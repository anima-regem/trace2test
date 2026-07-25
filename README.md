# Trace2Test

> Your production failure should happen once. Trace2Test makes it a test forever.

An AI support agent just refunded a customer **twice** — ₹4,998 out the door instead of
₹2,499. No exception was thrown. Every HTTP call returned 200. Classic monitoring sees a
healthy system quietly losing money.

Trace2Test closes the loop that observability usually leaves open:

1. **Detect** — the agent's runs are evaluated in-band; semantic failures become SigNoz
   traces, metrics, and logs. A SigNoz alert fires and webhooks the control plane, which
   opens an incident pinned to the exact failing trace.
2. **Compile** — the control plane pulls that trace from SigNoz and distills it into a
   *case bundle*: the original request, every LLM exchange, every tool call, and the
   violated expectation. The trace **is** the test.
3. **Reproduce** — the same agent binary is re-run against a **world simulator** that
   serves the recorded LLM responses and simulated tools. The ₹4,998 double-refund
   replays deterministically, in ~100 ms, for $0, with zero side effects
   (`tool.mode=simulated` on every span).
4. **Verify** — a candidate fix (prompt `v2`) runs against the same simulated world with
   a live LLM, N times. Verdict: `fixed 3/3, cost $0.0013`. The replay traces land back
   in SigNoz next to the original, tagged `trace2test.variant=candidate`.

Built for the **Agents of SigNoz** hackathon, Track 1: AI & Agent Observability.

## Architecture

```mermaid
flowchart LR
    subgraph demo [Demo system - the patient]
        AG[agent-gateway :8100\nLLM tool-calling agent]
        PAY[payments-svc :8101]
        CRM[crm-svc :8102]
        AG -->|tools| PAY & CRM
        AG -->|chat| OPENAI[OpenAI]
    end

    subgraph signoz [SigNoz - Foundry-cast]
        SIG[SigNoz :8080\ntraces / metrics / logs]
        ALERT[alert: agent.eval.failures > 0]
    end

    subgraph t2t [Trace2Test - the machinery]
        CP[control plane :8787\nincidents / cases / runs / UI]
        SIM[world simulator :8788\nrecorded LLM + simulated tools]
        REP[agent-replay :8110\nsame agent code, env points at simulator]
    end

    AG -- OTLP --> SIG
    ALERT -- webhook --> CP
    CP -- pull failing trace --> SIG
    CP -- replay w/ baggage --> REP
    REP -->|OPENAI_BASE_URL, tool URLs| SIM
    REP -- OTLP, tagged trace2test.* --> SIG
```

The trick that makes replay honest: **the agent is never modified**. The replay process
is the identical FastAPI app started with three environment overrides
(`OPENAI_BASE_URL`, `PAYMENTS_URL`, `CRM_URL`) pointing at the simulator. Which case to
serve and whether the LLM is recorded or live travels as W3C **baggage**
(`trace2test.case_id`, `trace2test.variant`) — the same propagation machinery OTel
already uses, so every replay span in SigNoz carries the case id and the source trace id.

## Quickstart

Prereqs: Docker, [uv](https://docs.astral.sh/uv/), an OpenAI API key,
[Foundry](https://foundry.signoz.io) (`foundryctl`).

```bash
cp .env.example .env          # put your OPENAI_API_KEY in
make bootstrap                # uv sync + cast SigNoz via Foundry + provision alert/webhook
make services                 # start the 6 host processes
make seed                     # fire the ticket that makes the agent over-refund
```

Then either click through the UI at **http://localhost:8787** (the SigNoz alert opens the
incident within ~3 minutes; buttons drive compile → reproduce → verify), or run the whole
loop unattended:

```bash
make golden                   # failure -> alert -> incident -> case -> reproduce -> verify
```

SigNoz itself is at **http://localhost:8080** (`admin@trace2test.local` /
`Trace2Test!demo1`): the failing trace, the replay traces (filter
`trace2test.mode=replay`), the `POLICY VIOLATION` logs (trace-correlated), and the
`agent.eval.failures` metric + alert that started it all.

## What to look at

| Where | What you see |
| --- | --- |
| SigNoz trace of the failure | `agent.run → llm.exchange ×4 → tool.payments.refund_charge ×2 → eval.outcome` with `agent.attempted_refund_minor=499800` vs `expected=249900` |
| Control plane UI | incident (from the real alert) → case bundle → reproduce verdict → fix verdict |
| Replay trace in SigNoz | same span shapes, but `service=world-simulator` under the tools, `tool.mode=simulated`, `trace2test.variant=baseline` |
| `data/cases/case-*/case.json` | the compiled case: request, exchanges, tool calls, expectation, fixture hash |

## Repo map

```
apps/                agent-gateway, payments-svc, crm-svc (the demo system)
trace2test/          the product: contract, telemetry, signoz client, compiler,
                     simulator, replay runner, sqlite store
control_plane/       FastAPI control plane + single-file UI
prompts/             v1.txt (the bug) and v2.txt (the fix)
scripts/             dev_up/down, provisioning, seed, golden path
casting.yaml         Foundry deployment of SigNoz + SigNoz MCP
docs/                telemetry contract spec, 3-minute demo script
```

## Design notes

- **The eval is part of the system under observation.** `eval.outcome` spans +
  `agent.eval.*` metrics are first-class telemetry, so detection uses stock SigNoz
  machinery (threshold alert on a metric) — no side channel.
- **Reproduce is free and deterministic** because the recorded LLM responses are served
  back verbatim; **verify is honest** because the candidate prompt gets a *live* model
  while the world stays frozen.
- **Idempotency everywhere**: alert webhooks collapse onto one incident per trace;
  compiling twice yields the same `fixture_hash`.
- Everything SigNoz-facing goes through its real HTTP API (session auth, trace fetch,
  query_range, rule/channel provisioning) — discovered against SigNoz v0.134.

## Tests

```bash
make test    # compiler determinism, simulator replay/divergence, store idempotency
make lint
```
