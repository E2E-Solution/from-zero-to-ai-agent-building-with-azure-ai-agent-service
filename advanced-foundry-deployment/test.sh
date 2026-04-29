#!/usr/bin/env bash
# Stage 3 demo runner — five modes, one coherent story per surface.
#
#   ./test.sh                    # defaults to `agents`
#   ./test.sh agents             # 6 calls vs the hosted triage agent (incl. cross-session recall)
#   ./test.sh agents --fresh     # same, with per-run uuid in user-IDs (clean memory)
#   ./test.sh gateway            # 12-burst vs the governed prompt agent → APIM 429s
#   ./test.sh gateway --fresh    # same, with per-run uuid suffix
#   ./test.sh eval               # quality + safety eval against the triage agent
#   ./test.sh redteam            # PyRIT-backed adversarial scan of the triage agent
#
# Reads stack outputs from `advanced-foundry-deployment/infra`. The stack
# must be up + RBAC propagated (10-30 min after `pulumi up`) first.

set -euo pipefail

MODE="${1:-agents}"
shift || true   # consume mode; remaining args (e.g. --fresh) pass through

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

read_output() {
  (cd infra && pulumi stack output "$1" 2>/dev/null) || true
}

echo "Mode: ${MODE}"

case "${MODE}" in
  gateway)
    PROJECT_ENDPOINT="$(read_output project_endpoint)"
    AGENT_NAME="$(read_output governed_agent_name)"
    if [[ -z "${PROJECT_ENDPOINT}" || -z "${AGENT_NAME}" ]]; then
      echo "error: project_endpoint / governed_agent_name not exported from infra stack" >&2
      exit 1
    fi
    echo "Project endpoint: ${PROJECT_ENDPOINT}"
    echo "Governed agent:   ${AGENT_NAME}"
    uv run --project . python invoke_agent.py gateway \
      --project-endpoint "${PROJECT_ENDPOINT}" \
      --agent-name "${AGENT_NAME}" \
      "$@"
    ;;
  agents)
    AGENT_URL="$(read_output triage_responses_url)"
    if [[ -z "${AGENT_URL}" ]]; then
      echo "error: triage_responses_url not exported from the infra stack" >&2
      exit 1
    fi
    echo "Triage URL: ${AGENT_URL}  (fraud-triage)"
    uv run --project . python invoke_agent.py agents \
      --url "${AGENT_URL}" \
      "$@"
    ;;
  eval)
    AGENT_URL="$(read_output triage_responses_url)"
    PROJECT_ENDPOINT="$(read_output project_endpoint)"
    ACCOUNT_NAME="$(read_output account_name)"
    MODEL_DEPLOYMENT_NAME="$(read_output chat_model_deployment)"
    if [[ -z "${AGENT_URL}" || -z "${PROJECT_ENDPOINT}" ]]; then
      echo "error: triage_responses_url / project_endpoint not exported from infra stack" >&2
      exit 1
    fi
    echo "Triage URL: ${AGENT_URL}"
    echo "Project:    ${PROJECT_ENDPOINT}"
    AGENT_URL="${AGENT_URL}" \
    AZURE_AI_PROJECT_ENDPOINT="${PROJECT_ENDPOINT}" \
    AOAI_ENDPOINT="https://${ACCOUNT_NAME}.openai.azure.com" \
    MODEL_DEPLOYMENT_NAME="${MODEL_DEPLOYMENT_NAME}" \
    uv run --project . python evaluations/run_evals.py "$@"
    ;;
  redteam)
    AGENT_URL="$(read_output triage_responses_url)"
    PROJECT_ENDPOINT="$(read_output project_endpoint)"
    if [[ -z "${AGENT_URL}" || -z "${PROJECT_ENDPOINT}" ]]; then
      echo "error: triage_responses_url / project_endpoint not exported from infra stack" >&2
      exit 1
    fi
    echo "Triage URL: ${AGENT_URL}"
    echo "Project:    ${PROJECT_ENDPOINT}"
    AGENT_URL="${AGENT_URL}" \
    AZURE_AI_PROJECT_ENDPOINT="${PROJECT_ENDPOINT}" \
    uv run --project . python red_team/run_redteam.py "$@"
    ;;
  *)
    echo "error: unknown mode '${MODE}'. Use 'agents', 'gateway', 'eval' or 'redteam'." >&2
    exit 1
    ;;
esac
