# Trace2Test Integration Contract v1

Any agent that emits this telemetry gets detect → compile → reproduce → verify for free.
The demo's refund agent is one implementation; nothing in `trace2test/` imports it.

## Spans (per agent run, one trace)

| Span | Required attributes | Purpose |
| --- | --- | --- |
| `agent.run` (root) | `agent.name`, `agent.version`, `agent.prompt_version`, `agent.request_json`, `agent.outcome`, `agent.attempted_refund_minor`, `agent.expected_refund_minor` | run envelope; `agent.request_json` is what the compiler replays |
| `llm.exchange` (one per model call) | `llm.request_json`, `llm.response_json`, `llm.input_tokens`, `llm.output_tokens` | the recorded world for the simulator; response is the OpenAI assistant message |
| `tool.<service>.<name>` (one per tool call) | `tool.name`, `tool.request`, `tool.response`, `tool.side_effect`, `tool.mode` (`live` / `dry_run` / `simulated` / `denied`) | recorded fixtures + the side-effect audit trail |
| `eval.outcome` | `agent.outcome` (`pass` / `semantic_failure`), `eval.failure_category` (`wrong_amount` / `multiple_refunds` / `no_refund` / `wrong_charge`), `eval.score`, `agent.attempted_refund_minor`, `agent.expected_refund_minor` | in-band evaluation — this is what SigNoz alerts on |

JSON payload attributes are truncated at 8 KB (`bounded_json`).

## Metrics

- `agent.eval.total` (counter) — labeled `agent.name`, `agent.prompt_version`
- `agent.eval.failures` (counter) — plus `eval.failure_category`

The provisioned SigNoz alert is a threshold rule on `agent.eval.failures` (rate > 0,
1m frequency, 5m window) delivered to the `trace2test-webhook` channel.

## Logs

Semantic failures log `POLICY VIOLATION [...]` at ERROR level through the OTel logging
handler, so they are trace-correlated in SigNoz.

## Baggage (replay control channel)

The replay runner sets W3C baggage; OTel propagation carries it through the agent into
the simulator, and a `BaggageSpanProcessor` copies `trace2test.*` entries onto every
span so replays are queryable in SigNoz:

- `trace2test.case_id` — which recorded world the simulator serves
- `trace2test.mode` — `replay`
- `trace2test.variant` — `baseline` (recorded LLM) or `candidate` (live LLM, simulated tools)
- `trace2test.source_trace_id` — the production trace this replay descends from

## Environment seams (what makes an agent replayable)

The agent must reach its LLM and every tool through env-configurable base URLs:
`OPENAI_BASE_URL`, `PAYMENTS_URL`, `CRM_URL`. The replay process is the same code with
those three variables pointed at the world simulator.

## Case bundle (`data/cases/<case_id>/case.json`, schema `trace2test.case.v1`)

- `request` — the original `/agent/run` body (from `agent.request_json`)
- `expectation` — expected refund, currency, max refund calls
- `observed_failure` — outcome, category, attempted amount, prompt version
- `llm_exchanges[]` / `tool_calls[]` — ordered recorded fixtures
- `fixture_hash` — sha256 over the fixtures; compiling the same trace twice is identical
