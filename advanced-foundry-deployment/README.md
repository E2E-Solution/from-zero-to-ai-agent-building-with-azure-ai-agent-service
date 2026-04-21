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
│   ├── __main__.py              # Pulumi program — ~26 resources (with governance)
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
| `gateway-governed` | 12 concurrent hits on the **declarative** `fraud-gateway-agent` through Foundry's Responses API. APIM's rate-limit policy on the AI Gateway returns 429 on the overshoot — proof the gateway is in the path. |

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
| `apimanagement:ApiManagementService` (Basic v2) | APIM instance backing Foundry's AI Gateway. |
| `apimanagement:Policy` | Service-scope `rawxml` policy envelope — seed for rate-limit/quota rules. |
| `cognitiveservices:ProjectConnection` (`category=ApiManagement`) | **The one-liner that enables AI Gateway for this project.** Target is the `*.azure-api.net` FQDN of the APIM instance — custom domains are unsupported. |
| `authorization:RoleAssignment` (Foundry MI → APIM Service Reader) | Lets the Foundry project MI discover APIM policies + metrics for the portal Traces tab. |
| `azurefoundry:AgentV2` `fraud-gateway-agent` (`kind=prompt`) | Declarative agent used for the gateway demo — same MCP server + memory store as the MAF container, but Foundry hosts the loop so its calls flow through APIM. |

## Verification checklist

1. `curl $(pulumi stack output fraud_agent_url)/health` → `{"status":"healthy"}`
2. One low-risk alert → the agent should call MCP `calculate_risk_score`, get a score below 30, and emit `DECISION: ALLOW`.
3. One impossible-travel alert → the agent should call `block_credit_card` and emit `BLOCKED`.
4. Same user, follow-up alert → the MAF memory provider should recall the block (no second `block_credit_card` call).
5. App Insights should show traces for each of the above under the `fraud-agent` role name.
6. `./test.sh gateway-governed` — the declarative agent answers via Foundry's Responses API; hammering it triggers APIM 429s on the overshoot. The MAF-container path (still at `fraud_agent_url`) stays unaffected — only the Foundry-dispatched traffic routes through the gateway.

## Governance architecture (slide-7 summary)

Slide 7 of the talk ships with real demo evidence. Architecture in one
diagram — drawn at full scale in the deck's `GatewayDiagram` component:

```
┌────────┐    /responses    ┌───────────────────┐     ┌──────────────────────┐     ┌──────────┐
│ client │ ───────────────▶ │  Foundry project  │ ──▶ │  AI Gateway (APIM v2) │ ──▶ │  model   │
└────────┘                   │  fraud-gateway…   │     │  rate-limit · TPM     │     │  MCP ACA │
                             └───────────────────┘     │  audit · correlation  │     │  memory  │
                                                       └───────────────────────┘     └──────────┘
                                          (Foundry-dispatched traffic only)
                                                      │
                                                      │ 429 Too Many Requests on overshoot
                                                      ▼

(MAF container bypasses the gateway — direct path from MAF code to Model / MCP /
MemoryStore. Exactly the Slide 4 trade-off: declarative when you want governance,
native when you want portability and full control.)
```

### Preview caveats

- **MCP governance via AI Gateway is preview.** Only MCP tools declared
  after the gateway is associated, without managed OAuth, route through
  APIM. Our `fraud-gateway-agent` meets both conditions because the
  Pulumi program creates the `ProjectConnection(category=ApiManagement)`
  *before* the declarative agent.
- **`rawxml` format for APIM policies.** The default `xml` format HTML-
  entity-encodes attribute values that APIM's validator then rejects.
  `format="rawxml"` preserves the payload and is what we use.
- **APIM v2 SKU required.** The Foundry portal's "Add AI Gateway" flow
  only surfaces APIM instances in the v2 tier family. We use `BasicV2` for
  demo cost — swap to `StandardV2`/`PremiumV2` for production.

## Clean up

```bash
cd infra && pulumi destroy --yes
# If you ever recreate the same account in swedencentral, purge the subdomain reservation first:
az cognitiveservices account purge --name foundry-talk-adv-dev --location swedencentral --resource-group rg-foundry-talk-adv-dev
```
