<script setup lang="ts">
// Pure SVG so it scales crisply at 1920×1080 and PDF export.
</script>

<template>
  <svg viewBox="0 0 1400 480" class="w-full" style="max-height: 480px">
    <!-- boxes -->
    <g>
      <!-- client -->
      <rect x="20" y="200" width="180" height="80" rx="12" fill="var(--foundry-card)" stroke="var(--foundry-dim)" stroke-width="1.5" />
      <text x="110" y="230" text-anchor="middle" fill="var(--foundry-dim)" font-size="12" font-family="Inter" letter-spacing="2">CLIENT</text>
      <text x="110" y="256" text-anchor="middle" fill="var(--foundry-ink)" font-size="18" font-family="Inter" font-weight="600">invoke_agent.py</text>
    </g>

    <g>
      <!-- Foundry project -->
      <rect x="280" y="180" width="230" height="120" rx="12" fill="var(--foundry-card)" stroke="var(--foundry-azure)" stroke-width="1.5" />
      <text x="395" y="208" text-anchor="middle" fill="var(--foundry-azure)" font-size="12" font-family="Inter" letter-spacing="2">FOUNDRY PROJECT</text>
      <text x="395" y="240" text-anchor="middle" fill="var(--foundry-ink)" font-size="16" font-family="Inter" font-weight="600">fraud-gateway-agent</text>
      <text x="395" y="266" text-anchor="middle" fill="var(--foundry-dim)" font-size="12" font-family="JetBrains Mono">kind=prompt</text>
      <text x="395" y="284" text-anchor="middle" fill="var(--foundry-dim)" font-size="12" font-family="JetBrains Mono">/responses</text>
    </g>

    <g>
      <!-- AI Gateway (APIM) -->
      <rect x="590" y="140" width="260" height="200" rx="12" fill="var(--foundry-card)" stroke="var(--foundry-teal)" stroke-width="2" />
      <text x="720" y="170" text-anchor="middle" fill="var(--foundry-teal)" font-size="12" font-family="Inter" letter-spacing="2">AI GATEWAY · APIM v2</text>
      <text x="720" y="200" text-anchor="middle" fill="var(--foundry-ink)" font-size="18" font-family="Inter" font-weight="600">apim-foundry-talk-adv</text>
      <text x="720" y="230" text-anchor="middle" fill="var(--foundry-dim)" font-size="12" font-family="JetBrains Mono">rate-limit-by-key</text>
      <text x="720" y="250" text-anchor="middle" fill="var(--foundry-dim)" font-size="12" font-family="JetBrains Mono">TPM/RPM · quotas</text>
      <text x="720" y="270" text-anchor="middle" fill="var(--foundry-dim)" font-size="12" font-family="JetBrains Mono">IP filters · audit</text>
      <text x="720" y="300" text-anchor="middle" fill="var(--foundry-vermillion)" font-size="14" font-family="Inter" font-weight="600">→ 429 Too Many Requests</text>
    </g>

    <g>
      <!-- model deployment -->
      <rect x="950" y="60" width="220" height="110" rx="12" fill="var(--foundry-card)" stroke="var(--foundry-gold)" stroke-width="1.5" />
      <text x="1060" y="88" text-anchor="middle" fill="var(--foundry-gold)" font-size="12" font-family="Inter" letter-spacing="2">MODEL</text>
      <text x="1060" y="116" text-anchor="middle" fill="var(--foundry-ink)" font-size="16" font-family="Inter" font-weight="600">gpt-4o-mini</text>
      <text x="1060" y="140" text-anchor="middle" fill="var(--foundry-dim)" font-size="12" font-family="JetBrains Mono">GlobalStandard · 10 TPM</text>
    </g>

    <g>
      <!-- MCP -->
      <rect x="950" y="200" width="220" height="110" rx="12" fill="var(--foundry-card)" stroke="var(--foundry-purple)" stroke-width="1.5" />
      <text x="1060" y="228" text-anchor="middle" fill="var(--foundry-purple)" font-size="12" font-family="Inter" letter-spacing="2">MCP · ACA</text>
      <text x="1060" y="256" text-anchor="middle" fill="var(--foundry-ink)" font-size="16" font-family="Inter" font-weight="600">mcp-risk</text>
      <text x="1060" y="280" text-anchor="middle" fill="var(--foundry-dim)" font-size="12" font-family="JetBrains Mono">FastMCP · 3 tools</text>
    </g>

    <g>
      <!-- Memory -->
      <rect x="950" y="340" width="220" height="110" rx="12" fill="var(--foundry-card)" stroke="var(--foundry-vermillion)" stroke-width="1.5" />
      <text x="1060" y="368" text-anchor="middle" fill="var(--foundry-vermillion)" font-size="12" font-family="Inter" letter-spacing="2">MEMORY STORE</text>
      <text x="1060" y="396" text-anchor="middle" fill="var(--foundry-ink)" font-size="16" font-family="Inter" font-weight="600">fraud_ops_memory</text>
      <text x="1060" y="420" text-anchor="middle" fill="var(--foundry-dim)" font-size="12" font-family="JetBrains Mono">Cosmos · per-user scope</text>
    </g>

    <!-- arrows -->
    <defs>
      <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto">
        <path d="M0,0 L0,10 L10,5 z" fill="var(--foundry-line)" />
      </marker>
    </defs>
    <line x1="200" y1="240" x2="275" y2="240" stroke="var(--foundry-line)" stroke-width="2" marker-end="url(#arrow)" />
    <line x1="510" y1="240" x2="585" y2="240" stroke="var(--foundry-line)" stroke-width="2" marker-end="url(#arrow)" />
    <line x1="850" y1="180" x2="945" y2="115" stroke="var(--foundry-line)" stroke-width="2" marker-end="url(#arrow)" />
    <line x1="850" y1="240" x2="945" y2="250" stroke="var(--foundry-line)" stroke-width="2" marker-end="url(#arrow)" />
    <line x1="850" y1="300" x2="945" y2="390" stroke="var(--foundry-line)" stroke-width="2" marker-end="url(#arrow)" />

    <!-- dashed bypass for MAF container -->
    <g opacity="0.5">
      <line x1="110" y1="280" x2="1060" y2="500" stroke="var(--foundry-dim)" stroke-width="1.5" stroke-dasharray="8 6" />
      <text x="620" y="455" fill="var(--foundry-dim)" font-size="12" font-family="JetBrains Mono">MAF container path — direct, bypasses gateway</text>
    </g>
  </svg>
</template>
