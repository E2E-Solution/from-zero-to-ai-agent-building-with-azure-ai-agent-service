"""Stage 1 demo runner — fires the canonical impossible-travel fraud alert."""

from __future__ import annotations

import asyncio

from agent import build_agent

NEW_TRANSACTION_EVENT = """\
ALERT: New Transaction Attempt
User ID: user_123
Amount: $2000
Merchant: Electronics Store
Location: Tokyo, Japan
Time: 09:15
"""


async def run_demo() -> None:
    print("--- INCOMING EVENT STREAM ---")
    print(NEW_TRANSACTION_EVENT)
    print("-----------------------------------\n")
    print("AGENT ACTIVATED. Analyzing...\n")

    agent = build_agent()
    # max_tokens bump: small local models often run long while explaining their
    # reasoning before they get to the action tool. Default ~512 truncates
    # before block_credit_card fires.
    result = await agent.run(
        NEW_TRANSACTION_EVENT,
        client_kwargs={"max_tokens": 2000},
    )
    print(result)
    print("\n--- ANALYSIS COMPLETE ---")


if __name__ == "__main__":
    asyncio.run(run_demo())
