"""Stage 1 — fraud-detection agent built with Microsoft Agent Framework.

Runs entirely on your laptop via Foundry Local — no Azure deployment, no
network calls to Foundry cloud.

Uses ``OpenAIChatCompletionClient`` against Foundry Local's OpenAI-compatible
chat-completions endpoint, NOT ``FoundryLocalClient``. The latter has a known
issue (Apr 2026) where Qwen-style ``<tool_call>`` blocks don't get translated
into actual tool invocations. The chat-completions client parses the structured
``tool_calls`` field correctly and the agent loop fires the Python functions.

``FoundryLocalManager`` resolves the dynamically-assigned port and ensures the
model is downloaded and loaded before the first request.
"""

from __future__ import annotations

import os

from agent_framework import Agent
from agent_framework.openai import OpenAIChatCompletionClient
from foundry_local import FoundryLocalManager

from tools import block_credit_card, get_recent_transactions, get_user_profile

LOCAL_MODEL_ALIAS = os.environ.get("FOUNDRY_LOCAL_MODEL", "qwen2.5-7b")

SYSTEM_PROMPT = """\
You are a Senior Fraud Analyst Agent. You take ACTION on transaction alerts.
You do not just analyze — you must call tools and decide.

For every transaction alert you receive, follow this exact procedure:

STEP 1 — gather data (always, no exceptions):
  call get_user_profile(user_id)
  call get_recent_transactions(user_id)

STEP 2 — decide. If ANY of these are true:
  • impossible travel (user cannot physically reach the new location in the
    elapsed time since the last transaction)
  • amount unusually high vs the user's pattern
  • high-risk merchant (electronics, gift cards, wire transfer, crypto)
then you MUST call block_credit_card(user_id, reason) — do not skip this.
The reason must be one short sentence.

STEP 3 — write a 2-sentence summary of what you did and why.

Do NOT end your response with analysis only. You must either call
block_credit_card OR explicitly write "DECISION: ALLOW" if the transaction
is legitimate.
"""


def build_agent() -> Agent:
    # Bootstraps Foundry Local: downloads the model on first run, picks a port,
    # exposes an OpenAI-compatible endpoint at `manager.endpoint`.
    manager = FoundryLocalManager(LOCAL_MODEL_ALIAS)
    model_id = manager.get_model_info(LOCAL_MODEL_ALIAS).id

    client = OpenAIChatCompletionClient(
        model=model_id,
        base_url=manager.endpoint,
        api_key="not-needed",  # Foundry Local doesn't authenticate localhost
    )
    return Agent(
        client=client,
        name="FraudDetectionAgent",
        instructions=SYSTEM_PROMPT,
        tools=[get_user_profile, get_recent_transactions, block_credit_card],
    )
