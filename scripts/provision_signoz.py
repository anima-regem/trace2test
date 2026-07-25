"""Provision SigNoz for Trace2Test: admin account, webhook channel, alert rule.

Idempotent — safe to run repeatedly. The dashboard is provisioned in scripts/provision_dashboard
(P5). SigNoz runs in Docker, so the webhook URL uses host.docker.internal to reach the
control plane on the host.
"""

import sys

from trace2test.config import CONTROL_PLANE_URL, SIGNOZ_URL
from trace2test.signoz_client import SigNozClient

CHANNEL_NAME = "trace2test-webhook"
ALERT_NAME = "Agent semantic failure (Trace2Test)"


def webhook_url() -> str:
    # From inside the SigNoz container, the host's control plane is host.docker.internal.
    return CONTROL_PLANE_URL.replace("localhost", "host.docker.internal").replace(
        "127.0.0.1", "host.docker.internal"
    ) + "/webhooks/signoz"


# Verified against SigNoz v0.134: schemaVersion v2alpha1 + version v5 on POST /api/v1/rules.
# notificationSettings is required — v2alpha1 rules are rejected without it.
# Trace-based: counts eval.outcome spans marked semantic_failure (replays excluded via
# trace2test.mode). Span counts avoid metric temporality/cache pitfalls entirely.
ALERT_RULE = {
    "schemaVersion": "v2alpha1",
    "alert": ALERT_NAME,
    "alertType": "TRACES_BASED_ALERT",
    "ruleType": "threshold_rule",
    "version": "v5",
    "evalWindow": "5m0s",
    "frequency": "1m0s",
    "condition": {
        "compositeQuery": {
            "queryType": "builder",
            "panelType": "graph",
            "queries": [
                {
                    "type": "builder_query",
                    "spec": {
                        "name": "A",
                        "signal": "traces",
                        "stepInterval": 60,
                        "disabled": False,
                        "aggregations": [{"expression": "count()"}],
                        "filter": {
                            "expression": (
                                "name = 'eval.outcome' "
                                "AND agent.outcome = 'semantic_failure' "
                                "AND trace2test.mode NOT EXISTS"
                            )
                        },
                        "having": {"expression": ""},
                    },
                }
            ],
        },
        "selectedQueryName": "A",
        "thresholds": {
            "kind": "basic",
            "spec": [
                {
                    "name": "critical",
                    "target": 0,
                    "targetUnit": "",
                    "recoveryTarget": None,
                    "matchType": "1",
                    "op": "1",
                    "channels": [CHANNEL_NAME],
                }
            ],
        },
    },
    "evaluation": {"kind": "rolling", "spec": {"evalWindow": "5m0s", "frequency": "1m0s"}},
    "labels": {"severity": "critical", "source": "trace2test"},
    "annotations": {
        "summary": "An agent run was evaluated as a semantic failure.",
        "description": (
            "An eval.outcome span reported semantic_failure. Trace2Test will pull the "
            "failing trace and open an incident automatically."
        ),
    },
    "notificationSettings": {"groupBy": [], "renotify": {"enabled": False}},
}


def main() -> int:
    client = SigNozClient()

    created = client.register_if_needed()
    print(f"admin account: {'created' if created else 'already exists'}")

    client.login()
    print(f"login ok ({SIGNOZ_URL})")

    channel = client.create_webhook_channel(CHANNEL_NAME, webhook_url())
    print(f"webhook channel '{CHANNEL_NAME}' -> {webhook_url()}: ok ({str(channel)[:80]})")

    rule = client.create_rule(ALERT_RULE)
    print(f"alert rule '{ALERT_NAME}': ok ({str(rule)[:80]})")

    print("\nprovisioning complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
