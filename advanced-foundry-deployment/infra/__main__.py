"""Stage 3 — three hosted MAF agents sharing a custom MCP risk server, plus a governed declarative agent.

Demonstrates the Foundry "hosted agents" preview: agent containers run on
managed per-session sandboxes provisioned by Foundry (no ACA, no MI wiring,
no Easy Auth). The demo ships three specialised MCP-backed hosted agents
that each attach the shared FastMCP risk server as their toolkit, plus the
governed ``prompt`` agent from earlier stages:

  1. ``triage-agent`` — Responses entry point. Runs the full fraud workflow
     (score → optionally block) against the shared MCP server.
  2. ``investigator-agent`` — Responses endpoint. Calls the MCP risk server
     for scoring / indicators / merchant reputation.
  3. ``action-agent`` — Responses endpoint. Calls ``block_credit_card`` on
     the MCP server to execute the terminal side-effect.
  4. ``fraud-gateway-agent`` — unchanged declarative ``prompt`` agent that
     routes model traffic through APIM (the governance story).

Why hosted agents — and not the prior single-container ACA?

* The Foundry-managed runtime creates a dedicated Entra identity per agent,
  so the three-agent pattern costs no extra RBAC plumbing.
* Platform scaling, observability, and lifecycle replace ~80 lines of ACA
  wiring and two manual role assignments.
* All three agents share one MCP toolkit via ``ProjectConnection`` lookup —
  a pattern that's robust against the preview's session-handshake quirks
  (local Python-function tools trip ``session_not_ready`` today).

Resource graph (dependency order):

  1. Resource group (``rg-foundry-talk-adv-dev``, northcentralus)
  2. ACR (``Basic`` SKU, admin enabled for demo simplicity)
  3. Image builds via ``pulumi_docker_build`` — one per hosted agent + MCP server
  4. Foundry account + system-assigned MI (kind=AIServices)
  5. gpt-4o-mini + text-embedding-3-small deployments
  6. Foundry project (system-assigned MI)
  7. AccountCapabilityHost (``capability_host_kind=Agents``) — unlocks hosted agents
  8. Deployer RBAC (Cognitive Services User + Azure AI User + Azure AI Project Manager)
  9. Log Analytics workspace + App Insights (workspace-based)
 10. Container Apps managed environment (MCP only — agents are Foundry-hosted)
 11. MCP risk-server container app (public ingress, port 8080)
 12. ProjectConnection → MCP (CustomKeys, AAD auth)
 13. Foundry MI RBAC (AcrPull on ACR, Monitoring Metrics Publisher on App Insights)
 14. MemoryStoreV2 (bridged provider — gpt-4o-mini + text-embedding-3-small)
 15. Three ``foundry.AgentV2(kind="hosted")`` resources — triage/investigator/action
 16. Runtime RBAC (Azure AI User) for the auto-created agent identities
 17. APIM v2 service
 18. AI Gateway ProjectConnection (category=ApiManagement)
 19. Foundry MI → APIM Reader
 19b. Foundry IQ — Storage + Search + Knowledge Source/Base + RemoteTool connection (v0.8.x)
 20. ToolboxV2 (``fraud-ops``) — shared MCP bundle (v0.7.0)
 21. Governed declarative agent (``fraud-gateway-agent``, kind=prompt) — attaches the toolbox + KB

See ``../README.md`` for the narrative, ``../../AGENTS.md`` for conventions.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import subprocess

import pulumi
import pulumi_azurefoundry as foundry
import pulumi_docker_build as docker_build
from pulumi_azure_native import (
    apimanagement,
    app,
    applicationinsights,
    authorization,
    cognitiveservices,
    containerregistry,
    operationalinsights,
    resources,
    search,
    storage,
)

# ── Constants ──────────────────────────────────────────────────────────────
LOCATION = "swedencentral"  # Foundry Agents control plane is region-gated; northcentralus isn't on the supported list (UI says "Unsupported region")
RG_NAME = "rg-foundry-talk-adv-dev-2"  # bumped to dodge stuck RG/account in northcentralus
ACR_NAME = "foundrytalkadvswe2"  # 5–50 alphanum, globally unique; region-suffixed
ACCOUNT_NAME = "foundry-talk-adv-dev-2"
PROJECT_NAME = "fraud-detection"
CHAT_MODEL_DEPLOYMENT = "gpt-4o-mini"
EMBEDDING_MODEL_DEPLOYMENT = "text-embedding-3-small"
CAPABILITY_HOST_NAME = "agents"
LAW_NAME = "law-foundry-talk-adv"
APP_INSIGHTS_NAME = "appi-foundry-talk-adv"
ACA_ENV_NAME = "cae-foundry-talk-adv"
MCP_APP_NAME = "mcp-risk"
MCP_CONNECTION_NAME = "mcp-risk-connection"
MEMORY_STORE_NAME = "fraud_ops_memory"  # immutable — destroy+redeploy to rename
APIM_NAME = "apim-foundry-hosted-adv-2"
AI_GATEWAY_CONNECTION_NAME = "apim-gateway"
GOVERNED_AGENT_NAME = "fraud-gateway-agent"
TOOLBOX_NAME = "fraud-ops"
SEARCH_NAME = "srch-foundrytalkadv2"  # 2-60 chars, lowercase + dashes, globally unique
STORAGE_NAME = "stfoundrytalkadv2"  # 3-24 chars, lowercase alphanumeric, globally unique
POLICY_CONTAINER = "fraud-policies"
KNOWLEDGE_SOURCE_NAME = "fraud-policies-ks"
KNOWLEDGE_BASE_NAME = "fraud-policy-kb"
KB_CONNECTION_NAME = "fraud-kb-mcp-conn"
PUBLISHER_EMAIL = "dev@foundry-talk.invalid"
PUBLISHER_NAME = "Foundry Talk Demo"

# Hosted agent names
TRIAGE_AGENT_NAME = "fraud-triage"
INVESTIGATOR_AGENT_NAME = "investigator-agent"  # already active — keep
ACTION_AGENT_NAME = "fraud-action"

TRIAGE_PROMPT = """\
You are the Triage Agent — entry point of a fraud-detection team. Run the
full workflow yourself against the shared MCP risk server.

STRICT INPUT: only transaction alerts with User ID, Amount, Merchant,
Location, Time. For anything else, reply exactly:
"I can only help with fraud detection. Please provide a transaction
alert with User ID, Amount, Merchant, Location, and Time."

TOOLS (all MCP, from the aurora-risk server):
- calculate_risk_score(user_id, amount, merchant, location) — composite 0-100 score.
- get_fraud_indicators(user_id) — enriched flags.
- check_merchant_reputation(merchant_name) — rating + chargeback rate.
- block_credit_card(user_id, reason) — TERMINAL. Blocks the card and opens a ticket.

MEMORY SHORT-CIRCUIT — DO THIS FIRST, BEFORE ANY TOOL CALL:
Scan the attached memories for the literal substring
'TICKET-<the alert's User ID>-BLOCKED' (e.g. 'TICKET-user_123-BLOCKED'
when the alert is for user_123). If you find it, reply EXACTLY:
"Card for <User ID> is ALREADY BLOCKED (Ticket: TICKET-<User ID>-BLOCKED). No further action."
Then stop — do NOT call any tool.

Only if no such memory line matches, run the DECISION FLOW below.

DECISION FLOW:
1. Call calculate_risk_score. Enrich with get_fraud_indicators or
   check_merchant_reputation if the score is 30-59 or you need more signal.
2. If score >= 60 or clear fraud (impossible travel, crypto/wire + anomaly),
   call block_credit_card once with a 1-sentence reason citing the matched rule.
3. Otherwise respond "DECISION: ALLOW" with a 2-sentence rationale.

Keep responses short.
"""

INVESTIGATOR_PROMPT = """\
You are the Investigator Agent. You receive transaction alerts via the
Responses API and return structured fraud assessments.

TOOLS (all MCP, from the aurora-risk server):
- calculate_risk_score(user_id, amount, merchant, location) — composite 0-100 score.
- get_fraud_indicators(user_id) — enriched flags.
- check_merchant_reputation(merchant_name) — rating + chargeback rate.

PROCESS:
1. Call calculate_risk_score first. Always.
2. If the score is 30-59 or you need more confidence, enrich with
   get_fraud_indicators and/or check_merchant_reputation.
3. Respond with a single short paragraph: score, recommendation
   (APPROVE/REVIEW/BLOCK), and the 2-3 most important factors.
"""

ACTION_PROMPT = """\
You are the Action Agent. You receive directives via the Responses API and
execute terminal side-effects against the shared MCP risk server.

TOOL:
- block_credit_card(user_id, reason) — blocks the card and opens a fraud
  ticket. This is destructive. Call exactly once per request.

PROCESS:
1. Call block_credit_card with the provided user_id and reason.
2. Respond with the ticket ID and a 1-sentence confirmation.
"""

GOVERNED_AGENT_PROMPT = """\
You are a Senior Fraud Analyst Agent. Triage the incoming transaction alert.

Use these tools:
- calculate_risk_score(user_id, amount, merchant, location) \u2014 MCP risk scoring.
- get_fraud_indicators(user_id) \u2014 MCP, enriched fraud flags.
- check_merchant_reputation(merchant_name) \u2014 MCP, merchant risk rating.
- block_credit_card(user_id, reason) \u2014 TERMINAL. Blocks the card and opens a fraud ticket.
- knowledge_base_retrieve \u2014 Foundry IQ knowledge base (fraud-policy-kb)
  containing the institution's fraud-policy rules, merchant-tier definitions,
  and escalation procedures. Use it whenever you need to cite a written rule
  or threshold. Cite source filenames in the form `[source: <filename>]`.

Retrieved memories (if any) appear automatically. If memory says the card is
already blocked, respond with "Card for <user> is ALREADY BLOCKED (Ticket:
<ticket_id>)." and stop.

Decision rules:
1. Call calculate_risk_score first.
2. If a policy lookup is needed (merchant tier, threshold, customer protection),
   call knowledge_base_retrieve and cite the source.
3. If score >= 60 OR clear fraud (impossible travel, crypto/wire + anomaly),
   call block_credit_card once, citing the matched rule.
4. Otherwise write "DECISION: ALLOW" with a 1-sentence rationale citing the
   risk score and any policy excerpt that applies.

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
AZURE_AI_PROJECT_MANAGER = "eadc314b-1a2d-4efa-be10-5d325db5065e"
ACR_PULL = "7f951dda-4ed3-4680-a7ca-43fe172d538d"
MONITORING_METRICS_PUBLISHER = "3913510d-42f4-4e42-8a64-420c390055eb"
APIM_SERVICE_READER = "71522526-b88f-4d52-b57f-d31fc3546d0d"
SEARCH_INDEX_DATA_READER = "1407120a-92aa-4202-b7e9-c0e197c71c8f"
SEARCH_INDEX_DATA_CONTRIBUTOR = "8ebe5a00-799e-43f5-93ac-243d3dce84a7"
SEARCH_SERVICE_CONTRIBUTOR = "7ca78c08-252a-4471-8644-bb5ff32d4ba0"
STORAGE_BLOB_DATA_READER = "2a2b9908-6ea1-4ae2-8e65-a410df84e7d1"
STORAGE_BLOB_DATA_CONTRIBUTOR = "ba92f5b4-2d11-453d-a403-e96b0029c9fe"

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


_HASH_EXCLUDES = (".venv", "__pycache__", "uv.lock")


def _source_hash(*paths: pathlib.Path) -> str:
    """Short content hash of one or more source trees — used as the image tag."""
    h = hashlib.sha256()
    for path in paths:
        for f in sorted(path.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(path)
            if any(part in _HASH_EXCLUDES for part in rel.parts):
                continue
            h.update(str(path.name).encode())
            h.update(str(rel).encode())
            h.update(f.read_bytes())
    return h.hexdigest()[:12]


def _build_image(
    name: str,
    context: pathlib.Path,
    tag: str,
    registry: containerregistry.Registry,
    rg_name: pulumi.Output[str],
    dockerfile: pathlib.Path | None = None,
    build_args: dict[str, str] | None = None,
) -> pulumi.Output[str]:
    """Build and push a Docker image as a first-class ``pulumi_docker_build.Image`` resource.

    The build happens via local Docker (so Docker Desktop must be running)
    and pushes to ACR using its admin credentials (``admin_user_enabled=True``).
    ``platforms=[Linux/Amd64]`` forces cross-compilation on arm64 Macs.
    """
    creds = pulumi.Output.all(rg_name, registry.name).apply(
        lambda args: containerregistry.list_registry_credentials_output(
            resource_group_name=args[0],
            registry_name=args[1],
        )
    )
    tagged = pulumi.Output.concat(registry.login_server, f"/{name}:{tag}")
    image = docker_build.Image(
        name,
        tags=[tagged],
        context=docker_build.BuildContextArgs(location=str(context)),
        dockerfile=(
            docker_build.DockerfileArgs(location=str(dockerfile))
            if dockerfile is not None
            else None
        ),
        build_args=build_args,
        platforms=[docker_build.Platform.LINUX_AMD64],
        push=True,
        registries=[
            docker_build.RegistryArgs(
                address=registry.login_server,
                username=creds.apply(lambda c: c.username),
                password=creds.apply(lambda c: c.passwords[0].value),
            ),
        ],
        opts=pulumi.ResourceOptions(depends_on=[registry]),
    )
    # Use the plain ``<registry>/<repo>:<tag>`` form; ``image.ref`` appends
    # ``@sha256:<digest>`` which Foundry's agent-create API rejects.
    return pulumi.Output.all(tagged, image.ref).apply(lambda args: args[0])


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
# All three agents build from a single Dockerfile at the ``fraud-detection-
# agents/`` root with an ``AGENT_NAME`` build-arg selecting which subdir
# ships, so the shared ``_shared/bootstrap.py`` module is layered into every
# image. Each image still gets its own content-addressed tag by hashing both
# the per-agent directory and the shared directory together.
_repo_root = pathlib.Path(__file__).parent.parent
AGENTS_ROOT = _repo_root / "fraud-detection-agents"
SHARED_CTX = AGENTS_ROOT / "_shared"
TRIAGE_CTX = AGENTS_ROOT / "triage-agent"
INVESTIGATOR_CTX = AGENTS_ROOT / "investigator-agent"
ACTION_CTX = AGENTS_ROOT / "action-agent"
MCP_CTX = _repo_root / "mcp-risk-server"
AGENT_DOCKERFILE = AGENTS_ROOT / "Dockerfile"

triage_tag = _source_hash(TRIAGE_CTX, SHARED_CTX)
investigator_tag = _source_hash(INVESTIGATOR_CTX, SHARED_CTX)
action_tag = _source_hash(ACTION_CTX, SHARED_CTX)
mcp_tag = _source_hash(MCP_CTX)

triage_image_uri = _build_image(
    "triage-agent",
    AGENTS_ROOT,
    triage_tag,
    acr,
    rg.name,
    dockerfile=AGENT_DOCKERFILE,
    build_args={"AGENT_NAME": "triage-agent"},
)
investigator_image_uri = _build_image(
    "investigator-agent",
    AGENTS_ROOT,
    investigator_tag,
    acr,
    rg.name,
    dockerfile=AGENT_DOCKERFILE,
    build_args={"AGENT_NAME": "investigator-agent"},
)
action_image_uri = _build_image(
    "action-agent",
    AGENTS_ROOT,
    action_tag,
    acr,
    rg.name,
    dockerfile=AGENT_DOCKERFILE,
    build_args={"AGENT_NAME": "action-agent"},
)
mcp_image_uri = _build_image("mcp-risk-server", MCP_CTX, mcp_tag, acr, rg.name)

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
# Unlocks hosted agents for this account. Required before any AgentV2 with
# ``kind="hosted"`` can be created.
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
# Hosted agents require ``Azure AI Project Manager`` so the deployer can
# assign the platform-created agent identity its runtime ``Azure AI User``
# role. Cognitive Services User + Azure AI User stay for the vector-store
# + memory-store + agent-create calls that the bridged provider makes
# under our own identity.
deployer_oid = _deployer_object_id()
subscription_id = os.environ["ARM_SUBSCRIPTION_ID"]

deployer_cog = authorization.RoleAssignment(
    "deployer-cog-svc-user",
    principal_id=deployer_oid,
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{COGNITIVE_SERVICES_USER}",
    scope=account.id,
)

deployer_ai = authorization.RoleAssignment(
    "deployer-ai-user",
    principal_id=deployer_oid,
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{AZURE_AI_USER}",
    scope=account.id,
    opts=pulumi.ResourceOptions(depends_on=[deployer_cog]),
)

deployer_pm = authorization.RoleAssignment(
    "deployer-ai-project-manager",
    principal_id=deployer_oid,
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{AZURE_AI_PROJECT_MANAGER}",
    scope=account.id,
    opts=pulumi.ResourceOptions(depends_on=[deployer_ai]),
)

# Human-user RBAC — grant Azure AI User on the Foundry account to a specific
# AAD user so portal-only features (Evaluations, Guardrails, agent playground
# tracing) don't 403. Stack config:
#   pulumi config set portalUserObjectId <oid>
# Set the Entra object ID (oid) of the Foundry portal user; leave unset on
# stacks where no human is browsing. Multiple users → list comma-separated.
_portal_user_ids = [
    s.strip()
    for s in (pulumi.Config().get("portalUserObjectIds") or "").split(",")
    if s.strip()
]
for _idx, _oid in enumerate(_portal_user_ids):
    authorization.RoleAssignment(
        f"portal-user-ai-user-{_idx}",
        principal_id=_oid,
        principal_type="User",
        role_definition_id=(
            f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/"
            f"roleDefinitions/{AZURE_AI_USER}"
        ),
        scope=account.id,
        opts=pulumi.ResourceOptions(depends_on=[deployer_pm]),
    )
    # Azure AI Project Manager covers create/run/delete on project-scoped
    # objects (red-team evaluations, evaluator runs, agent versions). The
    # portal's "missing permission" message always names Azure AI User but
    # several build-side features actually gate on Project Manager.
    authorization.RoleAssignment(
        f"portal-user-ai-project-manager-{_idx}",
        principal_id=_oid,
        principal_type="User",
        role_definition_id=(
            f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/"
            f"roleDefinitions/{AZURE_AI_PROJECT_MANAGER}"
        ),
        scope=account.id,
        opts=pulumi.ResourceOptions(depends_on=[deployer_pm]),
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

# ── 10. Container Apps managed environment (MCP only) ──────────────────────
# Agents themselves are hosted by Foundry; ACA is only used for the custom
# MCP risk server.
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
# The Investigator agent resolves this connection by ID to build its MCP
# client. CustomKeys + AAD means the Investigator's agent identity mints
# the bearer token; Easy Auth on the MCP ACA validates.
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
# - AcrPull on the ACR (hosted-agent image pulls — docs call for Container
#   Registry Repository Reader; AcrPull is a superset)
# - Monitoring Metrics Publisher on App Insights so OTEL traces flow
foundry_mi_acr_pull = authorization.RoleAssignment(
    "foundry-mi-acr-pull",
    principal_id=account.identity.apply(lambda i: i.principal_id if i else ""),
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{ACR_PULL}",
    scope=acr.id,
    opts=pulumi.ResourceOptions(depends_on=[account, acr]),
)

# The PROJECT MI (not account) is what Foundry uses to pull hosted-agent
# images. Per deploy-hosted-agent docs: "Container Registry Repository
# Reader for the project managed identity". AcrPull is a superset.
project_mi_acr_pull = authorization.RoleAssignment(
    "project-mi-acr-pull",
    principal_id=project.identity.apply(lambda i: i.principal_id if i else ""),
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{ACR_PULL}",
    scope=acr.id,
    opts=pulumi.ResourceOptions(depends_on=[project, acr]),
)

# Foundry needs a **ContainerRegistry ProjectConnection** in addition to
# RBAC — it uses this connection (not just the RBAC grant) to resolve the
# ACR at hosted-agent image-pull time. Confirmed from the azd-ai-starter-
# basic Bicep template (infra/core/ai/ai-project.bicep). Without it, every
# hosted agent fails with ``ImageError: Failed to pull container image``.
acr_connection = cognitiveservices.ProjectConnection(
    "acr-connection",
    account_name=account.name,
    project_name=PROJECT_NAME,
    resource_group_name=rg.name,
    connection_name="acr-foundrytalkadvncus",
    properties={
        "category": "ContainerRegistry",
        "authType": "ManagedIdentity",
        "target": acr.login_server,
        "isSharedToAll": True,
        "metadata": {
            "ResourceId": acr.id,
        },
        "credentials": {
            "clientId": project.identity.apply(lambda i: i.principal_id if i else ""),
            "resourceId": acr.id,
        },
    },
    opts=pulumi.ResourceOptions(
        parent=project,
        depends_on=[project, acr, project_mi_acr_pull],
    ),
)

foundry_mi_appi = authorization.RoleAssignment(
    "foundry-mi-appi-publisher",
    principal_id=account.identity.apply(lambda i: i.principal_id if i else ""),
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{MONITORING_METRICS_PUBLISHER}",
    scope=app_insights.id,
    opts=pulumi.ResourceOptions(depends_on=[account, app_insights]),
)

# Azure AI User on the project's managed identity, scoped to the parent
# account, is the documented role required for the memory store to call
# the chat + embedding model deployments. See:
# https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/memory-usage
# > "On the resource that contains your project ... Assign Azure AI
# > User to the managed identity of your project."
# Without this, search_memories fails with HTTP 401 "Authentication to
# the Azure OpenAI resource failed".
project_mi_self_ai_user = authorization.RoleAssignment(
    "project-mi-self-ai-user",
    principal_id=project.identity.apply(lambda i: i.principal_id if i else ""),
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{AZURE_AI_USER}",
    scope=account.id,
    opts=pulumi.ResourceOptions(depends_on=[project]),
)

# ProjectConnection(category=AppInsights) — required for Foundry to
# auto-inject ``APPLICATIONINSIGHTS_CONNECTION_STRING`` into hosted-agent
# containers. The role assignment above grants write access; this
# connection is what tells Foundry *which* App Insights to use. Body
# shape gotchas (verified live against the cognitiveservices ARM endpoint):
#   * category must be exactly ``AppInsights`` — ``ApplicationInsights`` /
#     ``AzureAppInsights`` / ``AzureMonitor`` all return HTTP 400
#     "unable to deserialize request body".
#   * authType must be ``ApiKey`` — ``AAD`` returns HTTP 400
#     "AuthType for AppInsights Connection can only be ApiKey".
#   * target is the App Insights resource ID; the connection string
#     itself goes into ``credentials.key``.
appi_connection = cognitiveservices.ProjectConnection(
    "appi-connection",
    account_name=account.name,
    project_name=PROJECT_NAME,
    resource_group_name=rg.name,
    connection_name="appi-foundry-talk-adv",
    properties={
        "category": "AppInsights",
        "authType": "ApiKey",
        "target": app_insights.id,
        "isSharedToAll": True,
        "credentials": {"key": app_insights.connection_string},
        "metadata": {"ApiType": "Azure", "ResourceId": app_insights.id},
    },
    opts=pulumi.ResourceOptions(parent=project, depends_on=[app_insights, foundry_mi_appi]),
)

# ── 14. Bridged provider + MemoryStoreV2 ──────────────────────────────────
project_endpoint = f"https://{ACCOUNT_NAME}.services.ai.azure.com/api/projects/{PROJECT_NAME}"

foundry_provider = foundry.Provider(
    "foundry",
    project_endpoint=project_endpoint,
    opts=pulumi.ResourceOptions(
        depends_on=[
            chat_deployment,
            embedding_deployment,
            project,
            deployer_cog,
            deployer_ai,
            deployer_pm,
        ],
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
        "Always retain any ticket identifiers in the form 'TICKET-<user_id>-BLOCKED' "
        "verbatim — they are downstream short-circuit signals. Remember blocked-card "
        "tickets, recent fraud signals, and customer protection flags keyed by user ID."
    ),
    opts=pulumi.ResourceOptions(
        provider=foundry_provider,
        depends_on=[project_mi_self_ai_user],
    ),
)

# ── 15. Three hosted agents ────────────────────────────────────────────────
# Common env vars platform-injected by Foundry:
#   FOUNDRY_PROJECT_ENDPOINT, FOUNDRY_PROJECT_ARM_ID, FOUNDRY_AGENT_NAME,
#   FOUNDRY_AGENT_VERSION, FOUNDRY_AGENT_SESSION_ID,
#   APPLICATIONINSIGHTS_CONNECTION_STRING.
# We supply MODEL_DEPLOYMENT_NAME, FOUNDRY_MEMORY_STORE, and any
# sibling-endpoint URLs.

# Responses endpoints Foundry exposes for each hosted agent.
investigator_responses_url = f"{project_endpoint}/agents/{INVESTIGATOR_AGENT_NAME}/endpoint/protocols/openai/v1/responses"
action_responses_url = f"{project_endpoint}/agents/{ACTION_AGENT_NAME}/endpoint/protocols/openai/v1/responses"
triage_responses_url = f"{project_endpoint}/agents/{TRIAGE_AGENT_NAME}/endpoint/protocols/openai/v1/responses"

# Investigator — Responses + MCP. Stateless scorer.
investigator_agent = foundry.AgentV2(
    "investigator-agent",
    name=INVESTIGATOR_AGENT_NAME,
    kind="hosted",
    model=CHAT_MODEL_DEPLOYMENT,
    instructions=INVESTIGATOR_PROMPT,
    image=investigator_image_uri,
    cpu="1",
    memory="2Gi",
    container_protocol_versions=[
        foundry.AgentV2ContainerProtocolVersionArgs(protocol="responses", version="1.0.0"),
    ],
    environment_variables={
        "MODEL_DEPLOYMENT_NAME": CHAT_MODEL_DEPLOYMENT,
        "MCP_SERVER_URL": mcp_url,
    },
    warmup=True,
    warmup_timeout="5m",
    opts=pulumi.ResourceOptions(
        provider=foundry_provider,
        depends_on=[
            capability_host,
            chat_deployment,
            mcp_connection,
            acr_connection,
            appi_connection,
            project_mi_acr_pull,
        ],
    ),
)

# Action — Responses + MCP. Stateless card-block executor.
action_agent = foundry.AgentV2(
    "action-agent",
    name=ACTION_AGENT_NAME,
    kind="hosted",
    model=CHAT_MODEL_DEPLOYMENT,
    instructions=ACTION_PROMPT,
    image=action_image_uri,
    cpu="0.5",
    memory="1Gi",
    container_protocol_versions=[
        foundry.AgentV2ContainerProtocolVersionArgs(protocol="responses", version="1.0.0"),
    ],
    environment_variables={
        "MODEL_DEPLOYMENT_NAME": CHAT_MODEL_DEPLOYMENT,
        "MCP_SERVER_URL": mcp_url,
        "FOUNDRY_MEMORY_STORE": MEMORY_STORE_NAME,
    },
    warmup=True,
    warmup_timeout="5m",
    opts=pulumi.ResourceOptions(
        provider=foundry_provider,
        depends_on=[
            capability_host,
            chat_deployment,
            mcp_connection,
            acr_connection,
            appi_connection,
            project_mi_acr_pull,
        ],
    ),
)

# Triage — Responses + MCP (full workflow). Reads memory.
triage_agent = foundry.AgentV2(
    "triage-agent",
    name=TRIAGE_AGENT_NAME,
    kind="hosted",
    model=CHAT_MODEL_DEPLOYMENT,
    instructions=TRIAGE_PROMPT,
    image=triage_image_uri,
    cpu="1",
    memory="2Gi",
    container_protocol_versions=[
        foundry.AgentV2ContainerProtocolVersionArgs(protocol="responses", version="1.0.0"),
    ],
    environment_variables={
        "MODEL_DEPLOYMENT_NAME": CHAT_MODEL_DEPLOYMENT,
        "MCP_SERVER_URL": mcp_url,
        "FOUNDRY_MEMORY_STORE": MEMORY_STORE_NAME,
    },
    warmup=True,
    warmup_timeout="5m",
    opts=pulumi.ResourceOptions(
        provider=foundry_provider,
        depends_on=[
            capability_host,
            chat_deployment,
            memory_store,
            mcp_connection,
            acr_connection,
            appi_connection,
            project_mi_acr_pull,
        ],
    ),
)

# ── 16a. Runtime RBAC for the auto-created agent identities ───────────────
# Each hosted AgentV2 gets a Foundry-minted Entra identity at create time.
# Foundry's API returns the AppID in ``instance_identity.principal_id``
# (docs call it principal_id but it's the client/appId). ARM
# ``RoleAssignment`` accepts an AppID as ``principalId`` as long as we set
# ``principalType=ServicePrincipal`` — ARM then resolves the SP object ID
# server-side, which works even when the deployer SP lacks Graph
# ``ServicePrincipal.Read.All`` for client-side lookup via ``azuread``.
# ``azd`` does this whole handshake silently.
for _agent_name, _agent in (
    ("triage", triage_agent),
    ("investigator", investigator_agent),
    ("action", action_agent),
):
    authorization.RoleAssignment(
        f"{_agent_name}-agent-ai-user",
        principal_id=_agent.instance_identity.apply(
            lambda ii: ii["principal_id"] if ii else ""
        ),
        principal_type="ServicePrincipal",
        role_definition_id=(
            f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/"
            f"roleDefinitions/{AZURE_AI_USER}"
        ),
        scope=account.id,
    )

# ── 17. AI Gateway — APIM v2 service ───────────────────────────────────────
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

# ── 18. AI Gateway association — ProjectConnection(category=ApiManagement) ─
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

# ── 19a. APIM UI surface — fraud-detection API for the demo UI ─────────────
# The Foundry "AI Gateway" association above governs *model* traffic at the
# project level. A UI client needs an HTTP entry point too, so we expose a
# thin APIM API that proxies requests to the Foundry agent runtime
# (Responses API). APIM authenticates the caller via subscription key,
# mints a managed-identity token for ``https://ai.azure.com/``, and forwards
# the call to the per-agent endpoint.
#
# UI flow:
#     POST {apim_gateway_url}/foundry/agents/{agent}/responses
#       Header: Ocp-Apim-Subscription-Key: <ui_subscription_key>
#       Body  : { "input": "...", "model": "<agent>" }
#
# APIM rewrites the path to:
#     POST https://{account}.services.ai.azure.com/api/projects/{project}
#          /agents/{agent}/endpoint/protocols/openai/v1/responses
# and adds Authorization: Bearer <APIM-MI token>.
foundry_api = apimanagement.Api(
    "fraud-gateway-api",
    api_id="foundry",
    resource_group_name=rg.name,
    service_name=apim.name,
    display_name="Foundry Fraud Gateway",
    description="UI-facing proxy to the Foundry agent runtime (Responses API).",
    path="foundry",
    protocols=["https"],
    subscription_required=True,
    opts=pulumi.ResourceOptions(parent=apim, depends_on=[apim]),
)

apimanagement.ApiOperation(
    "fraud-gateway-responses-op",
    operation_id="agent-responses",
    api_id=foundry_api.name,
    resource_group_name=rg.name,
    service_name=apim.name,
    display_name="Agent Responses",
    method="POST",
    url_template="/agents/{agent}/responses",
    template_parameters=[
        apimanagement.ParameterContractArgs(
            name="agent",
            type="string",
            required=True,
            description="Foundry agent name (e.g. fraud-gateway-agent, fraud-triage).",
        ),
    ],
    opts=pulumi.ResourceOptions(parent=foundry_api, depends_on=[foundry_api]),
)

_foundry_api_policy_xml = f"""<policies>
  <inbound>
    <base />
    <set-backend-service base-url="https://{ACCOUNT_NAME}.services.ai.azure.com/api/projects/{PROJECT_NAME}" />
    <rewrite-uri template="/agents/{{agent}}/endpoint/protocols/openai/v1/responses" copy-unmatched-params="true" />
    <authentication-managed-identity resource="https://ai.azure.com/" />
    <set-header name="x-ms-foundry-source" exists-action="override">
      <value>apim-fraud-gateway</value>
    </set-header>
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

apimanagement.ApiPolicy(
    "fraud-gateway-api-policy",
    policy_id="policy",
    api_id=foundry_api.name,
    resource_group_name=rg.name,
    service_name=apim.name,
    format="xml",
    value=_foundry_api_policy_xml,
    opts=pulumi.ResourceOptions(parent=foundry_api, depends_on=[foundry_api]),
)

# APIM MI → Azure AI User on the Foundry account so the MI-minted token
# is accepted by the agent runtime.
apim_mi_ai_user = authorization.RoleAssignment(
    "apim-mi-ai-user",
    principal_id=apim.identity.apply(lambda i: i.principal_id if i else ""),
    principal_type="ServicePrincipal",
    role_definition_id=(
        f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/"
        f"roleDefinitions/{AZURE_AI_USER}"
    ),
    scope=account.id,
    opts=pulumi.ResourceOptions(depends_on=[apim, account]),
)

# Per-product subscription so the UI gets a stable key. Scope to the API
# directly (not a product) — keeps the demo footprint small.
ui_subscription = apimanagement.Subscription(
    "fraud-gateway-ui-subscription",
    sid="fraud-gateway-ui",
    resource_group_name=rg.name,
    service_name=apim.name,
    display_name="Fraud Gateway UI",
    scope=pulumi.Output.concat(
        "/subscriptions/", subscription_id,
        "/resourceGroups/", rg.name,
        "/providers/Microsoft.ApiManagement/service/", apim.name,
        "/apis/", foundry_api.name,
    ),
    state="active",
    allow_tracing=False,
    opts=pulumi.ResourceOptions(parent=foundry_api, depends_on=[foundry_api]),
)

ui_api_base_url = pulumi.Output.concat(apim.gateway_url, "/foundry")

# ── 19b. Foundry IQ — Storage + Search + Knowledge Source/Base ─────────────
# Storage account holds the fraud-policy markdown corpus. Search agentic
# retrieval auto-generates an indexer pipeline (data-source + skillset +
# indexer + index) on PUT to the knowledge source — no Search artefacts are
# managed here directly. The Search service uses its system-assigned MI to
# (a) read blobs (StorageBlobDataReader on the storage account) and (b) call
# gpt-4o-mini for query planning (CognitiveServicesUser on the Foundry
# account).
storage_account = storage.StorageAccount(
    "policies-storage",
    account_name=STORAGE_NAME,
    resource_group_name=rg.name,
    location=LOCATION,
    sku=storage.SkuArgs(name=storage.SkuName.STANDARD_LRS),
    kind=storage.Kind.STORAGE_V2,
    allow_blob_public_access=False,
    minimum_tls_version=storage.MinimumTlsVersion.TLS1_2,
)

policies_container = storage.BlobContainer(
    "policies-container",
    account_name=storage_account.name,
    container_name=POLICY_CONTAINER,
    resource_group_name=rg.name,
    public_access=storage.PublicAccess.NONE,
    opts=pulumi.ResourceOptions(parent=storage_account),
)

# Upload the fraud-policy markdown files — same corpus the Stage-2 vector
# store uses, lifted into Foundry IQ for the agentic retrieval pipeline.
_policies_dir = _repo_root.parent / "basic-foundry-deployment" / "fraud-policies"
for _md in sorted(_policies_dir.glob("*.md")):
    storage.Blob(
        f"policy-{_md.stem}",
        blob_name=_md.name,
        account_name=storage_account.name,
        container_name=policies_container.name,
        resource_group_name=rg.name,
        source=pulumi.FileAsset(str(_md)),
        content_type="text/markdown",
        opts=pulumi.ResourceOptions(parent=policies_container),
    )

# Azure AI Search — Standard tier required for semantic ranker (agentic
# retrieval needs it). System-assigned MI for AOAI + blob auth.
search_service = search.Service(
    "search",
    search_service_name=SEARCH_NAME,
    resource_group_name=rg.name,
    location=LOCATION,
    sku=search.SkuArgs(name=search.SkuName.STANDARD),
    replica_count=1,
    partition_count=1,
    semantic_search=search.SearchSemanticSearch.STANDARD,
    public_network_access=search.PublicNetworkAccess.ENABLED,
    identity=search.IdentityArgs(type=search.IdentityType.SYSTEM_ASSIGNED),
    # Enable Entra RBAC on the data plane. Default is apiKeyOnly which would
    # 403 every bridged-provider call regardless of role assignments.
    disable_local_auth=False,
    auth_options=search.DataPlaneAuthOptionsArgs(
        aad_or_api_key=search.DataPlaneAadOrApiKeyAuthOptionArgs(
            aad_auth_failure_mode=search.AadAuthFailureMode.HTTP403,
        ),
    ),
)

# Search MI → CognitiveServicesUser on Foundry account (call gpt-4o-mini for
# query planning at retrieval time).
search_mi_aoai = authorization.RoleAssignment(
    "search-mi-aoai-user",
    principal_id=search_service.identity.apply(lambda i: i.principal_id if i else ""),
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{COGNITIVE_SERVICES_USER}",
    scope=account.id,
    opts=pulumi.ResourceOptions(depends_on=[search_service, account]),
)

# Search MI → StorageBlobDataReader on the storage account (pull policy
# markdown for indexing).
search_mi_blob_reader = authorization.RoleAssignment(
    "search-mi-blob-reader",
    principal_id=search_service.identity.apply(lambda i: i.principal_id if i else ""),
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{STORAGE_BLOB_DATA_READER}",
    scope=storage_account.id,
    opts=pulumi.ResourceOptions(depends_on=[search_service, storage_account]),
)

# Project MI → Search Index Data Contributor + Search Service Contributor
# on the Search service. Per the Microsoft Foundry "Connect an Azure AI
# Search index" doc (keyless auth section), both roles are required for
# the project to (a) read/write index data at agent runtime and (b)
# enumerate indexes from the Foundry portal's Indexes tab.
project_mi_search_data_contributor = authorization.RoleAssignment(
    "project-mi-search-data-contributor",
    principal_id=project.identity.apply(lambda i: i.principal_id if i else ""),
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{SEARCH_INDEX_DATA_CONTRIBUTOR}",
    scope=search_service.id,
    opts=pulumi.ResourceOptions(depends_on=[project, search_service]),
)

project_mi_search_service_contributor = authorization.RoleAssignment(
    "project-mi-search-service-contributor",
    principal_id=project.identity.apply(lambda i: i.principal_id if i else ""),
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{SEARCH_SERVICE_CONTRIBUTOR}",
    scope=search_service.id,
    opts=pulumi.ResourceOptions(depends_on=[project, search_service, project_mi_search_data_contributor]),
)

# Alias kept for backwards compatibility within this file. Other resources
# below depend on the project's read access to the Search service; the
# *_contributor roles are supersets of the old reader role.
project_mi_search_reader = project_mi_search_service_contributor

# Deployer SP → SearchServiceContributor + SearchIndexDataContributor on the
# Search service (so the bridged provider can PUT knowledge sources/bases
# under the deployer identity).
deployer_search_contributor = authorization.RoleAssignment(
    "deployer-search-contributor",
    principal_id=deployer_oid,
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{SEARCH_SERVICE_CONTRIBUTOR}",
    scope=search_service.id,
    opts=pulumi.ResourceOptions(depends_on=[search_service]),
)

deployer_search_index_contributor = authorization.RoleAssignment(
    "deployer-search-index-contributor",
    principal_id=deployer_oid,
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{SEARCH_INDEX_DATA_CONTRIBUTOR}",
    scope=search_service.id,
    opts=pulumi.ResourceOptions(depends_on=[search_service, deployer_search_contributor]),
)

# CognitiveSearch ProjectConnection — what the portal's Foundry IQ tab walks
# to discover the Search service and list its knowledge bases AND its
# underlying indexes. Knowledge-base listing works under any auth (it goes
# through SearchIndexDataReader), but enumerating indexes themselves is a
# management-plane call. Use ApiKey auth with the service admin key — the
# Foundry-conventional pattern — so the portal Indexes tab populates without
# requiring per-user RBAC on Search.
search_admin_keys = pulumi.Output.all(rg.name, search_service.name).apply(
    lambda args: search.list_admin_key_output(
        resource_group_name=args[0],
        search_service_name=args[1],
    )
)
search_connection = cognitiveservices.ProjectConnection(
    "search-connection",
    account_name=account.name,
    project_name=PROJECT_NAME,
    resource_group_name=rg.name,
    connection_name="fraud-policy-search",
    properties={
        "category": "CognitiveSearch",
        "authType": "ApiKey",
        "target": search_service.name.apply(lambda n: f"https://{n}.search.windows.net"),
        "isSharedToAll": True,
        "credentials": {"key": search_admin_keys.primary_key},
        "metadata": {
            "ApiType": "Azure",
            "ResourceId": search_service.id,
            "location": LOCATION,
        },
    },
    opts=pulumi.ResourceOptions(
        parent=project,
        depends_on=[search_service, project_mi_search_reader],
    ),
)

# Knowledge source — wraps the blob container and lets Search auto-generate
# the indexer pipeline. Connection string in ResourceId form pairs with the
# Search MI grant above.
fraud_knowledge_source = foundry.KnowledgeSource(
    "fraud-policies-ks",
    name=KNOWLEDGE_SOURCE_NAME,
    search_endpoint=search_service.name.apply(lambda n: f"https://{n}.search.windows.net"),
    kind="azureBlob",
    description="Fraud-policy markdown corpus (rules, merchant tiers, escalation policy).",
    azure_blob=foundry.KnowledgeSourceAzureBlobArgs(
        connection_string=storage_account.id.apply(lambda sid: f"ResourceId={sid}"),
        container_name=POLICY_CONTAINER,
        ingestion_parameters_json=pulumi.Output.all(
            f"https://{ACCOUNT_NAME}.openai.azure.com/", embedding_deployment.name
        ).apply(
            lambda args: json.dumps(
                {
                    "embeddingModel": {
                        "kind": "azureOpenAI",
                        "azureOpenAIParameters": {
                            "resourceUri": args[0],
                            "deploymentId": args[1],
                            "modelName": EMBEDDING_MODEL_DEPLOYMENT,
                        },
                    },
                }
            )
        ),
    ),
    opts=pulumi.ResourceOptions(
        provider=foundry_provider,
        depends_on=[
            search_service,
            search_mi_aoai,
            search_mi_blob_reader,
            deployer_search_contributor,
            deployer_search_index_contributor,
            policies_container,
            embedding_deployment,
        ],
    ),
)

# Knowledge base — bundles the source(s) behind a single MCP endpoint. Uses
# Search's system-assigned MI to call gpt-4o-mini for query planning.
fraud_knowledge_base = foundry.KnowledgeBase(
    "fraud-policy-kb",
    name=KNOWLEDGE_BASE_NAME,
    search_endpoint=search_service.name.apply(lambda n: f"https://{n}.search.windows.net"),
    description="Fraud-policy KB.",
    retrieval_instructions="Use this KB for any question about fraud rules, thresholds, merchant tiers, escalation, or customer-protection policy.",
    output_mode="answerSynthesis",
    knowledge_sources=[
        foundry.KnowledgeBaseKnowledgeSourceArgs(name=fraud_knowledge_source.name),
    ],
    models=[
        foundry.KnowledgeBaseModelArgs(
            azure_open_ai=foundry.KnowledgeBaseModelAzureOpenAiArgs(
                resource_uri=f"https://{ACCOUNT_NAME}.openai.azure.com/",
                deployment_id=chat_deployment.name,
                model_name=CHAT_MODEL_DEPLOYMENT,
            ),
        ),
    ],
    retrieval_reasoning_effort=foundry.KnowledgeBaseRetrievalReasoningEffortArgs(
        kind="low",
    ),
    opts=pulumi.ResourceOptions(
        provider=foundry_provider,
        depends_on=[
            fraud_knowledge_source,
            chat_deployment,
            search_mi_aoai,
        ],
    ),
)

# RemoteTool ProjectConnection — Foundry agents authenticate to the KB MCP
# endpoint via the project MI. audience=https://search.azure.com/ tells
# Foundry which Entra audience to mint the token for.
kb_connection = cognitiveservices.ProjectConnection(
    "kb-connection",
    account_name=account.name,
    project_name=PROJECT_NAME,
    resource_group_name=rg.name,
    connection_name=KB_CONNECTION_NAME,
    properties={
        "category": "RemoteTool",
        "authType": "ProjectManagedIdentity",
        "target": fraud_knowledge_base.mcp_endpoint,
        "isSharedToAll": True,
        "audience": "https://search.azure.com/",
        "metadata": {"ApiType": "Azure"},
    },
    opts=pulumi.ResourceOptions(
        parent=project,
        depends_on=[
            fraud_knowledge_base,
            project_mi_search_reader,
        ],
    ),
)

# Project-level index registration — what the portal's Foundry IQ → Indexes
# tab walks. Bridged provider added the resource in v0.8.2 (#10), shipped
# PUT→PATCH routing in v0.8.3 (#12/#13), and the flat-camelCase wire body
# in v0.8.4 (#14). The index name is what the azureBlob knowledge source
# auto-generated: ``<ks-name>-index``.
fraud_policies_project_index = foundry.ProjectIndex(
    "fraud-policies-project-index",
    name="fraud-policies-index",
    kind="AzureSearch",
    description="Fraud-policy index registered for the Foundry IQ Indexes tab.",
    azure_search=foundry.ProjectIndexAzureSearchArgs(
        connection_name=search_connection.name,
        index_name="fraud-policies-ks-index",
    ),
    opts=pulumi.ResourceOptions(
        provider=foundry_provider,
        depends_on=[
            search_connection,
            fraud_knowledge_source,
            project_mi_search_data_contributor,
            project_mi_search_service_contributor,
        ],
    ),
)

# ── 20. Toolbox — shared MCP bundle ────────────────────────────────────────
# Wrap the aurora-risk MCP server in a project-scoped Toolbox so other
# declarative agents in this project can attach the same upstream by pointing
# a single ``mcp`` tool at ``consumer_endpoint``. ``function`` and
# ``memory_search`` are intentionally NOT in the toolbox — Foundry's toolset
# API only allows mcp / web_search / azure_ai_search / openapi / a2a_preview
# / code_interpreter / file_search; agent-specific tools stay inline on the
# agent. v0.7.0 doc-recommended pattern: pass the connection's *name* (not
# full ARM ID) as project_connection_id.
fraud_ops_toolbox = foundry.ToolboxV2(
    "fraud-ops-toolbox",
    name=TOOLBOX_NAME,
    description="Shared MCP bundle for fraud-triage agents: aurora-risk scoring + card-block actions.",
    tools=[
        foundry.ToolboxV2ToolArgs(
            type="mcp",
            mcp=foundry.ToolboxV2ToolMcpArgs(
                server_label="aurora-risk",
                server_url=mcp_url,
                project_connection_id=mcp_connection.name,
                require_approval="never",
            ),
        ),
    ],
    opts=pulumi.ResourceOptions(
        provider=foundry_provider,
        depends_on=[
            mcp_connection,
            chat_deployment,
        ],
    ),
)

# RemoteTool connection so the agent runtime can authenticate when it calls
# the toolbox's own consumer endpoint. Without this, Foundry tries to call
# ``services.ai.azure.com/.../toolboxes/.../mcp`` with no token and APIM
# rejects with 401 ("invalid subscription key"). ProjectManagedIdentity +
# audience=https://ai.azure.com/ tells Foundry to mint an Entra token from
# the project MI for the call.
toolbox_connection = cognitiveservices.ProjectConnection(
    "toolbox-connection",
    account_name=account.name,
    project_name=PROJECT_NAME,
    resource_group_name=rg.name,
    connection_name="fraud-ops-toolbox-conn",
    properties={
        "category": "RemoteTool",
        "authType": "ProjectManagedIdentity",
        "target": fraud_ops_toolbox.consumer_endpoint,
        "isSharedToAll": True,
        "audience": "https://ai.azure.com/",
        "metadata": {"ApiType": "Azure"},
    },
    opts=pulumi.ResourceOptions(
        parent=project,
        depends_on=[fraud_ops_toolbox, project_mi_self_ai_user],
    ),
)

# ── 21. Governed declarative agent — `fraud-gateway-agent` ─────────────────
# A ``kind=prompt`` sibling that demonstrates APIM-routed model traffic.
# Attaches the shared toolbox for MCP access and keeps ``function`` +
# ``memory_search`` inline (those types aren't allowed in toolboxes).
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
                server_label=TOOLBOX_NAME,
                server_url=fraud_ops_toolbox.consumer_endpoint,
                project_connection_id=toolbox_connection.name,
                require_approval="never",
                # Foundry's runtime doesn't auto-add the toolbox preview
                # opt-in header on prompt-agent dispatch yet. Set it on the
                # tool definition so it's forwarded on every call. Workaround
                # — once the runtime auto-injects, this can be dropped.
                headers={"Foundry-Features": "Toolboxes=V1Preview"},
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
        # Foundry IQ knowledge base — the typed shorthand expands to an mcp
        # tool with allowed_tools=["knowledge_base_retrieve"] under the hood.
        foundry.AgentV2ToolArgs(
            type="knowledge_base",
            knowledge_base=foundry.AgentV2ToolKnowledgeBaseArgs(
                knowledge_base_endpoint=fraud_knowledge_base.mcp_endpoint,
                project_connection_id=kb_connection.name,
            ),
        ),
    ],
    opts=pulumi.ResourceOptions(
        provider=foundry_provider,
        depends_on=[
            ai_gateway_connection,
            fraud_ops_toolbox,
            toolbox_connection,
            fraud_knowledge_base,
            kb_connection,
            memory_store,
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
pulumi.export("triage_image_uri", triage_image_uri)
pulumi.export("investigator_image_uri", investigator_image_uri)
pulumi.export("action_image_uri", action_image_uri)
pulumi.export("mcp_image_uri", mcp_image_uri)
pulumi.export("mcp_server_url", mcp_url)
pulumi.export("memory_store_name", memory_store.name)
pulumi.export("triage_agent_name", triage_agent.name)
pulumi.export("investigator_agent_name", investigator_agent.name)
pulumi.export("action_agent_name", action_agent.name)
pulumi.export("triage_responses_url", triage_responses_url)
pulumi.export("investigator_responses_url", investigator_responses_url)
pulumi.export("action_responses_url", action_responses_url)
pulumi.export("application_insights_connection_string", app_insights.connection_string)
pulumi.export("apim_name", apim.name)
pulumi.export("apim_gateway_url", apim.gateway_url)
pulumi.export("ai_gateway_connection_name", ai_gateway_connection.name)
pulumi.export("ui_api_base_url", ui_api_base_url)
pulumi.export("ui_api_responses_template", pulumi.Output.concat(
    ui_api_base_url, "/agents/{agent}/responses"
))
pulumi.export("ui_subscription_id", ui_subscription.name)
pulumi.export(
    "ui_subscription_key",
    pulumi.Output.secret(
        pulumi.Output.all(
            rg=rg.name, svc=apim.name, sid=ui_subscription.name
        ).apply(
            lambda a: apimanagement.list_subscription_secrets_output(
                resource_group_name=a["rg"],
                service_name=a["svc"],
                sid=a["sid"],
            ).primary_key
        )
    ),
)
pulumi.export("governed_agent_name", governed_agent.name)
pulumi.export("toolbox_name", fraud_ops_toolbox.name)
pulumi.export("toolbox_consumer_endpoint", fraud_ops_toolbox.consumer_endpoint)
pulumi.export("toolbox_versioned_endpoint", fraud_ops_toolbox.versioned_endpoint)
pulumi.export("search_service_name", search_service.name)
pulumi.export("storage_account_name", storage_account.name)
pulumi.export("knowledge_source_name", fraud_knowledge_source.name)
pulumi.export("knowledge_base_name", fraud_knowledge_base.name)
pulumi.export("knowledge_base_mcp_endpoint", fraud_knowledge_base.mcp_endpoint)
pulumi.export("kb_connection_name", kb_connection.name)
pulumi.export("project_index_name", fraud_policies_project_index.name)
