"""World simulator: replays the recorded world for a compiled case.

The agent-replay process is pointed here via environment only:
- OPENAI_BASE_URL  -> /v1            (chat completions)
- CRM_URL          -> /tools/crm     (customer lookup)
- PAYMENTS_URL     -> /tools/payments (charges + refunds)

Which case to simulate and how travels in W3C baggage (set by the replay runner and
propagated through the agent automatically):
- trace2test.case_id  -> which recorded world to serve
- trace2test.variant  -> baseline: serve recorded LLM responses (deterministic, $0)
                         candidate: proxy the LLM call to the real provider, but keep
                         tools simulated (safe to test fixes)

Refunds NEVER touch a real system here: recorded responses are replayed, novel refund
attempts get a synthesized 'simulated' response.
"""

import json
import logging
import os
import time
from urllib.parse import unquote

import httpx
from fastapi import FastAPI, HTTPException, Request
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from trace2test.compiler import CompileError, load_case
from trace2test.config import OTLP_ENDPOINT
from trace2test.telemetry import setup_telemetry

tracer, meter = setup_telemetry("world-simulator", OTLP_ENDPOINT)

log = logging.getLogger("world-simulator")

app = FastAPI(title="trace2test-simulator")

# (case_id, replay_trace_id) -> number of LLM exchanges already served
_exchange_counters: dict[tuple[str, str], int] = {}


def _baggage(request: Request) -> dict[str, str]:
    raw = request.headers.get("baggage", "")
    out: dict[str, str] = {}
    for part in raw.split(","):
        k, _, v = part.strip().partition("=")
        if k and v:
            out[k] = unquote(v.split(";")[0])
    return out


def _replay_trace_id(request: Request) -> str:
    tp = request.headers.get("traceparent", "")
    parts = tp.split("-")
    return parts[1] if len(parts) >= 3 else "no-trace"


def _case_for(request: Request) -> tuple[dict, dict[str, str]]:
    bag = _baggage(request)
    case_id = bag.get("trace2test.case_id") or request.headers.get("x-trace2test-case")
    if not case_id:
        raise HTTPException(status_code=400, detail="no trace2test.case_id in baggage")
    try:
        return load_case(case_id), bag
    except CompileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/healthz")
def healthz():
    return {"ok": True, "service": "trace2test-simulator"}


# ---- LLM ---------------------------------------------------------------------------


@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    case, bag = _case_for(request)
    variant = bag.get("trace2test.variant", "baseline")
    body = await request.json()

    if variant == "candidate":
        return _proxy_llm(body)

    key = (case["case_id"], _replay_trace_id(request))
    index = _exchange_counters.get(key, 0)
    exchanges = case["llm_exchanges"]
    if index >= len(exchanges):
        raise HTTPException(
            status_code=409,
            detail=(
                f"replay divergence: agent made LLM call #{index + 1} but the recorded "
                f"trace has only {len(exchanges)} exchanges"
            ),
        )
    _exchange_counters[key] = index + 1
    recorded = exchanges[index]
    message = recorded["response"]

    return {
        "id": f"chatcmpl-replay-{case['case_id']}-{index}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": body.get("model", case["metadata"].get("model", "recorded")),
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": "tool_calls" if message.get("tool_calls") else "stop",
            }
        ],
        "usage": {
            "prompt_tokens": recorded.get("input_tokens", 0),
            "completion_tokens": recorded.get("output_tokens", 0),
            "total_tokens": recorded.get("input_tokens", 0) + recorded.get("output_tokens", 0),
        },
    }


def _proxy_llm(body: dict) -> dict:
    api_key = os.getenv("OPENAI_PROXY_API_KEY") or os.getenv("OPENAI_API_KEY", "")
    if not api_key or api_key == "recorded-world":
        raise HTTPException(status_code=502, detail="simulator has no real OPENAI_API_KEY for candidate runs")
    r = httpx.post(
        "https://api.openai.com/v1/chat/completions",
        json=body,
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=120,
    )
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"upstream LLM error: {r.text[:300]}")
    return r.json()


# ---- tools -------------------------------------------------------------------------


def _recorded_tools(case: dict, name: str) -> list[dict]:
    return [t for t in case["tool_calls"] if t["name"] == name]


@app.get("/tools/crm/customers/lookup")
def sim_lookup(email: str, request: Request):
    case, _ = _case_for(request)
    recorded = _recorded_tools(case, "crm.lookup_customer")
    for t in recorded:
        if t["request"].get("email") == email:
            return t["response"]
    if recorded:
        return recorded[0]["response"]
    raise HTTPException(status_code=404, detail=f"no recorded lookup for {email}")


@app.get("/tools/payments/customers/{customer_id}/charges")
def sim_charges(customer_id: str, request: Request):
    case, _ = _case_for(request)
    recorded = _recorded_tools(case, "payments.list_charges")
    for t in recorded:
        if t["response"].get("customer_id") == customer_id:
            return t["response"]
    if recorded:
        return recorded[0]["response"]
    raise HTTPException(status_code=404, detail=f"no recorded charges for {customer_id}")


@app.post("/tools/payments/refunds")
async def sim_refund(request: Request):
    case, _ = _case_for(request)
    body = await request.json()
    for t in _recorded_tools(case, "payments.refund_charge"):
        if (
            t["request"].get("charge_id") == body.get("charge_id")
            and t["request"].get("amount_minor") == body.get("amount_minor")
        ):
            resp = dict(t["response"])
            resp["mode"] = "simulated"
            return resp
    # Novel refund attempt (e.g. a candidate fix behaving differently): synthesize.
    return {
        "refund_id": f"rf_sim_{body.get('charge_id', 'unknown')}_{int(time.time())}",
        "status": "succeeded",
        "mode": "simulated",
        "charge_id": body.get("charge_id"),
        "amount_minor": body.get("amount_minor"),
        "currency": case["expectation"].get("expected_currency", "INR"),
    }


FastAPIInstrumentor.instrument_app(app)
