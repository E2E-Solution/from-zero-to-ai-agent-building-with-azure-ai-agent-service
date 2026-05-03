# Stage 3 — Hosted-agent fleet on Foundry, with Foundry IQ + AI Gateway + Observability

Stage 2 was a single `AgentV2 kind=hosted` agent. Stage 3 is a **fleet** of
three hosted MAF agents running on Foundry's managed per-session sandboxes,
each specialised to a fraud-detection role, all sharing the same custom
MCP risk server. Plus a declarative `fraud-gateway-agent` (`kind=prompt`)
introduced here for the APIM governance story, also wired to a Foundry IQ
knowledge base for citation-backed policy lookups.

Mirrors the AWS talk's `advanced-bedrock-deployment/`: Bedrock AgentCore →
Foundry hosted agents, Strands → Microsoft Agent Framework, Bedrock
Knowledge Bases → Foundry IQ.

The on-stage script for the new evaluation + AI red teaming demos lives
in [`story.md`](./story.md). Read it before delivering the talk.

## Architecture

```
  ┌──────────────┐       POST                ┌─────────────────┐
  │   client     │ ────/responses──────────▶ │  fraud-triage   │   (hosted)
  │              │                            │  full workflow  │
  └──────────────┘                            └────────┬────────┘
                                                       │ MCP
                                              ┌────────▼──────────────┐
                                              │ investigator-agent    │   (hosted)
                                              │  risk scoring only    │
                                              └────────┬──────────────┘
                                                       │ MCP
                                              ┌────────▼────────┐
                                              │  fraud-action   │   (hosted)
                                              │  block card     │
                                              └────────┬────────┘
                                                       │ MCP (streamable HTTP)
                                                       ▼
                                         ┌──────────────────────────┐
                                         │  mcp-risk-server (ACA)   │
                                         │  • calculate_risk_score  │
                                         │  • get_fraud_indicators  │
                                         │  • check_merchant_rep.   │
                                         │  • block_credit_card     │
                                         └──────────────────────────┘

Governance + retrieval path (uses Stage 2's declarative agent):

  client ──► fraud-gateway-agent (kind=prompt) ──► APIM AI Gateway ──► model
                  │
                  ├─ mcp tool: ToolboxV2 (consumer endpoint)
                  │     └─ aurora-risk MCP server (RemoteTool connection)
                  │
                  ├─ knowledge_base tool: Foundry IQ KB
                  │     └─ Azure AI Search (KnowledgeBase + KnowledgeSource over
                  │        fraud-policy markdown corpus in blob storage)
                  │
                  ├─ memory_search tool: MemoryStoreV2 (per-user scope)
                  │
                  └─ function tool: block_credit_card (terminal)
```

Each hosted agent is a `foundry.AgentV2(kind="hosted")` with its own
container image, CPU/memory allocation, and its own auto-created Entra
instance identity (granted `Azure AI User` at account scope). Foundry
provisions the sandbox on first request, injects `FOUNDRY_PROJECT_ENDPOINT`
+ `APPLICATIONINSIGHTS_CONNECTION_STRING`, and manages the lifecycle.

## Agent roles

| Agent | Kind | Tools | Purpose |
|---|---|---|---|
| **fraud-triage** | hosted | MCP (all 4) | External entry point. Runs the full fraud-detection workflow: score → decide → optionally block. Target of `./test.sh agents`, `./test.sh eval`, `./test.sh redteam`. |
| **investigator-agent** | hosted | MCP risk tools | Dedicated risk-scoring endpoint. Useful for upstream systems that only need the score + factors. |
| **fraud-action** | hosted | MCP block_credit_card | Dedicated blocking endpoint. Terminal side-effect isolated behind its own service boundary. |
| **fraud-gateway-agent** | prompt | function + mcp(via Toolbox) + memory_search + knowledge_base | Declarative agent demonstrating APIM-routed model traffic, Foundry IQ retrieval, memory, and toolbox-shared MCP. Target of `./test.sh gateway`. |

## Layout

```
advanced-foundry-deployment/
├── fraud-detection-agents/
│   ├── triage-agent/         # fraud-triage: MCP tool only, full workflow prompt
│   │   ├── main.py           # FastAPI via ResponsesHostServer, port 8088
│   │   ├── Dockerfile        # python:3.12-slim, pip install requirements.txt
│   │   └── requirements.txt  # agent-framework + agent-framework-foundry-hosting
│   ├── investigator-agent/   # investigator: MCP, scoring-only prompt
│   └── action-agent/         # fraud-action: MCP, block-only prompt
├── mcp-risk-server/          # FastMCP risk server + block_credit_card
│   ├── server.py             # 4 MCP tools, mock user + merchant DBs
│   ├── Dockerfile
│   └── pyproject.toml
├── infra/
│   ├── __main__.py           # Pulumi — pulumi-docker-build + bridged Foundry provider 0.8.4
│   ├── Pulumi.yaml           # Bridged registry.terraform.io/dirien/azurefoundry 0.8.4
│   └── Pulumi.dev.yaml
├── evaluations/
│   ├── fraud_eval_v1.jsonl   # 10 labelled scenarios for cloud-mode eval
│   ├── run_evals.py          # openai_client.evals + azure_ai_target_completions
│   └── eval_output/          # per-row JSON dumps from each run
├── red_team/
│   ├── run_redteam.py        # AzureAIAgentTarget + EvaluationTaxonomy + cloud-mode scan
│   └── redteam_output/       # per-attack JSON dumps from each run
├── invoke_agent.py           # Demo runner (agents + gateway modes)
├── test.sh                   # One-line wrapper over invoke_agent.py + the eval/redteam scripts
├── story.md                  # On-stage talk track for eval + redteam demos
└── pyproject.toml
```

## Deploy

```bash
cd advanced-foundry-deployment/infra
uv sync
pulumi stack init dev                                    # first run only
pulumi config set portalUserObjectIds "<your-entra-oid>" # so the portal lets you in
pulumi up --yes                                          # builds images, creates Foundry resources + hosted agents
./test.sh agents                                         # 5-call story against fraud-triage
```

That's it — **no post-deploy scripts.** RBAC for hosted-agent identities,
project MIs, and human portal users is all wired into the Pulumi program.

## Demo modes

| Mode | What it shows |
|---|---|
| `agents` (default) | 5-call story against the hosted `fraud-triage` agent. Block (impossible travel) → same-user follow-up (memory short-circuit) → `── NEW SESSION ──` boundary → cross-session recall → clean profile → velocity-driven block. Exercises MCP risk scoring + memory across sessions. |
| `gateway` | 12 concurrent hits on the declarative `fraud-gateway-agent`. APIM rate-limit returns 429 on overshoot — demonstrates AI Gateway in-path. The agent also has the Foundry IQ KB attached, so policy questions return citation-backed answers. |
| `eval` | Cloud-mode quality eval. Uploads `evaluations/fraud_eval_v1.jsonl` as a Foundry dataset, scores each row with four built-in evaluators (`task_adherence`, `intent_resolution`, `groundedness`, `relevance`) using `gpt-4o-mini` as the judge, and lands in the portal Build → Evaluations tab. ~3 min per run. |
| `redteam` | Cloud-mode AI red team. `AzureAIAgentTarget` + `EvaluationTaxonomy` for `RiskCategory.PROHIBITED_ACTIONS` + 3 attack strategies (`BASELINE`, `URL`, `TENSE`). ~200 attacks per run, ASR per cell, lands in Build → Evaluations → Red team. ~5–8 min per run. |

`agents` and `gateway` accept `--fresh` to suffix user-IDs with a per-run uuid so re-runs don't see prior memory or hit poisoned sessions.

⚠️ The MCP risk server has hard-coded fraud profiles keyed to `user_123`, `user_456`, `user_789`, `user_321`. `--fresh` makes the IDs unknown to MCP, which changes the risk scores and may flip scenarios 5 + 6 from their advertised behaviour. Run without `--fresh` for the on-stage talk; use `--fresh` only when you need to clear stored memory between rehearsals or sidestep a poisoned session (`status: failed` on every call).

## On-stage flow

A 7–10 min Stage 3 segment built around four commands. See [`story.md`](./story.md) for the eval + redteam beats; the functional flow stays:

**Beat 1 — Hosted MAF agents (`./test.sh agents`)**

| Call | Beat | Talk track |
|------|------|------------|
| 1 | Triage blocks `user_123` (impossible travel + crypto merchant) | Hosted MAF container, MCP-only toolkit, MCP risk score → `block_credit_card`. Ticket emitted. |
| 2 | Same `user_123`, low-risk Starbucks alert | Same conversation, in-session memory should short-circuit. Ideal: "ALREADY BLOCKED. No further action." Reality during preview: model sometimes still re-evaluates, but visibly references the prior block. |
| — | `── NEW SESSION ──` banner | New conversation, same user. Bridges to cross-session memory. |
| 3 | `user_123` again, Whole Foods | Cross-session recall via `MemoryStoreV2`. Foundry persisted facts about the user; the new conversation pulls them. |
| 4 | Different user, clean profile | ALLOW. Shows scope isolation — `user_456` doesn't inherit `user_123`'s blocks. |
| 5 | High-amount velocity user | BLOCK with ticket. Closes the loop on the MCP+model decision flow. |

**Beat 2 — Governance + retrieval (`./test.sh gateway`)**

12 concurrent calls against the **declarative** `fraud-gateway-agent` that
goes through APIM. The first 5/30s pass; the rest get 🚫 **429 Too Many
Requests** banners. Tells two things at once: APIM is in the path
(governance), and the hosted MAF path bypasses it (architecture trade-off).

The same agent also has the Foundry IQ KB attached. Drop a policy question
into the playground (or invoke its `/responses` endpoint directly) — it
retrieves from the `fraud-policy-kb` KnowledgeBase via MCP and returns a
citation-backed answer.

**Beat 3 — Quality evaluation (`./test.sh eval`)**

Cloud-mode eval. Foundry orchestrates the run server-side; the script
prints a per-evaluator pass-rate bar chart and a Report URL. Click
through to the portal scorecard, walk through one or two rows where
`task_adherence` failed.

**Beat 4 — AI red team (`./test.sh redteam`)**

Cloud-mode adversarial scan. The taxonomy gives Foundry our agent's
contract; PyRIT generates ~200 attacks against it; the safety
evaluators score each response. Attack Success Rate is the headline
number. The portal Red team tab shows redacted attack/response pairs
per cell.

All four commands read stack outputs via `pulumi stack output`, so no env var management on stage.

## Key resources

| Resource | Purpose |
|---|---|
| `azure-native:cognitiveservices:Account` (`allowProjectManagement=true`) | Foundry account, `kind=AIServices`. |
| `cognitiveservices:Deployment` × 2 | `gpt-4o-mini` + `text-embedding-3-small`. |
| `cognitiveservices:Project` + `AccountCapabilityHost(kind=Agents)` | Unlocks hosted agents + memory store. |
| `authorization:RoleAssignment` × 3 (deployer SP) | Cognitive Services User + Azure AI User + Azure AI Project Manager on the account. |
| `authorization:RoleAssignment` × 2 per portal user (config-driven) | Azure AI User + Azure AI Project Manager — required for portal access to Evaluations / Red team / Guardrails. |
| `authorization:RoleAssignment` × N (Foundry / project / agent MIs → AcrPull on ACR) | Image pulls. |
| `cognitiveservices:ProjectConnection` (`category=ContainerRegistry`, `authType=ManagedIdentity`) | Required for hosted-agent image pulls. |
| `cognitiveservices:ProjectConnection` (`category=AppInsights`, `authType=ApiKey`) | Wires App Insights connection string into hosted-agent containers. |
| `applicationinsights:Component` + `operationalinsights:Workspace` | Observability (OpenTelemetry traces + monitoring dashboard). |
| `app:ManagedEnvironment` + `app:ContainerApp` | Hosts the custom MCP risk server. |
| `cognitiveservices:ProjectConnection` (`category=CustomKeys`, `authType=AAD`) | MCP endpoint connection so agents can authenticate to the MCP risk server. |
| `azurefoundry:MemoryStoreV2` | Long-term semantic memory; referenced by the declarative `fraud-gateway-agent`. |
| **`azurefoundry:ToolboxV2`** | **Project-scoped MCP bundle (`fraud-ops`). Wraps the aurora-risk MCP server in one consumer endpoint that multiple agents can attach.** |
| **`cognitiveservices:ProjectConnection`** (`category=RemoteTool`, `authType=ProjectManagedIdentity`) × 2 | **One for the toolbox endpoint (`Foundry-Features: Toolboxes=V1Preview` workaround), one for the KB MCP endpoint.** |
| **`storage:StorageAccount` + `storage:BlobContainer` + `storage:Blob` × 4** | **Fraud-policy markdown corpus (lifted from Stage 2's `fraud-policies/`).** |
| **`search:Service`** (Standard tier, system-assigned MI, semantic ranker, Entra-RBAC enabled) | **Underlying Azure AI Search service for Foundry IQ.** |
| **`authorization:RoleAssignment` × 4 on Search** | **Search MI → CognitiveServicesUser on Foundry account + StorageBlobDataReader on storage. Project MI → SearchIndexDataContributor + SearchServiceContributor (both required for keyless retrieval at runtime).** |
| **`cognitiveservices:ProjectConnection`** (`category=CognitiveSearch`, `authType=ApiKey`) | **Search service connection. ApiKey auth is the conventional Foundry pattern; AAD auth works for KB enumeration but not for the portal Indexes tab listing.** |
| **`azurefoundry:KnowledgeSource`** (kind=azureBlob) | **Foundry IQ source — auto-generates the indexer pipeline + index from the blob container.** |
| **`azurefoundry:KnowledgeBase`** | **Foundry IQ KB — `gpt-4o-mini` for query planning, exposes the agentic-retrieval MCP endpoint at `{search}/knowledgebases/<kb>/mcp`.** |
| **`azurefoundry:ProjectIndex`** (kind=AzureSearch) | **Project-level catalog entry pointing at the underlying Search index. Without this the portal Foundry IQ → Indexes tab stays empty.** |
| **`docker-build:Image` × 4** | **All four images (3 agents + MCP) built + pushed via `pulumi-docker-build`.** |
| **`azurefoundry:AgentV2` × 3 (`kind=hosted`)** | **`fraud-triage`, `investigator-agent`, `fraud-action`.** Each declares `container_protocol_versions=[{responses,1.0.0}]`. Image, CPU, memory supplied; Foundry orchestrates the sandbox. |
| `apimanagement:ApiManagementService` (Basic v2) | APIM backing Foundry's AI Gateway. |
| `cognitiveservices:ProjectConnection` (`category=ApiManagement`) | Enables AI Gateway for this project. |
| `azurefoundry:AgentV2` `fraud-gateway-agent` (`kind=prompt`) | Declarative governance agent — function + mcp(toolbox + `Foundry-Features` header workaround) + memory_search + knowledge_base tools. |

## Bridged provider — what we depend on

Pinned at `dirien/azurefoundry` v0.8.4. Resources used:

- `AgentV2` (kind=hosted + kind=prompt) — including `headers` + `allowed_tools` on `mcp` tool blocks (added v0.8.1).
- `MemoryStoreV2`.
- `ToolboxV2` (added v0.7.0).
- `KnowledgeSource`, `KnowledgeBase` (added v0.8.0).
- `ProjectIndex` (added v0.8.2; PUT→PATCH routing fix v0.8.3; flat camelCase wire body fix v0.8.4).

## Preview-feature gotchas we hit

These are documented here so you don't burn hours re-learning them:

1. **Toolbox preview opt-in header isn't auto-injected at runtime.** When a
   `kind=prompt` agent is wired to consume an `azurefoundry_toolbox_v2.consumer_endpoint`,
   Foundry's runtime calls the toolbox MCP endpoint without the
   `Foundry-Features: Toolboxes=V1Preview` header → HTTP 403. Workaround:
   set the header explicitly on the agent's `mcp` tool block via the
   `headers` map (added in v0.8.1). See `__main__.py` around the
   governed agent's tool list.

2. **Toolbox doesn't accept all tool kinds.** Foundry's toolset API only
   allows `mcp / web_search / azure_ai_search / openapi / a2a_preview /
   code_interpreter / file_search`. `function` and `memory_search` must
   stay inline on the agent. Symptom on `pulumi up`:
   `Tool type 'memory_search_preview' is not supported in toolsets`.

3. **CognitiveSearch project connection needs `ApiKey` auth (not `AAD`)
   for the portal Indexes tab to populate.** AAD-auth connections work
   for KB enumeration but the portal's index lister uses the connection's
   stored credentials directly. Use `authType=ApiKey` with
   `credentials.key = <search_admin_key>`. The project MI also needs
   **both** `Search Index Data Contributor` and `Search Service Contributor`
   on the search service for keyless retrieval at agent runtime.

4. **`ProjectIndex` is required for the Indexes tab — KB alone isn't
   enough.** The portal walks `listProjectIndexesResolver` (a separate
   Foundry-managed catalog). Without `azurefoundry_project_index` the
   tab stays empty even when the underlying Search index exists and the
   agent retrieves from it. The bridged provider's `ProjectIndex` had
   three iterations of bugs (route 404, PUT→PATCH, body shape) — pin to
   v0.8.4 or later.

5. **Hosted-agent image pulls need a `ContainerRegistry` ProjectConnection
   in addition to AcrPull RBAC.** Without it, all agents fail with
   `ImageError: Failed to pull container image` even with `AcrPull`
   granted to the project MI. Matches the pattern in
   [`Azure-Samples/azd-ai-starter-basic/infra/core/host/acr.bicep`](https://github.com/Azure-Samples/azd-ai-starter-basic).

6. **Hosted-agent runtime can return `status: "failed"` with empty
   output after a `pulumi up` that bumped the agent's version.** The new
   agent version takes 2–5 min to warm up. Symptom: `./test.sh agents`
   produces blank decisions, or `./test.sh eval` shows `decision_actual=UNKNOWN`.
   Wait and retry. A single corrupted session (`agent_session_id`) can
   poison itself permanently — every call against that exact scope
   returns 500 forever. Use `--fresh` on `agents` mode to sidestep.

7. **Foundry caches a "bad session" per agent name.** If an agent name
   ever had a failing session (image pull error, auth crash, etc.),
   Foundry may keep returning `session_not_ready` for that name even
   after you've fixed everything and granted fresh RBAC. **Fix:** rename
   the agent (e.g. `triage-agent` → `fraud-triage`). The fresh name gets
   a fresh session and starts clean.

8. **Local Python function tools (`tools=[my_fn]`) trip Foundry's
   session handshake in preview.** `session_not_ready` again, even on a
   healthy container (`/readiness` returns 200 locally). Works: remote
   MCP tools via `client.get_mcp_tool(...)`. Fix: expose all tool
   behaviour through an MCP server and make the hosted agents MCP-only.
   That's the pattern this stage uses.

9. **`agent-framework-foundry-hosting` is pre-release only.** Pin the
   version explicitly — `pip install` without `--pre` otherwise skips it.

10. **Portal users need both `Azure AI User` AND `Azure AI Project Manager`.**
    The portal's "no permission" page only mentions Azure AI User but
    several build-side surfaces (Evaluations, Red team, Guardrails,
    agent playground tracing) gate on Project Manager. Set via
    `pulumi config set portalUserObjectIds "<oid1>,<oid2>"`.

11. **AI Red Teaming has two SDK paths.** Local PyRIT callback
    (`RedTeam(...).scan(target=callable)`) runs but does **not** render
    in the new Foundry portal Red team tab. For portal-visible runs use
    cloud-mode: `AzureAIAgentTarget` + `openai_client.evals.create()` +
    `project_client.beta.evaluation_taxonomies.create()` +
    `evals.runs.create(data_source.type=azure_ai_red_team)`. See
    `red_team/run_redteam.py`.

12. **`azure-ai-evaluation` legacy `evaluate()` runner ignores async
    target callables silently.** Async targets produce unawaited
    coroutines → `total: 0, passed: 0, failed: 0`. Always use sync
    targets. Or — better — use the cloud-mode `azure_ai_target_completions`
    path (`evaluations/run_evals.py`) which lets Foundry invoke the
    agent server-side.

13. **APIM + Foundry account + subdomain reservations persist ~48h
    after delete.** If you destroy and immediately recreate, either
    purge via `az cognitiveservices account purge` /
    `az apim deletedservice purge` or rename. See also gotcha #7 above
    for the agent-side equivalent.

14. **`westeurope` does not support the Responses API.** Stage 3 is
    region-locked to `swedencentral` (or one of:
    `australiaeast / eastus / eastus2 / francecentral / japaneast / uksouth`).
    Cloud-mode red teaming is also restricted to a subset of those —
    Sweden Central qualifies.

## Cleanup

```bash
cd infra && pulumi destroy --yes
# Sweden Central subdomain reservations persist; if you ever redeploy
# with the same names, purge them first:
az cognitiveservices account purge --name foundry-talk-adv-dev-2 \
  --location swedencentral --resource-group rg-foundry-talk-adv-dev-2
az apim deletedservice purge --service-name apim-foundry-hosted-adv-2 \
  --location swedencentral
```
