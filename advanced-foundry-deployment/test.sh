#!/usr/bin/env bash
# Stage 3 demo runner — invokes the MAF container agent + the Foundry-hosted
# governed agent.
#
# Container modes (hit the ACA MAF container directly over HTTP):
#   ./test.sh                  # defaults to `demo`
#   ./test.sh demo
#   ./test.sh longterm         # 2 phases, user reused — cross-session memory
#   ./test.sh longterm-fresh   # `longterm` with a unique user per run
#   ./test.sh gateway          # 6 MCP-heavy scenarios
#   ./test.sh gateway-fresh
#
# Governed mode (hits the declarative fraud-gateway-agent via Foundry's
# Responses API; traffic flows through the APIM AI Gateway):
#   ./test.sh gateway-governed
#
# Reads stack outputs from `advanced-foundry-deployment/infra`. The stack
# must be up + RBAC propagated (10-30 min after `pulumi up`) first.

set -euo pipefail

MODE="${1:-demo}"
WAIT_SECONDS="${WAIT_SECONDS:-30}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

read_output() {
  (cd infra && pulumi stack output "$1" 2>/dev/null) || true
}

echo "Mode: ${MODE}"

case "${MODE}" in
  gateway-governed)
    PROJECT_ENDPOINT="$(read_output project_endpoint)"
    AGENT_NAME="$(read_output governed_agent_name)"
    if [[ -z "${PROJECT_ENDPOINT}" || -z "${AGENT_NAME}" ]]; then
      echo "error: project_endpoint / governed_agent_name not exported from infra stack" >&2
      exit 1
    fi
    echo "Project endpoint: ${PROJECT_ENDPOINT}"
    echo "Governed agent:   ${AGENT_NAME}"
    uv run --project . python invoke_agent.py gateway-governed \
      --project-endpoint "${PROJECT_ENDPOINT}" \
      --agent-name "${AGENT_NAME}"
    ;;
  *)
    AGENT_URL="$(read_output fraud_agent_url)"
    if [[ -z "${AGENT_URL}" ]]; then
      echo "error: fraud_agent_url not exported from the infra stack" >&2
      exit 1
    fi
    echo "Agent URL: ${AGENT_URL}"
    uv run --project . python invoke_agent.py "${MODE}" \
      --url "${AGENT_URL}" \
      --wait-seconds "${WAIT_SECONDS}"
    ;;
esac
