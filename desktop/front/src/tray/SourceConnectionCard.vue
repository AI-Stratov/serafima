<script setup lang="ts">
defineProps<{
  title: string;
  connected: boolean;
  loadError?: string;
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
      <span v-if="loadError" class="tray-pill-muted">Недоступен</span>
      <span v-else-if="connected" class="tray-pill-ok">{{ connectedLabel ?? 'Подключён' }}</span>
      <span v-else class="tray-pill-muted">{{ disconnectedLabel ?? 'Не настроен' }}</span>
    </div>

    <p v-if="loadError" class="tray-banner tray-banner--error" role="alert">{{ loadError }}</p>
    <slot v-else />

    <div v-if="!loadError && $slots.actions" class="tray-card-actions">
      <slot name="actions" />
    </div>

    <slot v-if="!loadError" name="extra" />

    <div v-if="message" :class="['tray-banner', {'tray-banner--error': isError}]">
      {{ message }}
    </div>
  </div>
</template>
