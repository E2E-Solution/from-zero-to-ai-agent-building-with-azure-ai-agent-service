<!-- Managed by agent: keep in sync with README.md when stages change. Follows https://agents.md/. -->

# AGENTS.md

> For AI coding agents working in this repo. Humans: read [`README.md`](./README.md) instead.

## What this repo is

A three-stage demo for a Pulumi/Microsoft Foundry talk: **"From Prompt Agent to
Production: AI Agents on Azure AI Foundry"**. Mirrors the structure of the AWS
Bedrock AgentCore talk at
`/Users/dirien/Tools/repos/from-works-on-my-machine-to-production-ready-ai-agents-with-amazon-bedrock-agent-core`.

Single fraud-detection narrative — the same agent grows from a local Python
script to a containerized Foundry-hosted production agent.

## Stages

| Stage | Path | Foundry agent kind | What it ships |
|-------|------|--------------------|---------------|
| 1 | `local-prototype/` | none — orchestration runs locally | MAF `Agent` + `FoundryChatClient`, plain-Python tool functions, `demo_simulation.py` runner. |
| 2 | `basic-foundry-deployment/` | `prompt` (declarative) | Pulumi: Foundry account + `gpt-4o-mini` + vector store of fraud-policy docs + AI Content Safety + `AgentApplication` + `AgentV2` via the bridged `dirien/azurefoundry` TF provider. Tools are JSON-schema function defs; orchestration runs in Foundry. |
| 3 | `advanced-foundry-deployment/` | none — MAF code runs in a container | Pulumi: ACR + image builds + MCP server (FastMCP) + fraud-agent Container App + Foundry `MemoryStoreV2` + `ProjectConnection` + Application Insights + Managed Identity. The agent is MAF code using `FoundryChatClient`, `FoundryMemoryProvider`, and `MCPStreamableHTTPTool`. |

## Conventions

- **Pulumi only** for IaC. `pulumi-azure-native` + the bridged `dirien/azurefoundry` provider. No Bicep, no `azapi`, no Terraform native.
- **Python everywhere.** No TypeScript anywhere in this repo.
- **`swedencentral`** for everything (Foundry, ACR, Container Apps, AI Search). Foundry's Responses API + vector stores don't run in `westeurope` — only in `australiaeast / eastus / eastus2 / francecentral / japaneast / swedencentral / uksouth`. Sweden Central has the widest EU model coverage.
- **uv** for all Python package management. `pyproject.toml` per project, `uv sync` to install.
- **ESC envs imported in `Pulumi.<stack>.yaml`** (per-stack), never in `Pulumi.yaml`. Stage 2 + 3 each define their own `Pulumi.dev.yaml` with `environment: [foundry-talk/dev]`.

## Bridged provider

The TF-bridged `dirien/azurefoundry` provider supplies typed Pulumi resources for the Foundry data plane (agents, files, vector stores). It lives at:

- Source: `https://github.com/dirien/terraform-provider-azurefoundry`
- Local clone (for hacking): `/Users/dirien/Tools/repos/terraform-provider-azurefoundry`
- TF Registry: `registry.terraform.io/dirien/azurefoundry`
- Bridge command: `pulumi package add terraform-provider registry.terraform.io/dirien/azurefoundry 0.4.0` (both Stage 2 and Stage 3 are pinned at 0.4.0; Stage 3 uses the `MemoryStoreV2` + hosted-agent fields that 0.4.0 added)

Provider config (typed):

- `project_endpoint` — required
- Auth: `oidc_token` + `client_id` + `tenant_id` (ESC OIDC, **preferred**); falls back to `client_secret`, `api_key`, `use_azure_cli`, or `DefaultAzureCredential` chain.
- Reads `ARM_OIDC_TOKEN` / `ARM_CLIENT_ID` / `ARM_TENANT_ID` from env (Pulumi ESC compatibility), so no provider block fields needed when running under `pulumi env run ediri/pulumi-idp/auth`.

## Commands

ESC env imports are in each stack's `Pulumi.dev.yaml`, so the env auto-loads — no `pulumi env run` prefix needed for `infra/`. Stage 1's runner is pure Python (no Pulumi project) so it does need the prefix to inject env vars.

| Task | Command |
|------|---------|
| Install stage deps | `cd <stage>/infra && uv sync` |
| Preview a stage | `cd <stage>/infra && pulumi preview` |
| Deploy a stage | `cd <stage>/infra && pulumi up --yes` |
| Destroy a stage | `cd <stage>/infra && pulumi destroy --yes` |
| Run Stage 1 demo | `cd local-prototype && ./run.sh` |
| Refresh stack state | `pulumi up -r --yes` (use `-r` after external `az` deletes) |

## Gotchas

1. **ESC OIDC token expires every hour.** If `az` CLI commands start failing with `AADSTS700024`, re-issue via `pulumi env run ediri/pulumi-idp/auth -- bash -c 'az login --service-principal --username "$ARM_CLIENT_ID" --federated-token "$ARM_OIDC_TOKEN" --tenant "$ARM_TENANT_ID"'`. `pulumi-azure-native` and the bridged provider's OIDC path pick up the env vars natively and refresh on each run — only the `az` CLI caches.
2. **Custom subdomain reservation.** Deleting a Foundry cognitive account leaves a soft-delete with a 48-hour subdomain reservation. Purge it before recreating: `az cognitiveservices account purge --name <name> --location <region> --resource-group <rg>`.
3. **RBAC propagation.** Managed-identity role assignments take 10–30 min to flow through Foundry's access-check cache. Symptom: 401 from the Responses API immediately after `pulumi up`. Wait and retry — don't add more role assignments.
4. **MAF doesn't load `.env` files automatically.** Either set env vars in the shell (recommended — Pulumi ESC handles this) or call `dotenv.load_dotenv()` at the start of your script.
5. **`pulumi package add terraform-provider <name>` defaults to `registry.opentofu.org`.** Always prefix with `registry.terraform.io/` for the bridged azurefoundry provider.
6. **Stage 1 has no cloud dependency.** Stage 1 runs entirely on Foundry Local — no Azure account, no Stage 2 prerequisite. Stage 2 and Stage 3 are independently deployable (each has its own resource group + Foundry account).
7. **Pyright unresolved-import warnings** for `agent_framework`, `pulumi_azurefoundry`, `pulumi_azure_native` are expected false positives — the venvs live under each stage's `.venv` and editor-side Pyright doesn't index them. Ignore.
8. **`project.name` is the ARM path, not the bare project name.** `cognitiveservices.Project.name` returns `<account>/<project>` (e.g. `foundry-talk-dev/fraud-detection`). When constructing the Foundry data-plane `project_endpoint` for the bridged provider, use the literal `PROJECT_NAME` constant, not `project.name.apply(...)`. Symptom: every FileV2/VectorStoreV2/AgentV2 upload returns 404 "project does not exist".
9. **`westeurope` does not support the Responses API** and therefore no Foundry vector stores, no `prompt` agent kind. Supported regions (as of 2026-04): `australiaeast / eastus / eastus2 / francecentral / japaneast / swedencentral / uksouth`. Symptom: HTTP 400 "Vector stores are not supported in this region." See <https://learn.microsoft.com/en-us/azure/ai-foundry/openai/how-to/responses#region-availability>.

## Prerequisites for running

- Membership in the `ediri` Pulumi org (the `pulumi-idp/auth` ESC env lives there).
- Python 3.11+ with [`uv`](https://docs.astral.sh/uv/) on PATH.
- `pulumi` CLI ≥ 3.231.
- `az` CLI 2.84+ on PATH (Stage 3 only — used by `az acr build`).

## Do NOT

- **Never** commit secrets. Pulumi ESC or `pulumi config set --secret` only.
- **Never** introduce a third Pulumi provider. Azure-native + dirien/azurefoundry is the entire dependency set.
- **Never** add a fourth stage without updating both `README.md` and the table above.
- **Never** put `environment:` imports in `Pulumi.yaml` — always in the per-stack `Pulumi.<stack>.yaml`.
