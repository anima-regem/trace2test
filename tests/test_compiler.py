import json

import pytest

from trace2test.compiler import CompileError, compile_case, load_case


class FakeClient:
    def __init__(self, spans):
        self._spans = spans

    def wait_for_trace(self, trace_id, timeout_s=60):
        return self._spans


def test_compile_case_extracts_everything(fake_trace_spans, cases_dir):
    case = compile_case("t" * 32, client=FakeClient(fake_trace_spans))

    assert case["case_id"] == f"case-{'t' * 12}"
    assert case["request"]["customer_email"] == "asha@example.com"
    assert case["expectation"]["expected_refund_minor"] == 249900
    assert case["observed_failure"]["failure_category"] == "multiple_refunds"
    assert case["observed_failure"]["attempted_refund_minor"] == 499800
    assert len(case["llm_exchanges"]) == 2
    assert len(case["tool_calls"]) == 2
    # exchanges ordered by start time
    assert case["llm_exchanges"][0]["response"]["tool_calls"]
    assert case["llm_exchanges"][1]["response"]["content"]
    # tool ordering respects start time (refund at 1025 before final llm at 1030)
    assert case["tool_calls"][0]["name"] == "crm.lookup_customer"
    assert case["tool_calls"][1]["name"] == "payments.refund_charge"

    on_disk = load_case(case["case_id"])
    assert on_disk == case


def test_compile_is_deterministic(fake_trace_spans, cases_dir):
    a = compile_case("t" * 32, client=FakeClient(fake_trace_spans))
    b = compile_case("t" * 32, client=FakeClient(fake_trace_spans))
    assert a["fixture_hash"] == b["fixture_hash"]


def test_compile_rejects_non_agent_trace(fake_trace_spans, cases_dir):
    spans = [s for s in fake_trace_spans if s["name"] != "agent.run"]
    with pytest.raises(CompileError, match="no agent.run span"):
        compile_case("t" * 32, client=FakeClient(spans))


def test_compile_rejects_trace_without_request(fake_trace_spans, cases_dir):
    for s in fake_trace_spans:
        s["attributes"].pop("agent.request_json", None)
    with pytest.raises(CompileError, match="agent.request_json"):
        compile_case("t" * 32, client=FakeClient(fake_trace_spans))
