<script setup lang="ts">
defineProps<{
  label: string;
  accent?: "azure" | "teal" | "red" | "gold" | "purple";
}>();
</script>

<template>
  <div :class="`foundry-card foundry-card--${accent ?? 'azure'}`">
    <div class="foundry-caption" :style="{ color: `var(--foundry-${accent ?? 'azure'})` }">{{ label }}</div>
    <div class="mt-2">
      <slot />
    </div>
  </div>
</template>
