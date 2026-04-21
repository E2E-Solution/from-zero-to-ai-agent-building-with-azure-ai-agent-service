<script setup lang="ts">
const rows = [
  { feature: "Orchestrator",    s1: "MAF, local",                            s2: "Foundry (declarative)",                s3: "MAF container + declarative" },
  { feature: "Guardrails",      s1: "System prompt",                         s2: "RAI policy + Content Safety",           s3: "RAI policy + Red Teaming" },
  { feature: "Memory",          s1: "In-process dict",                       s2: "Vector store (fraud-policies)",         s3: "MemoryStoreV2 (Cosmos-backed)" },
  { feature: "Tools",           s1: "Plain Python functions",                s2: "JSON-schema functions + file_search",   s3: "FastMCP + declarative + memory_search" },
  { feature: "AI Gateway",      s1: "—",                                     s2: "—",                                    s3: "APIM v2 (models + MCP preview)" },
  { feature: "Observability",   s1: "stdout",                                s2: "Portal Traces + OTEL",                 s3: "App Insights + OTEL gen_ai" },
  { feature: "Deploy target",   s1: "Foundry Local (laptop)",                s2: "Foundry Agent Service",                 s3: "ACA + Foundry Agent Service" },
];
</script>

<template>
  <table class="w-full text-sm">
    <thead>
      <tr class="foundry-caption text-left">
        <th class="pb-2 pr-4 font-semibold"></th>
        <th class="pb-2 pr-4 font-semibold" style="color: var(--foundry-azure)">Stage 1 — Local</th>
        <th class="pb-2 pr-4 font-semibold" style="color: var(--foundry-teal)">Stage 2 — Declarative</th>
        <th class="pb-2 pr-4 font-semibold" style="color: var(--foundry-purple)">Stage 3 — MAF + Governed</th>
      </tr>
    </thead>
    <tbody>
      <tr
        v-for="(row, i) in rows"
        :key="row.feature"
        :class="i % 2 === 0 ? '' : 'bg-[color:var(--foundry-card)]'"
      >
        <td class="py-2 pr-4 font-semibold" style="color: var(--foundry-ink)">{{ row.feature }}</td>
        <td class="py-2 pr-4" style="color: var(--foundry-dim)">{{ row.s1 }}</td>
        <td class="py-2 pr-4" style="color: var(--foundry-dim)">{{ row.s2 }}</td>
        <td class="py-2 pr-4" style="color: var(--foundry-ink)">{{ row.s3 }}</td>
      </tr>
    </tbody>
  </table>
</template>
