<script setup lang="ts">
import {useId} from 'vue';
import type {UiBridgeContext, UiDesign} from '@serafima/ui-sdk';
import {UiSdkError} from '@serafima/ui-sdk';
import {useCabinetForm, type CabinetFormPayload} from '../../forms/cabinet';
import type {ShellMountEnv} from '../render';
import Field from '../design/Field.vue';
import Button from '../design/Button.vue';
import Status from '../design/Status.vue';
import Card from '../design/Card.vue';

export type FormViewPayload = CabinetFormPayload;

const props = defineProps<{payload: FormViewPayload; env: ShellMountEnv; ctx: UiBridgeContext; design?: UiDesign}>();
const fieldId = useId();
const {values, phase, bad, load, run} = useCabinetForm(props.payload, {
  read() {
    const query = props.payload.query?.id ?? props.payload.query?.contract;
    if (!query) throw new UiSdkError('bad_view', 'У настройки не задан способ чтения.');
    return props.env.bridge.query(props.ctx, query, {});
  },
  apply: (action, input, revision) => props.env.bridge.command(props.ctx, action.command_ref.local_id, input, revision),
  error: (reason, fallback) => reason instanceof UiSdkError ? reason.message : fallback,
});
</script>

<template>
  <Card :title="payload.title ?? ''">
    <div v-for="(field, index) in payload.fields" :key="field.id">
      <label :for="fieldId + index">{{ field.label }}</label>
      <Field :id="fieldId + index" v-model="values[field.id]" :disabled="phase !== 'ready'" :options="field.options?.map(option => [option.value, option.label])" />
    </div>
    <Status v-if="phase === 'loading'">Загружаю настройку…</Status>
    <Status v-if="bad" bad>{{ bad }}</Status>
    <Button v-if="phase === 'error'" @activate="load">Обновить настройку</Button>
    <Button v-for="action in payload.actions" :key="action.id" primary :disabled="phase !== 'ready'" @activate="run(action)">{{ action.title }}</Button>
  </Card>
</template>
