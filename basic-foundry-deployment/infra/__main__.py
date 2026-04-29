"""Stage 2 — single hosted MAF agent on Foundry, with content-safety guardrails.

Mirrors the AWS Bedrock companion talk's Stage 2 ("AgentCore Runtime + Bedrock
Guardrails") on Azure: one containerised agent, governed by one extra Foundry
feature (Azure AI Content Safety RAI policy on the model deployment).

The agent code lives in ``../fraud-detection-agent/`` and is the same
``agent.py`` / ``tools.py`` / ``main.py`` Stage 1 validates locally — vendored
into this directory so the Docker build context stays self-contained. The
agent autodetects ``FOUNDRY_PROJECT_ENDPOINT`` (platform-injected at runtime)
and switches its chat client from ``OpenAIChatCompletionClient`` (Foundry
Local on a laptop) to ``FoundryChatClient`` (cloud).

Resource graph (dependency order):

  1. Resource group
  2. Azure Container Registry (Basic, admin enabled for demo simplicity)
  3. Image build via ``pulumi-docker-build`` — ``fraud-detection-agent:<hash>``
  4. Foundry account (kind=AIServices, system-assigned MI)
  5. RAI policy with HIGH content filters + prompt-attack blocks
     (Bedrock-Guardrails parity — the "extra Foundry feature")
  6. ``gpt-4o-mini`` deployment, with the RAI policy attached
  7. Foundry project (system-assigned MI)
  8. ``AccountCapabilityHost(kind=Agents)`` — unlocks hosted agents
  9. Deployer RBAC (Cognitive Services User + Azure AI User + Azure AI Project Manager)
 10. Foundry MI → AcrPull on the registry (so the platform can pull the image)
 11. ProjectConnection → ACR (so Foundry's hosted runtime sees the registry)
 12. AgentV2 (kind=hosted) ``fraud-detection-agent`` — the deployed container
 13. Hosted-agent runtime RBAC (Azure AI User on the auto-created agent identity)

See ``../README.md`` for the talk script.
"""

from __future__ import annotations

import hashlib
import os
import pathlib
import subprocess

import pulumi
import pulumi_azurefoundry as foundry
import pulumi_docker_build as docker_build
from pulumi_azure_native import (
    authorization,
    cognitiveservices,
    containerregistry,
    resources,
)

# ── Constants ──────────────────────────────────────────────────────────────
LOCATION = "swedencentral"
RG_NAME = "rg-foundry-talk-basic-dev"
ACR_NAME = "foundrytalkbasicswe"  # 5–50 alphanum, globally unique
ACCOUNT_NAME = "foundry-talk-basic-dev-2"
PROJECT_NAME = "fraud-detection"
CHAT_MODEL_DEPLOYMENT = "gpt-4o-mini"
CAPABILITY_HOST_NAME = "agents"
RAI_POLICY_NAME = "fraud-only"
ACR_CONNECTION_NAME = "acr-connection"
AGENT_NAME = "fraud-detection-agent"

# Subscription-scoped built-in role definition IDs.
COGNITIVE_SERVICES_USER = "a97b65f3-24c7-4388-baec-2e87135dc908"
AZURE_AI_USER = "53ca6127-db72-4b80-b1b0-d745d6d5456d"
AZURE_AI_PROJECT_MANAGER = "eadc314b-1a2d-4efa-be10-5d325db5065e"
ACR_PULL = "7f951dda-4ed3-4680-a7ca-43fe172d538d"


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


def _source_hash(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    for p in sorted(path.rglob("*")):
        if any(part in _HASH_EXCLUDES for part in p.parts):
            continue
        if p.is_file():
            h.update(p.relative_to(path).as_posix().encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:12]


_repo_root = pathlib.Path(__file__).resolve().parent.parent
_agent_dir = _repo_root / "fraud-detection-agent"

subscription_id = os.environ["ARM_SUBSCRIPTION_ID"]
deployer_oid = _deployer_object_id()


# ── 1. Resource group ──────────────────────────────────────────────────────
rg = resources.ResourceGroup("rg", resource_group_name=RG_NAME, location=LOCATION)


# ── 2. Azure Container Registry ────────────────────────────────────────────
acr = containerregistry.Registry(
    "acr",
    registry_name=ACR_NAME,
    resource_group_name=rg.name,
    location=LOCATION,
    sku=containerregistry.SkuArgs(name=containerregistry.SkuName.BASIC),
    admin_user_enabled=True,  # demo simplicity — `az acr login` not required
)

acr_creds = pulumi.Output.all(rg=rg.name, name=acr.name).apply(
    lambda a: containerregistry.list_registry_credentials_output(
        resource_group_name=a["rg"], registry_name=a["name"]
    )
)


# ── 3. Image build via pulumi-docker-build ─────────────────────────────────
# Hash the agent source tree so the image tag bumps whenever code changes.
_agent_hash = _source_hash(_agent_dir)
_agent_image_uri = pulumi.Output.concat(
    acr.login_server, "/", AGENT_NAME, ":", _agent_hash
)

agent_image = docker_build.Image(
    "fraud-detection-agent",
    context=docker_build.BuildContextArgs(location=str(_agent_dir)),
    dockerfile=docker_build.DockerfileArgs(
        location=str(_agent_dir / "Dockerfile")
    ),
    platforms=[docker_build.Platform.LINUX_AMD64],
    push=True,
    tags=[_agent_image_uri],
    registries=[
        docker_build.RegistryArgs(
            address=acr.login_server,
            username=acr_creds.username,
            password=acr_creds.passwords[0].value,
        )
    ],
)
# Use the plain ``<registry>/<repo>:<tag>`` form; ``image.ref`` appends
# ``@sha256:<digest>`` which Foundry's agent-create API rejects.
agent_image_uri = pulumi.Output.all(_agent_image_uri, agent_image.ref).apply(
    lambda args: args[0]
)


# ── 4. Foundry account ─────────────────────────────────────────────────────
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


# ── 5. RAI policy — Bedrock-Guardrails parity ──────────────────────────────
# HIGH-strength filters across the four built-in harm categories (prompt +
# completion), plus prompt-attack and protected-material blocks. This is the
# "extra Foundry feature" Stage 2 adds — same role Bedrock Guardrails plays
# in the AWS companion talk.
rai_policy = cognitiveservices.RaiPolicy(
    "rai-fraud-only",
    account_name=account.name,
    resource_group_name=rg.name,
    rai_policy_name=RAI_POLICY_NAME,
    properties=cognitiveservices.RaiPolicyPropertiesArgs(
        base_policy_name="Microsoft.DefaultV2",
        mode="Blocking",
        content_filters=[
            cognitiveservices.RaiPolicyContentFilterArgs(
                name=name,
                enabled=True,
                blocking=True,
                severity_threshold=cognitiveservices.ContentLevel.HIGH,
                source=source,
            )
            for name in ("Hate", "Sexual", "Violence", "Selfharm")
            for source in (
                cognitiveservices.RaiPolicyContentSource.PROMPT,
                cognitiveservices.RaiPolicyContentSource.COMPLETION,
            )
        ]
        + [
            cognitiveservices.RaiPolicyContentFilterArgs(
                name="Jailbreak",
                enabled=True,
                blocking=True,
                source=cognitiveservices.RaiPolicyContentSource.PROMPT,
            ),
            cognitiveservices.RaiPolicyContentFilterArgs(
                name="Indirect Attack",
                enabled=True,
                blocking=True,
                source=cognitiveservices.RaiPolicyContentSource.PROMPT,
            ),
            cognitiveservices.RaiPolicyContentFilterArgs(
                name="Protected Material Text",
                enabled=True,
                blocking=True,
                source=cognitiveservices.RaiPolicyContentSource.COMPLETION,
            ),
            cognitiveservices.RaiPolicyContentFilterArgs(
                name="Protected Material Code",
                enabled=True,
                blocking=False,
                source=cognitiveservices.RaiPolicyContentSource.COMPLETION,
            ),
        ],
    ),
    opts=pulumi.ResourceOptions(parent=account),
)


# ── 6. gpt-4o-mini deployment, governed by the RAI policy ──────────────────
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
        rai_policy_name=rai_policy.name,
    ),
    opts=pulumi.ResourceOptions(parent=account, depends_on=[rai_policy]),
)


# ── 7. Foundry project ─────────────────────────────────────────────────────
project = cognitiveservices.Project(
    "project",
    account_name=account.name,
    resource_group_name=rg.name,
    project_name=PROJECT_NAME,
    location=LOCATION,
    identity=cognitiveservices.IdentityArgs(type="SystemAssigned"),
    opts=pulumi.ResourceOptions(parent=account, depends_on=[chat_deployment]),
)


# ── 8. Capability host — unlocks hosted agents on this account ─────────────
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


# ── 9. Deployer RBAC ───────────────────────────────────────────────────────
deployer_cog_user = authorization.RoleAssignment(
    "deployer-cog-svc-user",
    principal_id=deployer_oid,
    principal_type="ServicePrincipal",
    role_definition_id=(
        f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/"
        f"roleDefinitions/{COGNITIVE_SERVICES_USER}"
    ),
    scope=account.id,
    opts=pulumi.ResourceOptions(depends_on=[project]),
)

deployer_ai_user = authorization.RoleAssignment(
    "deployer-ai-user",
    principal_id=deployer_oid,
    principal_type="ServicePrincipal",
    role_definition_id=(
        f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/"
        f"roleDefinitions/{AZURE_AI_USER}"
    ),
    scope=account.id,
    opts=pulumi.ResourceOptions(depends_on=[deployer_cog_user]),
)

deployer_ai_pm = authorization.RoleAssignment(
    "deployer-ai-project-manager",
    principal_id=deployer_oid,
    principal_type="ServicePrincipal",
    role_definition_id=(
        f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/"
        f"roleDefinitions/{AZURE_AI_PROJECT_MANAGER}"
    ),
    scope=account.id,
    opts=pulumi.ResourceOptions(depends_on=[deployer_ai_user]),
)


# ── 10. AcrPull RBAC — both Foundry MI and Project MI ──────────────────────
# Foundry's hosted-agent runtime resolves images using the project MI (per
# the deploy-hosted-agent docs); the account MI also needs AcrPull because
# the platform's outer pull path uses it. Granting both avoids "Failed to
# pull container image" errors that appear after RBAC propagation.
foundry_mi_acr_pull = authorization.RoleAssignment(
    "foundry-mi-acr-pull",
    principal_id=account.identity.apply(lambda i: i.principal_id if i else ""),
    principal_type="ServicePrincipal",
    role_definition_id=(
        f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/"
        f"roleDefinitions/{ACR_PULL}"
    ),
    scope=acr.id,
    opts=pulumi.ResourceOptions(depends_on=[acr, account]),
)

project_mi_acr_pull = authorization.RoleAssignment(
    "project-mi-acr-pull",
    principal_id=project.identity.apply(lambda i: i.principal_id if i else ""),
    principal_type="ServicePrincipal",
    role_definition_id=(
        f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/"
        f"roleDefinitions/{ACR_PULL}"
    ),
    scope=acr.id,
    opts=pulumi.ResourceOptions(depends_on=[acr, project]),
)


# ── 11. ProjectConnection → ACR ────────────────────────────────────────────
# Foundry needs a `ContainerRegistry` connection in addition to RBAC — the
# hosted-agent platform uses it to resolve the registry at image-pull time.
# `authType=ManagedIdentity` with `credentials.clientId = project_mi.principal_id`
# matches the azd-ai-starter-basic Bicep template.
acr_connection = cognitiveservices.ProjectConnection(
    "acr-connection",
    account_name=account.name,
    project_name=PROJECT_NAME,
    resource_group_name=rg.name,
    connection_name=ACR_CONNECTION_NAME,
    properties={
        "category": "ContainerRegistry",
        "authType": "ManagedIdentity",
        "target": acr.login_server,
        "isSharedToAll": True,
        "metadata": {"ResourceId": acr.id},
        "credentials": {
            "clientId": project.identity.apply(
                lambda i: i.principal_id if i else ""
            ),
            "resourceId": acr.id,
        },
    },
    opts=pulumi.ResourceOptions(
        parent=project,
        depends_on=[capability_host, project_mi_acr_pull, foundry_mi_acr_pull],
    ),
)


# ── 12. AgentV2 — kind=hosted, the deployed container ──────────────────────
project_endpoint = (
    f"https://{ACCOUNT_NAME}.services.ai.azure.com/api/projects/{PROJECT_NAME}"
)

foundry_provider = foundry.Provider(
    "foundry",
    project_endpoint=project_endpoint,
    opts=pulumi.ResourceOptions(
        depends_on=[
            chat_deployment,
            project,
            capability_host,
            deployer_cog_user,
            deployer_ai_user,
            deployer_ai_pm,
            acr_connection,
        ]
    ),
)

fraud_agent = foundry.AgentV2(
    "fraud-detection-agent",
    name=AGENT_NAME,
    kind="hosted",
    model=CHAT_MODEL_DEPLOYMENT,
    instructions=(
        "Hosted MAF fraud-detection agent. The actual SYSTEM_PROMPT is baked "
        "into the container's agent.py — see ../fraud-detection-agent/."
    ),
    image=agent_image_uri,
    cpu="1",
    memory="2Gi",
    container_protocol_versions=[
        foundry.AgentV2ContainerProtocolVersionArgs(
            protocol="responses", version="1.0.0"
        ),
    ],
    environment_variables={
        "MODEL_DEPLOYMENT_NAME": CHAT_MODEL_DEPLOYMENT,
    },
    warmup=True,
    warmup_timeout="5m",
    opts=pulumi.ResourceOptions(
        provider=foundry_provider,
        depends_on=[
            agent_image,
            chat_deployment,
            capability_host,
            acr_connection,
            foundry_mi_acr_pull,
            project_mi_acr_pull,
        ],
    ),
)


# ── 13. Hosted-agent runtime RBAC ──────────────────────────────────────────
# Foundry mints a dedicated Entra identity per hosted agent. It needs
# Azure AI User on the account to call the model deployment at runtime.
authorization.RoleAssignment(
    "fraud-agent-ai-user",
    principal_id=fraud_agent.instance_identity.apply(
        lambda ii: ii["principal_id"] if ii else ""
    ),
    principal_type="ServicePrincipal",
    role_definition_id=(
        f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/"
        f"roleDefinitions/{AZURE_AI_USER}"
    ),
    scope=account.id,
)


# Per-agent Responses URL — what `test.sh` POSTs to. Note: the path is
# ``protocols/openai/responses`` (no ``/v1/`` segment) plus the
# ``api-version=v1`` query param. Stage 3's URLs include ``/v1/`` for legacy
# reasons; the current platform serves both, but the docs example uses this
# shorter form.
fraud_responses_url = (
    f"{project_endpoint}/agents/{AGENT_NAME}/endpoint/protocols/openai/responses?api-version=v1"
)


# ── Exports ────────────────────────────────────────────────────────────────
pulumi.export("resource_group_name", rg.name)
pulumi.export("account_name", account.name)
pulumi.export("project_name", project.name)
pulumi.export("project_endpoint", project_endpoint)
pulumi.export("chat_model_deployment", chat_deployment.name)
pulumi.export("rai_policy_name", rai_policy.name)
pulumi.export("acr_login_server", acr.login_server)
pulumi.export("agent_image_uri", agent_image_uri)
pulumi.export("agent_name", fraud_agent.name)
pulumi.export("fraud_responses_url", fraud_responses_url)
