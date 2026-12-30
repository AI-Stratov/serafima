<script setup lang="ts">
import {useId} from 'vue';
import {useCabinetForm, type CabinetFormAction, type CabinetFormPayload} from '../../forms/cabinet';

export type FormViewPayload = CabinetFormPayload;

export interface FormViewBridge {
  query(queryId: string, input: Record<string, unknown>): Promise<unknown>;
  command(commandId: string, input: Record<string, unknown>, revision: string | null): Promise<unknown>;
}

const props = defineProps<{payload: FormViewPayload; bridge: FormViewBridge}>();
const fieldId = useId();
const {values, phase, bad, load, run} = useCabinetForm(props.payload, {
  read() {
    const query = props.payload.query?.id ?? props.payload.query?.contract;
    if (!query) throw new Error('У настройки не задан способ чтения.');
    return props.bridge.query(query, {});
  },
  apply: (action: CabinetFormAction, input, revision) =>
    props.bridge.command(action.command_ref.local_id, input, revision),
  error: (reason, fallback) => (reason instanceof Error ? reason.message : fallback),
});
</script>

<template>
  <section class="form-view">
    <h3 v-if="payload.title">{{ payload.title }}</h3>
    <div v-for="(field, index) in payload.fields" :key="field.id" class="form-view__field">
      <label :for="fieldId + index">{{ field.label }}</label>
      <select
        v-if="field.options?.length"
        :id="fieldId + index"
        v-model="values[field.id]"
        :disabled="phase !== 'ready'"
      >
        <option v-for="option in field.options" :key="option.value" :value="option.value">
          {{ option.label }}
        </option>
      </select>
      <input
        v-else
        :id="fieldId + index"
        v-model="values[field.id]"
        :disabled="phase !== 'ready'"
        type="text"
      />
    </div>
    <p v-if="phase === 'loading'" role="status">Загружаю настройку...</p>
    <p v-if="bad" role="alert">{{ bad }}</p>
    <button v-if="phase === 'error'" type="button" @click="load">Обновить настройку</button>
    <button
      v-for="action in payload.actions"
      :key="action.id"
      type="button"
      :disabled="phase !== 'ready'"
      @click="run(action)"
    >
      {{ action.title }}
    </button>
  </section>
</template>
