"""Trace2Test control plane.

Receives SigNoz alert webhooks, resolves them to failing traces, and manages the
incident -> case -> verification lifecycle. Webhook intake is idempotent: alertmanager
retries and duplicate alerts collapse onto one incident per trace_id.
"""

import logging

from fastapi import FastAPI, HTTPException, Request
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from trace2test import store
from trace2test.config import OTLP_ENDPOINT, SIGNOZ_URL
from trace2test.signoz_client import SigNozClient, SigNozError
from trace2test.telemetry import setup_telemetry

tracer, meter = setup_telemetry("trace2test-control-plane", OTLP_ENDPOINT)

log = logging.getLogger("control-plane")

app = FastAPI(title="trace2test-control-plane")
signoz = SigNozClient()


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


FastAPIInstrumentor.instrument_app(app)
