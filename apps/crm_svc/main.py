"""crm-svc: customer lookup. Synthetic demo data only — includes fake PII so the
Trace2Test redaction pass has something real to prove itself on."""

from fastapi import FastAPI, HTTPException
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from trace2test.config import OTLP_ENDPOINT
from trace2test.telemetry import setup_telemetry

tracer, meter = setup_telemetry("crm-svc", OTLP_ENDPOINT)

app = FastAPI(title="crm-svc")

CUSTOMERS = {
    "asha@example.com": {
        "id": "cust_1024",
        "name": "Asha Rao",
        "email": "asha@example.com",
        "phone": "+91-98765-43210",  # synthetic PII — must be redacted in compiled cases
        "plan": "annual",
        "payment_method": "visa •••• 4242",
    }
}


@app.get("/healthz")
def healthz():
    return {"ok": True, "service": "crm-svc"}


@app.get("/customers/lookup")
def lookup_customer(email: str):
    customer = CUSTOMERS.get(email.lower().strip())
    if not customer:
        raise HTTPException(status_code=404, detail=f"no customer for {email}")
    return customer


FastAPIInstrumentor.instrument_app(app)
