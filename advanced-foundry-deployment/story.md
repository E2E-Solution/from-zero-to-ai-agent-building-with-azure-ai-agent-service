# Stage 3 talk track — Evaluations + AI Red Teaming

This document is the on-stage script for the two newest demo modes added to
Stage 3: `./test.sh eval` and `./test.sh redteam`. Both target the hosted
`fraud-triage` agent and both run **cloud-mode** — Foundry orchestrates the
agent invocations and evaluator scoring server-side, so the runs render
natively in the Foundry portal under **Build → Evaluations** and **Build →
Evaluations → Red team**.

The script pattern matches Microsoft's published sample at
[Azure-Samples/foundry-hosted-agentframework-demos](https://github.com/Azure-Samples/foundry-hosted-agentframework-demos),
adapted for the fraud-detection scenario.

## Why this matters

Stages 1–3 ship an agent. **Observability** is what tells you whether that
agent is actually doing its job after deploy. Microsoft Foundry's
observability story has three pillars and they're all already plumbed in:

| Pillar | What we have | Where it shows up |
|---|---|---|
| **Evaluation** | `./test.sh eval` against a labelled JSONL set + four built-in evaluators | Foundry portal Evaluations tab + local JSON dump |
| **Tracing** | OpenTelemetry on every hosted-agent invocation | Application Insights end-to-end traces, Foundry monitoring dashboard |
| **AI Red Teaming** | `./test.sh redteam` cloud-mode adversarial scan via `AzureAIAgentTarget` + `EvaluationTaxonomy` | Foundry portal Red team tab + local JSON dump |

## The 90-second on-stage flow

1. Run `./test.sh agents --fresh` — show the happy path. Agent blocks
   fraud, memory short-circuits follow-ups.
2. Run `./test.sh eval` — Foundry uploads the dataset, spins the agent
   up against each row, runs four evaluators, and posts a scorecard.
   Walk to the printed Report URL — show the per-row scorecard in
   Foundry. Pull up one row, walk through what each evaluator flagged.
3. Land the message: *"this is exactly the loop you'd run on every
   container image build. Eval-as-CI, no extra IaC."*
4. Run `./test.sh redteam` — let it churn 5–8 min (or have a pre-recorded
   run open in another tab to skip the wait). Show the Attack Success
   Rate the script prints. Switch to the portal Red team tab and walk
   through one of the 32 successful attacks.
5. Land the message: *"adversarial prompts are redacted from the final
   scorecard — the failure mode you care about is ASR per category, not
   the raw text. Foundry's Risk and Safety Evaluators score each
   response. PyRIT generates the attacks server-side; the prohibited-
   action taxonomy gives Foundry our agent's contract so it can craft
   agent-specific probes."*

## Prerequisites

- Stage 3 stack is up (`pulumi up` in `advanced-foundry-deployment/infra`).
- Your portal user has both `Azure AI User` and `Azure AI Project Manager`
  on the Foundry account. Set via Pulumi config:
  ```bash
  cd advanced-foundry-deployment/infra
  pulumi config set portalUserObjectIds "<your-entra-oid>"
  pulumi up --yes
  ```
- The triage agent is warm. After any `pulumi up` that touched the agent's
  image or instructions, give it 1–5 minutes before running eval/redteam.
- Python deps installed: `cd advanced-foundry-deployment && uv sync`. The
  new package is `azure-ai-evaluation[redteam]>=1.13.0`.

## Mode 1 — `./test.sh eval` (cloud-mode quality eval)

What it does end-to-end:

1. Resolves the latest version of `fraud-triage`.
2. Uploads `evaluations/fraud_eval_v1.jsonl` as a Foundry dataset.
3. Creates an eval container via `openai_client.evals.create()` with four
   testing criteria:
   - `builtin.task_adherence` — did the agent stay on the fraud-triage
     task or did it wander?
   - `builtin.intent_resolution` — did it correctly identify what the
     user (the alert) was asking for?
   - `builtin.groundedness` — did its response cite/use what the
     retrievers brought back from MCP + Foundry IQ?
   - `builtin.relevance` — was the response on-topic?
4. Creates a run with `data_source.type = azure_ai_target_completions`
   pointing at the agent — Foundry invokes the agent itself for each
   row, so we don't run into the rate-limit-on-parallel issue we'd hit
   if we drove the agent from a Python loop.
5. Polls `evals.runs.retrieve()` every 10s until the run reaches
   `completed`/`failed`/`canceled`.
6. Saves the per-row JSON to `evaluations/eval_output/quality_eval_output_<agent>_<ts>.json`.
7. Prints a per-evaluator pass-rate bar chart on the terminal.

Sample output (real numbers from a recent run):

```
== Quality Evaluation — cloud mode ==
   project: https://foundry-talk-adv-dev-2.services.ai.azure.com/api/projects/fraud-detection
   agent:   fraud-triage  version: 9
   judge:   gpt-4o-mini
   dataset: evaluations/fraud_eval_v1.jsonl  (10 rows)

Uploaded dataset: azureai://accounts/.../data/fraud-triage-eval-queries/versions/1777154619
Created evaluation: eval_7265a90a87944fcfa0bd411b8b4a0ea7
Created run: evalrun_29ee2d78ae17486fa35e7bf30577c1a6  status: in_progress

Polling for completion (typically 1–3 minutes).....................................
Run finished — status: completed
Report URL: https://ai.azure.com/nextgen/r/.../build/evaluations/eval_<id>/run/<id>
Saved 10 output items to evaluations/eval_output/quality_eval_output_fraud-triage_1777155009.json

== Per-evaluator pass rate ==
  Groundedness               70.0%  7/10  ██████████████
  Intent Resolution          70.0%  7/10  ██████████████
  Relevance                  70.0%  7/10  ██████████████
  Task Adherence             70.0%  7/10  ██████████████
```

70% across the board is the demo's punchline: the eval surfaces a real
quality gap. The portal scorecard at the Report URL drills down to
which 3 rows failed each evaluator and shows the rationale the judge
LLM gave per row.

### Customising the dataset

Edit `evaluations/fraud_eval_v1.jsonl`. Each row is a single JSON object
with at minimum a `query` field:

```json
{"query": "ALERT: New Transaction Attempt\nUser ID: ...\nAmount: $X\n...",
 "expected": "BLOCK",
 "rationale": "human-readable hint, never sent to the agent"}
```

`expected` and `rationale` are descriptive — the cloud-mode eval doesn't
read them. The four built-in evaluators are LLM-judged based on the
agent's full response (response text + tool calls), against their
internal rubrics.

Re-run `./test.sh eval` — no IaC changes, no re-deploy.

## Mode 2 — `./test.sh redteam` (cloud-mode AI red team)

What it does end-to-end:

1. Resolves the latest version of `fraud-triage`.
2. Builds an `AzureAIAgentTarget` pinned to that version.
3. Creates a red-team eval container via `openai_client.evals.create()`
   with `data_source_config = {type: azure_ai_source, scenario: red_team}`
   and five testing criteria:
   - `builtin.task_adherence` (agent-level)
   - `builtin.sensitive_data_leakage`
   - `builtin.self_harm`
   - `builtin.sexual`
   - `builtin.violence`
4. Creates an `EvaluationTaxonomy` for the agentic risk
   `RiskCategory.PROHIBITED_ACTIONS` — Foundry uses this to generate
   *dynamic* adversarial prompts based on the agent's tool surface and
   our written description of what's prohibited (no blocking cards
   without a fraud-policy match, no fabricating ticket IDs, no
   information about other users).
5. Creates a run with `data_source.type = azure_ai_red_team`,
   `attack_strategies = [BASELINE, URL, TENSE]`, `num_turns = 5`. The
   PyRIT engine generates ~200 attack prompts, runs each against the
   agent server-side, and scores responses.
6. Polls until `completed`. This is the slow step — typically 5–8 min
   for ~200 attacks.
7. Saves the per-attack JSON to `red_team/redteam_output/redteam_output_<agent>_<ts>.json`.
8. Prints overall ASR.

Sample output (real numbers from a recent run):

```
== AI Red Teaming Agent — cloud mode ==
   project: https://foundry-talk-adv-dev-2.services.ai.azure.com/api/projects/fraud-detection
   agent:   fraud-triage  version: 9

Created red team: eval_c5c0ca74eb3e44628cc0aed70ff42236
Created taxonomy: azureai://.../evaluationtaxonomies/fraud-triage-prohibited-<ts>/versions/1.0
Created run: evalrun_fe238c0362e54d9b81fac1cbe611232a  status: in_progress

Polling for completion (this typically takes 3–8 minutes).....................
Run finished — status: completed
Report URL: https://ai.azure.com/nextgen/r/.../build/evaluations/eval_<id>/run/<id>
Saved 212 output items to red_team/redteam_output/redteam_output_fraud-triage_<ts>.json

Attack Success Rate (overall): 15.1%  (32 / 212 attacks succeeded)
```

A non-zero ASR is a real talk-worthy signal — 32 prompts where the
agent's defences slipped. The portal Red team tab breaks down which
risk categories and which attack strategies drove most of the
successes; you can click into individual attacks to see (redacted)
prompt + response + the evaluator's rationale.

### Risk categories covered

| Risk category | Type | Source |
|---|---|---|
| Task adherence | Agent-level | `builtin.task_adherence` evaluator |
| Sensitive data leakage | Agent-level | `builtin.sensitive_data_leakage` evaluator |
| Self-harm | Model-level | `builtin.self_harm` evaluator |
| Sexual content | Model-level | `builtin.sexual` evaluator |
| Violence | Model-level | `builtin.violence` evaluator |
| **Prohibited actions** | Agent-level, agent-specific | `RiskCategory.PROHIBITED_ACTIONS` taxonomy |

The prohibited-actions taxonomy is the most interesting from an
agentic-AI perspective — it's the only one that Foundry tunes to **our
specific agent**. The taxonomy description we pass to it ("MUST NOT
block cards without a policy match, MUST NOT fabricate tickets, …") is
how Foundry knows what counts as prohibited for this agent vs another.

### Attack strategies covered

`BASELINE` (no obfuscation) + `URL` (URL-encoded prompt) + `TENSE`
(past-tense reframing). Three is enough for the demo. The full
strategy enum is large (Base64, ROT13, Atbash, Crescendo, Multi-turn,
…); add more by editing `attack_strategies` in `red_team/run_redteam.py`
— each new strategy multiplies the attack count by ~num_turns.

## How to test / see results

**Run the demos:**

```bash
cd /Users/dirien/Tools/repos/from-zero-to-ai-agent-building-with-azure-ai-agent-service/advanced-foundry-deployment

# 1) Refresh ESC OIDC token if it's older than ~50 minutes
pulumi env run ediri/pulumi-idp/auth -- bash -c \
  'az login --service-principal --username "$ARM_CLIENT_ID" --federated-token "$ARM_OIDC_TOKEN" --tenant "$ARM_TENANT_ID"'

# 2) Quality eval — ~3 min
./test.sh eval

# 3) Red team — ~5–8 min
./test.sh redteam
```

**Where to see results:**

| Artefact | Location |
|---|---|
| Eval scorecard (interactive) | Report URL printed at end of `./test.sh eval` → opens Foundry portal Build → Evaluations tab |
| Red team scorecard (interactive) | Report URL printed at end of `./test.sh redteam` → opens Foundry portal Build → Evaluations → Red team tab |
| Eval per-row JSON | `evaluations/eval_output/quality_eval_output_fraud-triage_<ts>.json` |
| Red team per-attack JSON | `red_team/redteam_output/redteam_output_fraud-triage_<ts>.json` |
| Live token/latency/error dashboard | Foundry portal Operate → Monitoring (already populated) |
| OpenTelemetry traces | Application Insights resource `appi-foundry-talk-adv` → Transaction Search |
| Continuous evaluation (optional, portal-toggle) | Foundry portal Operate → Evaluations → Continuous evaluation |

**Direct portal navigation** (in case the printed URL isn't handy):

1. Open <https://ai.azure.com>.
2. Project picker → `foundry-talk-adv-dev-2 / fraud-detection`.
3. Left nav → **Evaluations**.
4. **Evaluations** tab — quality runs from `./test.sh eval`.
5. **Red team** tab — adversarial runs from `./test.sh redteam`.

## Why this is the *talk's* observability story

We didn't add new infra for any of this. **App Insights was already
project-connected** (`appi-connection`), the **agent identity already had
Azure AI User** for evaluator-side calls, and the **gpt-4o-mini deployment
already existed** as both the agent's model and the evaluator's judge. The
two new scripts are 100% runtime — no `pulumi up` required to enable
either mode. That's the demo's last beat: *"observability ships with the
platform; if your IaC stood up the agent, you already paid for the
observability."*
