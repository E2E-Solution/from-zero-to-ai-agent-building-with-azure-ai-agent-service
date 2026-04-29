#!/bin/bash
set -euo pipefail

# Install dependencies with uv (creates .venv on first run).
echo "Installing dependencies with uv..."
uv sync

LOG=$(mktemp -t stage1-server.XXXXXX.log)

# Start the hosted-agent server (Responses protocol on port 8088).
# Foundry Local's first invocation downloads ${FOUNDRY_LOCAL_MODEL:-qwen2.5-7b}
# (~5 GB), which can take several minutes — tail the log for progress.
echo "Starting local hosted-agent server (port 8088)... log: $LOG"
uv run python -u server.py > "$LOG" 2>&1 &
SERVER_PID=$!
trap 'kill $SERVER_PID 2>/dev/null || true; wait $SERVER_PID 2>/dev/null || true' EXIT

# Drive the demo client — polls /readiness, then POSTs the fraud alert.
uv run python -u demo_simulation.py

echo
echo "--- Server log tail ---"
tail -n 30 "$LOG" || true
