<script setup lang="ts">
import {computed, nextTick, ref} from 'vue';
import SourceConnectionCard from '../SourceConnectionCard.vue';
import type {TelegramChat, TelegramSaveInput, TelegramSourceStatus} from '../types';
import {useActionFeedback} from '../useActionFeedback';

const props = defineProps<{
  source: TelegramSourceStatus | null;
  loadError?: string;
  save: (input: TelegramSaveInput) => Promise<TelegramSourceStatus>;
}>();

const MAX_CHATS = 100;
const numericId = /^-?[1-9][0-9]{0,20}$/;
const username = /^@?[a-z][a-z0-9_]{3,63}$/i;
const draft = ref<TelegramSaveInput | null>(null);
const adding = ref(false);
const identifier = ref('');
const identifierInput = ref<HTMLInputElement | null>(null);
const validation = ref('');
const addButton = ref<HTMLButtonElement>();

function onEscape(event: KeyboardEvent): void {
  if (event.key !== 'Escape' || feedback.state.busy || (!adding.value && !draft.value)) return;
  event.preventDefault();
  event.stopPropagation();
  if (adding.value) {
    void cancelAdd();
  } else {
    reset();
    addButton.value?.focus();
  }
}

async function cancelAdd(): Promise<void> {
  adding.value = false;
  identifier.value = '';
  validation.value = '';
  await nextTick();
  addButton.value?.focus();
}
const feedback = useActionFeedback();
const chats = computed(() => draft.value?.allowed_chats ?? props.source?.allowed_chats ?? []);
const conflict = computed(() => draft.value && props.source && draft.value.settings_revision !== props.source.settings_revision);
const editable = computed(() => props.source?.managed && props.source.configured && !conflict.value && !feedback.state.busy);

function edit(next: TelegramChat[]): void {
  if (!props.source || !editable.value) return;
  draft.value = {settings_revision: props.source.settings_revision, allowed_chats: next};
  feedback.state.message = '';
}

function setMode(chat: TelegramChat, event: Event): void {
  const mode = (event.target as HTMLSelectElement).value;
  if (mode !== 'urgent' && mode !== 'digest') return;
  edit(chats.value.map(item => item.chat_id === chat.chat_id ? {...item, mode} : item));
}

async function showInput(): Promise<void> {
  adding.value = true;
  await nextTick();
  identifierInput.value?.focus();
}

function add(): void {
  const raw = identifier.value.trim();
  const isNumeric = numericId.test(raw);
  if (!isNumeric && !username.test(raw)) {
    validation.value = 'Введи числовой ID чата или имя пользователя Telegram.';
    return;
  }
  const chatId = isNumeric ? raw : '@' + raw.replace(/^@/, '').toLowerCase();
  if (chats.value.some(item => item.chat_id === chatId)) {
    validation.value = 'Этот чат уже есть в списке.';
    return;
  }
  edit([...chats.value, {chat_id: chatId, mode: 'digest'}]);
  validation.value = '';
  identifier.value = '';
  adding.value = false;
}

function reset(): void {
  draft.value = null;
  adding.value = false;
  identifier.value = '';
  validation.value = '';
  feedback.state.message = '';
}

async function saveDraft(): Promise<void> {
  const next = draft.value;
  if (!next || !editable.value || adding.value) return;
  await feedback.run(async () => {
    const result = await props.save(next);
    draft.value = null;
    const matches = next.allowed_chats.length === result.allowed_chats.length && next.allowed_chats.every(
      (item, index) => {
        const saved = result.allowed_chats[index];
        return saved?.chat_id === item.chat_id && saved.mode === item.mode && saved.title === item.title;
      },
    );
    return matches ? 'Список чатов сохранён' : 'Список снова изменился. Показаны текущие настройки.';
  });
}
</script>

<template>
  <SourceConnectionCard
    title="Telegram"
    @keydown="onEscape"
    connected-label="Настроен"
    :connected="Boolean(source?.configured)"
    :load-error="loadError"
    :disconnected-label="source ? 'Не настроен' : 'Недоступен'"
  >
    <p v-if="!source" class="tray-card-meta">{{ loadError || 'Не удалось получить настройки Telegram с сервера.' }}</p>
    <p v-else-if="!source.configured" class="tray-card-meta">Подключи сессию Telegram на сервере.</p>
    <p v-else-if="!source.managed" class="tray-card-meta">Список чатов задаётся в конфигурации сервера.</p>
    <fieldset v-if="source || draft" class="telegram-chats" :disabled="!editable" aria-label="Чаты Telegram">
      <p v-if="!chats.length && source?.configured" class="tray-card-meta">Выбери чаты, за которыми следить</p>
      <div v-for="chat in chats" :key="chat.chat_id" class="telegram-row">
        <span class="telegram-name">
          {{ chat.title || chat.chat_id }}
          <small v-if="chat.title" class="tray-card-meta">{{ chat.chat_id }}</small>
        </span>
        <div class="telegram-controls">
          <select
            class="tray-input telegram-mode"
            :aria-label="'Режим ' + chat.chat_id"
            :value="chat.mode"
            @change="setMode(chat, $event)"
          >
            <option value="digest">Дайджест</option>
            <option value="urgent">Срочные</option>
          </select>
          <button
            type="button"
            class="tray-quiet-link"
            :aria-label="'Убрать ' + chat.chat_id"
            @click="edit(chats.filter(item => item.chat_id !== chat.chat_id))"
          >
            Убрать
          </button>
        </div>
      </div>
      <template v-if="source?.managed && source.configured">
        <form v-if="adding" class="telegram-add" @submit.prevent="add">
          <label>
            ID чата или @username
            <input ref="identifierInput" v-model="identifier" class="tray-input" autocomplete="off" @input="validation = ''">
          </label>
          <div v-if="validation" class="tray-card-meta" role="alert">{{ validation }}</div>
          <div class="tray-card-actions">
            <button type="submit" class="tray-btn tray-btn--sm" :disabled="!identifier.trim() || chats.length >= MAX_CHATS">Добавить</button>
            <button type="button" class="tray-btn tray-btn--sm tray-btn--ghost" @click="cancelAdd">Отмена</button>
          </div>
        </form>
        <button v-else ref="addButton" type="button" class="tray-btn tray-btn--sm tray-btn--ghost" :disabled="chats.length >= MAX_CHATS" @click="showInput">
          Добавить чат
        </button>
      </template>
    </fieldset>
    <div v-if="conflict && !feedback.state.busy" class="tray-banner" role="status">
      На сервере список изменился. Загрузи актуальные настройки и повтори правку.
    </div>
    <div v-if="draft" class="tray-card-actions">
      <button type="button" class="tray-btn tray-btn--sm" :disabled="!editable || adding" @click="saveDraft">
        {{ feedback.state.busy ? 'Сохраняю…' : 'Сохранить список' }}
      </button>
      <button type="button" class="tray-quiet-link" :disabled="feedback.state.busy" @click="reset">
        {{ conflict ? 'Загрузить актуальный список' : 'Отмена' }}
      </button>
    </div>
    <div v-if="feedback.state.message" :class="['tray-banner', {'tray-banner--error': feedback.state.isError}]" role="status">
      {{ feedback.state.isError ? 'Не удалось подтвердить сохранение. ' : '' }}{{ feedback.state.message }}
    </div>
  </SourceConnectionCard>
</template>

<style scoped>
.telegram-chats,
.telegram-add {
  display: grid;
  gap: var(--space-8);
  min-inline-size: 0;
  margin: 0;
  border: 0;
  padding: 0;
}
.telegram-chats > button { justify-self: start; }
.telegram-row, .telegram-controls { display: flex; align-items: center; gap: var(--space-8); }
.telegram-row { justify-content: space-between; }
.telegram-name { min-width: 0; overflow-wrap: anywhere; }
.telegram-name small { display: block; }
.telegram-mode { width: auto; }
.telegram-add input { display: block; width: 100%; box-sizing: border-box; }
@media (max-width: 460px) {
  .telegram-row { flex-direction: column; align-items: start; gap: var(--space-4); }
}
</style>
