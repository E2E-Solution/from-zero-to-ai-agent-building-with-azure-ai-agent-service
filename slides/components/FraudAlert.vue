<script setup lang="ts">
defineProps<{
  userId?: string;
  amount?: string;
  merchant?: string;
  location?: string;
  time?: string;
}>();
</script>

<template>
  <pre class="foundry-card foundry-card--red text-sm" style="background: #10172A">
<span style="color: var(--foundry-vermillion); font-weight: 700">ALERT:</span> <span style="color: var(--foundry-ink)">New Transaction Attempt</span>
User ID:  <span style="color: var(--foundry-gold)">{{ userId ?? 'user_123' }}</span>
Amount:   <span style="color: var(--foundry-vermillion)">{{ amount ?? '$2000' }}</span>
Merchant: <span style="color: var(--foundry-teal)">{{ merchant ?? 'Electronics Store' }}</span>
Location: <span style="color: var(--foundry-azure)">{{ location ?? 'Tokyo, Japan' }}</span>
Time:     <span style="color: var(--foundry-dim)">{{ time ?? '09:15' }}</span>
  </pre>
</template>
