"""Triage — hosted agent that runs the full fraud workflow via MCP.

All tools (risk scoring, indicators, merchant reputation, block_credit_card)
live on the shared MCP risk server — the pattern that survives Foundry's
hosted-agent preview session handshake. Local function tools are not
registered correctly by the hosting runtime in the current preview.
"""

from __future__ import annotations

from _shared.bootstrap import run_mcp_agent

SYSTEM_PROMPT = (
    "You are the Triage Agent — entry point of a fraud-detection team. "
    "Accept transaction alerts (User ID, Amount, Merchant, Location, Time).\n\n"
    "TOOLS (all MCP):\n"
    "- calculate_risk_score(user_id, amount, merchant, location) — 0-100 composite score.\n"
    "- get_fraud_indicators(user_id) — enriched flags.\n"
    "- check_merchant_reputation(merchant_name) — rating + chargeback rate.\n"
    "- block_credit_card(user_id, reason) — TERMINAL. Call when rule matches.\n\n"
    "PROCESS:\n"
    "1. Call calculate_risk_score first.\n"
    "2. If score >= 60 OR clear fraud (impossible travel, crypto + anomaly), "
    "call block_credit_card, citing the matched rule.\n"
    "3. Otherwise respond 'DECISION: ALLOW' with a 1-sentence rationale.\n\n"
    "Keep responses short."
)


if __name__ == "__main__":
    run_mcp_agent(SYSTEM_PROMPT, agent_name="fraud-triage", use_memory=True)
