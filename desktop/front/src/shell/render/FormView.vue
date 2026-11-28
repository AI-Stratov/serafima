<script setup lang="ts">

import {onBeforeUnmount, onMounted, reactive, ref} from 'vue';
import type {JsonObject, UiBridgeContext, UiDesign} from '@serafima/ui-sdk';
import {UiSdkError} from '@serafima/ui-sdk';
import type {ShellMountEnv} from '../render';
import Field from '../design/Field.vue';
import Button from '../design/Button.vue';
import Status from '../design/Status.vue';
import Card from '../design/Card.vue';

export interface FormViewPayload {
  readonly title?: string;
  readonly renderer: string;
  readonly query?: {readonly id?: string; readonly contract?: string};
  readonly fields: readonly {readonly id: string; readonly label: string; readonly type: string; readonly options?: readonly {readonly value: string; readonly label: string}[]}[];
  readonly actions: readonly {readonly id: string; readonly title: string; readonly command_ref: {readonly local_id: string}; readonly input_fields: readonly string[]}[];
  readonly revision_field?: string;
}

const props = defineProps<{payload: FormViewPayload; env: ShellMountEnv; ctx: UiBridgeContext; design?: UiDesign}>();
const values = reactive<Record<string, string>>({});
const revision = ref<string | null>(null);
const bad = ref('');
const loading = ref(false);
const ready = ref(false);
const saving = ref(false);
let disposed = false;

async function load(): Promise<void> {
  if (loading.value || saving.value) return;
  loading.value = true;
  ready.value = false;
  bad.value = '';
  try {
    const contract = props.payload.query?.id ?? props.payload.query?.contract;
    if (!contract) throw new UiSdkError('bad_view', 'У настройки не задан способ чтения.');
    const result = await props.env.bridge.query(props.ctx, contract, {});
    if (disposed) return;
    if (!result || typeof result !== 'object' || Array.isArray(result)) throw new UiSdkError('bad_response', 'Не удалось прочитать настройку.');
    const row = result as JsonObject;
    const next: Record<string, string> = {};
    for (const field of props.payload.fields) {
      const value = row[field.id];
      if (typeof value !== 'string') throw new UiSdkError('bad_response', 'Не удалось прочитать настройку.');
      next[field.id] = value;
    }
    const revisionField = props.payload.revision_field;
    const revisionValue = revisionField ? row[revisionField] : null;
    if (revisionField && (typeof revisionValue !== 'string' || !revisionValue)) throw new UiSdkError('bad_response', 'Не удалось прочитать версию настройки.');
    Object.assign(values, next);
    revision.value = typeof revisionValue === 'string' ? revisionValue : null;
    ready.value = true;
  } catch (error) {
    if (!disposed) bad.value = error instanceof UiSdkError ? error.message : 'Не удалось загрузить настройку.';
  } finally {
    if (!disposed) loading.value = false;
  }
}
onMounted(load);
onBeforeUnmount(() => {disposed = true;});

async function run(action: FormViewPayload['actions'][number]) {
  if (!ready.value || loading.value || saving.value) return;
  bad.value = '';
  const input: Record<string, string> = {};
  for (const fieldId of action.input_fields) {
    const value = values[fieldId];
    if (typeof value !== 'string') {
      bad.value = `Значение ${fieldId} не задано.`;
      return;
    }
    input[fieldId] = value;
  }
  saving.value = true;
  try {
    const status = await props.env.bridge.command(props.ctx, action.command_ref.local_id, input as never, revision.value);
    if (disposed) return;
    if (status.status !== 'known' || !status.receipt) {
      ready.value = false;
      bad.value = 'Не удалось подтвердить сохранение. Обновите настройку.';
      return;
    }
    revision.value = status.receipt.resource_revision;
    for (const fieldId of action.input_fields) {
      const next = status.receipt.result[fieldId];
      if (typeof next === 'string') values[fieldId] = next;
    }
  } catch (error) {
    if (!disposed) {
      ready.value = false;
      bad.value = error instanceof UiSdkError ? error.message : 'Не удалось сохранить настройку.';
    }
  } finally {
    if (!disposed) saving.value = false;
  }
}
</script>

<template>
  <Card :title="payload.title ?? ''">
    <div v-for="field in payload.fields" :key="field.id">
      <label :for="field.id">{{ field.label }}</label>
      <Field v-model="values[field.id]" :disabled="!ready || loading || saving" :options="field.options?.map(option => [option.value, option.label])" />
    </div>
    <Status v-if="loading">Загружаю настройку…</Status>
    <Status v-if="bad" bad>{{ bad }}</Status>
    <Button v-if="bad && !loading" :disabled="saving" @activate="load">Обновить настройку</Button>
    <Button v-for="action in payload.actions" :key="action.id" primary :disabled="!ready || loading || saving" @activate="run(action)">{{ action.title }}</Button>
  </Card>
</template>
