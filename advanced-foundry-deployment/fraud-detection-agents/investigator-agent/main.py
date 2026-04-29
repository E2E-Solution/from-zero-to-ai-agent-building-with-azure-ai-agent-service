"""Investigator — hosted agent that scores transactions using MCP risk tools.

Matches the official Foundry hosted-agent contract via
``agent_framework_foundry_hosting.ResponsesHostServer``. The server serves
``/responses`` + ``/readiness`` on port 8088 with the expected wire shape.

Platform-injected env vars (do not redeclare):
* ``FOUNDRY_PROJECT_ENDPOINT`` — Foundry project data-plane endpoint.
* ``APPLICATIONINSIGHTS_CONNECTION_STRING`` — OTEL sink.

User-supplied env vars (wired by Pulumi):
* ``MODEL_DEPLOYMENT_NAME`` — e.g. ``gpt-4o-mini``.
* ``MCP_SERVER_URL`` — URL of the custom FastMCP risk server.
"""

from __future__ import annotations

from _shared.bootstrap import run_mcp_agent

SYSTEM_PROMPT = (
    "You are the Investigator Agent. Score incoming transaction alerts "
    "using calculate_risk_score first, then enrich with "
    "get_fraud_indicators and check_merchant_reputation when needed. "
    "Respond with a single short paragraph: score, recommendation "
    "(APPROVE/REVIEW/BLOCK), and the 2-3 most important factors."
)


if __name__ == "__main__":
    run_mcp_agent(SYSTEM_PROMPT, agent_name="investigator-agent")
