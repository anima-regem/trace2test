"""Trace2Test control plane.

Receives SigNoz alert webhooks, resolves them to failing traces, and manages the
incident -> case -> verification lifecycle. Webhook intake is idempotent: alertmanager
retries and duplicate alerts collapse onto one incident per trace_id.
"""

import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from trace2test import replay, store
from trace2test.compiler import CompileError, compile_case, list_case_ids, load_case
from trace2test.config import OTLP_ENDPOINT, SIGNOZ_URL
from trace2test.signoz_client import SigNozClient, SigNozError
from trace2test.telemetry import setup_telemetry

tracer, meter = setup_telemetry("trace2test-control-plane", OTLP_ENDPOINT)

log = logging.getLogger("control-plane")

app = FastAPI(title="trace2test-control-plane")
signoz = SigNozClient()


STATIC_DIR = Path(__file__).parent / "static"


@app.get("/", include_in_schema=False)
def ui():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/healthz")
def healthz():
    return {"ok": True, "service": "trace2test-control-plane"}


@app.post("/webhooks/signoz")
async def signoz_webhook(request: Request):
    """Alertmanager-style webhook from SigNoz.

    The alert payload identifies *that* agents are failing; the control plane asks
    SigNoz *which* traces failed (last 15m) and opens one incident per trace.
    Always returns 200 so alertmanager does not retry-storm; failures are reported
    in the body and logged.
    """
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    alerts = payload.get("alerts") or [{}]
    alert_name = (
        alerts[0].get("labels", {}).get("alertname")
        or payload.get("groupLabels", {}).get("alertname")
        or "unknown-alert"
    )

    try:
        trace_ids = signoz.search_failing_eval_traces(lookback_minutes=60)
    except SigNozError as exc:
        log.error("webhook received but SigNoz query failed: %s", exc)
        return {"ok": False, "error": str(exc), "incidents_created": 0}

    created = 0
    conn = store.connect()
    try:
        for trace_id in trace_ids:
            summary = {
                "alert_name": alert_name,
                "signoz_trace_url": signoz.trace_url(trace_id),
            }
            if store.create_incident(conn, trace_id, alert_name, summary):
                created += 1
                log.info("incident opened for trace %s", trace_id)
    finally:
        conn.close()

    return {
        "ok": True,
        "alert_name": alert_name,
        "matching_traces": len(trace_ids),
        "incidents_created": created,
    }


@app.get("/api/incidents")
def api_incidents():
    conn = store.connect()
    try:
        incidents = store.list_incidents(conn)
    finally:
        conn.close()
    for inc in incidents:
        inc["signoz_url"] = f"{SIGNOZ_URL}/trace/{inc['trace_id']}"
    return {"incidents": incidents}


@app.get("/api/incidents/{incident_id}")
def api_incident(incident_id: int):
    conn = store.connect()
    try:
        inc = store.get_incident(conn, incident_id)
    finally:
        conn.close()
    if not inc:
        raise HTTPException(status_code=404, detail="no such incident")
    inc["signoz_url"] = f"{SIGNOZ_URL}/trace/{inc['trace_id']}"
    return inc


@app.post("/api/incidents/{incident_id}/compile")
def api_compile(incident_id: int):
    """Compile the incident's failing trace into a replayable case bundle."""
    conn = store.connect()
    try:
        inc = store.get_incident(conn, incident_id)
        if not inc:
            raise HTTPException(status_code=404, detail="no such incident")
        with tracer.start_as_current_span("case.compile") as span:
            span.set_attribute("trace2test.source_trace_id", inc["trace_id"])
            try:
                case = compile_case(inc["trace_id"], client=signoz, alert_name=inc["alert_name"])
            except CompileError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            span.set_attribute("trace2test.case_id", case["case_id"])
        store.create_case(
            conn,
            case["case_id"],
            incident_id,
            inc["trace_id"],
            f"data/cases/{case['case_id']}/case.json",
            case["fixture_hash"],
        )
        store.attach_case(conn, incident_id, case["case_id"])
    finally:
        conn.close()
    return {
        "case_id": case["case_id"],
        "fixture_hash": case["fixture_hash"],
        "expectation": case["expectation"],
        "observed_failure": case["observed_failure"],
        "llm_exchanges": len(case["llm_exchanges"]),
        "tool_calls": len(case["tool_calls"]),
    }


@app.get("/api/cases")
def api_cases():
    conn = store.connect()
    try:
        rows = store.list_cases(conn)
    finally:
        conn.close()
    known = set(list_case_ids())
    for row in rows:
        row["bundle_present"] = row["id"] in known
    return {"cases": rows}


@app.post("/api/cases/{case_id}/reproduce")
def api_reproduce(case_id: str):
    """Replay the case against the recorded world. Deterministic, no LLM cost."""
    try:
        case = load_case(case_id)
    except CompileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    with tracer.start_as_current_span("case.reproduce") as span:
        span.set_attribute("trace2test.case_id", case_id)
        result = replay.reproduce(case)
        span.set_attribute("trace2test.reproduced", result["reproduced"])
    conn = store.connect()
    try:
        store.record_run(conn, case_id, "reproduce", "baseline", result)
    finally:
        conn.close()
    result["replay_trace_url"] = f"{SIGNOZ_URL}/trace/{result['trace_id']}"
    return result


@app.post("/api/cases/{case_id}/verify")
def api_verify(case_id: str, prompt_version: str = "v2", runs: int = 3):
    """Test a candidate prompt against the case: live LLM, simulated world."""
    try:
        case = load_case(case_id)
    except CompileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    with tracer.start_as_current_span("case.verify") as span:
        span.set_attribute("trace2test.case_id", case_id)
        span.set_attribute("trace2test.candidate_prompt", prompt_version)
        report = replay.verify(case, prompt_version, runs=runs)
        span.set_attribute("trace2test.verdict", report["verdict"])
    conn = store.connect()
    try:
        for r in report["results"]:
            store.record_run(conn, case_id, "verify", "candidate", r)
    finally:
        conn.close()
    for r in report["results"]:
        r["replay_trace_url"] = f"{SIGNOZ_URL}/trace/{r['trace_id']}"
    return report


@app.get("/api/runs")
def api_runs(case_id: str | None = None):
    conn = store.connect()
    try:
        return {"runs": store.list_runs(conn, case_id)}
    finally:
        conn.close()


FastAPIInstrumentor.instrument_app(app)
