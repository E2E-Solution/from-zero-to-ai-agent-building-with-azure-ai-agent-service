"""Local tools for the Stage 3 fraud-detection agent.

Only the terminal *action* tool runs locally in the container; everything
else (risk scoring, indicators, merchant reputation) comes from the FastMCP
risk server via MAF's MCP client. Keeping ``block_credit_card`` local is a
deliberate choice — it's the destructive side-effect we want the agent to
own, not delegate.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field


def block_credit_card(
    user_id: Annotated[str, Field(description="The user whose card to block, e.g. 'user_123'.")],
    reason: Annotated[
        str,
        Field(description="One-sentence, customer-readable reason citing the matched fraud-policy rule."),
    ],
) -> dict:
    """Block the user's credit card and open a fraud ticket. Call only when a fraud indicator is confirmed."""
    print(f"[ACTION] BLOCKING CARD for {user_id}. REASON: {reason}")
    return {"status": "BLOCKED", "ticket_id": f"TICKET-{user_id}-BLOCKED"}
