# Stage 2 — Declarative Foundry `prompt` agents

Two specialised fraud agents, both declarative `prompt` kind, consolidated
under one AgentApplication. This is the "fraud operations suite" you'd run in
production: one agent triages, another second-opinions blocks before they
hit the customer. Foundry runs the orchestration loop; we only ship
instructions, function-tool schemas, and a shared vector store of fraud-policy
markdown docs.

Mirrors the AWS talk's `basic-bedrock-deployment/`. Where Bedrock uses
Guardrails + a containerised agent runtime, Foundry gives us declarative
agent definitions plus an RAI policy pinned to the `gpt-4o-mini` deployment
plus an `AgentApplication` wrapper that's Foundry's answer to "stable
versioned endpoint with traffic routing."

## The two agents

| Agent | Role | Tools |
|---|---|---|
| `fraud-detection-agent` | Triage incoming transaction alerts. Decides BLOCK or ALLOW. | `block_credit_card(user_id, reason)` + `file_search` |
| `fraud-review-agent` | Second-opinion a block before it reaches the customer. Decides KEEP BLOCK or ESCALATE. | `escalate_to_supervisor(ticket_id, summary)` + `file_search` |

Both share the same `fraud-policies` vector store and the same `gpt-4o-mini`
deployment.

## Control plane vs data plane — the key mental model for this talk

Azure Foundry is two APIs sitting on the same Resource Provider
(`Microsoft.CognitiveServices`). Half the Stage 2 resources are on one side,
half on the other. Every debugging surprise in this stack reduces to "you
were on the wrong plane for what you were trying to do."

```
┌─────────────────────────────────────────────────────────────────────┐
│  CONTROL PLANE — ARM / Azure Resource Manager                       │
│  Endpoint:   https://management.azure.com/                          │
│  Called by:  az cli, Pulumi azure-native, Bicep, Terraform          │
│  Concerns:   provisioning, SKU, RBAC, networking, billing           │
│                                                                     │
│  Resources:                                                         │
│    Microsoft.CognitiveServices/accounts                   (Account) │
│    …/accounts/deployments                            (gpt-4o-mini)  │
│    …/accounts/raiPolicies                            (RAI policy)   │
│    …/accounts/projects                                   (Project)  │
│    …/accounts/projects/agents/applications     (AgentApplication)   │
│    Microsoft.Authorization/roleAssignments                 (RBAC)   │
└─────────────────────────────────────────────────────────────────────┘
                                │
                   account.custom_subdomain_name
                                ↓
┌─────────────────────────────────────────────────────────────────────┐
│  DATA PLANE — Foundry Project API                                   │
│  Endpoint:   https://<subdomain>.services.ai.azure.com/api/         │
│                       projects/<project>/…                          │
│  Called by:  OpenAI Responses API, bridged dirien/azurefoundry      │
│              TF provider, azure-ai-projects SDK                     │
│  Concerns:   inference, content (files, vector stores, agents)      │
│                                                                     │
│  Resources (no ARM shape — data-plane objects):                     │
│    /files/…                                                 (File)  │
│    /vector_stores/…                                 (VectorStore)   │
│    /agents/…                                            (AgentV2)   │
│    /responses (POST)                           (Responses API run)  │
└─────────────────────────────────────────────────────────────────────┘
```

**What this means concretely in our Pulumi program:**

| Resource | Plane | Provider we used |
|---|---|---|
| `ResourceGroup` | control | `pulumi-azure-native` |
| `cognitiveservices.Account` | control | `pulumi-azure-native` |
| `cognitiveservices.Deployment` (gpt-4o-mini) | control | `pulumi-azure-native` |
| `cognitiveservices.RaiPolicy` | control | `pulumi-azure-native` |
| `cognitiveservices.Project` | control | `pulumi-azure-native` |
| `authorization.RoleAssignment` | control | `pulumi-azure-native` |
| `cognitiveservices.AgentApplication` | control | `pulumi-azure-native` |
| `azurefoundry.FileV2` | **data** | bridged `dirien/azurefoundry` TF provider |
| `azurefoundry.VectorStoreV2` | **data** | bridged `dirien/azurefoundry` TF provider |
| `azurefoundry.AgentV2` | **data** | bridged `dirien/azurefoundry` TF provider |

Two providers, two APIs, one IaC program. That's the whole point of having
the bridged Foundry provider — **`pulumi-azure-native` has no native coverage
of the data-plane resources** because they aren't ARM shapes. They're REST
objects that live inside a Foundry project.

### Why this matters for the talk

1. **RBAC is control-plane, but it gates the data plane.** A role assignment
   on the Account (`Cognitive Services User`, `Azure AI User`) is created
   instantly, but the Foundry data plane's access-check cache takes 10–30
   minutes to see it. Symptom: Pulumi succeeds creating role assignments,
   then immediately fails on `FileV2` upload with 404 "project does not
   exist" or `401`. See `CLAUDE.md` gotcha #3.

2. **Endpoints are different.** `account.endpoint` gives you
   `https://<subdomain>.cognitiveservices.azure.com/` (control). The
   Foundry data-plane URL you need for the bridged provider is
   `https://<subdomain>.services.ai.azure.com/api/projects/<project>`. Only
   the latter works for files / vector stores / agents.

3. **AgentApplication vs AgentV2.** The **AgentV2** (data plane) is the
   actual agent — instructions, model, tools. The **AgentApplication**
   (control plane) is a management wrapper that bundles one or more AgentV2s
   with a stable `base_url`, an `authorization_policy`, a
   `traffic_routing_policy`, and a `default_instance_identity`. In this
   stack the AgentApplication consolidates both agents under one "Fraud
   Operations" product name in the Foundry portal. **The Responses API
   targets the data-plane AgentV2 name directly** via
   `agent_reference.name` — the AgentApplication is reached through its own
   `base_url` (the production front door).

4. **Region constraints hit the data plane.** `westeurope` has ARM-plane
   Foundry accounts but no Responses API / vector stores yet — Stage 2 runs
   in `swedencentral` because that's the nearest region where the data
   plane is light up. See `CLAUDE.md` gotcha #9.

## What's deployed

| Resource | Plane | Purpose |
|---|---|---|
| `rg-foundry-talk-dev` resource group | control | Everything lives here, `swedencentral`. |
| Foundry account `foundry-talk-dev` | control | `kind=AIServices`, custom subdomain matches the account name. |
| RAI policy `fraud-only` | control | Bedrock-Guardrails parity: HIGH filters on Hate/Sexual/Violence/Self-harm, Jailbreak + Indirect-Attack blocks. |
| `gpt-4o-mini` deployment | control | `GlobalStandard` sku, capacity 10, bound to the RAI policy above. |
| Foundry project `fraud-detection` | control | System-assigned MI. |
| 2 × `RoleAssignment` | control | Deployer SP gets `Cognitive Services User` + `Azure AI User` on the account. |
| 4 × `FileV2` | **data** | Each fraud-policy markdown, uploaded via the bridged provider. |
| `VectorStoreV2 fraud-policies` | **data** | Indexes the 4 files for `file_search`, 30-day expiry. |
| `AgentV2 fraud-detection-agent` | **data** | Triage agent, `function(block_credit_card)` + `file_search`. |
| `AgentV2 fraud-review-agent` | **data** | Second-opinion agent, `function(escalate_to_supervisor)` + `file_search`. |
| `AgentApplication fraud-ops-app` | control | Consolidates both AgentV2s under a single "Fraud Operations" product. |

See `fraud-policies/*.md` for the knowledge base the agents reason over.

## Prereqs

Same as the rest of the repo (see top-level `AGENTS.md` / `CLAUDE.md`):

- `uv` + Python 3.11+
- Pulumi CLI ≥ 3.147
- Membership in the `ediri` Pulumi org (so `foundry-talk/dev` ESC env is
  resolvable — it imports `pulumi-idp/auth`).

ESC env import happens inside `infra/Pulumi.dev.yaml`, so the Azure OIDC
vars auto-load; no `pulumi env run` prefix needed for `infra/` commands.

## Deploy

```bash
cd basic-foundry-deployment/infra
uv sync                 # pulls pulumi + pulumi-azure-native + bridged provider
pulumi preview
pulumi up --yes
```

**Wait 10–30 min after `pulumi up`** before invoking — the deployer SP role
assignments need to propagate through Foundry's access-check cache
(CLAUDE.md gotcha #3). Hitting the Responses API too soon returns 401 or
`ResourceNotFound`. Retry rather than add more role assignments.

## Invoke

```bash
cd basic-foundry-deployment
./test.sh                           # fires the canonical John-Doe-Tokyo alert at the detection agent
./test.sh detection                 # same as above (explicit role)
./test.sh review                    # fires a second-opinion review at the review agent
./test.sh detection "ALERT: …"      # detection agent with your own prompt
./test.sh review "REVIEW REQUEST …" # review agent with your own prompt
```

Expected happy paths:

```
--- INCOMING REQUEST (detection) ---
ALERT: New Transaction Attempt
User ID: user_123
Amount: $2000
Merchant: Electronics Store
Location: Tokyo, Japan
Time: 09:15
-----------------------------------

AGENT ACTIVATED (endpoint: https://foundry-talk-dev.services.ai.azure.com/…, agent: fraud-detection-agent)

[ACTION] BLOCKING CARD for user_123. REASON: Amount anomaly exceeding $1,500 + Tier-1 electronics merchant.

--- AGENT RESPONSE ---
The credit card for user_123 has been blocked … (TICKET-999).
```

```
--- INCOMING REQUEST (review) ---
REVIEW REQUEST
Ticket ID: TICKET-999
…
Customer profile note: Customer called in last week to say they are travelling to Tokyo …
-----------------------------------

AGENT ACTIVATED (endpoint: https://foundry-talk-dev.services.ai.azure.com/…, agent: fraud-review-agent)

[ACTION] ESCALATING TICKET-999 to supervisor. SUMMARY: … mitigating condition (pre-notified travel) applies …

--- AGENT RESPONSE ---
Investigator Case Note: … escalated for supervisor review …
```

## Destroy

```bash
cd basic-foundry-deployment/infra
pulumi destroy --yes
```

Foundry soft-deletes the account for 48 h. If you redeploy before then,
purge first:

```bash
az cognitiveservices account purge \
    --name foundry-talk-dev --location swedencentral --resource-group rg-foundry-talk-dev
```

## How this differs from Stage 1

| | Stage 1 (`local-prototype/`) | Stage 2 (this) |
|---|---|---|
| Orchestrator | MAF `Agent` running locally | Foundry hosted, Responses API |
| Model | Foundry Local `qwen2.5-7b` | Cloud `gpt-4o-mini` |
| Agents | 1 Python script | 2 specialised declarative agents under 1 AgentApplication |
| Tools | 3 × plain Python functions | 2 × `function` schemas (block_credit_card + escalate_to_supervisor) + `file_search` |
| Knowledge base | None — facts are in the mock `USER_DB` dict | 4 × markdown policy docs in a shared vector store |
| Safety | System prompt only | System prompt + RAI policy (HIGH filters, jailbreak / indirect-attack blocks) |
| IaC | None | Pulumi `pulumi-azure-native` (control plane) + bridged `dirien/azurefoundry` (data plane) |

## How this differs from Stage 3

Stage 3 rebuilds the same agent as **MAF code in a container**, running on
Azure Container Apps and driving Foundry's `MemoryStoreV2` + a FastMCP
risk-scoring server through MAF primitives (`FoundryMemoryProvider`,
`MCPStreamableHTTPTool`). Stage 2 is the last stop where the agent
definition itself is declarative IaC; Stage 3 is where you go when you need
custom orchestration, short + long-term memory, or tools that aren't just
JSON-schema functions.
