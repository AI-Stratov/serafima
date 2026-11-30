<script setup lang="ts">
import {reactive, ref, watch} from 'vue';
import SourceConnectionCard from './SourceConnectionCard.vue';
import {useActionFeedback} from './useActionFeedback';
import {formatMailCalendarCheckMessage} from './workSourcesClient';
import type {
  MailCalendarCheckResult,
  MailCalendarSaveInput,
  MailCalendarSourceStatus,
} from './workSourcesTypes';

const props = defineProps<{
  source: MailCalendarSourceStatus;
  loadError?: string;
  save: (input: MailCalendarSaveInput) => Promise<MailCalendarSourceStatus>;
  removeSecret: () => Promise<MailCalendarSourceStatus>;
  check: () => Promise<MailCalendarCheckResult>;
  pollNow: () => Promise<Record<string, unknown>>;
}>();

const status = useActionFeedback();
const dirty = ref(false);

const form = reactive({
  caldavEnabled: props.source.caldav_enabled ?? true,
  caldavUrl: props.source.caldav_url ?? '',
  caldavUsername: props.source.caldav_username ?? '',
  meetingLeadMinutes: props.source.meeting_lead_minutes ?? 30,
  imapEnabled: Boolean(props.source.imap_enabled),
  imapHost: props.source.imap_host ?? '',
  imapPort: props.source.imap_port ?? 993,
  imapUseSsl: props.source.imap_use_ssl ?? true,
  imapUsername: props.source.imap_username ?? '',
  imapFolder: props.source.imap_folder || 'INBOX',
  importantSendersText: (props.source.important_senders ?? []).join(', '),
  pollIntervalSeconds: props.source.poll_interval_seconds ?? 0,
  caFile: props.source.ca_file ?? '',
  secret: '',
  showAdvanced: Boolean(props.source.ca_file),
});

watch(
  () => props.source,
  next => {
    if (dirty.value) {
      return;
    }
    form.caldavEnabled = next.caldav_enabled ?? true;
    form.caldavUrl = next.caldav_url ?? '';
    form.caldavUsername = next.caldav_username ?? '';
    form.meetingLeadMinutes = next.meeting_lead_minutes ?? 30;
    form.imapEnabled = Boolean(next.imap_enabled);
    form.imapHost = next.imap_host ?? '';
    form.imapPort = next.imap_port ?? 993;
    form.imapUseSsl = next.imap_use_ssl ?? true;
    form.imapUsername = next.imap_username ?? '';
    form.imapFolder = next.imap_folder || 'INBOX';
    form.importantSendersText = (next.important_senders ?? []).join(', ');
    form.pollIntervalSeconds = next.poll_interval_seconds ?? 0;
    form.caFile = next.ca_file ?? '';
  },
  {deep: true},
);

function parseSenders(raw: string): string[] {
  return raw
    .split(/[,\n]/)
    .map(item => item.trim().toLowerCase())
    .filter(Boolean);
}

function onSave(): Promise<void> {
  const lead = Number(form.meetingLeadMinutes);
  if (!Number.isInteger(lead) || lead < 5 || lead > 120) {
    status.setValidationError('Заблаговременность напоминания должна быть от 5 до 120 минут');
    return Promise.resolve();
  }
  const port = Number(form.imapPort);
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    status.setValidationError('Порт IMAP должен быть целым числом от 1 до 65535');
    return Promise.resolve();
  }
  return status.run(async () => {
    await props.save({
      caldav_enabled: form.caldavEnabled,
      caldav_url: form.caldavUrl.trim() || null,
      caldav_username: form.caldavUsername.trim() || null,
      imap_enabled: form.imapEnabled,
      imap_host: form.imapHost.trim() || null,
      imap_port: port,
      imap_use_ssl: form.imapUseSsl,
      imap_username: form.imapUsername.trim() || null,
      imap_folder: form.imapFolder.trim() || 'INBOX',
      important_senders: parseSenders(form.importantSendersText),
      meeting_lead_minutes: lead,
      poll_interval_seconds: form.pollIntervalSeconds,
      ca_file: form.caFile.trim() || null,
      secret: form.secret.trim() || null,
    });
    form.secret = '';
    dirty.value = false;
    return 'Настройки почты и календаря сохранены';
  });
}

function onCheck(): Promise<void> {
  return status.run(async () => {
    const res = await props.check();
    return formatMailCalendarCheckMessage(res);
  });
}

function onPollNow(): Promise<void> {
  return status.run(async () => {
    const res = await props.pollNow();
    const events = Number(res?.calendar_events ?? 0);
    const mailChecked = Number(res?.mail_checked ?? 0);
    return `Событий календаря: ${events}, писем проверено: ${mailChecked}`;
  });
}

function onRemoveSecret(): Promise<void> {
  return status.run(async () => {
    await props.removeSecret();
    form.secret = '';
    return 'Секрет почты и календаря удалён';
  });
}
</script>

<template>
  <SourceConnectionCard
    title="Почта и календарь"
    :connected="Boolean(source.configured)"
    :load-error="loadError"
    :message="status.state.message"
    :is-error="status.state.isError"
  >
    <label class="tray-settings-check">
      <span>Включить календарь CalDAV (только чтение)</span>
      <input v-model="form.caldavEnabled" type="checkbox" @change="dirty = true">
    </label>

    <template v-if="form.caldavEnabled">
      <label class="tray-settings-row">
        <span>Адрес CalDAV</span>
        <input
          v-model="form.caldavUrl"
          type="url"
          class="tray-input"
          placeholder="https://mail.example.org/SOGo/dav"
          @input="dirty = true"
        >
      </label>

      <div class="tray-card-actions">
        <label class="tray-settings-row tray-settings-row--grow">
          <span>Логин CalDAV</span>
          <input
            v-model="form.caldavUsername"
            type="text"
            class="tray-input"
            placeholder="user@example.org"
            @input="dirty = true"
          >
        </label>
        <label class="tray-settings-row tray-settings-row--port">
          <span>Напоминать за (мин)</span>
          <input
            v-model.number="form.meetingLeadMinutes"
            type="number"
            min="5"
            max="120"
            class="tray-input"
            @input="dirty = true"
          >
        </label>
      </div>
    </template>

    <label class="tray-settings-check">
      <span>Включить почту IMAP (опционально, строго только чтение, выключено по умолчанию)</span>
      <input v-model="form.imapEnabled" type="checkbox" @change="dirty = true">
    </label>

    <template v-if="form.imapEnabled">
      <p class="tray-card-meta">
        IMAP работает только через EXAMINE и BODY.PEEK - статус непрочитанных писем не изменяется.
      </p>
      <div class="tray-card-actions">
        <label class="tray-settings-row tray-settings-row--grow">
          <span>Сервер IMAP</span>
          <input
            v-model="form.imapHost"
            type="text"
            class="tray-input"
            placeholder="imap.example.org"
            @input="dirty = true"
          >
        </label>
        <label class="tray-settings-row tray-settings-row--port">
          <span>Порт</span>
          <input
            v-model.number="form.imapPort"
            type="number"
            min="1"
            max="65535"
            class="tray-input"
            @input="dirty = true"
          >
        </label>
      </div>

      <label class="tray-settings-check">
        <span>Использовать SSL/TLS для IMAP</span>
        <input v-model="form.imapUseSsl" type="checkbox" @change="dirty = true">
      </label>

      <div class="tray-card-actions">
        <label class="tray-settings-row tray-settings-row--grow">
          <span>Логин IMAP</span>
          <input
            v-model="form.imapUsername"
            type="text"
            class="tray-input"
            placeholder="user@example.org"
            @input="dirty = true"
          >
        </label>
        <label class="tray-settings-row tray-settings-row--narrow">
          <span>Папка</span>
          <input
            v-model="form.imapFolder"
            type="text"
            class="tray-input"
            placeholder="INBOX"
            @input="dirty = true"
          >
        </label>
      </div>

      <label class="tray-settings-row">
        <span>Важные отправители (email или @домен через запятую)</span>
        <input
          v-model="form.importantSendersText"
          type="text"
          class="tray-input"
          placeholder="lead@example.org, @alerts.example.org"
          @input="dirty = true"
        >
      </label>
    </template>

    <label class="tray-settings-row">
      <span>Пароль или JSON-секрет (credential.v2 mail_calendar.secret)</span>
      <input
        v-model="form.secret"
        type="password"
        class="tray-input tray-input--secret"
        :placeholder="source.token_configured ? 'Сохранён - оставь пустым или введи новый' : 'Пароль приложения или JSON {caldav_password, imap_password}'"
      >
    </label>

    <label class="tray-settings-row">
      <span>Опрос календаря и почты</span>
      <select v-model.number="form.pollIntervalSeconds" class="tray-input" @change="dirty = true">
        <option :value="0">Только вручную</option>
        <option :value="60">Каждую минуту</option>
        <option :value="300">Каждые 5 минут</option>
        <option :value="900">Каждые 15 минут</option>
        <option :value="1800">Каждые 30 минут</option>
      </select>
    </label>

    <div class="tray-card-actions">
      <button
        type="button"
        class="tray-quiet-link"
        @click="form.showAdvanced = !form.showAdvanced"
      >
        {{ form.showAdvanced ? 'Скрыть сертификат' : 'Корпоративный сертификат (CA)' }}
      </button>
    </div>
    <label v-if="form.showAdvanced" class="tray-settings-row">
      <span>Путь к PEM-сертификату на сервере</span>
      <input
        v-model="form.caFile"
        type="text"
        class="tray-input"
        placeholder="/etc/ssl/certs/corp-ca.pem"
        @input="dirty = true"
      >
    </label>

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
        :disabled="status.state.busy || !source.configured"
        @click="onCheck"
      >
        Проверить
      </button>
      <button
        type="button"
        class="tray-btn tray-btn--sm tray-btn--ghost"
        :disabled="status.state.busy || !source.configured"
        @click="onPollNow"
      >
        Обновить сейчас
      </button>
      <button
        v-if="source.token_configured"
        type="button"
        class="tray-btn tray-btn--sm tray-btn--ghost"
        :disabled="status.state.busy"
        @click="onRemoveSecret"
      >
        Удалить секрет
      </button>
    </template>
  </SourceConnectionCard>
</template>
