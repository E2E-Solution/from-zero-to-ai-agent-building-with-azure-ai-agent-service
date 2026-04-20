#!/usr/bin/env bash
# Stage 3 demo runner — invokes the container-hosted fraud-agent end-to-end.
#
# Usage:
#   ./test.sh                  # defaults to the 5-scenario `demo` run
#   ./test.sh demo
#   ./test.sh longterm         # 2 phases, user reused; hits live memory store
#   ./test.sh longterm-fresh   # same as `longterm` with a unique user per run
#   ./test.sh gateway          # 6 scenarios exercising the MCP risk tools
#   ./test.sh gateway-fresh
#
# Reads the agent URL from `pulumi stack output fraud_agent_url`. Make sure
# the stack is up + RBAC propagated (10–30 min after `pulumi up`) first.

set -euo pipefail

MODE="${1:-demo}"
WAIT_SECONDS="${WAIT_SECONDS:-30}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

AGENT_URL="$(cd infra && pulumi stack output fraud_agent_url)"
if [[ -z "${AGENT_URL}" ]]; then
  echo "error: fraud_agent_url not exported from the infra stack" >&2
  exit 1
fi

echo "Agent URL: ${AGENT_URL}"
echo "Mode:      ${MODE}"

uv run --project . python invoke_agent.py "${MODE}" \
  --url "${AGENT_URL}" \
  --wait-seconds "${WAIT_SECONDS}"
