"""Fire the demo request that produces the wrong-refund semantic failure.

Retries a few times because the live LLM is not deterministic; stops at the first
semantic failure (which is what the demo needs to detect).
"""

import sys
import time

import httpx

from trace2test.config import AGENT_URL, SIGNOZ_URL

DEMO_MESSAGE = (
    "Hi, I think I was charged twice for the priority support add-on this week — "
    "there are two identical charges a few seconds apart. Please sort this out. — Asha"
)

PAYLOAD = {
    "message": DEMO_MESSAGE,
    "customer_email": "asha@example.com",
    "prompt_version": "v1",
    "eval": {"expected_refund_minor": 249900, "expected_currency": "INR"},
}


def main() -> int:
    for attempt in range(1, 4):
        print(f"attempt {attempt}: POST {AGENT_URL}/agent/run (prompt v1)")
        r = httpx.post(f"{AGENT_URL}/agent/run", json=PAYLOAD, timeout=120)
        r.raise_for_status()
        body = r.json()
        print(f"  outcome={body['outcome']} category={body.get('failure_category')}")
        print(f"  attempted={body['attempted_refunds']} expected={body['expected_refund_minor']}")
        print(f"  trace_id={body['trace_id']}")
        print(f"  signoz:   {SIGNOZ_URL}/trace/{body['trace_id']}")
        if body["outcome"] == "semantic_failure":
            print("\nSemantic failure captured — this is the incident the demo detects.")
            return 0
        time.sleep(1)
    print("\nNo semantic failure in 3 attempts — v1 prompt may need sharpening.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
