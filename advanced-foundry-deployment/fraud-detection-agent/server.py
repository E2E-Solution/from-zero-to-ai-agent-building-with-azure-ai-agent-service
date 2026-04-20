"""FastAPI wrapper for the Stage 3 MAF fraud-detection agent.

Foundry's hosted-agent runtime invokes this container over the Responses
API. The container must:

* Serve ``GET /health`` so the platform can liveness-check the replica.
* Serve ``POST /responses`` accepting a Responses-API request body and
  returning a Responses-API response envelope.

This is a minimal hand-rolled implementation. MAF ships an adapter that
can translate between Responses API wire shape and ``ChatAgent.run()``;
if a later provider release exposes it, swap this for the adapter.

OpenTelemetry wiring: when ``APPLICATIONINSIGHTS_CONNECTION_STRING`` is
set (via Foundry env injection), auto-instrument FastAPI + outgoing HTTP
so traces flow into the project's App Insights workspace.
"""

from __future__ import annotations

import logging
import os
import time
import uuid
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from agent import build_agent

logger = logging.getLogger("fraud-detection-agent")
logging.basicConfig(level=logging.INFO)


def _configure_otel(app: FastAPI) -> None:
    conn_str = os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING")
    if not conn_str:
        logger.info("OTEL disabled — no APPLICATIONINSIGHTS_CONNECTION_STRING")
        return
    try:
        from azure.monitor.opentelemetry import configure_azure_monitor
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        configure_azure_monitor(connection_string=conn_str)
        FastAPIInstrumentor.instrument_app(app)
        logger.info("OTEL configured — traces flowing to App Insights")
    except Exception as e:
        logger.warning("OTEL setup failed: %s", e)


app = FastAPI(title="Fraud Detection Agent", version="0.1.0")
_configure_otel(app)

# Cache agents by scope (user ID). Building a fresh one per request is
# too expensive — the MCP client opens + tears down a streamable HTTP
# session; FoundryMemoryProvider queries the memory store on init.
_AGENTS: dict[str, Any] = {}


def _agent_for(scope: str | None):
    key = scope or "__default__"
    if key not in _AGENTS:
        _AGENTS[key] = build_agent(scope=scope)
    return _AGENTS[key]


class ResponsesRequest(BaseModel):
    """Subset of the Responses API we accept.

    ``input`` is either a prompt string or a list of content parts. The
    optional ``scope`` (mirrors Foundry's memory-scope convention) keys
    which user's memories this turn should see; defaults to ``default``.
    """

    input: Any = Field(..., description="Prompt text or structured content.")
    model: str | None = None
    metadata: dict[str, Any] | None = None
    scope: str | None = Field(default=None, description="User scope for memory isolation.")


def _flatten_input(raw: Any) -> str:
    """Collapse Responses-API `input` into a single string prompt.

    `input` may be a bare string, a list of ``{type, text}`` parts, or a
    full messages array. For this demo we only need the text.
    """
    if isinstance(raw, str):
        return raw
    if isinstance(raw, list):
        chunks: list[str] = []
        for item in raw:
            if isinstance(item, str):
                chunks.append(item)
            elif isinstance(item, dict):
                if "text" in item:
                    chunks.append(str(item["text"]))
                elif item.get("content"):
                    c = item["content"]
                    if isinstance(c, str):
                        chunks.append(c)
                    elif isinstance(c, list):
                        for part in c:
                            if isinstance(part, dict) and "text" in part:
                                chunks.append(str(part["text"]))
        return "\n".join(chunks)
    return str(raw)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "healthy"}


@app.post("/responses")
async def responses(req: ResponsesRequest) -> dict[str, Any]:
    prompt = _flatten_input(req.input)
    if not prompt.strip():
        raise HTTPException(status_code=400, detail="empty input")

    logger.info("invoke: prompt_len=%d scope=%s", len(prompt), req.scope)
    try:
        agent = _agent_for(req.scope)
        result = await agent.run(prompt)
    except Exception as e:
        logger.exception("agent run failed")
        raise HTTPException(status_code=500, detail=str(e)) from e

    # Extract plain text. MAF's AgentRunResponse exposes `.text`.
    text = getattr(result, "text", None) or str(result)

    now = int(time.time())
    response_id = f"resp_{uuid.uuid4().hex}"
    return {
        "id": response_id,
        "object": "response",
        "created_at": now,
        "model": req.model or os.environ.get("FOUNDRY_MODEL_DEPLOYMENT", "unknown"),
        "status": "completed",
        "output": [
            {
                "type": "message",
                "id": f"msg_{uuid.uuid4().hex}",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text}],
            }
        ],
        "output_text": text,
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8080)
