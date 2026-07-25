import json

import pytest

RECORDED_ASSISTANT_TOOLCALL = {
    "role": "assistant",
    "content": None,
    "tool_calls": [
        {
            "id": "call_1",
            "type": "function",
            "function": {"name": "lookup_customer", "arguments": '{"email": "asha@example.com"}'},
        }
    ],
}

RECORDED_ASSISTANT_FINAL = {
    "role": "assistant",
    "content": "I refunded the duplicate charge.",
    "tool_calls": None,
}


def _span(name, attrs, start_ms=1000, span_id="s1", parent=None):
    return {
        "span_id": span_id,
        "trace_id": "t" * 32,
        "parent_span_id": parent,
        "service": "agent-gateway",
        "name": name,
        "kind": "Internal",
        "start_ms": start_ms,
        "duration_ns": 1_000_000,
        "attributes": attrs,
        "events": [],
        "has_error": False,
    }


@pytest.fixture
def fake_trace_spans():
    request_json = json.dumps(
        {
            "message": "I was charged twice, please fix it",
            "customer_email": "asha@example.com",
            "prompt_version": "v1",
            "eval": {"expected_refund_minor": 249900, "expected_currency": "INR"},
        }
    )
    return [
        _span(
            "agent.run",
            {
                "agent.name": "refund-agent",
                "agent.version": "0.1.0",
                "agent.prompt_version": "v1",
                "agent.request_json": request_json,
                "agent.outcome": "semantic_failure",
            },
            start_ms=1000,
            span_id="root",
        ),
        _span(
            "llm.exchange",
            {
                "llm.request_json": json.dumps({"model": "gpt-4o-mini", "messages": []}),
                "llm.response_json": json.dumps(RECORDED_ASSISTANT_TOOLCALL),
                "llm.input_tokens": "500",
                "llm.output_tokens": "20",
            },
            start_ms=1010,
            span_id="llm1",
            parent="root",
        ),
        _span(
            "tool.crm.lookup_customer",
            {
                "tool.name": "crm.lookup_customer",
                "tool.request": json.dumps({"email": "asha@example.com"}),
                "tool.response": json.dumps({"id": "cust_1024", "email": "asha@example.com"}),
                "tool.side_effect": "false",
                "tool.mode": "live",
            },
            start_ms=1020,
            span_id="tool1",
            parent="root",
        ),
        _span(
            "llm.exchange",
            {
                "llm.request_json": json.dumps({"model": "gpt-4o-mini", "messages": []}),
                "llm.response_json": json.dumps(RECORDED_ASSISTANT_FINAL),
                "llm.input_tokens": "600",
                "llm.output_tokens": "15",
            },
            start_ms=1030,
            span_id="llm2",
            parent="root",
        ),
        _span(
            "tool.payments.refund_charge",
            {
                "tool.name": "payments.refund_charge",
                "tool.request": json.dumps({"charge_id": "ch_9008", "amount_minor": 249900}),
                "tool.response": json.dumps(
                    {"refund_id": "rf_1", "status": "succeeded", "mode": "dry_run",
                     "charge_id": "ch_9008", "amount_minor": 249900, "currency": "INR"}
                ),
                "tool.side_effect": "true",
                "tool.mode": "dry_run",
            },
            start_ms=1025,
            span_id="tool2",
            parent="root",
        ),
        _span(
            "eval.outcome",
            {
                "agent.outcome": "semantic_failure",
                "eval.failure_category": "multiple_refunds",
                "agent.attempted_refund_minor": "499800",
                "agent.expected_refund_minor": "249900",
                "eval.score": "0",
                "agent.prompt_version": "v1",
            },
            start_ms=1040,
            span_id="eval1",
            parent="root",
        ),
    ]


@pytest.fixture
def cases_dir(tmp_path, monkeypatch):
    import trace2test.compiler as compiler

    monkeypatch.setattr(compiler, "CASES_DIR", tmp_path)
    return tmp_path
