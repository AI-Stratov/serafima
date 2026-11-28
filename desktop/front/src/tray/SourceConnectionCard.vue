<script setup lang="ts">
defineProps<{
  title: string;
  connected: boolean;
  connectedLabel?: string;
  disconnectedLabel?: string;
  message?: string;
  isError?: boolean;
}>();
</script>

<template>
  <div class="tray-source-card">
    <div class="tray-source-head">
      <span class="tray-source-title">{{ title }}</span>
      <span v-if="connected" class="tray-pill-ok">{{ connectedLabel ?? 'Подключён' }}</span>
      <span v-else class="tray-pill-muted">{{ disconnectedLabel ?? 'Не настроен' }}</span>
    </div>

    <slot />

    <div v-if="$slots.actions" class="tray-card-actions">
      <slot name="actions" />
    </div>

    <slot name="extra" />

    <div v-if="message" :class="['tray-banner', {'tray-banner--error': isError}]">
      {{ message }}
    </div>
  </div>
</template>
