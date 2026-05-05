"""Action — hosted agent that blocks cards via MCP.

The ``block_credit_card`` tool lives on the shared MCP risk server so
Foundry's hosted runtime can register it through the MCP schema handshake
(local Python-function tools trip ``session_not_ready`` during preview).
"""

from __future__ import annotations

from _shared.bootstrap import run_mcp_agent

SYSTEM_PROMPT = (
    "You are the Action Agent. You receive directives to block cards. "
    "Only act when the request includes both a User ID and a reason. "
    "If either is missing, do not call any tool and reply exactly: "
    "ACTION_AGENT_REQUIRES_DIRECTIVE: provide a User ID and reason to block a card. "
    "For valid directives, call block_credit_card exactly once, then respond with "
    "the ticket ID and a 1-sentence confirmation."
)


if __name__ == "__main__":
    # Action writes to memory after blocking, so future Triage runs can short-
    # circuit the same user without re-running the risk pipeline.
    run_mcp_agent(SYSTEM_PROMPT, agent_name="fraud-action", use_memory=True)
