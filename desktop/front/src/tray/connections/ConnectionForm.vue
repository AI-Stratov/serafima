<script setup lang="ts">
import {useId, watch} from 'vue';
import {FEEDBACK_TTL_MS} from '../useActionFeedback';
import {useCabinetForm} from '../../forms/cabinet';
import {formatError} from '../errors';
import type {ConnectionRef, ConnectionTransport, ConnectionView} from './types';

const props = defineProps<{view: ConnectionView; target: ConnectionRef; transport: ConnectionTransport}>();
const emit = defineEmits<{stale: []}>();
const fieldId = useId();
const form = props.view.payload;
const catalogErrors = new Set(['stale_catalog', 'stale_catalog_revision', 'stale_host_epoch']);
const {values, phase, bad, saved, load, run} = useCabinetForm(form, {
  read: () => props.transport.read(props.target),
  apply(action, input, revision) {
    if (!revision) return Promise.reject({code: 'revision_required'});
    return props.transport.apply(props.target, action.id, input, revision);
  },
  error(reason) {
    if (typeof reason === 'object' && reason !== null && 'code' in reason && typeof reason.code === 'string') {
      if (catalogErrors.has(reason.code)) emit('stale');
      if (reason.code === 'stale_revision') return 'Настройки уже изменились. Обнови форму и проверь значения.';
    }
    return formatError(reason);
  },
});
watch(saved, (value, _, onCleanup) => {
  if (!value) return;
  const timer = setTimeout(() => { saved.value = false; }, FEEDBACK_TTL_MS);
  onCleanup(() => clearTimeout(timer));
});
</script>

<template>
  <div class="connection-fields">
    <label v-for="(field, index) in form.fields" :key="field.id" class="tray-settings-row" :for="fieldId + '-' + index">
      <span>{{ field.label }}</span>
      <select v-if="field.type === 'select'" :id="fieldId + '-' + index" v-model="values[field.id]"
        class="tray-input" :disabled="phase !== 'ready'" @change="saved = false">
        <option v-for="option in field.options" :key="option.value" :value="option.value">{{ option.label }}</option>
      </select>
      <input v-else :id="fieldId + '-' + index" v-model="values[field.id]" class="tray-input" type="text"
        autocomplete="off" :disabled="phase !== 'ready'" @input="saved = false">
    </label>
    <p v-if="phase === 'loading'" class="tray-card-meta" role="status">Загружаю настройки…</p>
    <p v-if="bad" class="tray-banner tray-banner--error" role="alert">{{ bad }}</p>
    <div class="tray-card-actions">
      <button v-if="phase === 'error'" type="button" class="tray-quiet-link" @click="load">Обновить настройку</button>
      <button v-for="action in form.actions" :key="action.id" type="button" class="tray-btn tray-btn--sm"
        :disabled="phase !== 'ready'" @click="run(action)">{{ action.title }}</button>
      <span v-if="saved" class="tray-card-meta" role="status">Сохранено</span>
    </div>
  </div>
</template>

<style scoped>
.connection-fields { display: grid; grid-template-columns: minmax(0, 1fr); gap: 9px; padding: 0 12px 12px; overflow-wrap: anywhere; }
</style>
