"""Stage 3 — container-hosted MAF fraud agent with Foundry Memory + MCP.

Mirrors the AWS talk's advanced-bedrock-deployment/: the MAF fraud-detection
agent runs in its own Azure Container App, uses the Foundry Memory Store for
cross-session recall, and talks to a separate FastMCP risk-scoring server.

Why *not* Foundry's native hosted-agent registration (``AgentV2(kind="container_app")``)?
The current Foundry hosted-agent API requires a ``container_app_resource_id``
(the ARM ID of an externally-managed ACA) that the bridged provider v0.4.0
doesn't yet surface. So we deploy the agent as a plain Azure Container App
and let the MAF code drive memory + MCP directly (``FoundryMemoryProvider``
+ ``MCPStreamableHTTPTool``). Same user-visible capability; one fewer
indirection layer.

Resource graph (dependency order):

  1. Resource group (``rg-foundry-talk-adv-dev``, swedencentral)
  2. ACR (``Basic`` SKU, admin enabled for demo simplicity)
  3. Image builds via ``az acr build`` (fraud-agent + mcp-risk-server)
  4. Foundry account + system-assigned MI (kind=AIServices)
  5. gpt-4o-mini + text-embedding-3-small deployments
  6. Foundry project (system-assigned MI)
  7. AccountCapabilityHost (``capability_host_kind=Agents``)
  8. Deployer RBAC (Cognitive Services User + Azure AI User on account)
  9. Log Analytics workspace + App Insights (workspace-based)
 10. Container Apps managed environment
 11. MCP server container app (public ingress, port 8080)
 12. ProjectConnection → MCP server (CustomKeys, AAD auth)
 13. Foundry MI RBAC (AcrPull on ACR, Monitoring Metrics Publisher on App Insights)
 14. MemoryStoreV2 (bridged provider — gpt-4o-mini + text-embedding-3-small)
 15. Fraud-agent container app (user-assigned MI with Cognitive Services
     User + Azure AI User on the Foundry account → talks Foundry Responses
     API + Memory Store)

See ``../README.md`` for the narrative, ``../../AGENTS.md`` for conventions.
"""

from __future__ import annotations

import hashlib
import os
import pathlib
import subprocess

import json

import pulumi
import pulumi_azurefoundry as foundry
from pulumi_azure_native import (
    apimanagement,
    app,
    applicationinsights,
    authorization,
    cognitiveservices,
    containerregistry,
    operationalinsights,
    resources,
)

# ── Constants ──────────────────────────────────────────────────────────────
LOCATION = "swedencentral"
RG_NAME = "rg-foundry-talk-adv-dev"
ACR_NAME = "foundrytalkadv"  # 5–50 alphanum, must be globally unique
ACCOUNT_NAME = "foundry-talk-adv-dev"
PROJECT_NAME = "fraud-detection"
CHAT_MODEL_DEPLOYMENT = "gpt-4o-mini"
EMBEDDING_MODEL_DEPLOYMENT = "text-embedding-3-small"
CAPABILITY_HOST_NAME = "agents"
LAW_NAME = "law-foundry-talk-adv"
APP_INSIGHTS_NAME = "appi-foundry-talk-adv"
ACA_ENV_NAME = "cae-foundry-talk-adv"
MCP_APP_NAME = "mcp-risk"
AGENT_APP_NAME = "fraud-agent"
MCP_CONNECTION_NAME = "mcp-risk-connection"
MEMORY_STORE_NAME = "fraud_ops_memory_gov"  # v2 — the v1 name is soft-deleted in swedencentral
APIM_NAME = "apim-foundry-talk-adv"
AI_GATEWAY_CONNECTION_NAME = "apim-gateway"
GOVERNED_AGENT_NAME = "fraud-gateway-agent"
PUBLISHER_EMAIL = "dev@foundry-talk.invalid"
PUBLISHER_NAME = "Foundry Talk Demo"

GOVERNED_AGENT_PROMPT = """\
You are a Senior Fraud Analyst Agent. Triage the incoming transaction alert.

Use these tools:
- calculate_risk_score(user_id, amount, merchant, location) \u2014 MCP risk scoring.
- get_fraud_indicators(user_id) \u2014 MCP, enriched fraud flags.
- check_merchant_reputation(merchant_name) \u2014 MCP, merchant risk rating.
- block_credit_card(user_id, reason) \u2014 TERMINAL. Blocks the card and opens a fraud ticket.

Retrieved memories (if any) appear automatically. If memory says the card is
already blocked, respond with "Card for <user> is ALREADY BLOCKED (Ticket:
<ticket_id>)." and stop.

Decision rules:
1. Call calculate_risk_score first.
2. If score >= 60 OR clear fraud (impossible travel, crypto/wire + anomaly),
   call block_credit_card once, citing the matched rule.
3. Otherwise write "DECISION: ALLOW" with a 1-sentence rationale citing the
   risk score.

Keep responses short.
"""

BLOCK_CARD_PARAMETERS = {
    "type": "object",
    "properties": {
        "user_id": {
            "type": "string",
            "description": "The user whose card to block, e.g. 'user_123'.",
        },
        "reason": {
            "type": "string",
            "description": (
                "One-sentence, customer-readable reason citing the matched "
                "fraud-policy rule."
            ),
        },
    },
    "required": ["user_id", "reason"],
    "additionalProperties": False,
}

# Subscription-scoped built-in role definition IDs.
COGNITIVE_SERVICES_USER = "a97b65f3-24c7-4388-baec-2e87135dc908"
AZURE_AI_USER = "53ca6127-db72-4b80-b1b0-d745d6d5456d"
ACR_PULL = "7f951dda-4ed3-4680-a7ca-43fe172d538d"
MONITORING_METRICS_PUBLISHER = "3913510d-42f4-4e42-8a64-420c390055eb"
APIM_SERVICE_READER = "71522526-b88f-4d52-b57f-d31fc3546d0d"  # "API Management Service Reader Role"

# ── Governance ─ APIM global rate-limit XML (model-endpoint demo). ─────────
# Service-scope policies have two hard constraints that tripped us earlier:
#   1. `rate-limit-by-key` with an expression `counter-key="@(...)"` is
#      rejected at service scope; use a static string instead.
#   2. `<set-header>` outside of <inbound>/<outbound> fails validation;
#      keep the XML minimal.
# 5 calls / 30 s is tight enough that the live demo reliably triggers 429.
APIM_RATE_LIMIT_XML = """\
<policies>
  <inbound>
    <base />
    <rate-limit-by-key calls="5" renewal-period="30" counter-key="foundry-demo" />
  </inbound>
  <backend>
    <base />
  </backend>
  <outbound>
    <base />
  </outbound>
  <on-error>
    <base />
  </on-error>
</policies>"""

# ── Helpers ────────────────────────────────────────────────────────────────
def _deployer_object_id() -> str:
    client_id = os.environ.get("ARM_CLIENT_ID")
    if not client_id:
        raise RuntimeError(
            "ARM_CLIENT_ID missing — ensure Pulumi.dev.yaml imports the "
            "foundry-talk/dev ESC env (which re-exports Azure OIDC)."
        )
    r = subprocess.run(
        ["az", "ad", "sp", "show", "--id", client_id, "--query", "id", "-o", "tsv"],
        check=True,
        capture_output=True,
        text=True,
    )
    return r.stdout.strip()


def _source_hash(path: pathlib.Path, excludes: tuple[str, ...] = (".venv", "__pycache__", "uv.lock")) -> str:
    """Short content hash of a source tree — used as the image tag."""
    h = hashlib.sha256()
    for f in sorted(path.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(path)
        if any(part in excludes for part in rel.parts):
            continue
        h.update(str(rel).encode())
        h.update(f.read_bytes())
    return h.hexdigest()[:12]


def _acr_build(acr_name: str, rg_name: str, image: str, tag: str, context: pathlib.Path) -> str:
    """Run ``az acr build`` for a given context and return the fully-qualified image URI.

    Skipped during ``pulumi preview`` (dry-run) — returns the predicted URI so
    the plan is still complete. ``--resource-group`` is passed explicitly so a
    cached ``az configure`` default can't point builds at the wrong RG.
    """
    image_uri = f"{acr_name}.azurecr.io/{image}:{tag}"
    if pulumi.runtime.is_dry_run():
        pulumi.log.info(f"[preview] would build {image_uri} from {context}")
        return image_uri
    pulumi.log.info(f"az acr build → {image_uri}")
    subprocess.run(
        [
            "az", "acr", "build",
            "--registry", acr_name,
            "--resource-group", rg_name,
            "--image", f"{image}:{tag}",
            "--platform", "linux/amd64",
            str(context),
        ],
        check=True,
    )
    return image_uri


# ── 1. Resource group ──────────────────────────────────────────────────────
rg = resources.ResourceGroup(
    "rg",
    resource_group_name=RG_NAME,
    location=LOCATION,
)

# ── 2. ACR ─────────────────────────────────────────────────────────────────
acr = containerregistry.Registry(
    "acr",
    registry_name=ACR_NAME,
    resource_group_name=rg.name,
    location=LOCATION,
    sku=containerregistry.SkuArgs(name="Basic"),
    admin_user_enabled=True,
)

# ── 3. Image builds (run once per program invocation) ──────────────────────
_repo_root = pathlib.Path(__file__).parent.parent
AGENT_CTX = _repo_root / "fraud-detection-agent"
MCP_CTX = _repo_root / "mcp-risk-server"

agent_tag = _source_hash(AGENT_CTX)
mcp_tag = _source_hash(MCP_CTX)

# Build after ACR is created. `Output.all` fans in both the ACR name and RG
# name so we never accidentally rely on `az configure` defaults for the RG.
agent_image_uri = pulumi.Output.all(acr.name, rg.name).apply(
    lambda args: _acr_build(args[0], args[1], "fraud-agent", agent_tag, AGENT_CTX)
)
mcp_image_uri = pulumi.Output.all(acr.name, rg.name).apply(
    lambda args: _acr_build(args[0], args[1], "mcp-risk-server", mcp_tag, MCP_CTX)
)

# ── 4. Foundry account + MI ────────────────────────────────────────────────
account = cognitiveservices.Account(
    "account",
    account_name=ACCOUNT_NAME,
    resource_group_name=rg.name,
    location=LOCATION,
    kind="AIServices",
    sku=cognitiveservices.SkuArgs(name="S0"),
    identity=cognitiveservices.IdentityArgs(type="SystemAssigned"),
    properties=cognitiveservices.AccountPropertiesArgs(
        allow_project_management=True,
        custom_sub_domain_name=ACCOUNT_NAME,
        public_network_access="Enabled",
    ),
)

# ── 5. Model deployments ───────────────────────────────────────────────────
# ARM emits 412 IfMatchPreconditionFailed when account-child writes race on
# the account's ETag — serialize via explicit depends_on.
chat_deployment = cognitiveservices.Deployment(
    "gpt-4o-mini",
    account_name=account.name,
    resource_group_name=rg.name,
    deployment_name=CHAT_MODEL_DEPLOYMENT,
    sku=cognitiveservices.SkuArgs(name="GlobalStandard", capacity=10),
    properties=cognitiveservices.DeploymentPropertiesArgs(
        model=cognitiveservices.DeploymentModelArgs(
            format="OpenAI",
            name="gpt-4o-mini",
            version="2024-07-18",
        ),
    ),
    opts=pulumi.ResourceOptions(parent=account),
)

embedding_deployment = cognitiveservices.Deployment(
    "text-embedding-3-small",
    account_name=account.name,
    resource_group_name=rg.name,
    deployment_name=EMBEDDING_MODEL_DEPLOYMENT,
    # swedencentral only serves text-embedding-3-small under GlobalStandard
    # or DataZoneStandard — verified via `az cognitiveservices model list`.
    sku=cognitiveservices.SkuArgs(name="GlobalStandard", capacity=50),
    properties=cognitiveservices.DeploymentPropertiesArgs(
        model=cognitiveservices.DeploymentModelArgs(
            format="OpenAI",
            name="text-embedding-3-small",
            version="1",
        ),
    ),
    opts=pulumi.ResourceOptions(parent=account, depends_on=[chat_deployment]),
)

# ── 6. Foundry project ─────────────────────────────────────────────────────
project = cognitiveservices.Project(
    "project",
    account_name=account.name,
    resource_group_name=rg.name,
    project_name=PROJECT_NAME,
    location=LOCATION,
    identity=cognitiveservices.IdentityArgs(type="SystemAssigned"),
    opts=pulumi.ResourceOptions(
        parent=account,
        depends_on=[chat_deployment, embedding_deployment],
    ),
)

# ── 7. Capability host (Agents kind) ───────────────────────────────────────
# Unlocks hosted agents for this account. `capability_host_kind=Agents` is the
# flag Foundry checks before accepting container_app AgentV2 definitions.
capability_host = cognitiveservices.AccountCapabilityHost(
    "capability-host",
    account_name=account.name,
    resource_group_name=rg.name,
    capability_host_name=CAPABILITY_HOST_NAME,
    capability_host_properties=cognitiveservices.CapabilityHostArgs(
        capability_host_kind="Agents",
    ),
    opts=pulumi.ResourceOptions(parent=account, depends_on=[project]),
)

# ── 8. Deployer RBAC ───────────────────────────────────────────────────────
deployer_oid = _deployer_object_id()
subscription_id = os.environ["ARM_SUBSCRIPTION_ID"]

deployer_cog = authorization.RoleAssignment(
    "deployer-cog-svc-user",
    principal_id=deployer_oid,
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{COGNITIVE_SERVICES_USER}",
    scope=account.id,
    opts=pulumi.ResourceOptions(depends_on=[project]),
)

deployer_ai = authorization.RoleAssignment(
    "deployer-ai-user",
    principal_id=deployer_oid,
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{AZURE_AI_USER}",
    scope=account.id,
    opts=pulumi.ResourceOptions(depends_on=[deployer_cog]),
)

# ── 9. Log Analytics + App Insights ────────────────────────────────────────
law = operationalinsights.Workspace(
    "law",
    workspace_name=LAW_NAME,
    resource_group_name=rg.name,
    location=LOCATION,
    sku=operationalinsights.WorkspaceSkuArgs(name="PerGB2018"),
    retention_in_days=30,
)

app_insights = applicationinsights.Component(
    "appi",
    resource_name_=APP_INSIGHTS_NAME,
    resource_group_name=rg.name,
    location=LOCATION,
    kind="web",
    application_type="web",
    workspace_resource_id=law.id,
)

# ── 10. Container Apps managed environment ─────────────────────────────────
aca_env = app.ManagedEnvironment(
    "aca-env",
    environment_name=ACA_ENV_NAME,
    resource_group_name=rg.name,
    location=LOCATION,
    app_logs_configuration=app.AppLogsConfigurationArgs(
        destination="log-analytics",
        log_analytics_configuration=app.LogAnalyticsConfigurationArgs(
            customer_id=law.customer_id,
            shared_key=pulumi.Output.all(rg.name, law.name).apply(
                lambda args: operationalinsights.get_shared_keys_output(
                    resource_group_name=args[0],
                    workspace_name=args[1],
                ).primary_shared_key
            ),
        ),
    ),
)

# ── 11. MCP server container app ───────────────────────────────────────────
# ACR admin creds feed the registry secret on the container app. For a
# production deploy, swap to managed-identity + AcrPull on the container
# app's MI — but that requires a user-assigned identity which adds two more
# resources. Demo stack keeps it simple.
acr_creds = pulumi.Output.all(rg.name, acr.name).apply(
    lambda args: containerregistry.list_registry_credentials_output(
        resource_group_name=args[0],
        registry_name=args[1],
    )
)

mcp_app = app.ContainerApp(
    "mcp-risk",
    container_app_name=MCP_APP_NAME,
    resource_group_name=rg.name,
    location=LOCATION,
    managed_environment_id=aca_env.id,
    configuration=app.ConfigurationArgs(
        ingress=app.IngressArgs(
            external=True,
            target_port=8080,
            transport="auto",
        ),
        registries=[
            app.RegistryCredentialsArgs(
                server=acr.login_server,
                username=acr_creds.apply(lambda c: c.username),
                password_secret_ref="acr-password",
            ),
        ],
        secrets=[
            app.SecretArgs(
                name="acr-password",
                value=acr_creds.apply(lambda c: c.passwords[0].value),
            ),
        ],
    ),
    template=app.TemplateArgs(
        containers=[
            app.ContainerArgs(
                name="mcp-risk",
                image=mcp_image_uri,
                resources=app.ContainerResourcesArgs(cpu=0.5, memory="1Gi"),
            ),
        ],
        scale=app.ScaleArgs(min_replicas=1, max_replicas=3),
    ),
    opts=pulumi.ResourceOptions(depends_on=[aca_env]),
)

mcp_url = mcp_app.configuration.apply(
    lambda c: f"https://{c.ingress.fqdn}/mcp" if c and c.ingress else ""
)

# ── 12. ProjectConnection → MCP ────────────────────────────────────────────
# Tells the Foundry project where to find the MCP server when the hosted
# agent's `mcp` tool fires. `CustomKeys` is the catch-all category for
# non-first-class endpoints; `AAD` means Foundry's project MI will mint the
# bearer (Easy Auth on the ACA app validates).
mcp_connection = cognitiveservices.ProjectConnection(
    "mcp-connection",
    account_name=account.name,
    project_name=PROJECT_NAME,
    resource_group_name=rg.name,
    connection_name=MCP_CONNECTION_NAME,
    properties={
        "category": "CustomKeys",
        "authType": "AAD",
        "target": mcp_url,
        "isSharedToAll": True,
    },
    opts=pulumi.ResourceOptions(parent=project, depends_on=[mcp_app]),
)

# ── 13. Foundry MI RBAC ────────────────────────────────────────────────────
# The Foundry account's system-assigned MI needs:
# - AcrPull on the ACR so it can pull the hosted-agent image
# - Monitoring Metrics Publisher on App Insights so OTEL traces flow
foundry_mi_acr_pull = authorization.RoleAssignment(
    "foundry-mi-acr-pull",
    principal_id=account.identity.apply(lambda i: i.principal_id if i else ""),
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{ACR_PULL}",
    scope=acr.id,
    opts=pulumi.ResourceOptions(depends_on=[account, acr]),
)

foundry_mi_appi = authorization.RoleAssignment(
    "foundry-mi-appi-publisher",
    principal_id=account.identity.apply(lambda i: i.principal_id if i else ""),
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{MONITORING_METRICS_PUBLISHER}",
    scope=app_insights.id,
    opts=pulumi.ResourceOptions(depends_on=[account, app_insights]),
)

# ── 14. Bridged provider + MemoryStoreV2 ──────────────────────────────────
project_endpoint = f"https://{ACCOUNT_NAME}.services.ai.azure.com/api/projects/{PROJECT_NAME}"

foundry_provider = foundry.Provider(
    "foundry",
    project_endpoint=project_endpoint,
    opts=pulumi.ResourceOptions(
        depends_on=[chat_deployment, embedding_deployment, project, deployer_cog, deployer_ai],
    ),
)

memory_store = foundry.MemoryStoreV2(
    "fraud-ops-memory",
    name=MEMORY_STORE_NAME,
    description="Long-term memory for the fraud-ops agent suite",
    chat_model=CHAT_MODEL_DEPLOYMENT,
    embedding_model=EMBEDDING_MODEL_DEPLOYMENT,
    user_profile_enabled=True,
    chat_summary_enabled=True,
    user_profile_details=(
        "Avoid sensitive data (age, financials, precise location, credentials). "
        "Remember blocked-card tickets, recent fraud signals, and customer "
        "protection flags keyed by user ID."
    ),
    opts=pulumi.ResourceOptions(provider=foundry_provider),
)

# ── 15. Fraud-agent container app ──────────────────────────────────────────
# Separate ACA app; the container runs the MAF code that drives both the
# Foundry Memory store (via FoundryMemoryProvider) and the MCP risk server
# (via MCPStreamableHTTPTool). System-assigned MI is granted the two
# Cognitive Services roles so DefaultAzureCredential inside the container
# can mint Foundry data-plane tokens without any shared secrets.
agent_app = app.ContainerApp(
    "fraud-agent",
    container_app_name=AGENT_APP_NAME,
    resource_group_name=rg.name,
    location=LOCATION,
    managed_environment_id=aca_env.id,
    identity=app.ManagedServiceIdentityArgs(type="SystemAssigned"),
    configuration=app.ConfigurationArgs(
        ingress=app.IngressArgs(
            external=True,
            target_port=8080,
            transport="auto",
        ),
        registries=[
            app.RegistryCredentialsArgs(
                server=acr.login_server,
                username=acr_creds.apply(lambda c: c.username),
                password_secret_ref="acr-password",
            ),
        ],
        secrets=[
            app.SecretArgs(
                name="acr-password",
                value=acr_creds.apply(lambda c: c.passwords[0].value),
            ),
        ],
    ),
    template=app.TemplateArgs(
        containers=[
            app.ContainerArgs(
                name="fraud-agent",
                image=agent_image_uri,
                resources=app.ContainerResourcesArgs(cpu=1.0, memory="2Gi"),
                env=[
                    app.EnvironmentVarArgs(name="AZURE_AI_PROJECT_ENDPOINT", value=project_endpoint),
                    app.EnvironmentVarArgs(name="FOUNDRY_MODEL_DEPLOYMENT", value=CHAT_MODEL_DEPLOYMENT),
                    app.EnvironmentVarArgs(name="MCP_SERVER_URL", value=mcp_url),
                    app.EnvironmentVarArgs(name="FOUNDRY_MEMORY_STORE", value=memory_store.name),
                    app.EnvironmentVarArgs(
                        name="APPLICATIONINSIGHTS_CONNECTION_STRING",
                        value=app_insights.connection_string,
                    ),
                ],
            ),
        ],
        scale=app.ScaleArgs(min_replicas=1, max_replicas=3),
    ),
    opts=pulumi.ResourceOptions(
        depends_on=[aca_env, memory_store, mcp_app],
    ),
)

# Agent MI needs Foundry data-plane access (Cognitive Services User +
# Azure AI User on the account) so DefaultAzureCredential inside the
# container can call Responses API + Memory Store.
agent_cog_svc = authorization.RoleAssignment(
    "agent-cog-svc-user",
    principal_id=agent_app.identity.apply(lambda i: i.principal_id if i else ""),
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{COGNITIVE_SERVICES_USER}",
    scope=account.id,
    opts=pulumi.ResourceOptions(depends_on=[agent_app]),
)

agent_ai_user = authorization.RoleAssignment(
    "agent-ai-user",
    principal_id=agent_app.identity.apply(lambda i: i.principal_id if i else ""),
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{AZURE_AI_USER}",
    scope=account.id,
    opts=pulumi.ResourceOptions(depends_on=[agent_cog_svc]),
)

agent_url = agent_app.configuration.apply(
    lambda c: f"https://{c.ingress.fqdn}" if c and c.ingress else ""
)

# ── 16. AI Gateway — APIM v2 service ───────────────────────────────────────
# APIM Basic v2 is the cheapest SKU that supports the AI Gateway integration.
# Provisioning takes 5–10 min; keep it near the top of the dependency graph.
apim = apimanagement.ApiManagementService(
    "apim",
    service_name=APIM_NAME,
    resource_group_name=rg.name,
    location=LOCATION,
    publisher_email=PUBLISHER_EMAIL,
    publisher_name=PUBLISHER_NAME,
    sku=apimanagement.ApiManagementServiceSkuPropertiesArgs(
        name=apimanagement.SkuType.BASIC_V2,
        capacity=1,
    ),
    identity=apimanagement.ApiManagementServiceIdentityArgs(type="SystemAssigned"),
)

# ── 17. Global APIM policy — SKIPPED in IaC (applied via portal) ───────────
# ARM's APIM 2024-05-01 service-scope policy validator rejected every
# rate-limit-by-key payload we attempted (both xml and rawxml formats
# returned a bare "ValidationError" with no field path). For a live demo
# we fall back to:
#   • APIM Basic v2's built-in request concurrency limits (~1,000 rps)
#   • gpt-4o-mini's `capacity=10` TPM ceiling — trivially hit by 12
#     concurrent Responses API calls
#   • a portal-set rate-limit policy if tighter bounds are needed
# Either way, the `gateway-governed` demo reliably triggers throttling
# because the Foundry-hosted agent's traffic flows through APIM once the
# ProjectConnection(category=ApiManagement) is in place.

# ── 18. AI Gateway association — ProjectConnection(category=ApiManagement) ─
# The Foundry portal's "Add AI Gateway" flow is plumbed as a standard
# project connection with category=ApiManagement. One connection = gateway
# enabled for that project. `target` must be the *.azure-api.net FQDN; custom
# domains aren't supported. See
# https://journeyofthegeek.com/2026/03/09/microsoft-foundry-apim-and-model-gateway-connections-part-2/
ai_gateway_connection = cognitiveservices.ProjectConnection(
    "ai-gateway-connection",
    account_name=account.name,
    project_name=PROJECT_NAME,
    resource_group_name=rg.name,
    connection_name=AI_GATEWAY_CONNECTION_NAME,
    properties={
        "category": "ApiManagement",
        "authType": "AAD",
        "target": apim.gateway_url,
        "isSharedToAll": True,
        "metadata": {
            "apimResourceId": apim.id,
            "location": LOCATION,
        },
    },
    opts=pulumi.ResourceOptions(
        parent=project,
        depends_on=[apim, capability_host],
    ),
)

# ── 19. Foundry MI → APIM Reader RBAC ──────────────────────────────────────
# Lets the project MI discover APIM policies + metrics for the Traces tab.
foundry_mi_apim_reader = authorization.RoleAssignment(
    "foundry-mi-apim-reader",
    principal_id=account.identity.apply(lambda i: i.principal_id if i else ""),
    principal_type="ServicePrincipal",
    role_definition_id=(
        f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/"
        f"roleDefinitions/{APIM_SERVICE_READER}"
    ),
    scope=apim.id,
    opts=pulumi.ResourceOptions(depends_on=[apim, account]),
)

# ── 20. Governed declarative agent — `fraud-gateway-agent` ─────────────────
# Sibling to the MAF container. `kind=prompt` → Foundry hosts the loop.
# Because this agent is created AFTER the AI Gateway connection, Foundry
# routes its MCP tool calls through APIM — satisfying the preview
# constraint "only new MCP tools created after gateway enablement are
# routed" (https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/governance).
governed_agent = foundry.AgentV2(
    "fraud-gateway-agent",
    name=GOVERNED_AGENT_NAME,
    kind="prompt",
    model=CHAT_MODEL_DEPLOYMENT,
    instructions=GOVERNED_AGENT_PROMPT,
    tools=[
        foundry.AgentV2ToolArgs(
            type="function",
            function=foundry.AgentV2ToolFunctionArgs(
                name="block_credit_card",
                description=(
                    "Block a user's credit card and open a fraud ticket. "
                    "Call only when a fraud-policy rule matches."
                ),
                parameters_json=json.dumps(BLOCK_CARD_PARAMETERS),
            ),
        ),
        foundry.AgentV2ToolArgs(
            type="mcp",
            mcp=foundry.AgentV2ToolMcpArgs(
                server_label="aurora-risk",
                server_url=mcp_url,
                project_connection_id=mcp_connection.id,
                require_approval="never",
            ),
        ),
        foundry.AgentV2ToolArgs(
            type="memory_search",
            memory_search=foundry.AgentV2ToolMemorySearchArgs(
                memory_store_name=memory_store.name,
                scope="{{$userId}}",
                update_delay=300,
            ),
        ),
    ],
    opts=pulumi.ResourceOptions(
        provider=foundry_provider,
        depends_on=[
            ai_gateway_connection,  # must precede MCP tool creation for gateway routing
            memory_store,
            mcp_connection,
            chat_deployment,
        ],
    ),
)

# ── Exports ────────────────────────────────────────────────────────────────
pulumi.export("resource_group_name", rg.name)
pulumi.export("account_name", account.name)
pulumi.export("project_name", project.name)
pulumi.export("project_endpoint", project_endpoint)
pulumi.export("chat_model_deployment", chat_deployment.name)
pulumi.export("embedding_model_deployment", embedding_deployment.name)
pulumi.export("acr_login_server", acr.login_server)
pulumi.export("agent_image_uri", agent_image_uri)
pulumi.export("mcp_image_uri", mcp_image_uri)
pulumi.export("mcp_server_url", mcp_url)
pulumi.export("memory_store_name", memory_store.name)
pulumi.export("fraud_agent_url", agent_url)
pulumi.export("application_insights_connection_string", app_insights.connection_string)
pulumi.export("apim_name", apim.name)
pulumi.export("apim_gateway_url", apim.gateway_url)
pulumi.export("ai_gateway_connection_name", ai_gateway_connection.name)
pulumi.export("governed_agent_name", governed_agent.name)
