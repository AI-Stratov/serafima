<script setup lang="ts">
import {computed, onBeforeUnmount, ref, shallowRef, watch} from 'vue';
import {formatError} from '../errors';
import ConnectionForm from './ConnectionForm.vue';
import type {ConnectionCatalog, ConnectionTransport, ConnectionView} from './types';

const props = defineProps<{
  transport?: ConnectionTransport;
  nativeSources: readonly string[];
  connected?: boolean;
  serverId?: string;
  refresh: number;
}>();
const catalog = shallowRef<ConnectionCatalog | null>(null);
const active = ref('');
const loading = ref(false);
const problem = ref('');
const changed = ref(false);
let request = 0;

const identity = (view: ConnectionView) => JSON.stringify([view.instance_id, view.local_id]);
const version = computed(() => JSON.stringify([props.serverId, catalog.value?.host_epoch, catalog.value?.catalog_revision]));
const groups = computed(() => {
  type Group = {id: string; native: string | null; views: ConnectionView[]};
  const entries = new Map<string, Group>();
  for (const view of catalog.value?.views ?? []) {
    const group = entries.get(view.instance_id) ?? {id: view.instance_id, native: null, views: []};
    group.views.push(view);
    entries.set(group.id, group);
  }
  for (const source of props.nativeSources) {
    const id = source === 'voice' ? 'voice_bridge' : source;
    const group = entries.get(id) ?? {id, native: null, views: []};
    group.native = source;
    entries.set(id, group);
  }
  return [...entries.values()];
});
const repeatedTitles = computed(() => {
  const seen = new Set<string>();
  const repeated = new Set<string>();
  for (const view of catalog.value?.views ?? []) {
    if (seen.has(view.payload.title)) repeated.add(view.payload.title);
    seen.add(view.payload.title);
  }
  return repeated;
});

function collapse(event: KeyboardEvent, view: ConnectionView) {
  if (event.isComposing || event.defaultPrevented || active.value !== identity(view)) return;
  event.preventDefault();
  active.value = '';
  const container = event.currentTarget;
  if (container instanceof HTMLElement) container.querySelector('button')?.focus();
}

async function reload() {
  const current = ++request;
  problem.value = '';
  if (!props.transport || props.connected === false) {
    catalog.value = null;
    active.value = '';
    changed.value = false;
    loading.value = false;
    return;
  }
  loading.value = true;
  try {
    const next = await props.transport.list();
    if (current !== request) return;
    const previous = catalog.value;
    if (active.value && (previous?.host_epoch !== next.host_epoch || previous.catalog_revision !== next.catalog_revision
      || !next.views.some(view => identity(view) === active.value))) {
      active.value = '';
      changed.value = true;
    }
    catalog.value = next;
  } catch (reason) {
    if (current !== request) return;
    catalog.value = null;
    active.value = '';
    problem.value = formatError(reason);
  } finally {
    if (current === request) loading.value = false;
  }
}

function catalogChanged() {
  active.value = '';
  changed.value = true;
  void reload();
}
function toggle(view: ConnectionView) {
  changed.value = false;
  active.value = active.value === identity(view) ? '' : identity(view);
}
watch([() => props.serverId, () => props.transport, () => props.connected, () => props.refresh], ([server], old) => {
  if (server !== old?.[0]) {
    catalog.value = null;
    active.value = '';
    changed.value = false;
  }
  void reload();
}, {immediate: true});
onBeforeUnmount(() => { ++request; });
</script>

<template>
  <div v-if="transport && connected !== false" class="connection-list-head">
    <h2>Доступные подключения</h2>
    <button type="button" class="tray-quiet-link" :disabled="loading" aria-label="Обновить список подключений" @click="reload">Обновить</button>
  </div>
  <div v-if="problem" class="tray-banner tray-banner--error" role="status">
    Не удалось загрузить подключения. {{ problem }}
  </div>
  <p v-else-if="loading && !catalog" class="tray-card-meta" role="status">Загружаю подключения…</p>
  <p v-else-if="catalog && groups.length === 0" class="tray-card-meta" role="status">В этом профиле пока нет подключений.</p>
  <p v-else-if="changed && catalog" class="tray-card-meta" role="status">Подключения изменились. Открой форму снова.</p>
  <section v-for="group in groups" :key="group.id" class="connection-group">
    <slot v-if="group.native" :source="group.native" />
    <div v-for="view in group.views" :key="identity(view)" class="connection-view" @keydown.esc="collapse($event, view)">
      <button type="button" class="connection-heading" :aria-expanded="active === identity(view)"
        @click="toggle(view)">
        <span>{{ group.native && view.payload.title.toLowerCase() === group.id.toLowerCase() ? 'Параметры ' + view.payload.title : view.payload.title }}</span>
        <small v-if="repeatedTitles.has(view.payload.title)" class="tray-card-meta">{{ view.instance_id }} / {{ view.local_id }}</small>
        <span class="connection-caret" aria-hidden="true"></span>
      </button>
      <ConnectionForm v-if="catalog && transport && active === identity(view)" :key="version"
        :view="view" :transport="transport"
        :target="{instance_id:view.instance_id, local_id:view.local_id, host_epoch:catalog.host_epoch, catalog_revision:catalog.catalog_revision}"
        @stale="catalogChanged" />
    </div>
  </section>
</template>

<style scoped>
.connection-list-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.connection-list-head h2 { margin: 0; font-size: 14px; }
.connection-group { min-width: 0; display: grid; gap: 3px; }
.connection-view { background: var(--paper); border: var(--border-w) solid var(--card-edge); border-radius: var(--r-card); }
.connection-heading { display: flex; justify-content: space-between; align-items: center; gap: 10px; width: 100%; min-height: 38px; padding: 8px 12px; border: 0; border-radius: inherit; background: transparent; color: var(--ink); font: inherit; font-size: 13px; font-weight: 600; text-align: start; cursor: pointer; }
.connection-heading span:first-child, .connection-heading small { overflow-wrap: anywhere; min-width: 0; }
.connection-heading:hover { background: var(--wash); }
.connection-caret { height: 6px; width: 6px; flex: none; border-block-start: 1.5px solid var(--sub); border-inline-end: 1.5px solid var(--sub); transform: rotate(45deg); margin-inline-end: 4px; }
.connection-heading[aria-expanded="true"] .connection-caret { transform: rotate(135deg); }
</style>
