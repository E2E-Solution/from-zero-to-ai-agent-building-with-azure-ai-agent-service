<script setup lang="ts">
const pillars = [
  { label: "Foundry Agent Service", desc: "Hosted declarative agents + hosted MCP catalog", color: "var(--foundry-azure)" },
  { label: "Foundry Control Plane",  desc: "Trustworthy AI · Observability · Red Teaming",     color: "var(--foundry-teal)" },
  { label: "Foundry Models",         desc: "Azure-direct + partner catalog · Model Router",     color: "var(--foundry-gold)" },
  { label: "Foundry IQ",             desc: "Knowledge bases bound to agents",                   color: "var(--foundry-purple)" },
  { label: "Foundry Tools",          desc: "Speech · Vision · Doc Intelligence · Translator",   color: "var(--foundry-vermillion)" },
  { label: "Foundry Local",          desc: "Same SDK, on-device inference",                     color: "var(--foundry-dim)" },
];
</script>

<template>
  <div class="foundry-grid-6">
    <div
      v-for="p in pillars"
      :key="p.label"
      class="foundry-card"
      :style="{ borderColor: `color-mix(in srgb, ${p.color} 60%, var(--foundry-line))` }"
    >
      <div class="foundry-caption" :style="{ color: p.color }">{{ p.label }}</div>
      <div class="mt-2 text-[0.95rem] leading-snug">{{ p.desc }}</div>
    </div>
  </div>
</template>
