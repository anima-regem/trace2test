"""Trace2Test control plane (stub — extended in P2)."""

from fastapi import FastAPI

from trace2test.config import OTLP_ENDPOINT
from trace2test.telemetry import setup_telemetry

tracer, meter = setup_telemetry("trace2test-control-plane", OTLP_ENDPOINT)

app = FastAPI(title="trace2test-control-plane")


@app.get("/healthz")
def healthz():
    return {"ok": True, "service": "trace2test-control-plane"}
