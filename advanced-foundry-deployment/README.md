# Stage 3 — Container-hosted MAF fraud agent with Foundry Memory + MCP

The Stage 2 agent runs inside Foundry's declarative `prompt` runtime. Stage 3
moves the orchestration loop back into Python — the MAF fraud agent lives in
its own container, invoked over HTTP, with Foundry providing the model
(Responses API), the long-term memory store (`MemoryStoreV2`), and the
operational spine (Managed Identity, App Insights, Container Apps).

Mirrors the AWS talk's `advanced-bedrock-deployment/`: same architecture, same
scenarios — Bedrock AgentCore → Foundry hosted primitives, Cognito JWT → AAD
managed identity, Strands → Microsoft Agent Framework.

## Architecture

```
┌──────────────────────┐      ┌──────────────────────┐
│  invoke_agent.py     │      │ Foundry Memory Store │
│  (local demo runner) │      │  (MemoryStoreV2)     │
└──────────┬───────────┘      └───────▲──────────────┘
           │ HTTP                     │ FoundryMemoryProvider
           │ POST /responses          │ (per-turn semantic recall + summary)
           ▼                          │
┌──────────────────────────────────────┴─────────────┐
│  fraud-agent (Azure Container App, system MI)      │
│  • agent_framework.Agent                           │
│  • FoundryChatClient → project Responses API       │
│  • FoundryMemoryProvider (scope = user_id)         │
│  • MCPStreamableHTTPTool → risk scoring            │
│  • block_credit_card (local Python)                │
└──────────────────────────────────────────┬─────────┘
                                           │ streamable HTTP
                                           ▼
                             ┌──────────────────────────────┐
                             │  mcp-risk (ACA, FastMCP)     │
                             │  calculate_risk_score        │
                             │  get_fraud_indicators        │
                             │  check_merchant_reputation   │
                             └──────────────────────────────┘
```

## Why not Foundry's native hosted-agent registration?

Foundry exposes an `AgentV2(kind="container_app")` resource that — in theory —
manages the container lifecycle itself. In April 2026 the API requires a
`container_app_resource_id` field that the bridged `dirien/azurefoundry`
provider v0.4.0 doesn't surface. Rather than ship a bridged-provider PR mid
talk, Stage 3 keeps the agent as a plain Azure Container App and wires memory
+ MCP through MAF's first-party primitives. Same capability, one fewer
indirection layer, and the agent code remains portable (you could lift-and-
shift it to AKS, App Service, or any other runtime with no MAF changes).

## Layout

```
advanced-foundry-deployment/
├── fraud-detection-agent/       # MAF agent container
│   ├── agent.py                 # Agent factory (FoundryChatClient + memory + MCP)
│   ├── server.py                # FastAPI Responses-API wrapper
│   ├── tools.py                 # block_credit_card (local terminal action)
│   ├── Dockerfile
│   └── pyproject.toml
├── mcp-risk-server/             # FastMCP risk-scoring server
│   ├── server.py                # 3 tools, mock user + merchant DBs
│   ├── Dockerfile
│   └── pyproject.toml
├── infra/
│   ├── __main__.py              # Pulumi program — 22 resources
│   ├── Pulumi.yaml / .dev.yaml
│   └── pyproject.toml
├── invoke_agent.py              # Multi-scenario HTTP demo runner
├── test.sh                      # One-line wrapper over invoke_agent.py
└── pyproject.toml               # Deps for invoke_agent.py (httpx)
```

## Deploy

```bash
cd advanced-foundry-deployment/infra
uv sync
pulumi stack init dev                  # first run only
pulumi up --yes                         # ~5 min: builds both images, stands up ACA + Foundry + memory
# Wait 10–30 min for RBAC propagation (CLAUDE.md gotcha #3).
cd ..
./test.sh demo                          # 5 scenarios in one go
./test.sh longterm-fresh                # cross-session memory recall
./test.sh gateway-fresh                 # MCP risk-tool exercise
```

## Demo modes

| Mode | What it shows |
|---|---|
| `demo` (default) | Five scenarios in one session: block → short-circuit → allow → review → block. Short-term recall stays inside one `scope` (user ID). |
| `longterm` | Two phases against the *same* user, fresh sessions. `FoundryMemoryProvider` extracts memories in phase 1 (with `update_delay=0`), phase 2 recalls them. |
| `longterm-fresh` | Same as `longterm` but a unique user ID per run — safer for live demos without pruning the memory store. |
| `gateway` / `gateway-fresh` | Six scenarios that stress the MCP risk tools: known-safe → high-risk merchant → compounded indicators → new-account flag → normal pattern → chargeback combo. |

## Key resources

| Resource | Purpose |
|---|---|
| `azure-native:cognitiveservices:Account` | Foundry account, kind `AIServices`, `allowProjectManagement=true`. |
| `cognitiveservices:Deployment` × 2 | `gpt-4o-mini` for chat, `text-embedding-3-small` for memory retrieval. Both `GlobalStandard` in swedencentral. |
| `cognitiveservices:Project` + `AccountCapabilityHost` | Project + `capability_host_kind=Agents` unlock the Memory Store. |
| `applicationinsights:Component` + Log Analytics | Observability. Foundry MI gets Monitoring Metrics Publisher. |
| `app:ManagedEnvironment` + two `ContainerApp`s | Hosts MCP server and the fraud-agent. Agent MI has Cognitive Services User + Azure AI User on the account. |
| `cognitiveservices:ProjectConnection` (CustomKeys, AAD) | Target for the MCP server; the agent MI mints the AAD bearer. |
| `azurefoundry:MemoryStoreV2` | Long-term semantic memory; chat model + embedding model attached. |

## Verification checklist

1. `curl $(pulumi stack output fraud_agent_url)/health` → `{"status":"healthy"}`
2. One low-risk alert → the agent should call MCP `calculate_risk_score`, get a score below 30, and emit `DECISION: ALLOW`.
3. One impossible-travel alert → the agent should call `block_credit_card` and emit `BLOCKED`.
4. Same user, follow-up alert → the MAF memory provider should recall the block (no second `block_credit_card` call).
5. App Insights should show traces for each of the above under the `fraud-agent` role name.

## Clean up

```bash
cd infra && pulumi destroy --yes
# If you ever recreate the same account in swedencentral, purge the subdomain reservation first:
az cognitiveservices account purge --name foundry-talk-adv-dev --location swedencentral --resource-group rg-foundry-talk-adv-dev
```
