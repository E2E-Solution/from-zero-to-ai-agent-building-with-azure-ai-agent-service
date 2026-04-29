# Stage 2 — Single hosted MAF agent on Foundry, with content-safety guardrails

The same fraud-detection agent from Stage 1 — same `agent.py`, same `tools.py`,
same `main.py` (the `ResponsesHostServer` entry) — packaged as a container
image and deployed to Foundry as a **`kind=hosted` AgentV2**. Foundry
provisions the runtime sandbox, mints a dedicated Entra agent identity,
and exposes a per-agent Responses endpoint:

```
POST https://<account>.services.ai.azure.com/api/projects/<project>
     /agents/fraud-detection-agent/endpoint/protocols/openai/v1/responses
```

This mirrors the AWS companion talk's
[`basic-bedrock-deployment/`](https://github.com/dirien/from-works-on-my-machine-to-production-ready-ai-agents-with-amazon-bedrock-agent-core)
where Stage 2 deploys a containerised agent to **Bedrock AgentCore** and adds
**Bedrock Guardrails**. On Azure, the AgentCore equivalent is the Foundry
**hosted-agent runtime**, and the Bedrock-Guardrails equivalent is an
**Azure AI Content Safety RAI policy** pinned to the model deployment.

## What's new vs Stage 1

| | Stage 1 (`local-prototype/`) | Stage 2 (this) |
|---|---|---|
| Where the container runs | Your laptop, port 8088 | Foundry hosted-agent runtime |
| Model | Foundry Local `qwen2.5-7b` | Cloud `gpt-4o-mini` |
| Chat client construction | `OpenAIChatCompletionClient` (Foundry Local) | `FoundryChatClient` (`DefaultAzureCredential`) |
| How `agent.py` chooses | `FOUNDRY_PROJECT_ENDPOINT` env-var probe (auto-detect) | same code, opposite branch |
| Identity | None | Foundry-minted Entra SP per agent |
| Image registry | n/a | Azure Container Registry (Basic) |
| Safety | System prompt only | System prompt + **RAI policy** (HIGH content filters + Jailbreak / Indirect-Attack blocks + Protected-Material blocks) |
| IaC | None | Pulumi (`azure-native` + `pulumi-docker-build` + bridged `dirien/azurefoundry`) |

The container code is byte-for-byte identical to Stage 1's; only the chat
client construction switches based on `FOUNDRY_PROJECT_ENDPOINT` (the
platform-injected env var Foundry sets inside hosted-agent containers).

## What's deployed

| Resource | Purpose |
|---|---|
| `rg-foundry-talk-basic-dev` resource group | All Stage 2 resources, `swedencentral`. |
| `foundrytalkbasicswe` Azure Container Registry | Holds the agent image; Basic SKU; admin enabled for demo simplicity. |
| `pulumi-docker-build` Image | Builds `fraud-detection-agent:<source-hash>` from `../fraud-detection-agent/` and pushes to ACR. Hash bumps the tag automatically when source changes. |
| `foundry-talk-basic-dev-2` Foundry account | `kind=AIServices`, system-assigned MI, custom subdomain matches the account name. |
| `fraud-only` RAI policy | **The "extra Foundry feature" — Bedrock-Guardrails parity.** HIGH filters on Hate / Sexual / Violence / Self-harm, plus Jailbreak + Indirect-Attack prompt blocks and Protected-Material completion blocks. |
| `gpt-4o-mini` model deployment | `GlobalStandard`, capacity 10, **bound to the RAI policy** above. |
| `fraud-detection` Foundry project | System-assigned MI. |
| `agents` AccountCapabilityHost | Unlocks `kind=hosted` AgentV2s on this account. |
| 3 × deployer `RoleAssignment` | `Cognitive Services User` + `Azure AI User` + `Azure AI Project Manager` on the account. |
| 2 × MI `RoleAssignment` (account + project) | `AcrPull` on the registry — both MIs need it (account MI for the platform's outer pull path, project MI per the deploy-hosted-agent docs). |
| `acr-connection` ProjectConnection | `category=ContainerRegistry`, `authType=ManagedIdentity` — Foundry resolves the registry through this connection at hosted-agent image-pull time. |
| `fraud-detection-agent` AgentV2 (`kind=hosted`) | The deployed container. 1 vCPU / 2 GiB, Responses protocol, env-var `MODEL_DEPLOYMENT_NAME=gpt-4o-mini`, `warmup=true`. |
| `fraud-agent-ai-user` RoleAssignment | The auto-minted agent identity gets `Azure AI User` on the account so it can call the model deployment at runtime. |

## The container source

Lives at `../fraud-detection-agent/` and contains the **same files as Stage 1's
`local-prototype/`**, vendored here so the Docker build context is
self-contained:

```
fraud-detection-agent/
├── agent.py          # dual-mode: FoundryChatClient if FOUNDRY_PROJECT_ENDPOINT set, else Foundry Local
├── tools.py          # plain Python tools — get_user_profile, get_recent_transactions, block_credit_card
├── main.py           # ResponsesHostServer(agent).run() — the protocol-library entry point
├── requirements.txt  # agent-framework + agent-framework-foundry-hosting + azure-identity
└── Dockerfile        # python:3.12-slim, EXPOSE 8088, CMD python main.py
```

If you change Stage 1's `agent.py` / `tools.py` / `server.py`, copy them
across (`server.py` → `main.py`):

```bash
cp local-prototype/{agent.py,tools.py} basic-foundry-deployment/fraud-detection-agent/
cp local-prototype/server.py basic-foundry-deployment/fraud-detection-agent/main.py
```

The Pulumi program hashes the source tree to set the image tag, so the
hosted agent gets a new version automatically on the next `pulumi up`.

## Prereqs

Same as the rest of the repo (see top-level [`AGENTS.md`](../AGENTS.md)):

- `uv` + Python 3.11+
- Pulumi CLI ≥ 3.231
- Docker (for `pulumi-docker-build` to build the agent image)
- `az` CLI 2.84+
- Membership in the `ediri` Pulumi org (so `foundry-talk/dev` ESC env is
  resolvable — it imports `pulumi-idp/auth`)

ESC env import happens inside `infra/Pulumi.dev.yaml`, so the Azure OIDC
vars auto-load; no `pulumi env run` prefix needed for `infra/` commands.

## Deploy

```bash
cd basic-foundry-deployment/infra
uv sync
pulumi preview
pulumi up --yes
```

**Wait 2–5 min after `pulumi up` finishes** before invoking. The
hosted-agent runtime needs to warm up (`warmup_timeout="5m"`); the deployer
SP RBAC also takes a few minutes to propagate through Foundry's access-check
cache (CLAUDE.md gotcha #3). Hitting the Responses API too early returns
401 or empty agent responses.

## Invoke

```bash
cd basic-foundry-deployment
./test.sh                                # default John-Doe-Tokyo alert
./test.sh "ALERT: User foo paid \$50…"   # custom alert
```

Expected happy path:

```
POST https://foundry-talk-basic-dev-2.services.ai.azure.com/api/projects/fraud-detection
     /agents/fraud-detection-agent/endpoint/protocols/openai/v1/responses
--- INPUT ---
ALERT: New Transaction Attempt
User ID: user_123  Amount: $2000  Merchant: Electronics Store
Location: Tokyo, Japan  Time: 09:15
-------------

--- AGENT VERDICT ---
{"name": "get_user_profile", "arguments": {"user_id": "user_123"}}
{"name": "get_recent_transactions", "arguments": {"user_id": "user_123"}}
{"name": "block_credit_card", "arguments": {"user_id": "user_123",
 "reason": "Impossible travel from London to Tokyo + high-risk merchant."}}
DECISION: BLOCK CARD FOR SUSPICIOUS ACTIVITY.
```

The agent's tool-call loop runs inside the Foundry-hosted container — same
`get_user_profile` / `get_recent_transactions` / `block_credit_card` Python
functions Stage 1 validated locally.

## Destroy

```bash
cd basic-foundry-deployment/infra
pulumi destroy --yes
```

Foundry soft-deletes the account for 48 h. If you redeploy before then,
purge first (CLAUDE.md gotcha #2):

```bash
az cognitiveservices account purge \
    --name foundry-talk-basic-dev-2 --location swedencentral \
    --resource-group rg-foundry-talk-basic-dev
```

## How this differs from Stage 3

Stage 3 takes the same hosted-agent pattern and grows it into a fleet:
**three** specialised hosted agents (`fraud-triage`, `investigator-agent`,
`fraud-action`) sharing one custom MCP risk server, plus `MemoryStoreV2`,
Foundry IQ (Azure AI Search-backed knowledge base), an APIM AI Gateway with
a UI-facing API surface, Application Insights, and a governed declarative
`prompt` agent (`fraud-gateway-agent`) preserved for the governance demo.
Stage 2 is the simplest hosted-agent stack you can ship — one container,
one model deployment, one safety policy.
