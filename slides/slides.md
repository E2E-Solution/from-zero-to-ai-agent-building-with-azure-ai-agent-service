---
# slidev config
theme: ./theme-foundry
title: From Prompt Agent to Production — AI Agents on Azure AI Foundry
info: |
  Slidev deck for the Foundry talk. Feature-first narrative:
  declarative-vs-native agents, Guardrails, MCP, AI Gateway, Memory,
  Observability. Demo repo:
  https://github.com/dirien/from-zero-to-ai-agent-building-with-azure-ai-agent-service
class: text-center
drawings:
  persist: false
mdc: true
colorSchema: dark
canvasWidth: 1920
aspectRatio: 16/9
highlighter: shiki
lineNumbers: false
fonts:
  sans: 'Inter'
  mono: 'JetBrains Mono'
  provider: google
defaults:
  layout: default
---

<div class="h-full flex flex-col justify-center items-center gap-6">
  <div class="foundry-caption text-[var(--foundry-azure)]">FROM PROMPT AGENT TO PRODUCTION</div>
  <h1 class="text-6xl leading-tight">AI Agents on Azure AI Foundry</h1>
  <p class="text-[var(--foundry-dim)] text-xl max-w-3xl">
    Declarative agents, native MAF, guardrails, MCP, AI Gateway — what the platform gives you, what you still write, and when each wins.
  </p>
  <div class="foundry-footer justify-between !bottom-8">
    <span>Engin Diri</span>
    <span class="text-[var(--foundry-azure)]">dirien/foundry-talk</span>
  </div>
</div>

<!--
Cover. 30s hook: "Same fraud-detection agent evolves through three stages —
local → declarative → code-first container. The deck is about what Foundry
gives you for free vs what you still own."
-->

---

# The story we're telling

<div class="grid grid-cols-2 gap-8 mt-4">
  <FraudAlert />
  <div class="foundry-card foundry-card--azure flex flex-col justify-center">
    <div class="foundry-caption text-[var(--foundry-azure)]">THE IMPOSSIBLE</div>
    <p class="mt-2 text-xl leading-snug">
      London at <span class="text-[var(--foundry-gold)] font-semibold">09:00</span>.
      Tokyo at <span class="text-[var(--foundry-vermillion)] font-semibold">09:15</span>.
    </p>
    <p class="mt-4 text-[var(--foundry-dim)] text-[0.95rem]">
      ~9,600&nbsp;km. 15&nbsp;minutes. One customer. No scheduled Mach-38 flights.
      The agent needs to see this, reason about it, and act — before the charge settles.
    </p>
  </div>
</div>

<div class="foundry-footer">
  <span>Stage 1 · local-prototype/</span>
  <span>Scenario anchor — same for Bedrock + Foundry talks</span>
</div>

<!--
Narrative hook. Keep it to 60s. The audience now has a concrete agent job
they care about. Don't jump to architecture yet.
-->

---

# The problem with "just an LLM"

<div class="grid grid-cols-3 gap-6 mt-6">
  <FeatureCard label="MODEL ALONE" accent="gold">
    <div class="text-[var(--foundry-ink)] font-semibold mb-2">Gets you text.</div>
    <ul class="text-[var(--foundry-dim)] text-sm leading-relaxed list-disc pl-4">
      <li>No tool dispatch</li>
      <li>No memory across sessions</li>
      <li>No safety policy</li>
      <li>No rate limiting</li>
      <li>No audit trail</li>
    </ul>
  </FeatureCard>

  <FeatureCard label="PRODUCTION AGENT NEEDS" accent="azure">
    <ul class="text-[var(--foundry-ink)] text-sm leading-relaxed list-disc pl-4">
      <li>Tools (local + remote + MCP)</li>
      <li>Memory (short-term + long-term)</li>
      <li>Guardrails (RAI + Content Safety)</li>
      <li>Governance (rate limits + quotas)</li>
      <li>Observability (traces + evals)</li>
      <li>Identity (managed, no shared secrets)</li>
    </ul>
  </FeatureCard>

  <FeatureCard label="WHAT FOUNDRY SHIPS" accent="teal">
    <div class="text-[var(--foundry-ink)] font-semibold mb-2">All of it, as primitives.</div>
    <p class="text-[var(--foundry-dim)] text-sm leading-relaxed">
      Not an SDK. Not a pattern. First-class ARM resources + a Responses API.
      You pick <em>how much</em> of the loop you own.
    </p>
  </FeatureCard>
</div>

<div class="foundry-footer">
  <span>The rest of this deck is what each of those primitives looks like, in code.</span>
  <span></span>
</div>

---

# Foundry = platform, not endpoint

<div class="mt-4">
  <SixPillars />
</div>

<div class="mt-6 foundry-card text-[0.95rem] text-[var(--foundry-dim)]">
  <span class="text-[var(--foundry-ink)] font-semibold">Two planes share one RP</span>
  (<code class="text-[var(--foundry-azure)]">Microsoft.CognitiveServices</code>):
  the <span class="text-[var(--foundry-azure)]">control plane</span> — provisioning, SKU, RBAC — runs through ARM and <code>pulumi-azure-native</code>.
  The <span class="text-[var(--foundry-teal)]">data plane</span> — files, vector stores, agents, memory, responses —
  runs through <code>https://&lt;subdomain&gt;.services.ai.azure.com</code> and the bridged <code>dirien/azurefoundry</code> provider.
</div>

<!--
Doc refs for speaker notes:
- https://learn.microsoft.com/en-gb/azure/foundry/
- https://learn.microsoft.com/en-us/azure/foundry/agents/overview
- https://learn.microsoft.com/en-us/azure/foundry/concepts/ai-red-teaming-agent
- https://learn.microsoft.com/en-us/azure/foundry/agents/concepts/what-is-foundry-iq
-->

---

# Declarative vs Native — the choice

<ChoiceColumns
  left-title="Declarative prompt agent"
  left-subtitle="FOUNDRY HOSTS THE LOOP"
  right-title="Native MAF agent"
  right-subtitle="YOU HOST THE LOOP"
>
  <template #left>
    <ul class="text-sm leading-relaxed list-disc pl-4 text-[var(--foundry-ink)]">
      <li>Instructions + JSON-schema tools + vector store declared as IaC</li>
      <li>Foundry dispatches tool calls (function, file_search, mcp, memory_search)</li>
      <li>Invoked via Responses API + <code>agent_reference</code></li>
      <li>Goes through <span class="text-[var(--foundry-teal)]">AI Gateway</span> when associated</li>
      <li class="text-[var(--foundry-dim)]">audit-friendly · low-code · Foundry-managed</li>
    </ul>
  </template>
  <template #right>
    <ul class="text-sm leading-relaxed list-disc pl-4 text-[var(--foundry-ink)]">
      <li>You write Python/.NET — <code>agent_framework.Agent</code></li>
      <li>You own the loop, tools, middleware, memory</li>
      <li>Deploy anywhere — ACA, Functions, AKS</li>
      <li>Model calls go via <code>FoundryChatClient</code>; tool calls are yours</li>
      <li class="text-[var(--foundry-dim)]">portable · custom dispatch · code-first</li>
    </ul>
  </template>
</ChoiceColumns>

<div class="mt-5 foundry-card text-[0.95rem] leading-relaxed">
  <span class="foundry-caption text-[var(--foundry-gold)]">OUR STAGE 3</span>
  ships <span class="text-[var(--foundry-azure)]">both</span> side by side — a MAF container on ACA
  <em>and</em> a declarative <code>fraud-gateway-agent</code> sharing the same model, MCP server, and memory store.
  Pick one based on your trade-off, or run both.
</div>

<!--
Speaker-note reminder: control plane / data plane split landed on slide 3;
here we're orthogonal to that — it's about who runs the agent loop.
-->

---

# Guardrails as a platform feature

<div class="grid grid-cols-2 gap-6 mt-4">
  <div>
    <FeatureCard label="RAI POLICY · deployment scope" accent="red">
      <ul class="text-sm leading-relaxed list-disc pl-4 text-[var(--foundry-ink)]">
        <li>HIGH filters on Hate · Sexual · Violence · Self-harm</li>
        <li>Jailbreak + Indirect-Attack blocks</li>
        <li>Protected-Material detection</li>
        <li>Custom blocklists</li>
      </ul>
    </FeatureCard>

    <div class="mt-4">
      <FeatureCard label="PLUS" accent="teal">
        <ul class="text-sm leading-relaxed list-disc pl-4 text-[var(--foundry-ink)]">
          <li><b>Content Safety</b> service for non-agent flows</li>
          <li><b>Prompt Shields</b> — injection + jailbreak defence</li>
          <li><b>AI Red Teaming Agent</b> (preview) — adversarial eval</li>
        </ul>
      </FeatureCard>
    </div>
  </div>

  <div class="foundry-card foundry-card--red">
    <div class="foundry-caption text-[var(--foundry-vermillion)] mb-3">WIRING · 10 LINES OF IaC</div>

<<< @/snippets/rai-policy.py {all|3|6-11}

  </div>
</div>

<!--
RAI policy attaches to the model deployment. Bedrock Guardrails parity.
Speaker-note refs:
- https://learn.microsoft.com/en-us/azure/ai-services/content-safety/overview
- https://learn.microsoft.com/en-us/azure/foundry/concepts/ai-red-teaming-agent
-->

---

# MCP, first-class

**Hosted catalog** at `mcp.ai.azure.com` — Microsoft ships Azure DevOps MCP, MCP-Memory, GitHub MCP, etc.

**Custom domain tools** (our fraud risk scorer) — self-host on ACA or Azure Functions. Microsoft's own docs prescribe this — it's the recommended pattern, not a workaround.

**Auth** — `ProjectConnection(authType="AAD")`. The project MI mints the bearer; no shared secrets.

Declarative IaC binding:

<<< @/snippets/mcp-tool-declarative.py {all|2|4-6}

Native MAF, two lines:

<<< @/snippets/mcp-tool-maf.py

<!--
Ref: https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/model-context-protocol
-->

---

# AI Gateway — governance for agents

What the gateway gives you: per-project TPM/RPM + token quotas · IP filters · correlation IDs · audit logs · multi-provider model routing via **Model Router** · governance for MCP tools dispatched by Foundry-hosted agents (preview).

<<< @/snippets/ai-gateway-connection.py {all|7-10}

**Live**: `./test.sh gateway-governed` → 12 concurrent requests → APIM policy returns **429 Too Many Requests** on the overshoot. The MAF-container path is unaffected because it bypasses the gateway entirely — exactly the trade-off from slide 4.

<!--
Refs:
- https://learn.microsoft.com/en-us/azure/foundry/configuration/enable-ai-api-management-gateway-portal
- https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/governance
- https://journeyofthegeek.com/2026/03/09/microsoft-foundry-apim-and-model-gateway-connections-part-2/
-->

---

# Memory, managed

`MemoryStoreV2` — Cosmos-backed, per-user scope isolation. Chat model extracts; embedding model retrieves. User-profile memories + chat summaries.

**Four-step flow**: store events per user → extract facts (gpt-4o-mini) → consolidate + dedupe → retrieve by embedding.

Declarative binding:

<<< @/snippets/memory-search-tool.py

Native MAF `ContextProvider`:

<<< @/snippets/memory-provider.py

Demo: `./test.sh longterm-fresh` — cross-session recall after 30 s.

<!--
Ref: https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/microsoft-foundry-unlock-adaptive-personalized-agents-with-user-scoped-persisten/4505622
-->

---

# Observability, built in

<div class="grid grid-cols-2 gap-6 mt-4">
  <div>
    <div class="foundry-card foundry-card--azure">
      <div class="foundry-caption text-[var(--foundry-azure)] mb-3">TRACING — OTEL gen_ai</div>
      <ul class="text-sm leading-relaxed list-disc pl-4 text-[var(--foundry-ink)]">
        <li>Spans follow OTEL <code>gen_ai</code> semantic conventions</li>
        <li><code>gen_ai.provider.name = "microsoft.foundry"</code></li>
        <li>Surfaces in Foundry Portal · App Insights · Azure Monitor</li>
      </ul>
    </div>

    <div class="mt-4 foundry-card foundry-card--teal">
      <div class="foundry-caption text-[var(--foundry-teal)] mb-3">EVALUATORS · QUALITY DRIFT</div>
      <ul class="text-sm leading-relaxed list-disc pl-4 text-[var(--foundry-ink)]">
        <li>Sampled live traffic · offline eval sets</li>
        <li>Alerts on safety / groundedness drift</li>
        <li>Dashboards in Foundry portal</li>
      </ul>
    </div>
  </div>

  <div class="foundry-card foundry-card--purple">
    <div class="foundry-caption text-[var(--foundry-purple)] mb-3">TWO LINES · CONTAINER</div>

<<< @/snippets/otel-one-liner.py {all|1-2|4-6|8}

  </div>
</div>

<!--
Refs:
- https://learn.microsoft.com/en-us/azure/foundry/observability/how-to/trace-agent-setup
- https://learn.microsoft.com/en-us/azure/foundry/observability/how-to/evaluate-agent
-->

---
layout: default
---

# Three stages, one journey

<div class="mt-2">
  <StageMatrix />
</div>

<div class="grid grid-cols-2 gap-6 mt-6">
  <div class="foundry-card foundry-card--gold">
    <div class="foundry-caption text-[var(--foundry-gold)] mb-3">AWS ↔ AZURE MAP</div>
    <table class="text-sm w-full">
      <tbody>
        <tr><td class="py-1 pr-4 text-[var(--foundry-dim)]">Strands SDK</td><td>MAF</td></tr>
        <tr><td class="py-1 pr-4 text-[var(--foundry-dim)]">AgentCore Runtime</td><td>ACA + MAF / Agent Service</td></tr>
        <tr><td class="py-1 pr-4 text-[var(--foundry-dim)]">Bedrock Guardrails</td><td>RAI Policy + Content Safety</td></tr>
        <tr><td class="py-1 pr-4 text-[var(--foundry-dim)]">AgentCore Memory</td><td>MemoryStoreV2 + FoundryMemoryProvider</td></tr>
        <tr><td class="py-1 pr-4 text-[var(--foundry-dim)]">AgentCore Gateway</td><td>FastMCP + ProjectConnection + AI Gateway</td></tr>
        <tr><td class="py-1 pr-4 text-[var(--foundry-dim)]">CloudWatch + X-Ray</td><td>App Insights + OTEL</td></tr>
        <tr><td class="py-1 pr-4 text-[var(--foundry-dim)]">Cognito (Gateway auth)</td><td>Entra + Managed Identity</td></tr>
      </tbody>
    </table>
  </div>

  <div class="foundry-card foundry-card--azure">
    <div class="foundry-caption text-[var(--foundry-azure)] mb-3">TAKEAWAYS</div>
    <ul class="text-sm leading-relaxed list-disc pl-4 text-[var(--foundry-ink)]">
      <li><b>Declarative</b> when the loop is stable; <b>MAF</b> when you need to own dispatch.</li>
      <li>Guardrails, MCP, Memory, Gateway, Observability are <b>primitives</b>, not patterns.</li>
      <li>Pulumi two-provider rule — azure-native + dirien/azurefoundry — covers all of it.</li>
      <li>Same fraud scenario, two clouds: the platform primitives are finally first-class on both.</li>
    </ul>
  </div>
</div>

<div class="foundry-footer">
  <span>github.com/dirien/from-zero-to-ai-agent-building-with-azure-ai-agent-service</span>
  <span class="text-[var(--foundry-azure)]">Thanks!</span>
</div>
