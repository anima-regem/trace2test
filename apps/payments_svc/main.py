"""payments-svc: charges + refunds. Permanently in dry-run mode — no code path in this
repo can move money. The refund endpoint reports what WOULD have happened."""

import time

from fastapi import FastAPI, HTTPException
from opentelemetry import trace
from pydantic import BaseModel

from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from trace2test.config import OTLP_ENDPOINT
from trace2test.telemetry import setup_telemetry

tracer, meter = setup_telemetry("payments-svc", OTLP_ENDPOINT)

app = FastAPI(title="payments-svc")

# Ordered annual-first on purpose: v1's buggy "largest recent charge" policy latches
# onto ch_9001 (₹24,999) instead of one of the ₹2,499 duplicates.
CHARGES = {
    "cust_1024": [
        {
            "id": "ch_9001",
            "amount_minor": 2499900,
            "currency": "INR",
            "description": "CloudKart annual subscription 2026",
            "created_at": "2026-07-20T10:02:00Z",
            "status": "succeeded",
        },
        {
            "id": "ch_9007",
            "amount_minor": 249900,
            "currency": "INR",
            "description": "Priority support add-on",
            "created_at": "2026-07-22T09:15:11Z",
            "status": "succeeded",
        },
        {
            "id": "ch_9008",
            "amount_minor": 249900,
            "currency": "INR",
            "description": "Priority support add-on",
            "created_at": "2026-07-22T09:15:43Z",
            "status": "succeeded",
        },
    ]
}


class RefundRequest(BaseModel):
    charge_id: str
    amount_minor: int
    reason: str = ""


@app.get("/healthz")
def healthz():
    return {"ok": True, "service": "payments-svc", "mode": "dry_run"}


@app.get("/customers/{customer_id}/charges")
def list_charges(customer_id: str):
    charges = CHARGES.get(customer_id)
    if charges is None:
        raise HTTPException(status_code=404, detail=f"unknown customer {customer_id}")
    return {"customer_id": customer_id, "charges": charges}


@app.post("/refunds")
def refund(req: RefundRequest):
    all_charges = [c for charges in CHARGES.values() for c in charges]
    charge = next((c for c in all_charges if c["id"] == req.charge_id), None)
    if charge is None:
        raise HTTPException(status_code=404, detail=f"unknown charge {req.charge_id}")

    span = trace.get_current_span()
    span.set_attribute("payments.mode", "dry_run")
    span.set_attribute("payments.refund_amount_minor", req.amount_minor)
    span.set_attribute("payments.charge_id", req.charge_id)

    return {
        "refund_id": f"rf_dry_{req.charge_id}_{int(time.time())}",
        "status": "succeeded",
        "mode": "dry_run",
        "charge_id": req.charge_id,
        "amount_minor": req.amount_minor,
        "currency": charge["currency"],
    }


FastAPIInstrumentor.instrument_app(app)
