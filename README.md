# From Prompt Agent to Production: AI Agents on Azure AI Foundry

This repository demonstrates the journey of building and deploying AI agents on
Azure AI Foundry — from a local prototype on your laptop to a fully production-
ready deployment with Microsoft Agent Framework, Foundry Memory, and an MCP
Gateway. Using a real-world fraud detection scenario, you'll see how the same
agent concept evolves through three stages of maturity.

The structure deliberately mirrors the AWS Bedrock AgentCore companion talk so
the architectural choices map cleanly across clouds.

## The Story

A financial institution needs to detect fraudulent credit card transactions in
real time. A customer's card is used in London at 9:00 AM, then suddenly in
Tokyo at 9:15 AM. That's physically impossible — the agent must catch this and
block the card immediately.

This repository shows how to build that agent, starting with a quick prototype
on your machine and ending with a production system that includes persistent
memory, distributed tool access via MCP, and full observability.

## The Three Stages

### Stage 1 — Local prototype (hosted-agent local validation)

Get the idea working quickly. No Azure infrastructure — Python code, the
Microsoft Agent Framework SDK, an LLM running on **Foundry Local** on your
laptop, and the **Foundry hosted-agent protocol library**
(`agent-framework-foundry-hosting`) wrapped around the MAF agent. The server
exposes `POST /responses` + `GET /readiness` on port `8088` — the exact
contract Foundry's hosted runtime expects in production. This is the
[recommended local-validation step](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/deploy-hosted-agent#package-and-test-your-agent-locally)
before containerising the agent for Stage 3.

**Where:** [`local-prototype/`](./local-prototype/)

### Stage 2 — Single hosted MAF agent on Foundry, with content-safety guardrails

Take Stage 1's MAF agent — same `agent.py`, same `tools.py`, same
`ResponsesHostServer` entry point — package it as a container image, push to
ACR, and deploy as a Foundry **`AgentV2 kind=hosted`** via the bridged
[`dirien/azurefoundry`](https://registry.terraform.io/providers/dirien/azurefoundry/latest)
Terraform provider. Foundry provisions the runtime sandbox, mints a per-agent
Entra identity, and pins an **Azure AI Content Safety RAI policy** to the
model deployment (the Foundry equivalent of Bedrock Guardrails).

**What it adds:**

- Pulumi-managed Foundry account, `fraud-detection` project, `gpt-4o-mini`
  deployment, ACR Basic, `pulumi-docker-build` image
- `AgentV2 kind=hosted` exposing a per-agent Responses endpoint
- `fraud-only` RAI policy with HIGH content filters + Jailbreak / Indirect-
  Attack / Protected-Material blocks bound to the model deployment
- Foundry-minted Entra agent identity with the runtime RBAC pre-wired
- Container source byte-for-byte identical to Stage 1; `agent.py` switches
  between Foundry Local and `FoundryChatClient` based on the platform-injected
  `FOUNDRY_PROJECT_ENDPOINT` env var

**Where:** [`basic-foundry-deployment/`](./basic-foundry-deployment/)

### Stage 3 — Hosted-agent fleet on Foundry, with Foundry IQ + AI Gateway + Observability

Three hosted MAF agents (`fraud-triage` / `investigator-agent` / `fraud-action`)
running on Foundry's managed sandbox, all sharing one MCP risk server. Stage 2
leaned on a single declarative agent; Stage 3 grows that into a real production
shape: typed memory, retrieval-grounded knowledge, governance, and the full
observability story.

**What it adds:**

- **Hosted-agent fleet** — 3 `kind=hosted` MAF containers built and pushed via
  `pulumi-docker-build`, each Foundry-orchestrated with auto-minted Entra
  identities. Plus the Stage 2 declarative `fraud-gateway-agent` preserved
  for the governance demo.
- **Custom MCP server** — FastMCP container app exposing `calculate_risk_score`,
  `get_fraud_indicators`, `check_merchant_reputation`, `block_credit_card`.
- **Long-term memory** — `azurefoundry:MemoryStoreV2` referenced by the
  governed agent's `memory_search` tool, with cross-session recall keyed on
  user ID.
- **Toolbox** — `azurefoundry:ToolboxV2` (v0.7.0) bundles the MCP server
  behind one consumer endpoint that multiple agents can attach without
  duplicating connection wiring.
- **Foundry IQ knowledge base** — Azure AI Search service + Storage Account +
  fraud-policy markdown corpus uploaded to a blob container + agentic-retrieval
  `KnowledgeSource` (azureBlob) + `KnowledgeBase` exposed via MCP. Wired into
  the governed agent through the typed `knowledge_base` tool variant. Surfaces
  in the portal under Knowledge → Knowledge bases / Indexes (the latter
  populated by `azurefoundry:ProjectIndex`).
- **AI Gateway governance** — APIM v2 in front of Foundry models. The
  declarative `fraud-gateway-agent` routes through APIM so the `gateway`
  demo mode can trigger live 429s on overshoot.
- **Observability**:
  - Application Insights + OpenTelemetry auto-instrumentation, project-
    connected so traces show in the Foundry portal Operate dashboard.
  - **Cloud-mode quality eval** (`./test.sh eval`) — `IntentResolution`,
    `TaskAdherence`, `Groundedness`, `Relevance` evaluators run against a
    labelled JSONL via `openai_client.evals.create()` + `azure_ai_target_completions`.
    Renders in Foundry portal Build → Evaluations.
  - **Cloud-mode AI red team** (`./test.sh redteam`) — PyRIT-driven
    adversarial scan against `AzureAIAgentTarget` with a
    `RiskCategory.PROHIBITED_ACTIONS` taxonomy. Renders in Build →
    Evaluations → Red team. ~200 attacks per run, ASR per cell.

**Where:** [`advanced-foundry-deployment/`](./advanced-foundry-deployment/)
· talk script in [`advanced-foundry-deployment/story.md`](./advanced-foundry-deployment/story.md)
· slides in [`slides/`](./slides/)

## AWS ↔ Azure quick map

For the audience comparing this with the
[Bedrock AgentCore talk](https://github.com/dirien/from-works-on-my-machine-to-production-ready-ai-agents-with-amazon-bedrock-agent-core):

| AWS | Azure | Used in |
|---|---|---|
| Strands SDK | **Microsoft Agent Framework** (`agent-framework`) | Stage 1 + 3 |
| Bedrock AgentCore Runtime | **Foundry hosted agents** (`AgentV2 kind=hosted`) | Stage 3 |
| Bedrock Guardrails | **Azure AI Content Safety** | Stage 2 |
| AgentCore Memory | **Foundry `MemoryStoreV2`** | Stage 3 |
| AgentCore Gateway | **FastMCP container + `ToolboxV2` + `ProjectConnection` + AI Gateway (APIM v2)** | Stage 3 |
| Bedrock Knowledge Bases | **Foundry IQ — Azure AI Search + `KnowledgeSource` + `KnowledgeBase` + `ProjectIndex`** | Stage 3 |
| CloudWatch + X-Ray | **Application Insights + OpenTelemetry** | Stage 3 |
| ECR + image build | **ACR + `pulumi-docker-build`** | Stage 3 |
| Cognito (Gateway auth) | **Entra ID + Managed Identity** | Stage 3 |
| Bedrock evaluations | **Foundry built-in evaluators** (`builtin.task_adherence` / `intent_resolution` / `groundedness` / `relevance`) | Stage 3 |
| Bedrock guardrails red team | **Foundry AI Red Teaming Agent** (PyRIT-backed, cloud-mode via `AzureAIAgentTarget`) | Stage 3 |
| Strands `BedrockModel` direct call | **MAF `FoundryChatClient`** | Stage 1 + 3 |

## Prerequisites

Before running any stage, you'll need:

- **Python 3.11+**
- **[uv](https://github.com/astral-sh/uv)** — fast Python package manager
- **Azure subscription** with quota for `gpt-4o-mini` in `swedencentral` (or
  any region listed in [Responses API availability](https://learn.microsoft.com/en-us/azure/ai-foundry/openai/how-to/responses#region-availability)
  — the Responses API + vector stores don't run in `westeurope`)
- **[Pulumi](https://www.pulumi.com/) ≥ 3.231** — required for the bridged TF
  provider in Stage 2/3
- **Pulumi ESC** environment `ediri/pulumi-idp/auth` for Azure OIDC
  (no `az login` needed for IaC; Stage 1 uses `DefaultAzureCredential`)
- **`az` CLI 2.84+** — Stage 3 only, used by `az acr build` (no local Docker needed)

## License

MIT.
