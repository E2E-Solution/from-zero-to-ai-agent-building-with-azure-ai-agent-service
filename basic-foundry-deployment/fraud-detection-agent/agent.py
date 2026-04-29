"""Fraud-detection agent — same code shape for laptop validation and
Foundry hosted-agent deployment.

Dual-mode by environment:

* If ``FOUNDRY_PROJECT_ENDPOINT`` is set (the platform-injected env var Foundry
  exposes inside hosted-agent containers), build with ``FoundryChatClient``
  against ``MODEL_DEPLOYMENT_NAME`` — this is the path Stage 2 (single hosted
  agent) and Stage 3 (hosted-agent fleet) take in production.
* Otherwise, fall back to ``OpenAIChatCompletionClient`` against Foundry
  Local — the path Stage 1 takes for local validation. ``FoundryLocalClient``
  itself is avoided because the Qwen-style ``<tool_call>`` translation is
  broken (see ``README.md`` §Lessons learned).

Both paths return the same MAF ``Agent`` with the same tools and the same
system prompt — only the chat-client construction differs.
"""

from __future__ import annotations

import os

from agent_framework import Agent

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


def _build_cloud_client():
    """Foundry-cloud chat client used inside hosted-agent containers."""
    from agent_framework.foundry import FoundryChatClient
    from azure.identity import DefaultAzureCredential

    return FoundryChatClient(
        project_endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"],
        model=os.environ.get("MODEL_DEPLOYMENT_NAME", "gpt-4o-mini"),
        credential=DefaultAzureCredential(),
    )


def _build_local_client():
    """Foundry-Local chat client used for laptop validation."""
    from agent_framework.openai import OpenAIChatCompletionClient
    from foundry_local import FoundryLocalManager

    manager = FoundryLocalManager(LOCAL_MODEL_ALIAS)
    model_id = manager.get_model_info(LOCAL_MODEL_ALIAS).id
    return OpenAIChatCompletionClient(
        model=model_id,
        base_url=manager.endpoint,
        api_key="not-needed",  # Foundry Local doesn't authenticate localhost
    )


def build_agent() -> Agent:
    if "FOUNDRY_PROJECT_ENDPOINT" in os.environ:
        client = _build_cloud_client()
    else:
        client = _build_local_client()
    return Agent(
        client=client,
        name="FraudDetectionAgent",
        instructions=SYSTEM_PROMPT,
        tools=[get_user_profile, get_recent_transactions, block_credit_card],
        # Foundry's hosted runtime manages history; locally there's no shared
        # history across requests anyway — keep behaviour identical.
        default_options={"store": False},
    )
