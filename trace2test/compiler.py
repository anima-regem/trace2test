"""Case compiler: distills a failing SigNoz trace into a replayable case bundle.

A case bundle (data/cases/<case_id>/case.json) contains:
- the original agent request (reconstructed from the agent.run span)
- every recorded LLM exchange (request + response + token usage), in order
- every recorded tool call (request + response + side-effect flags), in order
- the evaluation expectation and observed failure

The bundle is everything the world simulator needs to replay the recorded world,
and everything the verifier needs to judge a candidate fix.
"""

import hashlib
import json
import time
from pathlib import Path

from trace2test import contract as c
from trace2test.config import CASES_DIR, SIGNOZ_URL
from trace2test.signoz_client import SigNozClient


class CompileError(RuntimeError):
    pass


def _loads(raw: str | None, default):
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return default


def compile_case(trace_id: str, client: SigNozClient | None = None,
                 alert_name: str | None = None) -> dict:
    """Compile the trace into a case bundle and write it to CASES_DIR."""
    client = client or SigNozClient()
    spans = client.wait_for_trace(trace_id, timeout_s=60)

    run_span = next((s for s in spans if s["name"] == c.SPAN_AGENT_RUN), None)
    if run_span is None:
        raise CompileError(f"trace {trace_id} has no {c.SPAN_AGENT_RUN} span — not an agent trace")
    eval_span = next((s for s in spans if s["name"] == c.SPAN_EVAL), None)
    if eval_span is None:
        raise CompileError(f"trace {trace_id} has no {c.SPAN_EVAL} span — cannot determine expectation")

    request = _loads(run_span["attributes"].get("agent.request_json"), None)
    if request is None:
        raise CompileError(
            f"trace {trace_id} predates agent.request_json recording — re-run the agent"
        )

    llm_exchanges = []
    for s in sorted(
        (s for s in spans if s["name"] == c.SPAN_LLM_EXCHANGE),
        key=lambda s: s["start_ms"],
    ):
        attrs = s["attributes"]
        llm_exchanges.append(
            {
                "index": len(llm_exchanges),
                "request": _loads(attrs.get(c.ATTR_LLM_REQUEST), {}),
                "response": _loads(attrs.get(c.ATTR_LLM_RESPONSE), {}),
                "input_tokens": int(attrs.get(c.ATTR_LLM_INPUT_TOKENS, 0) or 0),
                "output_tokens": int(attrs.get(c.ATTR_LLM_OUTPUT_TOKENS, 0) or 0),
            }
        )
    if not llm_exchanges:
        raise CompileError(f"trace {trace_id} has no {c.SPAN_LLM_EXCHANGE} spans")

    tool_calls = []
    for s in sorted(
        (s for s in spans if s["name"].startswith(c.SPAN_TOOL_PREFIX)),
        key=lambda s: s["start_ms"],
    ):
        attrs = s["attributes"]
        tool_calls.append(
            {
                "index": len(tool_calls),
                "name": attrs.get(c.ATTR_TOOL_NAME, s["name"].removeprefix(c.SPAN_TOOL_PREFIX)),
                "request": _loads(attrs.get(c.ATTR_TOOL_REQUEST), {}),
                "response": _loads(attrs.get(c.ATTR_TOOL_RESPONSE), {}),
                "side_effect": attrs.get(c.ATTR_TOOL_SIDE_EFFECT, "false") == "true",
                "mode": attrs.get(c.ATTR_TOOL_MODE, "live"),
            }
        )

    eval_attrs = eval_span["attributes"]
    run_attrs = run_span["attributes"]
    eval_spec = request.get("eval") or {}

    fixture_material = json.dumps(
        {"llm": llm_exchanges, "tools": tool_calls}, sort_keys=True
    ).encode()
    fixture_hash = hashlib.sha256(fixture_material).hexdigest()[:16]

    case_id = f"case-{trace_id[:12]}"
    case = {
        "case_id": case_id,
        "schema": "trace2test.case.v1",
        "source": {
            "trace_id": trace_id,
            "signoz_url": f"{SIGNOZ_URL}/trace/{trace_id}",
            "alert_name": alert_name,
            "compiled_at": time.time(),
        },
        "request": request,
        "expectation": {
            "expected_refund_minor": int(eval_attrs.get(c.ATTR_EXPECTED_REFUND, 0) or 0),
            "expected_currency": eval_spec.get("expected_currency", "INR"),
            "max_refund_calls": 1,
        },
        "observed_failure": {
            "outcome": eval_attrs.get(c.ATTR_AGENT_OUTCOME),
            "failure_category": eval_attrs.get(c.ATTR_EVAL_FAILURE_CATEGORY),
            "attempted_refund_minor": int(eval_attrs.get(c.ATTR_ATTEMPTED_REFUND, 0) or 0),
            "prompt_version": run_attrs.get(c.ATTR_PROMPT_VERSION),
        },
        "llm_exchanges": llm_exchanges,
        "tool_calls": tool_calls,
        "fixture_hash": fixture_hash,
        "metadata": {
            "agent_name": run_attrs.get(c.ATTR_AGENT_NAME),
            "agent_version": run_attrs.get(c.ATTR_AGENT_VERSION),
            "model": llm_exchanges[0]["request"].get("model"),
            "span_count": len(spans),
        },
    }

    case_dir = CASES_DIR / case_id
    case_dir.mkdir(parents=True, exist_ok=True)
    (case_dir / "case.json").write_text(json.dumps(case, indent=2))
    return case


def load_case(case_id: str) -> dict:
    path = CASES_DIR / case_id / "case.json"
    if not path.exists():
        raise CompileError(f"no such case: {case_id}")
    return json.loads(path.read_text())


def list_case_ids() -> list[str]:
    if not CASES_DIR.exists():
        return []
    return sorted(p.parent.name for p in CASES_DIR.glob("*/case.json"))


if __name__ == "__main__":
    import sys

    case = compile_case(sys.argv[1])
    print(json.dumps({k: case[k] for k in ("case_id", "expectation", "observed_failure",
                                           "fixture_hash")}, indent=2))
    print(f"llm_exchanges: {len(case['llm_exchanges'])}, tool_calls: {len(case['tool_calls'])}")
    print(f"written to {CASES_DIR / case['case_id'] / 'case.json'}")
