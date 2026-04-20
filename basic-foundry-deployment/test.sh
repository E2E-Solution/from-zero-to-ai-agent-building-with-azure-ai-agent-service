#!/usr/bin/env bash
#
# Stage 2 end-to-end test. Pulls stack outputs, exports the env vars that
# `invoke_agent.py` expects, then runs one of the two agents:
#
#   ./test.sh                    # detection agent, default John-Doe-Tokyo alert
#   ./test.sh detection          # same as above (explicit)
#   ./test.sh review             # review agent, default second-opinion request
#   ./test.sh detection "ALERT…" # detection agent with a custom prompt
#   ./test.sh review "REVIEW…"   # review agent with a custom prompt

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INFRA_DIR="$SCRIPT_DIR/infra"

cd "$INFRA_DIR"

# ESC-backed env vars (ARM_*, AZURE_*) are auto-loaded because Pulumi.dev.yaml
# imports foundry-talk/dev. Pull outputs once, parse in Python.
OUTPUTS_JSON="$(pulumi stack output --json)"

read_output() {
    printf '%s' "$OUTPUTS_JSON" | python3 -c "import json,sys; print(json.load(sys.stdin)['$1'])"
}

export AZURE_AI_PROJECT_ENDPOINT="$(read_output project_endpoint)"
export DETECTION_AGENT_NAME="$(read_output detection_agent_name)"
export REVIEW_AGENT_NAME="$(read_output review_agent_name)"

cd "$SCRIPT_DIR"
uv sync >/dev/null

if [[ $# -ge 1 ]]; then
    uv run python invoke_agent.py "$@"
else
    uv run python invoke_agent.py detection
fi
