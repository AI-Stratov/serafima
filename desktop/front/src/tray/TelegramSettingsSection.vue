<script setup lang="ts">
import {reactive, ref, watch} from 'vue';
import SourceConnectionCard from './SourceConnectionCard.vue';
import type {TelegramChat, TelegramChatMode} from './types';
import {useActionFeedback} from './useActionFeedback';
import {formatTelegramCheckMessage} from './workSourcesClient';
import type {
  TelegramCheckResult,
  TelegramFullSaveInput,
  TelegramFullSourceStatus,
  TelegramSessionBackend,
} from './workSourcesTypes';

const props = defineProps<{
  source: TelegramFullSourceStatus | null;
  loadError?: string;
  save: (input: TelegramFullSaveInput) => Promise<TelegramFullSourceStatus>;
  removeSession: () => Promise<TelegramFullSourceStatus>;
  check: () => Promise<TelegramCheckResult>;
  pollNow: () => Promise<Record<string, unknown>>;
}>();

const NUMERIC_CHAT_ID = /^-?[1-9][0-9]{0,20}$/;
const USERNAME_CHAT_ID = /^@?[a-z][a-z0-9_]{3,63}$/i;
const DEFAULT_WARNING =
  'Используй отдельную сессию только для Серафимы (serafima-telegram-login). Не передавай один и тот же auth_key или файл сессии другим клиентам - Telegram сбросит авторизацию.';

const status = useActionFeedback();
const dirty = ref(false);
const chatError = ref('');

const form = reactive({
  apiId: props.source?.api_id ? String(props.source.api_id) : '',
  sessionBackend: (props.source?.session_backend ?? 'sqlite') as TelegramSessionBackend,
  sessionName: props.source?.session_name || 'serafima_readonly',
  backendDsn: '',
  pollIntervalSeconds: props.source?.poll_interval_seconds ?? 0,
  mentionHandlesText: (props.source?.mention_handles ?? []).join(', '),
  allowedChats: (props.source?.allowed_chats ?? []).map(item => ({...item})) as TelegramChat[],
  sessionSecret: '',
  newChatId: '',
  newChatTitle: '',
  newChatMode: 'digest' as TelegramChatMode,
});

watch(
  () => props.source,
  next => {
    if (!next || dirty.value) {
      return;
    }
    form.apiId = next.api_id ? String(next.api_id) : '';
    form.sessionBackend = next.session_backend ?? 'sqlite';
    form.sessionName = next.session_name || 'serafima_readonly';
    form.pollIntervalSeconds = next.poll_interval_seconds ?? 0;
    form.mentionHandlesText = (next.mention_handles ?? []).join(', ');
    form.allowedChats = (next.allowed_chats ?? []).map(item => ({...item}));
  },
  {deep: true},
);

function parseHandles(raw: string): string[] {
  return raw
    .split(/[,\n]/)
    .map(item => item.trim())
    .filter(Boolean);
}

function addAllowedChat(): void {
  const raw = form.newChatId.trim();
  const isNumeric = NUMERIC_CHAT_ID.test(raw);
  if (!isNumeric && !USERNAME_CHAT_ID.test(raw)) {
    chatError.value = 'Укажи числовой ID чата (например -100123456) или @username';
    return;
  }
  const normalizedId = isNumeric ? raw : `@${raw.replace(/^@/, '').toLowerCase()}`;
  if (form.allowedChats.some(item => item.chat_id === normalizedId)) {
    chatError.value = 'Этот чат уже есть в списке разрешённых';
    return;
  }
  const title = form.newChatTitle.trim();
  form.allowedChats.push({
    chat_id: normalizedId,
    mode: form.newChatMode,
    ...(title ? {title} : {}),
  });
  form.newChatId = '';
  form.newChatTitle = '';
  form.newChatMode = 'digest';
  chatError.value = '';
  dirty.value = true;
}

function removeAllowedChat(chatId: string): void {
  form.allowedChats = form.allowedChats.filter(item => item.chat_id !== chatId);
  dirty.value = true;
}

function updateChatMode(chatId: string, event: Event): void {
  const mode = (event.target as HTMLSelectElement).value;
  if (mode !== 'urgent' && mode !== 'digest') {
    return;
  }
  form.allowedChats = form.allowedChats.map(item =>
    item.chat_id === chatId ? {...item, mode} : item,
  );
  dirty.value = true;
}

function onSave(): Promise<void> {
  const rawApiId = form.apiId.trim();
  let parsedApiId: number | null = null;
  if (rawApiId) {
    const num = Number(rawApiId);
    if (!Number.isInteger(num) || num < 1 || num > 2_147_483_647) {
      status.setValidationError('api_id должен быть положительным целым числом');
      return Promise.resolve();
    }
    parsedApiId = num;
  }
  const payload: TelegramFullSaveInput = {
    api_id: parsedApiId,
    session_backend: form.sessionBackend,
    session_name: form.sessionName.trim() || 'serafima_readonly',
    poll_interval_seconds: form.pollIntervalSeconds,
    mention_handles: parseHandles(form.mentionHandlesText),
    allowed_chats: form.allowedChats.map(item => ({
      chat_id: item.chat_id,
      mode: item.mode,
      ...(item.title ? {title: item.title} : {}),
    })),
    session_secret: form.sessionSecret.trim() || null,
  };
  if (form.sessionBackend !== 'sqlite' && form.backendDsn.trim()) {
    payload.backend_dsn = form.backendDsn.trim();
  }
  return status.run(async () => {
    await props.save(payload);
    form.sessionSecret = '';
    form.backendDsn = '';
    dirty.value = false;
    return 'Настройки Telegram сохранены';
  });
}

function onCheck(): Promise<void> {
  return status.run(async () => {
    const res = await props.check();
    return formatTelegramCheckMessage(res);
  });
}

function onPollNow(): Promise<void> {
  return status.run(async () => {
    const res = await props.pollNow();
    const fetched = Number(res?.ingested ?? res?.messages_fetched ?? res?.polled ?? 0);
    const urgent = Number(res?.urgent_published ?? 0);
    return `Прочитано сообщений Telegram: ${fetched}, срочных карточек: ${urgent}`;
  });
}

function onRemoveSession(): Promise<void> {
  return status.run(async () => {
    await props.removeSession();
    form.sessionSecret = '';
    return 'Секрет сессии Telegram удалён';
  });
}
</script>

<template>
  <SourceConnectionCard
    title="Telegram (только чтение)"
    :connected="Boolean(source?.configured)"
    :load-error="loadError"
    :message="status.state.message"
    :is-error="status.state.isError"
  >
    <p class="tray-banner" data-testid="telegram-session-warning">
      {{ source?.session_warning || DEFAULT_WARNING }}
    </p>

    <div class="tray-card-actions">
      <label class="tray-settings-row tray-settings-row--port">
        <span>API ID</span>
        <input
          v-model="form.apiId"
          type="text"
          inputmode="numeric"
          class="tray-input"
          placeholder="123456"
          @input="dirty = true"
        >
      </label>
      <label class="tray-settings-row tray-settings-row--grow">
        <span>Бэкенд сессии</span>
        <select v-model="form.sessionBackend" class="tray-input" @change="dirty = true">
          <option value="sqlite">sqlite (локальный файл / StringSession)</option>
          <option value="redisthon">redisthon (Redis)</option>
          <option value="alchemysession">alchemysession (SQLAlchemy)</option>
        </select>
      </label>
    </div>

    <label class="tray-settings-row">
      <span>Имя сессии (session_name)</span>
      <input
        v-model="form.sessionName"
        type="text"
        class="tray-input"
        placeholder="serafima_readonly"
        @input="dirty = true"
      >
    </label>

    <label v-if="form.sessionBackend !== 'sqlite'" class="tray-settings-row">
      <span>DSN внешнего хранилища сессии (backend_dsn)</span>
      <input
        v-model="form.backendDsn"
        type="password"
        class="tray-input tray-input--secret"
        :placeholder="source?.backend_dsn_configured ? 'Сохранён - оставь пустым или введи новый DSN' : 'redis://... или postgresql://...'"
        @input="dirty = true"
      >
    </label>

    <label class="tray-settings-row">
      <span>Секрет сессии (credential.v2 telegram.session)</span>
      <input
        v-model="form.sessionSecret"
        type="password"
        class="tray-input tray-input--secret"
        :placeholder="source?.token_configured ? 'Сохранён - оставь пустым или введи новый' : 'JSON {api_hash, session_string} из serafima-telegram-login'"
      >
    </label>

    <div class="tray-card-actions">
      <label class="tray-settings-row tray-settings-row--grow">
        <span>Упоминания (через запятую)</span>
        <input
          v-model="form.mentionHandlesText"
          type="text"
          class="tray-input"
          placeholder="@username, Имя"
          @input="dirty = true"
        >
      </label>
      <label class="tray-settings-row tray-settings-row--port">
        <span>Опрос</span>
        <select v-model.number="form.pollIntervalSeconds" class="tray-input" @change="dirty = true">
          <option :value="0">Вручную</option>
          <option :value="60">1 мин</option>
          <option :value="300">5 мин</option>
          <option :value="900">15 мин</option>
        </select>
      </label>
    </div>

    <div class="tray-settings-row">
      <span>Разрешённые чаты (allowlist, пусто - чтение заблокировано)</span>
      <div
        v-for="chat in form.allowedChats"
        :key="chat.chat_id"
        class="tray-card-actions"
        data-testid="telegram-allowed-chat-row"
      >
        <span class="tray-settings-row--grow">
          {{ chat.title ? `${chat.title} (${chat.chat_id})` : chat.chat_id }}
        </span>
        <select
          class="tray-input tray-settings-row--narrow"
          :aria-label="`Режим чата ${chat.chat_id}`"
          :value="chat.mode"
          @change="updateChatMode(chat.chat_id, $event)"
        >
          <option value="digest">digest</option>
          <option value="urgent">urgent</option>
        </select>
        <button
          type="button"
          class="tray-quiet-link"
          :aria-label="`Удалить чат ${chat.chat_id}`"
          @click="removeAllowedChat(chat.chat_id)"
        >
          Убрать
        </button>
      </div>

      <div class="tray-card-actions">
        <input
          v-model="form.newChatId"
          type="text"
          class="tray-input tray-settings-row--grow"
          aria-label="ID чата или @username"
          placeholder="-100123456 или @team_chat"
          @input="chatError = ''"
        >
        <input
          v-model="form.newChatTitle"
          type="text"
          class="tray-input tray-settings-row--grow"
          aria-label="Название чата"
          placeholder="Название (опционально)"
        >
        <select
          v-model="form.newChatMode"
          class="tray-input tray-settings-row--narrow"
          aria-label="Режим нового чата"
        >
          <option value="digest">digest</option>
          <option value="urgent">urgent</option>
        </select>
        <button
          type="button"
          class="tray-btn tray-btn--sm tray-btn--ghost"
          @click="addAllowedChat"
        >
          Добавить чат
        </button>
      </div>
      <div v-if="chatError" class="tray-card-meta" role="alert">{{ chatError }}</div>
    </div>

    <template #actions>
      <button
        type="button"
        class="tray-btn tray-btn--sm tray-btn--vault"
        :disabled="status.state.busy"
        @click="onSave"
      >
        Сохранить
      </button>
      <button
        type="button"
        class="tray-btn tray-btn--sm tray-btn--ghost"
        :disabled="status.state.busy || !source?.configured"
        @click="onCheck"
      >
        Проверить
      </button>
      <button
        type="button"
        class="tray-btn tray-btn--sm tray-btn--ghost"
        :disabled="status.state.busy || !source?.configured"
        @click="onPollNow"
      >
        Обновить сейчас
      </button>
      <button
        v-if="source?.token_configured"
        type="button"
        class="tray-btn tray-btn--sm tray-btn--ghost"
        :disabled="status.state.busy"
        @click="onRemoveSession"
      >
        Удалить сессию
      </button>
    </template>
  </SourceConnectionCard>
</template>
