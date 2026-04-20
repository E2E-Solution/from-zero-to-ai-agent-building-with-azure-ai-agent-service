"""Stage 2 — invoke one of the deployed Foundry fraud-ops agents.

Calls the Responses API via ``AIProjectClient.get_openai_client()`` with an
``agent_reference`` pointing at the **AgentV2** (data-plane name) we want to
run. The two agents (``fraud-detection-agent`` and ``fraud-review-agent``)
are both wrapped by the ``fraud-ops-app`` AgentApplication on the control
plane — see basic-foundry-deployment/README.md §Control plane vs data plane.

Handles the function-tool round-trip for both agents: executes
``block_credit_card`` / ``escalate_to_supervisor`` locally and posts the
result back until the agent returns a clean text response.

Mirrors the AWS talk's ``basic-bedrock-deployment/invoke_agent.py`` in shape,
but uses Foundry's Responses API instead of Bedrock's ``invoke_agent_runtime``.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from typing import Any

from azure.ai.projects import AIProjectClient
from azure.identity import (
    ChainedTokenCredential,
    ClientAssertionCredential,
    DefaultAzureCredential,
)

DETECTION_PROMPT = """\
ALERT: New Transaction Attempt
User ID: user_123
Amount: $2000
Merchant: Electronics Store
Location: Tokyo, Japan
Time: 09:15
"""

REVIEW_PROMPT = """\
REVIEW REQUEST
Ticket ID: TICKET-999
User ID: user_123
Original block reason: Tier-1 electronics merchant combined with an amount anomaly over $1,500.
Customer profile note: Customer called in last week to say they are travelling to Tokyo this month (traveling flag set on profile).
Pending with: customer-care queue
Please second-opinion this block.
"""

DEFAULT_PROMPTS: dict[str, str] = {
    "detection": DETECTION_PROMPT,
    "review": REVIEW_PROMPT,
}


def _credential():
    """Match the bridged provider's auth chain: ESC OIDC first, DefaultAzure fallback.

    Under ``pulumi env run ediri/foundry-talk/dev``, the ESC env exports
    ARM_OIDC_TOKEN / ARM_CLIENT_ID / ARM_TENANT_ID. Outside of ESC, fall back
    to ``az login`` or managed identity via ``DefaultAzureCredential``.
    """
    oidc = os.environ.get("ARM_OIDC_TOKEN")
    client_id = os.environ.get("ARM_CLIENT_ID")
    tenant_id = os.environ.get("ARM_TENANT_ID")
    if oidc and client_id and tenant_id:
        return ChainedTokenCredential(
            ClientAssertionCredential(
                tenant_id=tenant_id,
                client_id=client_id,
                func=lambda: oidc,
            ),
            DefaultAzureCredential(),
        )
    return DefaultAzureCredential()


def _local_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute a function tool locally. Stubs for both agents' tools."""
    if name == "block_credit_card":
        user_id = arguments.get("user_id", "<unknown>")
        reason = arguments.get("reason", "<no reason provided>")
        print(f"\n[ACTION] BLOCKING CARD for {user_id}. REASON: {reason}")
        return {"status": "BLOCKED", "ticket_id": "TICKET-999"}
    if name == "escalate_to_supervisor":
        ticket_id = arguments.get("ticket_id", "<unknown>")
        summary = arguments.get("summary", "<no summary>")
        print(f"\n[ACTION] ESCALATING {ticket_id} to supervisor. SUMMARY: {summary}")
        return {"status": "ESCALATED", "assigned_to": "supervisor-on-call"}
    raise ValueError(f"Unknown tool: {name}")


def _collect_tool_calls(response) -> list[Any]:
    """Flatten ``function_call`` output items from a Responses API response.

    Foundry returns tool calls as top-level output items with type
    ``function_call`` and a ``call_id``. Function outputs go back in the next
    ``responses.create`` call as items with type ``function_call_output``.
    """
    tool_calls: list[Any] = []
    for item in getattr(response, "output", []):
        if getattr(item, "type", None) == "function_call":
            tool_calls.append(item)
    return tool_calls


def _final_text(response) -> str:
    """Extract the assistant's final text from a Responses API response."""
    chunks: list[str] = []
    for item in getattr(response, "output", []):
        if getattr(item, "type", None) != "message":
            continue
        for content in getattr(item, "content", []) or []:
            text = getattr(content, "text", None)
            if text:
                chunks.append(text)
    return "\n".join(chunks).strip()


def invoke_agent(project_endpoint: str, agent_name: str, prompt: str) -> str:
    project = AIProjectClient(endpoint=project_endpoint, credential=_credential())
    openai = project.get_openai_client()

    response = openai.responses.create(
        input=prompt,
        extra_body={
            "agent_reference": {"type": "agent_reference", "name": agent_name},
        },
    )

    # Tool-call loop: keep posting function_call_output items back until the
    # agent returns a clean final message.
    while True:
        tool_calls = _collect_tool_calls(response)
        if not tool_calls:
            return _final_text(response)

        tool_outputs = []
        for call in tool_calls:
            args = json.loads(call.arguments) if call.arguments else {}
            result = _local_tool(call.name, args)
            tool_outputs.append(
                {
                    "type": "function_call_output",
                    "call_id": call.call_id,
                    "output": json.dumps(result),
                }
            )

        response = openai.responses.create(
            previous_response_id=response.id,
            input=tool_outputs,
            extra_body={
                "agent_reference": {"type": "agent_reference", "name": agent_name},
            },
        )


USAGE = """\
Usage: invoke_agent.py [detection|review] [custom-prompt]

  detection  (default) — fire the John-Doe-Tokyo fraud alert at fraud-detection-agent
  review              — fire the review request at fraud-review-agent

If the second positional argument is given, it overrides the built-in
prompt for whichever role you picked.

Required env vars (set by ./test.sh from stack outputs):
  AZURE_AI_PROJECT_ENDPOINT     — Foundry project data-plane endpoint
  DETECTION_AGENT_NAME          — AgentV2 name of the detection agent
  REVIEW_AGENT_NAME             — AgentV2 name of the review agent
"""


def main() -> None:
    endpoint = os.environ.get("AZURE_AI_PROJECT_ENDPOINT")
    if not endpoint:
        print(
            "error: AZURE_AI_PROJECT_ENDPOINT not set. Use ./test.sh or export "
            "it from the `project_endpoint` stack output.\n\n" + USAGE,
            file=sys.stderr,
        )
        sys.exit(1)

    role = sys.argv[1].lower() if len(sys.argv) > 1 else "detection"
    if role not in DEFAULT_PROMPTS:
        print(f"error: unknown role '{role}'.\n\n{USAGE}", file=sys.stderr)
        sys.exit(1)

    agent_env_var = (
        "DETECTION_AGENT_NAME" if role == "detection" else "REVIEW_AGENT_NAME"
    )
    agent_name = os.environ.get(agent_env_var)
    if not agent_name:
        print(
            f"error: {agent_env_var} not set. Use ./test.sh or export it from "
            "the matching stack output.",
            file=sys.stderr,
        )
        sys.exit(1)

    prompt = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_PROMPTS[role]

    print(f"--- INCOMING REQUEST ({role}) ---")
    print(prompt)
    print("-----------------------------------\n")
    print(f"AGENT ACTIVATED (endpoint: {endpoint}, agent: {agent_name})\n")

    try:
        final = invoke_agent(endpoint, agent_name, prompt)
    except Exception as exc:  # noqa: BLE001 — demo script, surface everything
        print(f"\nerror invoking agent: {exc}", file=sys.stderr)
        sys.exit(1)

    print("\n--- AGENT RESPONSE ---")
    print(final or "(no text output)")
    print("\n--- ANALYSIS COMPLETE ---")

    # Give the demo a tiny correlation ID so reruns are easy to distinguish
    # when watching the Foundry portal timeline.
    print(f"\nrun_id: {uuid.uuid4()}")


if __name__ == "__main__":
    main()
