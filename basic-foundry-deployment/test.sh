#!/usr/bin/env bash
#
# Stage 2 — invoke the deployed hosted agent's Responses endpoint.
#
#   ./test.sh                # default John-Doe-Tokyo fraud alert
#   ./test.sh "ALERT: ..."   # custom alert text
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INFRA_DIR="$SCRIPT_DIR/infra"

cd "$INFRA_DIR"

OUTPUTS_JSON="$(pulumi stack output --json)"

read_output() {
    printf '%s' "$OUTPUTS_JSON" | python3 -c "import json,sys; print(json.load(sys.stdin)['$1'])"
}

RESPONSES_URL="$(read_output fraud_responses_url)"

# DefaultAzureCredential picks up ARM_* env vars from the ESC env. The
# audience MUST be ai.azure.com — the Foundry agent runtime rejects tokens
# scoped to management.azure.com with 401.
TOKEN="$(az account get-access-token --resource https://ai.azure.com --query accessToken -o tsv)"

ALERT_TEXT="${1:-ALERT: New Transaction Attempt
User ID: user_123
Amount: \$2000
Merchant: Electronics Store
Location: Tokyo, Japan
Time: 09:15}"

cd "$SCRIPT_DIR"

echo "POST $RESPONSES_URL"
echo "--- INPUT ---"
echo "$ALERT_TEXT"
echo "-------------"

python3 - "$RESPONSES_URL" "$TOKEN" "$ALERT_TEXT" <<'PY'
import json
import sys

import urllib.request

url, token, alert = sys.argv[1:4]
payload = json.dumps({"input": alert, "stream": False}).encode()
req = urllib.request.Request(
    url,
    data=payload,
    method="POST",
    headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    },
)
with urllib.request.urlopen(req, timeout=300) as r:
    body = json.loads(r.read())

text = body.get("output_text")
if not text and isinstance(body.get("output"), list):
    chunks = []
    for item in body["output"]:
        for c in item.get("content", []) or []:
            if c.get("type") == "output_text" and c.get("text"):
                chunks.append(c["text"])
    text = "\n".join(chunks)

print("\n--- AGENT VERDICT ---")
print(text or json.dumps(body, indent=2))
PY
