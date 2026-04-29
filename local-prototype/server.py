"""Stage 1 — local hosted-agent server.

Wraps the MAF fraud-detection agent with ``ResponsesHostServer`` from
``agent_framework_foundry_hosting`` — the same protocol library Foundry's
hosted-agent runtime uses in production. The library exposes:

  * ``POST /responses``  — the agent's invocation surface
  * ``GET  /readiness``  — health check used by the platform

…on port **8088** locally, matching the contract documented at
https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/deploy-hosted-agent.

Running this file is the local-validation step before containerising the
agent and pushing it to ACR for Stage 3's hosted deployment.
"""

from __future__ import annotations

from agent_framework_foundry_hosting import ResponsesHostServer

from agent import build_agent


def main() -> None:
    agent = build_agent()
    server = ResponsesHostServer(agent)
    server.run()


if __name__ == "__main__":
    main()
