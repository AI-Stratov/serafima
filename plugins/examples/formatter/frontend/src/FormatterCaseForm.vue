<script setup lang="ts">

import {onMounted, ref} from 'vue';
import type {UiBackendBinding} from '@serafima/ui-sdk';
import {useUiContext, UiSdkError} from '@serafima/ui-sdk';
import {primaryBinding} from './bindings';

const ctx = useUiContext();
const caseText = ref('');
const revision = ref<string | null>(null);
const bad = ref('');
const busy = ref(false);
const done = ref('');

function binding(): UiBackendBinding {
  const value = primaryBinding(ctx);
  if (!value) {
    throw new UiSdkError('no_binding', 'нет привязки к серверу');
  }
  return value;
}

onMounted(async () => {
  try {
    const value = await ctx.query(binding(), 'settings', {});
    const record = value as Record<string, unknown>;
    if (typeof record['case'] === 'string') {
      caseText.value = record['case'];
    }
    if (typeof record['resource_revision'] === 'string') {
      revision.value = record['resource_revision'];
    }
  } catch (error) {
    bad.value = error instanceof UiSdkError ? error.message : 'запрос кейса не удался';
  }
});

async function submit(): Promise<void> {
  if (busy.value) {
    return;
  }
  busy.value = true;
  bad.value = '';
  try {

    const status = await ctx.command(binding(), 'set_case', {case: caseText.value}, revision.value);
    if (status.receipt) {
      revision.value = status.receipt.resource_revision;
      const next = status.receipt.result['case'];
      if (typeof next === 'string') {
        caseText.value = next;
      }
      done.value = status.receipt.changed ? 'Кейс сохранён' : 'Кейс не изменился';
    } else {
      done.value = '';
      bad.value = status.error ?? `команда не подтверждена (${status.status})`;
    }
  } catch (error) {
    bad.value = error instanceof UiSdkError ? error.message : 'команда не удалась';
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <section class="formatter-form" data-testid="formatter-form">
    <component :is="ctx.design.components.Field" v-model="caseText" data-testid="formatter-field" />
    <component
      :is="ctx.design.components.Button"
      primary
      :disabled="busy"
      data-testid="formatter-submit"
      @activate="submit"
    >Сохранить кейс</component>
    <component v-if="bad" :is="ctx.design.components.Status" bad data-testid="formatter-bad">{{ bad }}</component>
    <component v-else-if="done" :is="ctx.design.components.Status" data-testid="formatter-done">{{ done }}</component>
  </section>
</template>
