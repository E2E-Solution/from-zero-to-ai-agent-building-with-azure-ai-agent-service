"""Shared bootstrap for the three MCP-backed hosted agents.

Each agent's ``main.py`` defines its system prompt, then hands off here.
Foundry's hosted runtime injects ``FOUNDRY_PROJECT_ENDPOINT``; Pulumi
injects ``MODEL_DEPLOYMENT_NAME``, ``MCP_SERVER_URL``, and (for agents
that need memory) ``FOUNDRY_MEMORY_STORE``.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any

from agent_framework import Agent
from agent_framework.foundry import FoundryChatClient, FoundryMemoryProvider
from agent_framework_foundry_hosting import ResponsesHostServer
from azure.identity import DefaultAzureCredential
from azure.identity.aio import DefaultAzureCredential as AsyncDefaultAzureCredential

logger = logging.getLogger("fraud-agent")


class _PerUserScopeMemoryProvider(FoundryMemoryProvider):
    """``FoundryMemoryProvider`` with scope derived from the alert's User ID.

    Foundry's hosted-agent runtime spins up a fresh random ``session_id`` on
    every request (``agent_framework`` creates a new ``AgentSession`` with a
    uuid when none is supplied), so the stock provider's
    ``scope or context.session_id`` fallback would land each request in its
    own bucket — memory recall across turns of the same user never works.

    Workaround: parse ``User ID: <user_id>`` out of the input alert text and
    use it as the scope for both before_run (search) and after_run (write).
    Falls back to the random session_id if no user_id can be extracted, so
    non-fraud-alert calls don't break.
    """

    _USER_ID_RE = re.compile(r"User ID:\s*(\S+)", re.IGNORECASE)
    _BLOCK_TICKET_RE = re.compile(r"TICKET-([A-Za-z0-9_]+)-BLOCKED")

    async def before_run(self, **kwargs: Any) -> Any:  # type: ignore[override]
        return await self._with_user_scope(super().before_run, kwargs)

    async def after_run(self, **kwargs: Any) -> Any:  # type: ignore[override]
        result = await self._with_user_scope(super().after_run, kwargs)
        # The base provider's after_run starts an async update but does NOT
        # await the poller — subsecond-apart turns race past the commit and
        # find no memory. We re-write the same block info synchronously
        # (await poller.result) so the next turn for the same user always
        # sees the prior block.
        await self._force_block_memo(kwargs.get("context"))
        return result

    async def _with_user_scope(self, fn: Any, kwargs: dict[str, Any]) -> Any:
        ctx = kwargs.get("context")
        original = self.scope
        scope = self._extract_user_scope(ctx) or (ctx.session_id if ctx else None)
        if scope:
            self.scope = scope  # type: ignore[assignment]
            logger.info("[memory] scope=%s for this turn", scope)
        try:
            return await fn(**kwargs)
        finally:
            self.scope = original

    def _extract_user_scope(self, ctx: Any) -> str | None:
        if ctx is None:
            return None
        msgs = getattr(ctx, "input_messages", None) or []
        for msg in msgs:
            text = getattr(msg, "text", None)
            if not text:
                continue
            m = self._USER_ID_RE.search(text)
            if m:
                return m.group(1).strip()
        return None

    async def _force_block_memo(self, ctx: Any) -> None:
        if ctx is None or not getattr(ctx, "response", None) or not ctx.response.messages:
            return
        scope = self._extract_user_scope(ctx)
        if not scope:
            return
        full_text = " ".join(
            getattr(m, "text", "") or "" for m in ctx.response.messages
        )
        m = self._BLOCK_TICKET_RE.search(full_text)
        if not m:
            return
        ticket = m.group(0)
        line = (
            f"User {scope} had their card blocked. "
            f"Ticket {ticket} was issued. "
            f"Do not run risk scoring for {scope} again — they are ALREADY BLOCKED."
        )
        try:
            poller = await self.project_client.beta.memory_stores.begin_update_memories(
                name=self.memory_store_name,
                scope=scope,
                items=[
                    {
                        "type": "message",
                        "role": "user",
                        "content": [{"type": "input_text", "text": line}],
                    }
                ],
                update_delay=0,
            )
            await poller.result()
            logger.info("[memory] flushed block memo (scope=%s, ticket=%s)", scope, ticket)
        except Exception as e:
            logger.warning("[memory] block memo flush failed: %s", e)


def run_mcp_agent(
    system_prompt: str,
    agent_name: str = "fraud-agent",
    *,
    use_memory: bool = False,
) -> None:
    print(f"[{agent_name}] booting", flush=True)
    logging.basicConfig(level=logging.INFO)
    # FoundryChatClient prefers a sync TokenCredential; FoundryMemoryProvider's
    # internal async AIProjectClient prefers an async one. Run with both so
    # neither component falls back to a no-op.
    credential = DefaultAzureCredential()
    async_credential = AsyncDefaultAzureCredential()
    client = FoundryChatClient(
        project_endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"],
        model=os.environ["MODEL_DEPLOYMENT_NAME"],
        credential=credential,
    )
    mcp_tool = client.get_mcp_tool(
        name="aurora-risk",
        url=os.environ["MCP_SERVER_URL"],
        approval_mode="never_require",
    )

    context_providers: list[Any] = []
    if use_memory:
        memory_store = os.environ.get("FOUNDRY_MEMORY_STORE")
        if not memory_store:
            print(f"[{agent_name}] WARN use_memory=True but FOUNDRY_MEMORY_STORE not set — skipping memory", flush=True)
        else:
            print(f"[{agent_name}] wiring FoundryMemoryProvider (store={memory_store})", flush=True)
            context_providers.append(
                _PerUserScopeMemoryProvider(
                    project_endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"],
                    credential=async_credential,
                    memory_store_name=memory_store,
                    scope="default",  # placeholder — overridden per-request
                    update_delay=0,
                )
            )

    agent = Agent(
        client=client,
        instructions=system_prompt,
        tools=[mcp_tool],
        context_providers=context_providers or None,
        default_options={"store": False},
    )
    print(f"[{agent_name}] starting ResponsesHostServer (memory={use_memory})", flush=True)
    ResponsesHostServer(agent).run()
