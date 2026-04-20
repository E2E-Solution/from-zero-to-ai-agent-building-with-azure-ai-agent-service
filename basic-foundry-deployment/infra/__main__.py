"""Stage 2 — declarative Foundry `prompt` agents for fraud operations.

The same fraud analyst from Stage 1, this time hosted by Azure AI Foundry —
and split into two specialised agents that share one vector store and one
model deployment:

  • `fraud-detection-agent` — triages alerts, can call block_credit_card
  • `fraud-review-agent`    — second-opinions a block, can call escalate_to_supervisor

Both are wrapped by a single `AgentApplication` (control plane), which is
Foundry's equivalent of a Kubernetes Service: one branded product
("Fraud Operations") with a stable base_url, an authorization policy and a
traffic-routing policy in front of the individual agents.

Resources created (in dependency order):

  1. Resource group
  2. Foundry cognitive-services account (kind=AIServices, allowProjectManagement=true)
  3. RAI policy with HIGH filters + prompt-attack blocks (Bedrock-Guardrails parity)
  4. gpt-4o-mini deployment
  5. Foundry project (system-assigned MI)
  6. RBAC: deployer SP gets Cognitive Services User + Azure AI User on the account
  7. Foundry files (one per fraud-policy markdown), bridged provider
  8. Vector store over those files, bridged provider
  9. fraud-detection-agent (AgentV2, kind=prompt) + its function tool
  10. fraud-review-agent   (AgentV2, kind=prompt) + its function tool
  11. AgentApplication "fraud-ops-app" consolidating both agents

See ``../README.md`` §Control plane vs data plane for how the
AgentApplication (ARM) relates to the AgentV2s (Foundry data plane).
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess

import pulumi
import pulumi_azurefoundry as foundry
from pulumi_azure_native import authorization, cognitiveservices, resources

LOCATION = "swedencentral"
ACCOUNT_NAME = "foundry-talk-dev"
PROJECT_NAME = "fraud-detection"
MODEL_DEPLOYMENT_NAME = "gpt-4o-mini"
DETECTION_AGENT_NAME = "fraud-detection-agent"
REVIEW_AGENT_NAME = "fraud-review-agent"
AGENT_APPLICATION_NAME = "fraud-ops-app"
RAI_POLICY_NAME = "fraud-only"

# Subscription-scoped built-in role definition IDs.
# `Cognitive Services User` — required to call the Foundry data plane.
# `Azure AI User` — required to invoke agents under a Foundry project.
COGNITIVE_SERVICES_USER_ROLE_ID = "a97b65f3-24c7-4388-baec-2e87135dc908"
AZURE_AI_USER_ROLE_ID = "53ca6127-db72-4b80-b1b0-d745d6d5456d"

DETECTION_PROMPT = """\
You are a Senior Fraud Analyst Agent. You take ACTION on transaction alerts.
You do not just analyze — you must decide.

For every transaction alert you receive, follow this procedure:

STEP 1 — consult the fraud-policy knowledge base. Use the file_search tool to
look up the policies that apply to this alert (impossible travel, high-risk
merchant, escalation rules, customer protection). Cite the matched policies
in your reasoning.

STEP 2 — decide. If ANY of these hold:
  • impossible travel (user cannot physically reach the new location in time)
  • Tier-1 high-risk merchant (electronics, gift cards, wire transfer, crypto)
    combined with any other signal
  • amount anomaly above $1,500 outside the user's home country
  • card-testing cascade followed by a high-value attempt
then you MUST call block_credit_card(user_id, reason). The reason must cite
the matched policy rule in one short sentence, phrased so it can be read
verbatim to the customer.

STEP 3 — write a 2-sentence summary of what you did and why.

Do NOT end with analysis only. You must either call block_credit_card OR
write the exact literal text "DECISION: ALLOW" if the transaction is
legitimate.
"""

REVIEW_PROMPT = """\
You are a Fraud Review Agent. A card block has already been executed; your
job is to review the case and produce exactly ONE of two outcomes:

  A) Escalate — call escalate_to_supervisor(ticket_id, summary) and then
     write a short investigator case note. Do NOT also write
     "DECISION: KEEP BLOCK".
  B) Keep — write the exact literal text "DECISION: KEEP BLOCK" on its own
     line, followed by a short investigator case note. Do NOT also call
     escalate_to_supervisor.

Mixing A and B is a failure. Omitting both is a failure.

Review procedure:

STEP 1 — extract the ticket_id from the request (e.g. the line "Ticket ID:
TICKET-999" yields ticket_id="TICKET-999"). You MUST pass this exact value
to escalate_to_supervisor if you escalate.

STEP 2 — consult the fraud-policy knowledge base with file_search, especially
customer-protection-rules.md and escalation-policy.md.

STEP 3 — escalate (option A) if ANY of these apply:
  • the block reason relies only on a weak single signal
  • a mitigating condition from customer-protection-rules.md plausibly
    applies (pre-notified travel, known-merchant history, in-app
    authorisation, VIP status)
  • the original reason is vague or not customer-readable
Otherwise keep the block (option B).

STEP 4 — write the 3–5 sentence case note for the investigator's log.
Complete sentences, no internal rule IDs.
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

ESCALATE_PARAMETERS = {
    "type": "object",
    "properties": {
        "ticket_id": {
            "type": "string",
            "description": "The fraud ticket ID to escalate, e.g. 'TICKET-999'.",
        },
        "summary": {
            "type": "string",
            "description": (
                "2–3 sentence case summary for the human supervisor, written "
                "in plain language with the matched policy rule cited."
            ),
        },
    },
    "required": ["ticket_id", "summary"],
    "additionalProperties": False,
}


def _deployer_object_id() -> str:
    """Look up the object ID of the SP running this Pulumi program.

    ARM_CLIENT_ID is the application (client) ID; role assignments need the
    service principal object ID. `azuread` would give us this natively but the
    repo's convention (CLAUDE.md §Do NOT) forbids a third Pulumi provider, so
    we shell out to `az` — which is already authenticated via ESC OIDC.
    """
    client_id = os.environ.get("ARM_CLIENT_ID")
    if not client_id:
        raise RuntimeError(
            "ARM_CLIENT_ID not set — ensure Pulumi.dev.yaml imports the "
            "foundry-talk/dev ESC env which re-exports Azure OIDC."
        )
    result = subprocess.run(
        ["az", "ad", "sp", "show", "--id", client_id, "--query", "id", "-o", "tsv"],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


# ── 1. Resource group ───────────────────────────────────────────────────────

rg = resources.ResourceGroup(
    "rg",
    resource_group_name="rg-foundry-talk-dev",
    location=LOCATION,
)

# ── 2. Foundry cognitive-services account ───────────────────────────────────
# `kind=AIServices` + `allowProjectManagement=True` is what distinguishes a
# Foundry account from a plain Cognitive Services resource. The custom
# subdomain MUST match the account name for the Foundry data-plane URL to be
# deterministic (see subdomain reservation gotcha in CLAUDE.md #2).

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

# ── 3. RAI policy (Bedrock-Guardrails parity) ───────────────────────────────
# Mirrors the AWS talk's HIGH-strength filters plus two custom topic blocks
# that redirect off-topic prompts (entertainment, generic assistance) the same
# way the Bedrock Guardrail does. See fraud-policies/escalation-policy.md for
# the decision boundary — this RAI policy is the belt; the system prompt is
# the braces.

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

# ── 4. gpt-4o-mini deployment ───────────────────────────────────────────────

deployment = cognitiveservices.Deployment(
    "gpt-4o-mini",
    account_name=account.name,
    resource_group_name=rg.name,
    deployment_name=MODEL_DEPLOYMENT_NAME,
    sku=cognitiveservices.SkuArgs(name="GlobalStandard", capacity=10),
    properties=cognitiveservices.DeploymentPropertiesArgs(
        model=cognitiveservices.DeploymentModelArgs(
            format="OpenAI",
            name="gpt-4o-mini",
            version="2024-07-18",
        ),
        rai_policy_name=rai_policy.name,
    ),
    opts=pulumi.ResourceOptions(
        parent=account,
        # Serialize account-child writes. ARM emits 412 IfMatchPreconditionFailed
        # when Project/RoleAssignment/RaiPolicy/Deployment creates race on the
        # parent Account's ETag.
        depends_on=[rai_policy],
    ),
)

# ── 5. Foundry project ──────────────────────────────────────────────────────

project = cognitiveservices.Project(
    "project",
    account_name=account.name,
    resource_group_name=rg.name,
    project_name=PROJECT_NAME,
    location=LOCATION,
    identity=cognitiveservices.IdentityArgs(type="SystemAssigned"),
    opts=pulumi.ResourceOptions(parent=account, depends_on=[deployment]),
)

# ── 6. RBAC for the deployer SP ─────────────────────────────────────────────
# CLAUDE.md gotcha #3: propagation takes 10–30 min before the Responses API
# stops 401-ing. Scoped to the account so any project under it is reachable.

deployer_oid = _deployer_object_id()
subscription_id = os.environ["ARM_SUBSCRIPTION_ID"]

cognitive_services_user = authorization.RoleAssignment(
    "deployer-cog-svc-user",
    principal_id=deployer_oid,
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{COGNITIVE_SERVICES_USER_ROLE_ID}",
    scope=account.id,
    opts=pulumi.ResourceOptions(depends_on=[project]),
)

azure_ai_user = authorization.RoleAssignment(
    "deployer-ai-user",
    principal_id=deployer_oid,
    principal_type="ServicePrincipal",
    role_definition_id=f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization/roleDefinitions/{AZURE_AI_USER_ROLE_ID}",
    scope=account.id,
    opts=pulumi.ResourceOptions(depends_on=[cognitive_services_user]),
)

# ── 7. Bridged provider pointing at THIS project ────────────────────────────
# The Foundry data-plane endpoint is deterministic: custom subdomain + the
# standard services.ai.azure.com path + project name. `project_endpoint` is
# the only provider field we need to set; auth comes from ARM_* env vars that
# the ESC env exports (see CLAUDE.md §Bridged provider).

# NOTE: `project.name` is the ARM path `<account>/<project>`, not the bare
# project name — use the literal PROJECT_NAME for the data-plane URL.
project_endpoint = f"https://{ACCOUNT_NAME}.services.ai.azure.com/api/projects/{PROJECT_NAME}"

foundry_provider = foundry.Provider(
    "foundry",
    project_endpoint=project_endpoint,
    opts=pulumi.ResourceOptions(
        depends_on=[deployment, project, cognitive_services_user, azure_ai_user],
    ),
)

# ── 8. Upload fraud-policy docs as Foundry files ────────────────────────────

_policies_dir = pathlib.Path(__file__).parent.parent / "fraud-policies"
_policy_files = sorted(_policies_dir.glob("*.md"))

policy_uploads = [
    foundry.FileV2(
        f"policy-{path.stem}",
        source=str(path),
        purpose="assistants",
        opts=pulumi.ResourceOptions(provider=foundry_provider),
    )
    for path in _policy_files
]

# ── 9. Vector store over the uploaded files ─────────────────────────────────
# expiry_days=30 keeps storage costs in check for a demo stack; extend if a
# live workshop runs longer than a month. The bridged provider waits for the
# index to finish before returning.

vector_store = foundry.VectorStoreV2(
    "fraud-policies",
    name="fraud-policies",
    file_ids=[f.id for f in policy_uploads],
    expiry_anchor="last_active_at",
    expiry_days=30,
    opts=pulumi.ResourceOptions(provider=foundry_provider),
)

# ── 10. Two AgentV2 definitions (both kind=prompt) ──────────────────────────
# Both agents live under the same project, share the same model deployment
# and the same fraud-policy vector store. They differ in instructions and in
# their one *function* tool — the detection agent can only block, the review
# agent can only escalate. This is the "specialised agents under one product
# line" pattern that AgentApplication (below) consolidates.

_file_search_tool = foundry.AgentV2ToolArgs(
    type="file_search",
    vector_store_ids=[vector_store.id],
    max_num_results=4,
)

detection_agent = foundry.AgentV2(
    "fraud-detection-agent",
    name=DETECTION_AGENT_NAME,
    model=MODEL_DEPLOYMENT_NAME,
    kind="prompt",
    instructions=DETECTION_PROMPT,
    tools=[
        foundry.AgentV2ToolArgs(
            type="function",
            function=foundry.AgentV2ToolFunctionArgs(
                name="block_credit_card",
                description=(
                    "Block the user's credit card and open a fraud ticket. "
                    "Call only when a fraud-policy rule matches."
                ),
                parameters_json=json.dumps(BLOCK_CARD_PARAMETERS),
            ),
        ),
        _file_search_tool,
    ],
    opts=pulumi.ResourceOptions(
        provider=foundry_provider,
        depends_on=[deployment],
    ),
)

review_agent = foundry.AgentV2(
    "fraud-review-agent",
    name=REVIEW_AGENT_NAME,
    model=MODEL_DEPLOYMENT_NAME,
    kind="prompt",
    instructions=REVIEW_PROMPT,
    tools=[
        foundry.AgentV2ToolArgs(
            type="function",
            function=foundry.AgentV2ToolFunctionArgs(
                name="escalate_to_supervisor",
                description=(
                    "Escalate an existing fraud ticket to a human supervisor. "
                    "Call when the block looks shaky or a mitigating condition "
                    "plausibly applies."
                ),
                parameters_json=json.dumps(ESCALATE_PARAMETERS),
            ),
        ),
        _file_search_tool,
    ],
    opts=pulumi.ResourceOptions(
        provider=foundry_provider,
        depends_on=[deployment, detection_agent],
    ),
)

# ── 11. AgentApplication — control-plane product wrapping both agents ───────
# Control-plane construct (Microsoft.CognitiveServices/accounts/projects/agents/
# applications) that *consolidates* multiple data-plane AgentV2 definitions
# under a single branded application with a dedicated invocation endpoint
# (base_url), an authorization policy, and a traffic-routing policy.
#
# For this demo we just register both agents in the `agents` list so the
# Foundry portal shows them as one "Fraud Operations" product. A production
# deployment would also configure `traffic_routing_policy` (canary / blue-
# green across versions) and `authorization_policy` (who may invoke the app).
#
# Note: `invoke_agent.py` still calls the Responses API with the *agent*
# name in `agent_reference` — that's the data-plane path. The AgentApplication
# is reached via its own `base_url`, which is the control-plane path. See
# README.md §Control plane vs data plane.

fraud_ops_app = cognitiveservices.AgentApplication(
    "fraud-ops-app",
    # Use literal names rather than Outputs for the ARM path parameters — the
    # SDK's preview-time regex check treats unknown Outputs as empty strings.
    account_name=ACCOUNT_NAME,
    project_name=PROJECT_NAME,
    resource_group_name=rg.name,
    name=AGENT_APPLICATION_NAME,
    properties=cognitiveservices.AgenticApplicationPropertiesArgs(
        display_name="Fraud Operations",
        description=(
            "Consolidated fraud-ops agent suite: the detection agent triages "
            "alerts, the review agent second-opinions any block before it "
            "reaches the customer."
        ),
        agents=[
            cognitiveservices.AgentReferencePropertiesArgs(
                agent_name=DETECTION_AGENT_NAME,
            ),
            cognitiveservices.AgentReferencePropertiesArgs(
                agent_name=REVIEW_AGENT_NAME,
            ),
        ],
    ),
    opts=pulumi.ResourceOptions(
        parent=project,
        depends_on=[detection_agent, review_agent],
    ),
)

# ── Exports ─────────────────────────────────────────────────────────────────

pulumi.export("resource_group_name", rg.name)
pulumi.export("account_name", account.name)
pulumi.export("project_name", project.name)
pulumi.export("project_endpoint", project_endpoint)
pulumi.export("model_deployment_name", deployment.name)
pulumi.export("vector_store_id", vector_store.id)
pulumi.export("detection_agent_name", detection_agent.name)
pulumi.export("review_agent_name", review_agent.name)
pulumi.export("agent_application_name", fraud_ops_app.name)
