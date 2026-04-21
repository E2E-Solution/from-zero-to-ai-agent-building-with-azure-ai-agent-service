<script setup lang="ts">
defineProps<{
  leftTitle: string;
  leftSubtitle?: string;
  rightTitle: string;
  rightSubtitle?: string;
}>();
</script>

<template>
  <div class="grid grid-cols-2 gap-6">
    <div class="foundry-card foundry-card--azure">
      <div class="foundry-caption" style="color: var(--foundry-azure)">{{ leftSubtitle ?? 'Option A' }}</div>
      <h3 class="mt-1 mb-3">{{ leftTitle }}</h3>
      <slot name="left" />
    </div>
    <div class="foundry-card foundry-card--teal">
      <div class="foundry-caption" style="color: var(--foundry-teal)">{{ rightSubtitle ?? 'Option B' }}</div>
      <h3 class="mt-1 mb-3">{{ rightTitle }}</h3>
      <slot name="right" />
    </div>
  </div>
</template>
