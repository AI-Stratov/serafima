<script setup lang="ts">
import {reactive, ref, watch} from 'vue';
import SourceConnectionCard from './SourceConnectionCard.vue';
import {useActionFeedback} from './useActionFeedback';
import {formatSentryCheckMessage} from './workSourcesClient';
import type {
  SentryCheckResult,
  SentrySaveInput,
  SentrySourceStatus,
} from './workSourcesTypes';

const props = defineProps<{
  source: SentrySourceStatus;
  loadError?: string;
  save: (input: SentrySaveInput) => Promise<SentrySourceStatus>;
  removeToken: () => Promise<SentrySourceStatus>;
  check: () => Promise<SentryCheckResult>;
  pollNow: () => Promise<Record<string, unknown>>;
}>();

const status = useActionFeedback();
const dirty = ref(false);
const lastCheck = ref<SentryCheckResult | null>(null);

const form = reactive({
  baseUrl: props.source.base_url ?? '',
  organization: props.source.organization ?? '',
  projectsText: (props.source.projects ?? []).join(', '),
  pollIntervalSeconds: props.source.poll_interval_seconds ?? 0,
  writeEnabled: Boolean(props.source.write_enabled),
  caFile: props.source.ca_file ?? '',
  token: '',
  showAdvanced: Boolean(props.source.ca_file),
});

watch(
  () => props.source,
  next => {
    if (dirty.value) {
      return;
    }
    form.baseUrl = next.base_url ?? '';
    form.organization = next.organization ?? '';
    form.projectsText = (next.projects ?? []).join(', ');
    form.pollIntervalSeconds = next.poll_interval_seconds ?? 0;
    form.writeEnabled = Boolean(next.write_enabled);
    form.caFile = next.ca_file ?? '';
  },
  {deep: true},
);

function parseProjects(raw: string): string[] {
  return raw
    .split(/[,\n]/)
    .map(item => item.trim())
    .filter(Boolean);
}

function onSave(): Promise<void> {
  return status.run(async () => {
    await props.save({
      base_url: form.baseUrl.trim(),
      organization: form.organization.trim(),
      projects: parseProjects(form.projectsText),
      poll_interval_seconds: form.pollIntervalSeconds,
      write_enabled: form.writeEnabled,
      ca_file: form.caFile.trim() || null,
      token: form.token.trim() || null,
    });
    form.token = '';
    dirty.value = false;
    return 'Настройки Sentry сохранены';
  });
}

function onCheck(): Promise<void> {
  return status.run(async () => {
    const res = await props.check();
    lastCheck.value = res;
    return formatSentryCheckMessage(res);
  });
}

function onPollNow(): Promise<void> {
  return status.run(async () => {
    const res = await props.pollNow();
    const polled = Number(res?.polled ?? 0);
    const published = Number(res?.published ?? 0);
    return `Проверено проблем Sentry: ${polled}, в ленте: ${published}`;
  });
}

function onRemoveToken(): Promise<void> {
  return status.run(async () => {
    await props.removeToken();
    form.token = '';
    lastCheck.value = null;
    return 'Токен Sentry удалён';
  });
}
</script>

<template>
  <SourceConnectionCard
    title="Sentry"
    :connected="Boolean(source.configured)"
    :load-error="loadError"
    :message="status.state.message"
    :is-error="status.state.isError"
  >
    <label class="tray-settings-row">
      <span>Адрес Sentry</span>
      <input
        v-model="form.baseUrl"
        type="url"
        class="tray-input"
        placeholder="https://sentry.example.org"
        @input="dirty = true"
      >
    </label>

    <label class="tray-settings-row">
      <span>Организация (slug)</span>
      <input
        v-model="form.organization"
        type="text"
        class="tray-input"
        placeholder="my-org"
        @input="dirty = true"
      >
    </label>

    <label class="tray-settings-row">
      <span>Проекты (через запятую, пусто - все проекты)</span>
      <input
        v-model="form.projectsText"
        type="text"
        class="tray-input"
        placeholder="backend, frontend"
        @input="dirty = true"
      >
    </label>

    <label class="tray-settings-row">
      <span>Токен доступа (credential.v2 sentry.token)</span>
      <input
        v-model="form.token"
        type="password"
        class="tray-input tray-input--secret"
        :placeholder="source.token_configured ? 'Сохранён - оставь пустым или введи новый' : 'Auth Token (event:read)'"
      >
    </label>

    <label class="tray-settings-row">
      <span>Опрос ошибок</span>
      <select v-model.number="form.pollIntervalSeconds" class="tray-input" @change="dirty = true">
        <option :value="0">Только вручную</option>
        <option :value="60">Каждую минуту</option>
        <option :value="300">Каждые 5 минут</option>
        <option :value="900">Каждые 15 минут</option>
        <option :value="1800">Каждые 30 минут</option>
      </select>
    </label>

    <label class="tray-settings-check">
      <span>Разрешить изменение статуса issue через Action Gate (write_enabled)</span>
      <input v-model="form.writeEnabled" type="checkbox" @change="dirty = true">
    </label>
    <p class="tray-card-meta">
      Локальный переключатель write_enabled не зависит от прав (scopes) токена Sentry: фактические права токена проверяются отдельно через кнопку «Проверить».
    </p>

    <div v-if="lastCheck" class="tray-card-meta" data-testid="sentry-scopes-report">
      <template v-if="lastCheck.scopes_known">
        Права токена (auth.scopes): {{ (lastCheck.scopes ?? []).join(', ') || 'нет' }}.
        event:write: {{ lastCheck.has_event_write ? 'есть' : 'отсутствует' }}.
      </template>
      <template v-else>
        Сервер Sentry не вернул auth.scopes - права токена не установлены (scopes_known=false).
      </template>
    </div>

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
        :disabled="status.state.busy || !form.baseUrl.trim()"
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
        @click="onRemoveToken"
      >
        Удалить токен
      </button>
    </template>
  </SourceConnectionCard>
</template>
