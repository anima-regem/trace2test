from trace2test import store


def test_incident_idempotency(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    assert store.create_incident(conn, "trace-1", "alert", {}) is True
    assert store.create_incident(conn, "trace-1", "alert", {}) is False
    assert len(store.list_incidents(conn)) == 1


def test_case_and_runs_roundtrip(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    store.create_incident(conn, "trace-1", "alert", {})
    inc = store.list_incidents(conn)[0]
    store.create_case(conn, "case-1", inc["id"], "trace-1", "data/cases/case-1/case.json", "hash")
    store.attach_case(conn, inc["id"], "case-1")

    assert store.get_incident(conn, inc["id"])["case_id"] == "case-1"
    assert store.get_incident(conn, inc["id"])["status"] == "case_compiled"

    store.record_run(conn, "case-1", "reproduce", "baseline",
                     {"outcome": "semantic_failure", "prompt_version": "v1"})
    store.record_run(conn, "case-1", "verify", "candidate",
                     {"outcome": "pass", "prompt_version": "v2"})
    runs = store.list_runs(conn, "case-1")
    assert [r["kind"] for r in runs] == ["reproduce", "verify"]
