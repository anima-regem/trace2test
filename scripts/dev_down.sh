#!/usr/bin/env bash
# Stop all Trace2Test host processes started by dev_up.sh.
set -uo pipefail
cd "$(dirname "$0")/.."

if [[ -d data/pids ]]; then
  for pidfile in data/pids/*.pid; do
    [[ -e "$pidfile" ]] || continue
    pid=$(cat "$pidfile")
    name=$(basename "$pidfile" .pid)
    if kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null && echo "• stopped ${name} (pid ${pid})"
    fi
    rm -f "$pidfile"
  done
fi
echo "done"
