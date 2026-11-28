<template>
  <div class="unavailable" data-testid="ui-unavailable">
    <p class="title">{{ title }}</p>
    <p class="reason">{{ reason }}</p>
    <slot />
  </div>
</template>

<script setup lang="ts">
const props = defineProps<{reason?: string}>();
const title = 'Раздел недоступен';
</script>

<style scoped>
.unavailable {
  border: 1px solid var(--ui-border, #d0d7de);
  border-radius: 8px;
  padding: 16px;
}
.title {
  margin: 0 0 4px;
  font-weight: 600;
}
.reason {
  margin: 0;
  color: var(--ui-text-muted, #57606a);
  font-size: 13px;
}
</style>
