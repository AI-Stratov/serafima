<template>
  <Shell v-if="status?.state === 'ready'" :bridge="bridge" />
  <ConnectionSetup v-else-if="status" :state="status.state" :issue="status.issue" />
  <p v-else role="status" data-testid="connection-loading">Проверяем подключение...</p>
</template>

<script setup lang="ts">
import {onBeforeUnmount, onMounted, ref} from 'vue';
import Shell from '../shell/Shell.vue';
import {productBridge} from '../shell/product';
import ConnectionSetup from './ConnectionSetup.vue';
import {connectionStatus, type ConnectionStatus} from './connection';

const bridge = productBridge();
const status = ref<ConnectionStatus | null>(null);
let disposed = false;
onMounted(async () => {
  try {const value = await connectionStatus(); if (!disposed) status.value = value;}
  catch {if (!disposed) status.value = {state: 'blocked', issue: 'setup_unavailable'};}
});
onBeforeUnmount(() => {disposed = true;});
</script>
