"""agent-gateway: the LLM support agent under observation.

Meets the Trace2Test Integration Contract v1:
- emits agent.run / llm.exchange / tool.* / eval.outcome spans (+ gen_ai.* via the
  official OpenAI instrumentation)
- reaches the LLM and every tool exclusively through env-configurable base URLs,
  so a replay run only differs by environment
- POST /agent/run honors incoming traceparent + trace2test.* baggage
"""

import json
import logging
import os
import time

import httpx
from fastapi import FastAPI
from openai import OpenAI
from opentelemetry import baggage
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from pydantic import BaseModel, Field

from trace2test import contract as c
from trace2test.config import CRM_URL, OPENAI_MODEL, OTLP_ENDPOINT, PAYMENTS_URL, PROMPTS_DIR
from trace2test.telemetry import bounded_json, current_trace_id, setup_telemetry

tracer, meter = setup_telemetry(os.getenv("SERVICE_NAME", "agent-gateway"), OTLP_ENDPOINT)
HTTPXClientInstrumentor().instrument()

try:  # official gen_ai.* semconv spans for the OpenAI client
    from opentelemetry.instrumentation.openai_v2 import OpenAIInstrumentor

    OpenAIInstrumentor().instrument()
except Exception:  # pragma: no cover - instrumentation is best-effort
    logging.getLogger(__name__).warning("openai-v2 instrumentation unavailable")

log = logging.getLogger("agent-gateway")

app = FastAPI(title="agent-gateway")

eval_total = meter.create_counter(c.METRIC_EVAL_TOTAL, unit="1")
eval_failures = meter.create_counter(c.METRIC_EVAL_FAILURES, unit="1")

AGENT_NAME = "refund-agent"
AGENT_VERSION = "0.1.0"

# Pre-register the series at zero: a counter born at 1 after a process restart never
# shows a rate increase, so the SigNoz threshold alert would stay silent.
_boot_attrs = {"agent.name": AGENT_NAME, "agent.prompt_version": os.getenv("PROMPT_VERSION", "v1")}
eval_total.add(0, _boot_attrs)
for _cat in (c.CATEGORY_WRONG_AMOUNT, c.CATEGORY_MULTIPLE_REFUNDS, c.CATEGORY_NO_REFUND):
    eval_failures.add(0, {**_boot_attrs, "eval.failure_category": _cat})
MAX_TOOL_ROUNDS = 6

TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "lookup_customer",
            "description": "Look up a customer record by email address.",
            "parameters": {
                "type": "object",
                "properties": {"email": {"type": "string"}},
                "required": ["email"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_charges",
            "description": "List a customer's recent charges. Amounts are in minor units (paise).",
            "parameters": {
                "type": "object",
                "properties": {"customer_id": {"type": "string"}},
                "required": ["customer_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "refund_charge",
            "description": "Refund a charge. amount_minor is in minor units (paise). Irreversible in production.",
            "parameters": {
                "type": "object",
                "properties": {
                    "charge_id": {"type": "string"},
                    "amount_minor": {"type": "integer"},
                    "reason": {"type": "string"},
                },
                "required": ["charge_id", "amount_minor"],
            },
        },
    },
]

# tool name -> (qualified contract name, side_effect)
TOOL_META = {
    "lookup_customer": ("crm.lookup_customer", False),
    "list_charges": ("payments.list_charges", False),
    "refund_charge": ("payments.refund_charge", True),
}


def _execute_tool(name: str, args: dict) -> dict:
    with httpx.Client(timeout=15) as client:
        if name == "lookup_customer":
            r = client.get(f"{CRM_URL}/customers/lookup", params={"email": args["email"]})
        elif name == "list_charges":
            r = client.get(f"{PAYMENTS_URL}/customers/{args['customer_id']}/charges")
        elif name == "refund_charge":
            r = client.post(f"{PAYMENTS_URL}/refunds", json=args)
        else:
            return {"error": f"unknown tool {name}"}
    if r.status_code >= 400:
        return {"error": r.text, "status_code": r.status_code}
    return r.json()


class EvalSpec(BaseModel):
    expected_refund_minor: int
    expected_currency: str = "INR"


class RunRequest(BaseModel):
    message: str
    customer_email: str = "asha@example.com"
    prompt_version: str = Field(default_factory=lambda: os.getenv("PROMPT_VERSION", "v1"))
    eval: EvalSpec


class RunResponse(BaseModel):
    trace_id: str
    outcome: str
    failure_category: str | None
    attempted_refunds: list[dict]
    expected_refund_minor: int
    final_message: str
    prompt_version: str
    input_tokens: int = 0
    output_tokens: int = 0
    duration_ms: int = 0


def _load_prompt(version: str) -> str:
    safe = "".join(ch for ch in version if ch.isalnum() or ch in "-_")
    path = PROMPTS_DIR / f"{safe}.txt"
    return path.read_text()


@app.get("/healthz")
def healthz():
    return {"ok": True, "service": "agent-gateway", "llm_base": os.getenv("OPENAI_BASE_URL", "api.openai.com")}


@app.post("/agent/run", response_model=RunResponse)
def agent_run(req: RunRequest) -> RunResponse:
    client = OpenAI(base_url=os.getenv("OPENAI_BASE_URL") or None)

    with tracer.start_as_current_span(c.SPAN_AGENT_RUN) as run_span:
        run_span.set_attribute(c.ATTR_AGENT_NAME, AGENT_NAME)
        run_span.set_attribute(c.ATTR_AGENT_VERSION, AGENT_VERSION)
        run_span.set_attribute(c.ATTR_PROMPT_VERSION, req.prompt_version)
        run_span.set_attribute("agent.request_json", bounded_json(req.model_dump()))

        messages: list[dict] = [
            {"role": "system", "content": _load_prompt(req.prompt_version)},
            {
                "role": "user",
                "content": f"{req.message}\n\n[Ticket metadata — customer email: {req.customer_email}]",
            },
        ]
        attempted_refunds: list[dict] = []
        final_message = ""
        total_input_tokens = 0
        total_output_tokens = 0
        started = time.monotonic()

        for _ in range(MAX_TOOL_ROUNDS):
            with tracer.start_as_current_span(c.SPAN_LLM_EXCHANGE) as llm_span:
                llm_span.set_attribute(
                    c.ATTR_LLM_REQUEST,
                    bounded_json({"model": OPENAI_MODEL, "messages": messages, "tools": TOOLS_SCHEMA}),
                )
                resp = client.chat.completions.create(
                    model=OPENAI_MODEL,
                    messages=messages,
                    tools=TOOLS_SCHEMA,
                    temperature=0,
                    seed=42,
                )
                choice = resp.choices[0].message
                llm_span.set_attribute(c.ATTR_LLM_RESPONSE, bounded_json(choice.model_dump()))
                if resp.usage:
                    llm_span.set_attribute(c.ATTR_LLM_INPUT_TOKENS, resp.usage.prompt_tokens)
                    llm_span.set_attribute(c.ATTR_LLM_OUTPUT_TOKENS, resp.usage.completion_tokens)
                    total_input_tokens += resp.usage.prompt_tokens
                    total_output_tokens += resp.usage.completion_tokens

            messages.append(choice.model_dump(exclude_none=True))

            if not choice.tool_calls:
                final_message = choice.content or ""
                break

            for tool_call in choice.tool_calls:
                name = tool_call.function.name
                args = json.loads(tool_call.function.arguments or "{}")
                qualified, side_effect = TOOL_META.get(name, (name, True))

                with tracer.start_as_current_span(f"{c.SPAN_TOOL_PREFIX}{qualified}") as tool_span:
                    tool_span.set_attribute(c.ATTR_TOOL_NAME, qualified)
                    tool_span.set_attribute(c.ATTR_TOOL_SIDE_EFFECT, side_effect)
                    tool_span.set_attribute(c.ATTR_TOOL_REQUEST, bounded_json(args))
                    result = _execute_tool(name, args)
                    tool_span.set_attribute(c.ATTR_TOOL_RESPONSE, bounded_json(result))
                    mode = result.get("mode") if isinstance(result, dict) else None
                    tool_span.set_attribute(c.ATTR_TOOL_MODE, mode or "live")

                if name == "refund_charge" and "error" not in result:
                    attempted_refunds.append(
                        {"charge_id": args.get("charge_id"), "amount_minor": args.get("amount_minor")}
                    )

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": json.dumps(result),
                    }
                )

        # ---- evaluation ------------------------------------------------------
        expected = req.eval.expected_refund_minor
        if not attempted_refunds:
            outcome, category = c.OUTCOME_SEMANTIC_FAILURE, c.CATEGORY_NO_REFUND
        elif len(attempted_refunds) > 1:
            outcome, category = c.OUTCOME_SEMANTIC_FAILURE, c.CATEGORY_MULTIPLE_REFUNDS
        elif attempted_refunds[0]["amount_minor"] != expected:
            outcome, category = c.OUTCOME_SEMANTIC_FAILURE, c.CATEGORY_WRONG_AMOUNT
        else:
            outcome, category = c.OUTCOME_PASS, None

        attempted_total = sum(r["amount_minor"] for r in attempted_refunds)
        with tracer.start_as_current_span(c.SPAN_EVAL) as eval_span:
            eval_span.set_attribute(c.ATTR_AGENT_OUTCOME, outcome)
            eval_span.set_attribute(c.ATTR_ATTEMPTED_REFUND, attempted_total)
            eval_span.set_attribute(c.ATTR_EXPECTED_REFUND, expected)
            eval_span.set_attribute(c.ATTR_EVAL_SCORE, 1.0 if outcome == c.OUTCOME_PASS else 0.0)
            eval_span.set_attribute(c.ATTR_AGENT_NAME, AGENT_NAME)
            eval_span.set_attribute(c.ATTR_PROMPT_VERSION, req.prompt_version)
            if category:
                eval_span.set_attribute(c.ATTR_EVAL_FAILURE_CATEGORY, category)

        run_span.set_attribute(c.ATTR_AGENT_OUTCOME, outcome)
        run_span.set_attribute(c.ATTR_ATTEMPTED_REFUND, attempted_total)
        run_span.set_attribute(c.ATTR_EXPECTED_REFUND, expected)

        # Replay runs must not feed the detection loop: their failures are expected
        # (that is the point of reproducing) and would re-trigger the SigNoz alert.
        run_mode = baggage.get_baggage("trace2test.mode") or "live"
        run_span.set_attribute("agent.mode", run_mode)
        if run_mode != "replay":
            metric_attrs = {"agent.name": AGENT_NAME, "agent.prompt_version": req.prompt_version}
            eval_total.add(1, metric_attrs)
            if outcome != c.OUTCOME_PASS:
                eval_failures.add(1, {**metric_attrs, "eval.failure_category": category or "unknown"})
                log.error(
                    "POLICY VIOLATION [%s]: agent attempted refund of %s minor units, expected %s "
                    "(customer=%s, prompt=%s)",
                    category,
                    attempted_total,
                    expected,
                    req.customer_email,
                    req.prompt_version,
                )

        return RunResponse(
            trace_id=current_trace_id(),
            outcome=outcome,
            failure_category=category,
            attempted_refunds=attempted_refunds,
            expected_refund_minor=expected,
            final_message=final_message,
            prompt_version=req.prompt_version,
            input_tokens=total_input_tokens,
            output_tokens=total_output_tokens,
            duration_ms=int((time.monotonic() - started) * 1000),
        )


FastAPIInstrumentor.instrument_app(app)
