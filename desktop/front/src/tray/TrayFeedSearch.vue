<!-- Поиск по загруженным карточкам ленты. -->
<script setup lang="ts">
import {computed, nextTick, ref, watch} from 'vue';
import TrayIcon from './TrayIcon.vue';
import {formatSourceLabel} from './presence';
import {formatRelativeAge, sourceIconName, splitCardRefAndTitle, suggestionContent} from './suggestionPresentation';
import type {SuggestionCard} from './types';

const props = defineProps<{cards: SuggestionCard[]; totalOpen: number; title: string}>();
const emit = defineEmits<{back: []; open: [id: string]; settings: []}>();
const query = ref('');
const field = ref<HTMLInputElement | null>(null);
const list = ref<HTMLElement | null>(null);
const selected = ref<string | null>(null);

function normalize(value: string): string {
  return value.toLocaleLowerCase('ru').replaceAll('ё', 'е');
}

const rows = computed(() => props.cards.map(card => {
  const content = suggestionContent(card);
  const source = formatSourceLabel(card.source_kind);
  const {refCode, rest} = splitCardRefAndTitle(content.title);
  const keywords = normalize([card.title, source, card.source_kind, card.summary, card.why_now, card.project_key].join(' '));
  return {id: card.suggestion_id, source, kind: card.source_kind, refCode, title: rest, snippet: content.summary,
    age: formatRelativeAge(card.created_at), keywords};
}));
const matches = computed(() => {
  const words = normalize(query.value).trim().split(/\s+/);
  return rows.value.filter(row => words.every(word => row.keywords.includes(word)));
});
const current = computed(() => matches.value.find(row => row.id === selected.value));

watch(matches, result => {
  if (!result.some(row => row.id === selected.value)) selected.value = result[0]?.id ?? null;
}, {immediate: true});

function focusQuery(): void {
  field.value?.focus();
  field.value?.select();
}

function focusResult(): void {
  const element = list.value?.querySelector<HTMLButtonElement>('[aria-current="true"]');
  if (element) element.focus();
  else focusQuery();
}

function navigate(event: KeyboardEvent): void {
  if (event.isComposing || event.metaKey || event.ctrlKey || event.altKey || !matches.value.length) return;
  if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
  const index = matches.value.findIndex(row => row.id === selected.value);
  const offset = event.target === field.value ? 0 : event.key === 'ArrowDown' ? 1 : -1;
  event.preventDefault();
  selected.value = matches.value[Math.max(0, Math.min(index + offset, matches.value.length - 1))]!.id;
  void nextTick(focusResult);
}

defineExpose({focusQuery, focusResult});
</script>

<template>
  <section class="tray-library" :aria-label="title" @keydown="navigate">
    <header class="tray-library-head">
      <button type="button" class="tray-library-entry" @click="emit('back')"><TrayIcon name="back" :size="13" /> Сейчас</button>
      <h2>{{ title }}</h2>
      <button type="button" class="tray-dock-btn" aria-label="Открыть настройки" @click="emit('settings')"><TrayIcon name="settings" /></button>
    </header>
    <div class="tray-library-controls">
      <div class="tray-library-search" role="search">
        <TrayIcon name="search" :size="14" />
        <input ref="field" v-model="query" type="search" aria-label="Найти сигнал" placeholder="Название, номер, источник или имя" @keydown.enter.prevent="!$event.isComposing && current && emit('open', current.id)" />
        <button v-if="query" type="button" class="tray-dock-btn" aria-label="Очистить поиск" @click="query = ''; focusQuery()">
          <TrayIcon name="close" :size="12" />
        </button>
      </div>
    </div>
    <div ref="list" class="tray-library-results">
      <div class="tray-library-section"><h3>Открытые</h3><span>{{ matches.length }}</span></div>
      <p v-if="totalOpen > cards.length" class="tray-library-note">Для поиска доступны {{ cards.length }} из {{ totalOpen }} открытых.</p>
      <button v-for="row in matches" :key="row.id" type="button" class="tray-library-row" :data-source="row.kind"
        :aria-current="selected === row.id || undefined" @focus="selected = row.id" @click="selected = row.id; emit('open', row.id)">
        <span class="tray-meta-line">
          <TrayIcon :name="sourceIconName(row.kind)" :size="13" class="tray-source-glyph" />
          <span>{{ row.source }}</span><span v-if="row.refCode" class="tray-ref">{{ row.refCode }}</span>
          <span v-if="row.age" class="tray-age">{{ row.age }}</span>
        </span>
        <span class="tray-library-title">{{ row.title }}</span>
        <span v-if="row.snippet" class="tray-library-snippet">{{ row.snippet }}</span>
      </button>
      <p v-if="!matches.length" role="status" class="tray-library-note">{{ query.trim() ? 'Ничего не найдено.' : 'Открытых сигналов пока нет.' }}</p>
    </div>
    <footer class="tray-action-bar">
      <span class="tray-bar-anchor">{{ current?.source }} {{ current?.refCode }}</span>
      <button v-if="current" type="button" class="tray-bar-trigger" @click="emit('open', current.id)">Открыть <kbd class="tray-kbd">↵</kbd></button>
    </footer>
  </section>
</template>

<style scoped>
.tray-library { display: flex; flex: 1; flex-direction: column; min-height: 0; }
.tray-library-controls { padding: 0 12px 10px; border-bottom: .5px solid var(--hair); }
.tray-library-search { display: flex; align-items: center; gap: 8px; min-height: 35px; padding: 0 9px;
  border-radius: var(--r-card); color: var(--meta); background: var(--wash); box-shadow: inset 0 0 0 .65px var(--hair); }
.tray-library-search:focus-within { outline: 1px solid var(--focus); }
.tray-library-search input { flex: 1; min-width: 0; height: 31px; background: none; border: 0; outline: 0; font: inherit; color: var(--ink);
  appearance: none; }
.tray-library-search input::-webkit-search-cancel-button { -webkit-appearance: none; }
.tray-library-results { overflow: auto; min-height: 0; flex: 1; padding: 0 8px 10px; }
.tray-library-section { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; margin: 12px 9px 5px;
  color: var(--meta); font-size: 11px; }
.tray-library-section h3 { margin: 0; font-size: 12px; font-weight: 650; color: var(--sub); }
.tray-library-row { display: block; width: 100%; padding: 7px 9px; position: relative; background: transparent;
  border: 0; border-radius: var(--r-button); color: var(--ink); font: inherit; text-align: left; cursor: pointer; }
.tray-library-row + .tray-library-row::before { content: ''; position: absolute; inset: 0 9px auto; height: .5px; background: var(--soft-line); }
.tray-library-row[aria-current="true"] { background: var(--selected); box-shadow: inset 0 0 0 .5px var(--card-edge); }
.tray-library-row[aria-current="true"]::before, .tray-library-row[aria-current="true"] + .tray-library-row::before { content: none; }
.tray-library-row:focus-visible { outline-offset: -1px; }
.tray-library-title, .tray-library-snippet { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.tray-library-title { margin-top: 2px; font-size: 13px; line-height: 17px; font-weight: 590; }
.tray-library-snippet, .tray-library-note { font-size: 11.5px; line-height: 16px; color: var(--sub); }
.tray-library-note { margin: 8px 9px; }
</style>
