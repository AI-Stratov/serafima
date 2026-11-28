<script setup lang="ts">

import {computed, onMounted, ref} from 'vue';
import type {JsonObject, UiBridgeContext, UiFlatContent, UiListColumn, UiListAction} from '@serafima/ui-sdk';
import type {ShellMountEnv} from '../render';
import Card from '../design/Card.vue';
import Status from '../design/Status.vue';
import Action from './Action.vue';

type UiListContent = Extract<UiFlatContent, {type: 'list'}>;

const props = defineProps<{content: UiListContent; env: ShellMountEnv; ctx: UiBridgeContext; context: JsonObject}>();
const rows = ref<ReadonlyArray<Record<string, unknown>>>([]);
const bad = ref('');

onMounted(async () => {
  try {
    const result = await props.env.bridge.query(props.ctx, props.content.query_id, {});
    const list = typeof result === 'object' && result !== null && !Array.isArray(result)
      ? (result as Record<string, unknown>)[props.content.rows_field]
      : undefined;
    if (!Array.isArray(list)) {
      bad.value = `в ответе нет списка ${props.content.rows_field}`;
      return;
    }
    const seen = new Set<string>();
    for (const row of list) {
      if (typeof row !== 'object' || row === null || Array.isArray(row)) {
        bad.value = 'строка списка не объект';
        return;
      }
      const key = (row as Record<string, unknown>)[props.content.row_key_field];
      if (typeof key !== 'string' || seen.has(key)) {
        bad.value = `строка без стабильного ключа ${props.content.row_key_field}`;
        return;
      }
      seen.add(key);
    }
    rows.value = list as ReadonlyArray<Record<string, unknown>>;
  } catch (error) {
    bad.value = (error as {message?: string}).message ?? 'query failed';
  }
});

function text(row: Record<string, unknown>, column: UiListColumn): string {
  const value = row[column.field];
  if (column.format === 'boolean') {
    return value === true ? 'да' : value === false ? 'нет' : '';
  }
  return typeof value === 'string' ? value : JSON.stringify(value ?? null);
}

const rowKey = (row: Record<string, unknown>) => String(row[props.content.row_key_field]);

const rowSources = (row: Record<string, unknown>) => ({context: props.context, row: row as unknown as JsonObject});
const rowActionProps = (action: UiListAction, row: Record<string, unknown>) => ({
  title: action.title,
  activate: action.activate,
  env: props.env,
  ctx: props.ctx,
  sources: rowSources(row),
});
</script>

<template>
  <Card :title="content.title">
    <Status v-if="bad" bad>{{ bad }}</Status>
    <table v-else class="ui-list">
      <thead>
        <tr><th v-for="column in content.columns" :key="column.field">{{ column.title }}</th><th v-if="content.actions.length" /></tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="rowKey(row)">
          <td v-for="column in content.columns" :key="column.field" :class="`fmt-${column.format}`">{{ text(row, column) }}</td>
          <td v-if="content.actions.length">
            <Action v-for="action in content.actions" :key="action.local_id" v-bind="rowActionProps(action, row)" />
          </td>
        </tr>
      </tbody>
    </table>
  </Card>
</template>

<style scoped>
.ui-list{border-collapse:collapse}
.ui-list th,.ui-list td{border:1px solid var(--line, #d0d5dd);padding:var(--space-4, 4px)}
</style>
