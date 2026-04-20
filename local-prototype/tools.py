"""Mock fraud-detection tools.

Plain Python functions — Microsoft Agent Framework picks up the signature
and docstring to generate the tool schema for the LLM. No decorators needed.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

USER_DB: dict[str, dict] = {
    "user_123": {
        "name": "John Doe",
        "home_location": "London, UK",
        "last_transaction": {"time": "09:00", "location": "London, UK"},
        "status": "ACTIVE",
    },
}


def get_user_profile(
    user_id: Annotated[str, Field(description="The unique user ID, e.g. 'user_123'.")],
) -> dict:
    """Retrieve the user's home location, last transaction, and account status."""
    return USER_DB.get(user_id, {"error": "User not found"})


def get_recent_transactions(
    user_id: Annotated[str, Field(description="The unique user ID, e.g. 'user_123'.")],
) -> dict:
    """Return the most recent known transaction for the user."""
    user = USER_DB.get(user_id)
    if not user:
        return {"error": "No history found"}
    return user["last_transaction"]


def block_credit_card(
    user_id: Annotated[str, Field(description="The user whose card to block.")],
    reason: Annotated[str, Field(description="Detailed explanation of why the card is being blocked.")],
) -> dict:
    """Block the user's credit card and open a fraud ticket. Use only when fraud is confirmed."""
    print(f"\n[ACTION] BLOCKING CARD for {user_id}. REASON: {reason}")
    return {"status": "BLOCKED", "ticket_id": "TICKET-999"}
