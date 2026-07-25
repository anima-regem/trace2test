"""World simulator (stub — extended in P3)."""

from fastapi import FastAPI

app = FastAPI(title="trace2test-simulator")


@app.get("/healthz")
def healthz():
    return {"ok": True, "service": "trace2test-simulator"}
