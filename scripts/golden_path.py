"""End-to-end golden path: failure -> alert -> incident -> case -> reproduce -> verify.

This is the full Trace2Test loop using the REAL SigNoz alert (no shortcuts). Expect
~3-5 minutes wall time, dominated by the alert evaluation cycle (1m frequency +
alertmanager group wait).
"""

import sys
import time

import httpx

from scripts.seed_demo import PAYLOAD
from trace2test.config import AGENT_URL, CONTROL_PLANE_URL, SIGNOZ_URL

STEP = 0


def step(msg: str) -> None:
    global STEP
    STEP += 1
    print(f"\n[{STEP}] {msg}")


def main() -> int:
    t0 = time.time()

    step("seed: firing the customer ticket at the LIVE agent (prompt v1)")
    r = httpx.post(f"{AGENT_URL}/agent/run", json=PAYLOAD, timeout=120)
    r.raise_for_status()
    run = r.json()
    trace_id = run["trace_id"]
    print(f"    outcome={run['outcome']} category={run['failure_category']}")
    print(f"    attempted={sum(x['amount_minor'] for x in run['attempted_refunds'])} "
          f"expected={run['expected_refund_minor']} (minor units)")
    print(f"    trace: {SIGNOZ_URL}/trace/{trace_id}")
    if run["outcome"] != "semantic_failure":
        print("    agent did not fail this run — golden path needs a failure; re-run")
        return 1

    step("detect: waiting for the SigNoz alert to fire and open an incident (~2-4 min)")
    incident = None
    for _ in range(60):
        incs = httpx.get(f"{CONTROL_PLANE_URL}/api/incidents", timeout=10).json()["incidents"]
        incident = next((i for i in incs if i["trace_id"] == trace_id), None)
        if incident:
            break
        print("    …", end="", flush=True)
        time.sleep(10)
    print()
    if not incident:
        print("    no incident within 10 min — check alert rule / webhook channel")
        return 1
    print(f"    incident #{incident['id']} opened by alert '{incident['alert_name']}'")

    step("compile: distilling the failing trace into a replayable case")
    r = httpx.post(f"{CONTROL_PLANE_URL}/api/incidents/{incident['id']}/compile", timeout=120)
    r.raise_for_status()
    case = r.json()
    print(f"    case={case['case_id']} fixture={case['fixture_hash']} "
          f"llm_exchanges={case['llm_exchanges']} tool_calls={case['tool_calls']}")

    step("reproduce: replaying against the recorded world (deterministic, $0)")
    r = httpx.post(f"{CONTROL_PLANE_URL}/api/cases/{case['case_id']}/reproduce", timeout=120)
    r.raise_for_status()
    repro = r.json()
    print(f"    reproduced={repro['reproduced']} in {repro['duration_ms']}ms "
          f"(attempted={repro['attempted_minor']} vs expected={repro['expected_minor']})")
    print(f"    replay trace: {repro['replay_trace_url']}")
    if not repro["reproduced"]:
        print("    replay did not reproduce the recorded failure")
        return 1

    step("verify: testing candidate prompt v2 — live LLM, simulated world, 3 runs")
    r = httpx.post(
        f"{CONTROL_PLANE_URL}/api/cases/{case['case_id']}/verify",
        params={"prompt_version": "v2", "runs": 3},
        timeout=600,
    )
    r.raise_for_status()
    verdict = r.json()
    print(f"    verdict={verdict['verdict']} ({verdict['passes']}/{verdict['runs']} passed) "
          f"cost=${verdict['total_cost_usd']}")

    ok = verdict["verdict"] == "fixed"
    print(f"\n{'GOLDEN PATH COMPLETE' if ok else 'GOLDEN PATH FAILED'} "
          f"in {int(time.time() - t0)}s")
    print(f"  control plane: {CONTROL_PLANE_URL}")
    print(f"  signoz:        {SIGNOZ_URL}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
