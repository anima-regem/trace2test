import json

import pytest
from fastapi.testclient import TestClient

from trace2test.compiler import compile_case
from trace2test.simulator import app


class FakeClient:
    def __init__(self, spans):
        self._spans = spans

    def wait_for_trace(self, trace_id, timeout_s=60):
        return self._spans


@pytest.fixture
def sim(fake_trace_spans, cases_dir):
    case = compile_case("t" * 32, client=FakeClient(fake_trace_spans))
    return TestClient(app), case


def _headers(case_id, variant="baseline", trace="a" * 32):
    return {
        "baggage": f"trace2test.case_id={case_id},trace2test.variant={variant},trace2test.mode=replay",
        "traceparent": f"00-{trace}-{'b' * 16}-01",
    }


def test_llm_replay_serves_recorded_sequence(sim):
    client, case = sim
    h = _headers(case["case_id"])
    r1 = client.post("/v1/chat/completions", json={"model": "gpt-4o-mini"}, headers=h)
    assert r1.status_code == 200
    assert r1.json()["choices"][0]["message"]["tool_calls"]
    r2 = client.post("/v1/chat/completions", json={"model": "gpt-4o-mini"}, headers=h)
    assert r2.json()["choices"][0]["message"]["content"] == "I refunded the duplicate charge."
    # exceeding the recorded exchanges is a divergence, not silence
    r3 = client.post("/v1/chat/completions", json={"model": "gpt-4o-mini"}, headers=h)
    assert r3.status_code == 409


def test_llm_replay_counts_per_trace(sim):
    client, case = sim
    r1 = client.post("/v1/chat/completions", json={}, headers=_headers(case["case_id"], trace="c" * 32))
    r2 = client.post("/v1/chat/completions", json={}, headers=_headers(case["case_id"], trace="d" * 32))
    # both fresh traces get exchange #0
    assert r1.json()["choices"][0]["message"]["tool_calls"]
    assert r2.json()["choices"][0]["message"]["tool_calls"]


def test_requires_case_baggage(sim):
    client, _ = sim
    r = client.post("/v1/chat/completions", json={})
    assert r.status_code == 400


def test_tools_serve_recorded_world(sim):
    client, case = sim
    h = _headers(case["case_id"])
    r = client.get("/tools/crm/customers/lookup", params={"email": "asha@example.com"}, headers=h)
    assert r.json()["id"] == "cust_1024"


def test_recorded_refund_is_marked_simulated(sim):
    client, case = sim
    h = _headers(case["case_id"])
    r = client.post("/tools/payments/refunds",
                    json={"charge_id": "ch_9008", "amount_minor": 249900}, headers=h)
    body = r.json()
    assert body["status"] == "succeeded"
    assert body["mode"] == "simulated"


def test_novel_refund_is_synthesized_not_executed(sim):
    client, case = sim
    h = _headers(case["case_id"])
    r = client.post("/tools/payments/refunds",
                    json={"charge_id": "ch_9001", "amount_minor": 1}, headers=h)
    body = r.json()
    assert body["mode"] == "simulated"
    assert body["charge_id"] == "ch_9001"
