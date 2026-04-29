# Stage 1 — Local prototype (hosted-agent local validation)

Fraud-detection agent running on your laptop with **Microsoft Agent Framework
(MAF)** + **Foundry Local**, served behind the **Foundry hosted-agent protocol
library** (`agent-framework-foundry-hosting` → `azure-ai-agentserver-responses`).
This is the [recommended local-validation step](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/deploy-hosted-agent#package-and-test-your-agent-locally)
before containerising the agent and pushing it to Foundry as a hosted agent —
the server speaks the **exact same Responses protocol on port 8088** that
Foundry's runtime expects in production.

No Azure account, no network calls — the model and the orchestration loop both
run on this machine.

## What it does

A two-process flow:

* **`server.py`** — wraps the MAF agent in `ResponsesHostServer(...)` and
  exposes `POST /responses` + `GET /readiness` on `http://localhost:8088`.
* **`demo_simulation.py`** — HTTP client. Polls `/readiness`, then POSTs the
  canonical fraud alert to `/responses` and prints the verdict.

The agent itself takes a transaction alert for John Doe (London → Tokyo, 15 min
apart, $2000 electronics) and:

1. Calls `get_user_profile(user_123)` → returns home location + last txn
2. Calls `get_recent_transactions(user_123)` → returns last txn time + place
3. Reasons about impossible travel + unusual amount + high-risk merchant
4. Calls `block_credit_card(user_123, reason)` → prints the action banner
5. Emits a verdict line

## Tools

| Tool | Purpose |
|------|---------|
| `get_user_profile()` | Home location + account status |
| `get_recent_transactions()` | Last known transaction time + place |
| `block_credit_card()` | Blocks the card and opens a fraud ticket |

## Setup — exactly the steps that worked

These are the commands actually run during the build, not idealised
instructions. Recreate them on a fresh laptop and the demo works end-to-end.

### 1. Install Foundry Local

```bash
brew tap microsoft/foundrylocal
brew install foundrylocal
```

(Other platforms: `winget install Microsoft.FoundryLocal` on Windows;
`.deb`/`.rpm` from <https://github.com/microsoft/Foundry-Local/releases>.)

Verify the service started:

```bash
foundry service status
# 🟢 Model management service is running on http://127.0.0.1:<port>/openai/status
```

### 2. Pre-download a tool-capable model

The model **must** be marked `chat, tools` in `foundry model list`. Verified:

| Model | Size (GPU) | Tools? | Notes |
|---|---|---|---|
| `phi-4-mini` | 3.7 GB | nominally yes | Narrates tool use ("I would call get_user_profile…") instead of actually emitting tool calls. Don't use for this demo. |
| `qwen2.5-1.5b` | 1.5 GB | yes | Tool calls fire but reasoning quality is too thin; verdict often wrong. |
| `qwen2.5-7b` | 5.2 GB | **yes — what we use** | Reliable tool calling and solid reasoning. ~5 GB download, fits comfortably on Apple Silicon / NVIDIA. |

```bash
foundry model download qwen2.5-7b
foundry cache list
# 💾 qwen2.5-7b   qwen2.5-7b-instruct-generic-gpu:4
```

### 3. Install Python deps + run

`run.sh` boots `server.py` in the background, polls `/readiness`, then runs the
demo client against it. The server stays up only for the duration of the
script — kill it explicitly (`Ctrl-C`) when developing interactively.

```bash
cd local-prototype
./run.sh
```

Two-terminal flow (matches what you'd do when developing the container):

```bash
# Terminal 1 — server
uv sync
uv run python -u server.py

# Terminal 2 — client
curl -s http://localhost:8088/readiness
uv run python -u demo_simulation.py
# or hit it with raw curl:
curl -s -X POST http://localhost:8088/responses \
  -H 'Content-Type: application/json' \
  -d '{"input":"ALERT: ...","stream":false}' | jq
```

Override the model:

```bash
FOUNDRY_LOCAL_MODEL=qwen2.5-7b ./run.sh
```

## Lessons learned (slide-worthy)

These are the things we burned wall-clock figuring out. They belong in the talk
as concrete "here's what bites you" notes — not glossed over.

### 1. `FoundryLocalClient` is broken for tool calls (as of Apr 2026)

`agent_framework.foundry.FoundryLocalClient` does not currently invoke tools
when the underlying model returns OpenAI tool calls. Confirmed via Microsoft's
own community blog: <https://devblogs.microsoft.com/agent-framework/from-local-models-to-agent-workflows-building-a-deep-research-solution-with-microsoft-agent-framework-on-microsoft-foundry-local/>.

Symptom: agent runs, model emits text like
``<tool_call>{"name":"get_user_profile",...}</tool_call>``, but the Python
function never executes. The model hallucinates the response and continues.

**Workaround we use:** generic `OpenAIChatCompletionClient` with `base_url`
pointed at Foundry Local's endpoint (resolved by `FoundryLocalManager`).

```python
from agent_framework.openai import OpenAIChatCompletionClient
from foundry_local import FoundryLocalManager

manager = FoundryLocalManager("qwen2.5-7b")
client = OpenAIChatCompletionClient(
    model=manager.get_model_info("qwen2.5-7b").id,
    base_url=manager.endpoint,                 # http://127.0.0.1:<port>/v1
    api_key="not-needed",                      # localhost, no auth
)
```

Note: `OpenAIChatClient` (without "Completion" in the name) defaults to OpenAI's
new **Responses API** which Foundry Local does not implement → 404. Stick with
`OpenAIChatCompletionClient`.

### 2. Small local models need imperative prompts, not advisory ones

A polite system prompt like *"if fraud indicators are present, call
block_credit_card"* gets read as analysis guidance — the model gathers data via
tools, writes a thorough analysis, then **stops without acting**. It treats the
instruction as a thing it could do, not a thing it must do.

What works: a numbered procedure with **STEP** labels and **MUST** verbs, plus
an explicit "do NOT end with analysis only" final line. See `agent.py` for the
exact prompt that fires `block_credit_card` reliably.

This is much less of an issue with frontier models (GPT-4o-class), but Stage 1
runs on a 7B local model — without the directive prompt, the demo silently
no-ops the action step.

### 3. Foundry Local API quirks

- Endpoint is `http://127.0.0.1:<dynamic-port>/v1/chat/completions`, **not**
  `/openai/v1/...` (that path 404s). Use `FoundryLocalManager.endpoint` to get
  the right URL.
- The `foundry cache list` CLI sometimes returns "No models cached on device"
  even when models clearly exist on disk under `~/.foundry/cache/models/`.
  Service-state cache lag, not actual data loss. Trust `du` over `cache list`.
- The model ID for the OpenAI-style call is the resolved
  `qwen2.5-7b-instruct-generic-gpu:4` form, **not** the alias `qwen2.5-7b`.
  `FoundryLocalManager.get_model_info(alias).id` returns the right one.

### 4. Why we didn't use `phi-4-mini`

Listed as `chat, tools` capable in `foundry model list`, and the docs use it as
the canonical example. In practice the 4B model is too small to reliably emit
structured tool calls — it consistently described what it would do instead of
calling the function. We tried it; tools never fired.

### 5. `uv` quirks

`agent-framework-foundry-local` is a pre-release (1.0.0bxxxxxxx). Allow
prereleases globally for this project:

```toml
[tool.uv]
prerelease = "allow"
```

## What's wired together

```
┌────────────────────────┐  POST /responses     ┌────────────────────────────────┐
│ demo_simulation.py     │─────────────────────▶│ server.py                      │
│  GET  /readiness       │                      │  ResponsesHostServer(agent)    │
│  POST /responses       │◀─────────────────────│   ├─ /responses  (Responses)   │
│       (HTTP client)    │                      │   └─ /readiness  (health)      │
└────────────────────────┘                      │  port 8088                     │
                                                └──────────────┬─────────────────┘
                                                               │ Agent (MAF)
                                                               │  client = OpenAI-
                                                               │   ChatCompletionClient
                                                               │  tools  = [get_user_profile,
                                                               │            get_recent_transactions,
                                                               │            block_credit_card]
                                                               ▼
                                                http://127.0.0.1:<port>/v1
                                                               │
                                                ┌──────────────▼─────────────────────┐
                                                │ Foundry Local                      │
                                                │  qwen2.5-7b-instruct-generic-gpu:4 │
                                                └────────────────────────────────────┘
```

`ResponsesHostServer` (from `agent-framework-foundry-hosting`) sits in front of
the MAF `Agent` and translates between the **Responses protocol** Foundry
expects and MAF's `Agent.run()` loop. Tool calls (Python functions) fire
exactly as they would on the laptop, but the request/response wire format is
identical to what Foundry's hosted runtime serves.

## Verified-working invocation

Last successful run (with the directive prompt + qwen2.5-7b, via the
`ResponsesHostServer` on port 8088):

```
--- WAITING FOR LOCAL HOSTED-AGENT SERVER (http://localhost:8088) ---
Server ready.
--- INCOMING EVENT STREAM ---
ALERT: New Transaction Attempt
User ID: user_123  Amount: $2000  Merchant: Electronics Store
Location: Tokyo, Japan  Time: 09:15

AGENT ACTIVATED. POST /responses...
{"name": "get_user_profile", "arguments": {"user_id": "user_123"}}
{"name": "get_recent_transactions", "arguments": {"user_id": "user_123"}}
The user's home location is London, UK, and their last transaction was in
London at 09:00. Given that the new transaction is in Tokyo, Japan, it is
impossible for the user to have traveled there in the short time between
transactions. Additionally, the transaction amount of $2000 is unusually
high for this user. The merchant is an electronics store, which is a
high-risk category for fraud.
{"name": "block_credit_card", "arguments": {"user_id": "user_123",
 "reason": "High-risk transaction in Tokyo from London; unusual amount for user."}}

[ACTION] BLOCKING CARD for user_123. REASON: High-risk transaction...

DECISION: BLOCK CARD FOR SUSPICIOUS ACTIVITY.
--- ANALYSIS COMPLETE ---
```

Server-side log at the same time:

```
azure.ai.agentserver: AgentServerHost starting on 0.0.0.0:8088
azure.ai.agentserver: Host options: protocols=azure-ai-agentserver-core/2.0.0b3,
                     azure-ai-agentserver-responses/1.0.0b5
azure.ai.agentserver: 127.0.0.1 "GET  /readiness 1.1" 200
azure.ai.agentserver: 127.0.0.1 "POST /responses  1.1" 200 in ~17s
agent_framework: Function get_user_profile succeeded.
agent_framework: Function get_recent_transactions succeeded.
agent_framework: Function block_credit_card succeeded.
```

Same protocol library version (`azure-ai-agentserver-responses/1.0.0b5`) runs
inside Stage 3's hosted-agent containers on Foundry — local validation here
catches contract mismatches before they hit the cloud.

## Why Foundry Local + the hosted-agent protocol library for Stage 1

Three reasons:

1. **No Azure dependency.** Stage 1 runs on a clean laptop with zero cloud
   resources, full stop. Same parity as the AWS Bedrock companion talk's
   `local-prototype` (which calls Bedrock APIs but creates no infra).
2. **Same `Agent + ChatClient` abstraction across all three stages.** Only the
   client implementation swaps:
   - Stage 1 → `OpenAIChatCompletionClient` against Foundry Local
   - Stage 2 → declarative `prompt` agent in cloud Foundry (no client at all
     — Foundry hosts the loop)
   - Stage 3 → MAF agent containerised as a Foundry **hosted agent**, talking
     to `FoundryChatClient` against cloud
3. **Identical Responses protocol surface as production.** `server.py` runs the
   same `ResponsesHostServer` from `agent-framework-foundry-hosting` that
   Stage 3's hosted agents use. Endpoints (`/responses`, `/readiness`), port
   (`8088`), and on-the-wire payload shape match exactly — fixing a contract
   bug locally is free; fixing it after `pulumi up` costs an ACR push and a
   2–5 min hosted-agent warm-up cycle.

## References

Sources we relied on while debugging Stage 1. Worth keeping for slide
preparation and future "did this get fixed yet?" checks.

### `FoundryLocalClient` tool-call workaround (the big one)

- **Microsoft Agent Framework devblog — Deep Research on Foundry Local**
  <https://devblogs.microsoft.com/agent-framework/from-local-models-to-agent-workflows-building-a-deep-research-solution-with-microsoft-agent-framework-on-microsoft-foundry-local/>
  Documents the Qwen-text-vs-OpenAI-structured tool-call mismatch and shows
  the workaround pattern (use a generic chat client, not `FoundryLocalClient`).
- **Mirror of the same post on Semantic Kernel devblog**
  <https://devblogs.microsoft.com/semantic-kernel/from-local-models-to-agent-workflows-building-a-deep-research-solution-with-microsoft-agent-framework-on-microsoft-foundry-local/>
- **Microsoft Tech Community — real-world automation with Foundry Local + MAF**
  <https://techcommunity.microsoft.com/blog/azuredevcommunityblog/building-real-world-ai-automation-with-foundry-local-and-the-microsoft-agent-fra/4501898>
- **Tech Community — function calling with small language models in Foundry Local**
  <https://techcommunity.microsoft.com/blog/educatordeveloperblog/advanced-function-calling-and-multi-agent-systems-with-small-language-models-in-/4481180>
- **GitHub issue #3674 — Integrate directly with Foundry Tools from any chat client**
  <https://github.com/microsoft/agent-framework/issues/3674>
- **GitHub issue #2963 — `FoundryLocalAgent` works only with `RunAsync` (not streaming)**
  <https://github.com/microsoft/agent-framework/issues/2963>

### Microsoft Agent Framework basics

- **MAF overview** <https://learn.microsoft.com/en-us/agent-framework/overview/>
- **Your first agent (Python)**
  <https://learn.microsoft.com/en-us/agent-framework/get-started/your-first-agent>
- **Agent types — prompt vs container_app vs workflow**
  <https://learn.microsoft.com/en-us/agent-framework/user-guide/agents/agent-types/>
- **MAF v1.0 launch blog** <https://devblogs.microsoft.com/agent-framework/microsoft-agent-framework-version-1-0/>
- **GitHub source** <https://github.com/microsoft/agent-framework>
- **PyPI** <https://pypi.org/project/agent-framework/>

### Foundry Local

- **Provider docs (Python pivot)**
  <https://learn.microsoft.com/en-us/agent-framework/agents/providers/foundry-local>
- **Install instructions** <https://learn.microsoft.com/en-us/azure/ai-foundry/foundry-local/install>
- **Foundry Local releases (Linux .deb / .rpm + Windows installer)**
  <https://github.com/microsoft/Foundry-Local/releases>

### AWS comparison talk (companion repo)

- <https://github.com/dirien/from-works-on-my-machine-to-production-ready-ai-agents-with-amazon-bedrock-agent-core>

### MAF ↔ Bedrock AgentCore conceptual mapping

- **AgentCore Runtime** <https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agents-tools-runtime.html>
- **Foundry hosted (container_app) agents**
  <https://learn.microsoft.com/en-us/azure/foundry/agents/concepts/hosted-agents?view=foundry>
