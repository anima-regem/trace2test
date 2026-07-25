#!/usr/bin/env bash
# Start all Trace2Test host processes (demo services, simulator, control plane).
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ -f .env ]]; then set -a; source .env; set +a; fi

export OTEL_EXPORTER_OTLP_ENDPOINT="${OTEL_EXPORTER_OTLP_ENDPOINT:-http://localhost:4318}"
export OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=true

mkdir -p data/pids data/logs

start() { # start <name> <port> <module> [ENV=VAL ...]
  local name="$1" port="$2" module="$3"; shift 3
  if [[ -f "data/pids/${name}.pid" ]] && kill -0 "$(cat "data/pids/${name}.pid")" 2>/dev/null; then
    echo "• ${name} already running (pid $(cat "data/pids/${name}.pid"))"
    return
  fi
  env "$@" uv run uvicorn "$module" --host 127.0.0.1 --port "$port" \
    > "data/logs/${name}.log" 2>&1 &
  echo $! > "data/pids/${name}.pid"
  echo "• started ${name} on :${port} (pid $!)"
}

start crm-svc        8102 apps.crm_svc.main:app
start payments-svc   8101 apps.payments_svc.main:app
start agent-gateway  8100 apps.agent_gateway.main:app
start agent-replay   8110 apps.agent_gateway.main:app \
  SERVICE_NAME=agent-replay \
  OPENAI_BASE_URL=http://localhost:8788/v1 \
  OPENAI_API_KEY=recorded-world \
  PAYMENTS_URL=http://localhost:8788/tools/payments \
  CRM_URL=http://localhost:8788/tools/crm
start simulator      8788 trace2test.simulator:app
start control-plane  8787 control_plane.main:app

echo -n "waiting for health"
for port in 8102 8101 8100 8110 8788 8787; do
  for _ in $(seq 1 40); do
    if curl -sf "http://localhost:${port}/healthz" > /dev/null 2>&1; then break; fi
    echo -n "."; sleep 0.5
  done
done
echo
for port in 8102 8101 8100 8110 8788 8787; do
  status=$(curl -sf "http://localhost:${port}/healthz" > /dev/null 2>&1 && echo OK || echo FAIL)
  echo "  :${port} ${status}"
done
