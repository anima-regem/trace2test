"""Replay runner: re-executes a compiled case against the agent-replay process.

Each run gets a fresh trace whose every span carries trace2test.* baggage attributes,
so original and replay runs are cleanly separable in SigNoz. The agent-replay process
is identical agent code — only its environment points at the world simulator.

- baseline runs: recorded LLM + simulated tools -> deterministic, $0, reproduces the bug
- candidate runs: live LLM (with the candidate prompt) + simulated tools -> safe fix test
"""

import time

import httpx
from opentelemetry import baggage, context
from opentelemetry.propagate import inject

from trace2test.config import AGENT_REPLAY_URL

# gpt-4o-mini pricing (USD per 1M tokens)
PRICE_IN_PER_M = 0.15
PRICE_OUT_PER_M = 0.60


def _run_once(case: dict, variant: str, prompt_version: str | None = None) -> dict:
    request = dict(case["request"])
    if prompt_version:
        request["prompt_version"] = prompt_version

    ctx = context.Context()
    ctx = baggage.set_baggage("trace2test.case_id", case["case_id"], ctx)
    ctx = baggage.set_baggage("trace2test.mode", "replay", ctx)
    ctx = baggage.set_baggage("trace2test.variant", variant, ctx)
    ctx = baggage.set_baggage("trace2test.source_trace_id", case["source"]["trace_id"], ctx)

    headers: dict[str, str] = {}
    inject(headers, context=ctx)  # baggage only — no traceparent, so the agent roots a fresh trace
    r = httpx.post(f"{AGENT_REPLAY_URL}/agent/run", json=request, headers=headers, timeout=180)
    r.raise_for_status()
    body = r.json()

    cost_usd = 0.0
    if variant == "candidate":  # baseline serves recorded responses — no tokens are spent
        cost_usd = (
            body.get("input_tokens", 0) * PRICE_IN_PER_M
            + body.get("output_tokens", 0) * PRICE_OUT_PER_M
        ) / 1_000_000
    return {
        "variant": variant,
        "prompt_version": body.get("prompt_version"),
        "outcome": body.get("outcome"),
        "failure_category": body.get("failure_category"),
        "attempted_minor": sum(
            x.get("amount_minor", 0) for x in body.get("attempted_refunds", [])
        ),
        "expected_minor": body.get("expected_refund_minor"),
        "attempted_refunds": body.get("attempted_refunds", []),
        "trace_id": body.get("trace_id"),
        "duration_ms": body.get("duration_ms", 0),
        "input_tokens": body.get("input_tokens", 0),
        "output_tokens": body.get("output_tokens", 0),
        "cost_usd": round(cost_usd, 6),
        "final_message": body.get("final_message", ""),
    }


def reproduce(case: dict) -> dict:
    """Baseline replay: recorded world, expected to reproduce the original failure."""
    result = _run_once(case, variant="baseline")
    observed = case["observed_failure"]
    result["reproduced"] = (
        result["outcome"] == observed.get("outcome")
        and result["failure_category"] == observed.get("failure_category")
        and result["attempted_minor"] == observed.get("attempted_refund_minor")
    )
    return result


def verify(case: dict, prompt_version: str, runs: int = 3) -> dict:
    """Candidate verification: live LLM with the candidate prompt, simulated world."""
    results = []
    for _ in range(runs):
        results.append(_run_once(case, variant="candidate", prompt_version=prompt_version))
        time.sleep(0.3)

    passes = sum(1 for r in results if r["outcome"] == "pass")
    verdict = "fixed" if passes == runs else ("flaky" if passes else "still_failing")
    return {
        "prompt_version": prompt_version,
        "runs": runs,
        "passes": passes,
        "verdict": verdict,
        "total_cost_usd": round(sum(r["cost_usd"] for r in results), 6),
        "mean_duration_ms": int(sum(r["duration_ms"] for r in results) / max(len(results), 1)),
        "results": results,
    }
