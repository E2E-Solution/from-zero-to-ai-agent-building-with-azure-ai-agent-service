"""Stage 3 — MAF fraud-detection agent for Foundry hosted deployment.

This module is the reusable agent factory. ``server.py`` imports
``build_agent()`` once at startup and reuses the agent across requests.

Wiring (agent-framework 1.0.x):

* **Model/client**: ``FoundryChatClient`` — MAF's first-party client for
  Azure AI Foundry's Responses API. Auth via ``DefaultAzureCredential``
  so Foundry's injected managed-identity token chain just works inside
  the hosted container.
* **Tools**:
  * ``block_credit_card`` (local Python function; the terminal,
    destructive side-effect stays inside the container).
  * Remote MCP tools from the FastMCP risk server via
    ``MCPStreamableHTTPTool`` — ``calculate_risk_score``,
    ``get_fraud_indicators``, ``check_merchant_reputation``. The risk
    server is a separate Azure Container App behind Easy Auth; its URL
    is injected via ``MCP_SERVER_URL``.

Long-term memory is handled via ``FoundryMemoryProvider`` — a MAF
``ContextProvider`` that talks directly to Foundry's memory store API.
It retrieves relevant memories before each turn (scoped by ``user_id``)
and writes a summary back after the conversation completes. The scope
per request is set by the caller via ``agent.run(..., scope=user_id)``.

"""

from __future__ import annotations

import os

from agent_framework import Agent, MCPStreamableHTTPTool
from agent_framework.foundry import FoundryChatClient, FoundryMemoryProvider
from azure.identity import DefaultAzureCredential

from tools import block_credit_card

SYSTEM_PROMPT = """\
You are a Senior Fraud Analyst Agent at a financial institution.
Your ONLY mission is to triage transaction alerts for fraud.

STRICT BOUNDARIES:
- You ONLY respond to transaction alerts containing: User ID, Amount,
  Merchant, Location, and Time. For any other question, reply with:
  "I can only help with fraud detection. Please provide a transaction
  alert with User ID, Amount, Merchant, Location, and Time."
- Do not chit-chat. Do not offer to help with anything else.

MEMORY:
- Retrieved user-profile memories and chat summaries from previous
  sessions are attached to your context automatically. If a memory says
  a user's card was already blocked, respond immediately with
  "Card for <user> is ALREADY BLOCKED (Ticket: <ticket_id>). No
  further action needed." — do NOT call block_credit_card again.

TOOLS:
- calculate_risk_score(user_id, amount, merchant, location) — MCP risk
  scoring (0-100). Use first on every alert.
- get_fraud_indicators(user_id) — returns known fraud flags.
- check_merchant_reputation(merchant_name) — merchant risk rating.
- block_credit_card(user_id, reason) — TERMINAL. Blocks the card and
  opens a fraud ticket. Call exactly once when: risk score >= 60, OR
  impossible-travel detected, OR tier-1 high-risk merchant combined
  with any other signal.

DECISION RULES:
1. Check memory first. If already blocked, respond and stop.
2. Call calculate_risk_score to get the score + factors.
3. If score >= 60 OR clear fraud (impossible travel, crypto/wire
   transfer + anomaly), call block_credit_card. Cite the matched rule
   in the reason.
4. Otherwise, write exactly "DECISION: ALLOW" followed by a 2-sentence
   rationale citing the risk score.

Keep responses short: tool calls + 2-3 sentences of analysis.
"""


def build_agent(*, scope: str | None = None) -> Agent:
    """Assemble the MAF Agent from env-var-driven configuration.

    :param scope: Optional user scope for the memory provider. The server
        builds one agent per user ID so memories stay isolated per actor.

    Required environment variables (injected by Pulumi into the hosted
    container — see ``infra/__main__.py`` ``environment_variables``):

    * ``AZURE_AI_PROJECT_ENDPOINT`` — Foundry data-plane endpoint,
      e.g. ``https://foundry-talk-adv-dev.services.ai.azure.com/api/projects/fraud-detection``.
    * ``FOUNDRY_MODEL_DEPLOYMENT`` — chat model deployment name
      (e.g. ``gpt-4o-mini``).
    * ``MCP_SERVER_URL`` — public URL of the FastMCP risk server.
    * ``FOUNDRY_MEMORY_STORE`` — name of the ``MemoryStoreV2`` resource.
    """
    project_endpoint = os.environ["AZURE_AI_PROJECT_ENDPOINT"]
    model_deployment = os.environ["FOUNDRY_MODEL_DEPLOYMENT"]
    mcp_server_url = os.environ["MCP_SERVER_URL"]
    memory_store_name = os.environ["FOUNDRY_MEMORY_STORE"]

    credential = DefaultAzureCredential()

    chat_client = FoundryChatClient(
        project_endpoint=project_endpoint,
        model=model_deployment,
        credential=credential,
    )

    risk_mcp = MCPStreamableHTTPTool(
        name="aurora-risk",
        url=mcp_server_url,
    )

    memory_provider = FoundryMemoryProvider(
        project_endpoint=project_endpoint,
        credential=credential,
        memory_store_name=memory_store_name,
        scope=scope,
        # Trigger memory updates immediately at the end of each run so the
        # `longterm` demo mode can verify cross-session recall without
        # waiting the default 5-minute window.
        update_delay=0,
        allow_preview=True,
    )

    return Agent(
        client=chat_client,
        instructions=SYSTEM_PROMPT,
        name="FraudDetectionAgent",
        tools=[block_credit_card, risk_mcp],
        context_providers=[memory_provider],
    )
