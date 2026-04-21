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

### Stage 1 — Local prototype

Get the idea working quickly. No agent infrastructure — just Python code, the
Microsoft Agent Framework SDK, and an LLM hosted in Azure AI Foundry.

**Where:** [`local-prototype/`](./local-prototype/)

### Stage 2 — Declarative prompt agent on Foundry

Deploy the same agent to Foundry as a **declarative prompt agent**: model,
instructions, and tools defined entirely in Pulumi via the bridged
[`dirien/azurefoundry`](https://registry.terraform.io/providers/dirien/azurefoundry/latest)
Terraform provider. Foundry hosts the orchestration loop — no container, no
runtime SDK at request time.

**What it adds:**

- Pulumi-managed Foundry account, project, and `gpt-4o-mini` deployment
- Vector store of fraud-policy markdown docs, surfaced via the `file_search` tool
- Azure AI Content Safety policies enforcing fraud-only scope (the Foundry
  equivalent of Bedrock Guardrails)
- Responses-API client for invoking the deployed agent

**Where:** [`basic-foundry-deployment/`](./basic-foundry-deployment/)

### Stage 3 — Code-first MAF agent in a container, using Foundry primitives

Re-build the same agent in code with **Microsoft Agent Framework**, containerize
it, and run it as an Azure Container App that drives Foundry's Memory Store and
a hosted MCP risk server directly. Stage 2 leans on Foundry's declarative
runtime; Stage 3 gives the code back — orchestration lives in MAF, while model,
memory, and observability stay on Foundry.

**What it adds:**

- **Short-term memory:** MAF keeps conversational context within a scope
- **Long-term memory:** `FoundryMemoryProvider` extracts and recalls user-level
  facts across sessions (Foundry `MemoryStoreV2`)
- **MCP gateway:** three risk-scoring tools served by a FastMCP container;
  the agent reaches them via `MCPStreamableHTTPTool` + an AAD-authenticated
  `ProjectConnection`
- **Observability:** Application Insights + OpenTelemetry auto-instrumentation
- **AI Gateway governance:** APIM v2 sits in front of Foundry models and MCP
  tools; a second declarative agent (`fraud-gateway-agent`) lives alongside
  the MAF container so the `gateway-governed` demo can trigger APIM 429s live.

**Where:** [`advanced-foundry-deployment/`](./advanced-foundry-deployment/) · slides in [`slides/`](./slides/)

## AWS ↔ Azure quick map

For the audience comparing this with the
[Bedrock AgentCore talk](https://github.com/dirien/from-works-on-my-machine-to-production-ready-ai-agents-with-amazon-bedrock-agent-core):

| AWS | Azure | Used in |
|---|---|---|
| Strands SDK | **Microsoft Agent Framework** (`agent-framework`) | Stage 1 + 3 |
| Bedrock AgentCore Runtime | **Azure Container Apps + MAF** | Stage 3 |
| Bedrock Guardrails | **Azure AI Content Safety** | Stage 2 |
| AgentCore Memory | **Foundry `MemoryStoreV2` + `FoundryMemoryProvider`** | Stage 3 |
| AgentCore Gateway | **FastMCP container + `ProjectConnection` + AI Gateway (APIM v2)** | Stage 3 |
| CloudWatch + X-Ray | **Application Insights + OpenTelemetry** | Stage 3 |
| ECR + image build | **ACR + `az acr build`** | Stage 3 |
| Cognito (Gateway auth) | **Entra ID + Managed Identity** | Stage 3 |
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
