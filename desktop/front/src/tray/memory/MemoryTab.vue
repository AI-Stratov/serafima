<script setup lang="ts">
import {computed, nextTick, onMounted, onUnmounted, ref, watch} from 'vue';
import {formatError} from '../errors';
import {formatSourceLabel} from '../presence';
import {
  MEMORY_KINDS, memoryOperations, memoryTransport,
  type MemoryAction, type MemoryKind, type MemoryRequest, type MemoryTransport, type MemoryUnit,
} from './transport';

const props = defineProps<{serverId: string; transport?: MemoryTransport}>();
const api = props.transport ?? memoryTransport;
const operations = memoryOperations(props.serverId);
const {pending, busy} = operations;
const PAGE_SIZE = 20;
const SEARCH_DELAY_MS = 200;
const MAX_REASON = 500;
const MAX_BODY = 32000;
const actionTitle = {correct: 'Внести поправку', revoke: 'Отозвать запись?', redact: 'Затереть запись?'};
const actionBusyLabel = {correct: 'Сохраняю поправку…', revoke: 'Отзываю…', redact: 'Затираю…'};
const actionButton = {correct: 'Сохранить поправку', revoke: 'Отозвать', redact: 'Затереть'};
const successMessage = {correct: 'Поправка сохранена', revoke: 'Запись отозвана', redact: 'Текст записи затёрт'};
const formatDate = new Intl.DateTimeFormat('ru-RU', {day: 'numeric', month: 'short', year: 'numeric'});

const root = ref<HTMLElement>();
const searchField = ref<HTMLInputElement>();
const backButton = ref<HTMLButtonElement>();
const dialog = ref<HTMLDialogElement>();
const cancelButton = ref<HTMLButtonElement>();
const actionField = ref<HTMLTextAreaElement>();
const availability = ref<boolean | null>(null);
const rows = ref<MemoryUnit[]>([]);
const selected = ref<MemoryUnit | null>(null);
const query = ref('');
const scope = ref('');
const kind = ref<MemoryKind | ''>('');
const nextCursor = ref<number | null>(null);
const loading = ref(false);
const opening = ref(false);
const error = ref('');
const notice = ref('');
const action = ref<MemoryAction | null>(null);
const text = ref('');
let listVersion = 0;
let detailVersion = 0;
let expired = false;
let localOperation = false;
let debounce: ReturnType<typeof setTimeout> | undefined;
let trigger: HTMLElement | null = null;
let selectedId = '';
let previousScroll = 0;

const submittable = computed(() => {
  if (busy.value || pending.value) return false;
  const trimmed = text.value.trim();
  if (action.value === 'revoke') return true;
  if (action.value === 'redact') return trimmed.length > 0 && [...trimmed].length <= MAX_REASON;
  return trimmed.length > 0 && trimmed !== selected.value?.body_raw.trim() && [...trimmed].length <= MAX_BODY;
});

async function load(more = false): Promise<void> {
  clearTimeout(debounce);
  const version = ++listVersion;
  const before = more ? nextCursor.value : null;
  if (!more) {
    rows.value = [];
    nextCursor.value = null;
  }
  loading.value = true;
  error.value = '';
  try {
    if (availability.value !== true) {
      const available = await api.available();
      if (version !== listVersion) return;
      availability.value = available;
      if (!available) return;
    }
    const page = await api.list({
      ...(query.value.trim() && {query: query.value.trim()}),
      ...(scope.value.trim() && {scope: scope.value.trim()}),
      ...(kind.value && {kind: kind.value}),
      ...(before !== null && {before_seq: before}), limit: PAGE_SIZE,
    });
    if (version !== listVersion) return;
    rows.value = more ? [...rows.value, ...page.items] : page.items;
    nextCursor.value = page.has_more ? page.next_before_seq : null;
  } catch (err) {
    if (version === listVersion) error.value = formatError(err);
  } finally {
    if (version === listVersion) loading.value = false;
  }
}

watch([query, scope, kind], () => {
  clearTimeout(debounce);
  listVersion++;
  detailVersion++;
  opening.value = false;
  rows.value = [];
  nextCursor.value = null;
  loading.value = true;
  debounce = setTimeout(() => void load(), SEARCH_DELAY_MS);
}, {flush: 'sync'});

function reset(): void {
  query.value = '';
  scope.value = '';
  kind.value = '';
  void load();
}

function scrollParent(): HTMLElement | null {
  return root.value?.closest('.tray-body') ?? null;
}

async function open(id: string): Promise<void> {
  const version = ++detailVersion;
  error.value = '';
  notice.value = '';
  opening.value = true;
  try {
    const result = await api.get(id);
    if (version !== detailVersion) return;
    if (!result.found || !result.unit || result.unit.provenance.redacted) {
      await load();
      if (version === detailVersion) notice.value = 'Запись больше недоступна';
      return;
    }
    previousScroll = scrollParent()?.scrollTop ?? 0;
    selectedId = id;
    selected.value = result.unit;
    await nextTick();
    if (version === detailVersion) {
      const scroller = scrollParent();
      if (scroller) scroller.scrollTop = 0;
      backButton.value?.focus();
    }
  } catch (err) {
    if (version === detailVersion) error.value = formatError(err);
  } finally {
    if (version === detailVersion) opening.value = false;
  }
}

async function back(): Promise<void> {
  detailVersion++;
  selected.value = null;
  error.value = '';
  await nextTick();
  const scroller = scrollParent();
  if (scroller) scroller.scrollTop = previousScroll;
  const row = Array.from(root.value?.querySelectorAll<HTMLElement>('[data-unit]') ?? [])
    .find(item => item.dataset.unit === selectedId);
  (row ?? searchField.value)?.focus({preventScroll: true});
}

async function showAction(next: MemoryAction, event: Event): Promise<void> {
  if (!selected.value || pending.value || busy.value) return;
  trigger = event.currentTarget as HTMLElement;
  action.value = next;
  text.value = next === 'correct' ? selected.value.body_raw : '';
  error.value = '';
  await nextTick();
  dialog.value?.showModal();
  (next === 'correct' ? actionField.value : cancelButton.value)?.focus();
}

function onEscape(event: KeyboardEvent): void {
  if (event.key !== 'Escape' || action.value || !selected.value) return;
  const openMenu = root.value?.querySelector<HTMLDetailsElement>('details[open]');
  event.stopPropagation();
  event.preventDefault();
  if (openMenu) {
    openMenu.open = false;
    openMenu.querySelector('summary')?.focus();
  } else {
    void back();
  }
}

function closeAction(): void {
  dialog.value?.close();
  action.value = null;
  text.value = '';
  trigger?.focus();
}

async function perform(request: MemoryRequest, checkOnly = false): Promise<void> {
  error.value = '';
  localOperation = true;
  try {
    const result = await operations.run(request, api, checkOnly);
    if (expired) return;
    if (result === 'unknown') {
      closeAction();
      return;
    }
    closeAction();
    notice.value = successMessage[request.action];
    rows.value = [];
    selected.value = null;
    await load();
    if (!expired) searchField.value?.focus();
  } catch (err) {
    if (expired) return;
    if (pending.value) closeAction();
    error.value = formatError(err);
  } finally {
    localOperation = false;
  }
}

watch(pending, (current, last) => {
  if (last && !current && !localOperation) {
    selected.value = null;
    void load();
  }
}, {flush: 'sync'});

function submit(): void {
  if (!submittable.value || !selected.value || !action.value) return;
  void perform({
    action: action.value, unitId: selected.value.unit_id, requestId: crypto.randomUUID(),
    ...(action.value !== 'revoke' && {text: text.value.trim()}),
  });
}

onMounted(() => {
  void load();
  if (pending.value && !busy.value) void perform(pending.value, true);
});
onUnmounted(() => {
  expired = true;
  listVersion++;
  detailVersion++;
  clearTimeout(debounce);
});
</script>

<template>
  <section ref="root" class="memory-tab" role="tabpanel" @keydown="onEscape" aria-label="Память">
    <p v-if="notice" class="tray-banner" role="status">{{ notice }}</p>
    <p v-if="error && !action" class="tray-banner tray-banner--error" role="alert">{{ error }}</p>
    <div v-if="pending && !action" class="tray-banner" role="status">
      {{ busy ? 'Проверяю результат…' : 'Результат пока неизвестен.' }}
      <div v-if="!busy" class="tray-card-actions">
        <button type="button" class="tray-btn" @click="perform(pending, true)">Проверить статус</button>
        <button type="button" class="tray-btn" @click="perform(pending)">Повторить тот же запрос</button>
      </div>
    </div>
    <p v-if="availability === false" class="tray-banner">В этом профиле память отключена</p>
    <template v-else>
      <div v-show="!selected" class="memory-list">
        <label class="tray-settings-row">
          <span>Поиск по памяти</span>
          <input ref="searchField" v-model="query" type="search" class="tray-input" maxlength="500">
        </label>
        <div class="memory-filters">
          <label class="tray-settings-row"><span>Область</span>
            <input v-model="scope" class="tray-input" placeholder="repo:demo/atlas" maxlength="128">
          </label>
          <label class="tray-settings-row"><span>Вид записи</span>
            <select v-model="kind" class="tray-input">
              <option value="">Все виды</option>
              <option v-for="(label, key) in MEMORY_KINDS" :key="key" :value="key">{{ label }}</option>
            </select>
          </label>
        </div>
        <div v-if="rows.length" class="memory-results">
          <button v-for="row in rows" :key="row.unit_id" :data-unit="row.unit_id" type="button"
            class="memory-row" @click="open(row.unit_id)">
            <span class="memory-meta">{{ MEMORY_KINDS[row.unit_type] }} · {{ formatSourceLabel(row.source_system) }} · {{ formatDate.format(row.occurred_at) }}</span>
            <span class="memory-preview">{{ row.body_raw }}</span>
          </button>
        </div>
        <p v-if="loading || opening" role="status">{{ opening ? 'Открываю запись…' : 'Загружаю записи…' }}</p>
        <template v-else-if="!rows.length && !error">
          <p role="status">{{ query || scope || kind ? 'Ничего не найдено' : 'В памяти пока нет записей' }}</p>
          <button v-if="query || scope || kind" type="button" class="tray-btn" @click="reset">Сбросить фильтры</button>
        </template>
        <button v-if="error" type="button" class="tray-btn" @click="load()">Обновить список</button>
        <button v-if="nextCursor !== null" type="button" class="tray-btn" :disabled="loading" @click="load(true)">Показать ещё</button>
      </div>
      <div v-if="selected" class="memory-detail">
        <button ref="backButton" type="button" class="tray-btn tray-btn--ghost" @click="back">К результатам</button>
        <article class="tray-source-card">
          <h2 class="tray-source-title">{{ MEMORY_KINDS[selected.unit_type] }}</h2>
          <p class="memory-text">{{ selected.body_raw }}</p>
          <dl><dt>Источник</dt><dd>{{ formatSourceLabel(selected.source_system) }}<template v-if="selected.source_uri"> · {{ selected.source_uri }}</template></dd>
            <dt>Дата</dt><dd>{{ formatDate.format(selected.occurred_at) }}</dd></dl>
        </article>
        <div class="tray-card-actions">
          <button type="button" class="tray-btn" :disabled="!!pending" @click="showAction('correct', $event)">Внести поправку</button>
          <button type="button" class="tray-btn" :disabled="!!pending" @click="showAction('revoke', $event)">Отозвать</button>
          <details class="memory-more"><summary class="tray-btn tray-btn--ghost">Ещё</summary>
            <button type="button" class="tray-btn tray-btn--danger" :disabled="!!pending" @click="showAction('redact', $event)">Затереть текст…</button>
          </details>
        </div>
      </div>
    </template>
    <dialog v-if="action" ref="dialog" class="memory-dialog" aria-labelledby="memory-dialog-title"
      @cancel.prevent="!busy && closeAction()" @keydown.esc.stop.prevent="!busy && closeAction()">
      <form @submit.prevent="submit">
        <h2 id="memory-dialog-title" class="tray-source-title">{{ actionTitle[action] }}</h2>
        <p v-if="action === 'redact'">Текст исчезнет из памяти Серафимы. Восстановить его здесь нельзя. Ссылка на источник и причина останутся в журнале.</p>
        <p v-else-if="action === 'revoke'">Серафима перестанет учитывать запись. Текст останется в журнале памяти.</p>
        <label v-if="action !== 'revoke'" class="tray-settings-row">
          <span>{{ action === 'correct' ? 'Новая формулировка' : 'Причина (обязательно)' }}</span>
          <textarea ref="actionField" v-model="text" class="tray-input" :maxlength="action === 'correct' ? MAX_BODY : MAX_REASON"
            :rows="action === 'correct' ? 5 : 2" required :disabled="busy" />
        </label>
        <p v-if="error" class="tray-banner tray-banner--error" role="alert">{{ error }}</p>
        <div class="tray-card-actions">
          <button ref="cancelButton" type="button" class="tray-btn tray-btn--ghost" :disabled="busy" @click="closeAction">Отмена</button>
          <button type="submit" class="tray-btn" :class="{'tray-btn--danger': action === 'redact'}" :disabled="!submittable">{{ busy ? actionBusyLabel[action] : actionButton[action] }}</button>
        </div>
      </form>
    </dialog>
  </section>
</template>

<style scoped>
.memory-tab, .memory-list, .memory-detail, form { display: grid; gap: var(--space-12); min-width: 0; }
.memory-tab p, .memory-tab h2, .memory-tab dl, .memory-tab dd { margin: 0; }
.memory-tab .tray-btn { justify-self: start; }
.memory-filters { display: grid; grid-template-columns: 3fr 2fr; gap: var(--space-12); }
.memory-filters label { min-width: 0; }
.memory-results { background: var(--tray-background); border-radius: var(--radius-12); }
.memory-row { display: grid; gap: var(--space-4); width: 100%; padding: var(--space-12); background: transparent; color: var(--ink); border: 0; border-radius: var(--radius-8); text-align: start; font: inherit; cursor: pointer; }
.memory-row + .memory-row { border-top: 1px solid var(--line); }
.memory-row:hover { background: var(--tint); }
.memory-row:focus-visible, summary:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.memory-meta, dt { color: var(--muted); font-size: 12px; }
.memory-preview { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.memory-text, dd { white-space: pre-wrap; overflow-wrap: anywhere; }
dl { display: grid; grid-template-columns: auto 1fr; gap: var(--space-8); }
.memory-more summary { list-style: none; cursor: pointer; }
.memory-more summary::-webkit-details-marker { display: none; }
.memory-more[open] .tray-btn + button { margin-top: var(--space-4); }
.memory-dialog { box-sizing: border-box; width: min(440px, calc(100% - 32px)); max-height: calc(100% - 32px); padding: var(--space-24); border: 1px solid var(--edge); border-radius: var(--radius-18); background: var(--glass-solid); color: var(--ink); box-shadow: var(--shadow); }
.memory-dialog::backdrop { background: var(--line); }
.memory-dialog textarea { resize: vertical; height: auto; max-height: 35vh; }
.memory-dialog .tray-card-actions { justify-content: flex-end; }
@media (max-width: 440px) { .memory-filters { grid-template-columns: 1fr; } }
</style>
