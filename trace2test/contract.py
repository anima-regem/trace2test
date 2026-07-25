"""Integration Contract v1: the span names and attributes Trace2Test compiles from.

Any application that emits telemetry matching this contract — regardless of language
or framework — can have its failed traces compiled into regression cases.
"""

# ---- Span names -------------------------------------------------------------
SPAN_AGENT_RUN = "agent.run"
SPAN_LLM_EXCHANGE = "llm.exchange"  # wrapper around each model call; carries payloads
SPAN_EVAL = "eval.outcome"
SPAN_TOOL_PREFIX = "tool."  # e.g. tool.payments.refund_charge
SPAN_REPLAY_RUN = "trace2test.replay_run"  # emitted by the replay runner

# ---- Agent attributes -------------------------------------------------------
ATTR_AGENT_NAME = "agent.name"
ATTR_AGENT_VERSION = "agent.version"
ATTR_PROMPT_VERSION = "agent.prompt_version"
ATTR_AGENT_OUTCOME = "agent.outcome"  # pass | semantic_failure
ATTR_ATTEMPTED_REFUND = "agent.attempted_refund_minor"
ATTR_EXPECTED_REFUND = "agent.expected_refund_minor"

# ---- Eval attributes --------------------------------------------------------
ATTR_EVAL_SCORE = "eval.score"  # 1.0 pass / 0.0 fail
ATTR_EVAL_FAILURE_CATEGORY = "eval.failure_category"

# ---- Tool attributes --------------------------------------------------------
ATTR_TOOL_NAME = "tool.name"  # e.g. payments.refund_charge
ATTR_TOOL_SIDE_EFFECT = "tool.side_effect"  # bool
ATTR_TOOL_MODE = "tool.mode"  # live | dry_run | denied | recorded
ATTR_TOOL_REQUEST = "tool.request"  # bounded JSON string
ATTR_TOOL_RESPONSE = "tool.response"  # bounded JSON string

# ---- LLM exchange attributes (belt-and-suspenders alongside gen_ai.*) -------
ATTR_LLM_REQUEST = "llm.request_json"  # bounded JSON: {model, messages, tools}
ATTR_LLM_RESPONSE = "llm.response_json"  # bounded JSON: choice message
ATTR_LLM_INPUT_TOKENS = "gen_ai.usage.input_tokens"
ATTR_LLM_OUTPUT_TOKENS = "gen_ai.usage.output_tokens"

# ---- Trace2Test replay attributes (propagated via baggage) -------------------
ATTR_T2T_CASE_ID = "trace2test.case_id"
ATTR_T2T_VARIANT = "trace2test.variant"  # production | baseline | candidate
ATTR_T2T_RUN_ID = "trace2test.run_id"
ATTR_T2T_ORIGINAL_TRACE = "trace2test.original_trace_id"
ATTR_T2T_PROMPT_VERSION = "trace2test.prompt_version"
ATTR_T2T_FIXTURE_HASH = "trace2test.fixture_hash"
ATTR_T2T_SIDE_EFFECT_MODE = "trace2test.side_effect_mode"  # deny | dry_run

BAGGAGE_PREFIX = "trace2test."

# ---- Metrics ----------------------------------------------------------------
METRIC_EVAL_TOTAL = "agent.eval.total"
METRIC_EVAL_FAILURES = "agent.eval.failures"
METRIC_REPLAY_RUNS = "trace2test.replay.runs"

# ---- Outcomes / categories ---------------------------------------------------
OUTCOME_PASS = "pass"
OUTCOME_SEMANTIC_FAILURE = "semantic_failure"
CATEGORY_WRONG_AMOUNT = "wrong_amount"
CATEGORY_NO_REFUND = "no_refund"
CATEGORY_MULTIPLE_REFUNDS = "multiple_refunds"
CATEGORY_UNRECORDED_SIDE_EFFECT = "unrecorded_side_effect"

# Bound applied to recorded payload attributes (chars).
PAYLOAD_ATTR_LIMIT = 16_000

# Required evidence for a compilable trace (used by compiler validation).
REQUIRED_SPANS = (SPAN_AGENT_RUN, SPAN_LLM_EXCHANGE, SPAN_EVAL)
