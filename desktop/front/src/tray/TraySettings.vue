<script setup lang="ts">
import {computed, reactive, ref, watch} from 'vue';
import SourceConnectionCard from './SourceConnectionCard.vue';
import TelegramChats from './sources/TelegramChats.vue';
import WorkSourcesSettings from './WorkSourcesSettings.vue';
import MemoryTab from './memory/MemoryTab.vue';
import TrayGeneralSettings from './TrayGeneralSettings.vue';
import type {
  ContextRule,
  DiagnosticEntry,
  HotkeyState,
  SettingsTab,
  SourcesStatus,
  TelegramSaveInput,
  TelegramSourceStatus,
  TrayTransport,
  TrayPrefs,
  WorkSourcesActions,
} from './types';
import {formatError} from './errors';
import {useActionFeedback} from './useActionFeedback';

const DEFAULT_JQL = 'assignee = currentUser() AND resolution = Unresolved ORDER BY updated DESC';
const DEFAULT_STACKCHAN_PORT = 8788;

const props = defineProps<{
  tab: SettingsTab;
  prefs: TrayPrefs;
  hotkey: HotkeyState;
  autostartEnabled: boolean;
  quietUntil: string | null;
  rules: ContextRule[];
  savePrefs: (prefs: Parameters<TrayTransport['savePrefs']>[0]) => Promise<boolean>;
  toggleRule: (ruleId: string, enabled: boolean) => Promise<void>;
  sources: SourcesStatus | null;
  workSources?: WorkSourcesActions;
  saveTelegram?: (input: TelegramSaveInput) => Promise<TelegramSourceStatus>;
  saveGitLab: (input: {base_url: string; token: string}) => Promise<unknown>;
  removeGitLab: () => Promise<unknown>;
  checkGitLab: () => Promise<Record<string, unknown>>;
  configureGitLabWatch: (input: {enabled: boolean; url: string | null}) => Promise<unknown>;
  saveJira: (input: {
    base_url: string;
    poll_jql: string;
    poll_interval_seconds: number;
    ca_file: string | null;
    token: string | null;
  }) => Promise<unknown>;
  removeJiraToken: () => Promise<unknown>;
  checkJira: () => Promise<Record<string, unknown>>;
  pollJiraNow: () => Promise<Record<string, unknown>>;
  saveConfluence?: (input: {
    base_url: string;
    default_space: string | null;
    ca_file: string | null;
    token: string | null;
  }) => Promise<unknown>;
  removeConfluenceToken?: () => Promise<unknown>;
  checkConfluence?: () => Promise<Record<string, unknown>>;
  saveVoice?: (input: {
    stt_url: string;
    stt_model: string | null;
    stt_language: string | null;
    tts_url: string | null;
    tts_model: string | null;
    tts_voice: string | null;
    ws_enabled: boolean;
    port: number;
    persona_name: string | null;
    stt_token: string | null;
  }) => Promise<unknown>;
  removeVoiceToken?: () => Promise<unknown>;
  checkVoice?: () => Promise<Record<string, unknown>>;
  addRule: (input: {
    scope_kind: 'global' | 'project';
    project_key?: string | null;
    text: string;
  }) => Promise<unknown>;
  micDevices?: string[];
  appVersion?: string;
  diagnostics?: DiagnosticEntry[];
  serverId?: string;
  connected?: boolean;
}>();

const emit = defineEmits<{
  changeTab: [tab: SettingsTab];
  setQuiet: [minutes: number | null];
  clearDiagnostics: [];
}>();

const sourceErrors = computed(() => {
  const sources = props.sources;
  const unavailable = (source?: {available: boolean; error: string | null}) =>
    source && !source.available ? formatError(source.error || 'Не удалось загрузить настройки источника') : undefined;
  return {
    gitlab: unavailable(sources?.gitlab),
    jira: unavailable(sources?.jira),
    confluence: unavailable(sources?.confluence),
    voice: unavailable(sources?.voice),
    telegram: sources?.telegram && 'error' in sources.telegram ? formatError(sources.telegram.error) : undefined,
  };
});

const gitlabStatus = useActionFeedback();
const jiraStatus = useActionFeedback();
const confluenceStatus = useActionFeedback();
const voiceStatus = useActionFeedback();

const gitlabDirty = ref(false);
const jiraDirty = ref(false);
const confluenceDirty = ref(false);
const voiceDirty = ref(false);

const gitlabForm = reactive({
  baseUrl: props.sources?.gitlab?.instance_url ?? '',
  token: '',
  watchEnabled: props.sources?.gitlab?.watch?.enabled ?? false,
  watchUrl: props.sources?.gitlab?.watch?.url ?? '',
});

const jiraForm = reactive({
  baseUrl: props.sources?.jira?.base_url ?? '',
  token: '',
  pollJql: props.sources?.jira?.poll_jql || DEFAULT_JQL,
  pollIntervalSeconds: props.sources?.jira?.poll_interval_seconds ?? 300,
  caFile: props.sources?.jira?.ca_file ?? '',
  showAdvanced: Boolean(props.sources?.jira?.ca_file),
});

const confluenceForm = reactive({
  baseUrl: props.sources?.confluence?.base_url ?? '',
  token: '',
  defaultSpace: props.sources?.confluence?.default_space ?? '',
  caFile: props.sources?.confluence?.ca_file ?? '',
  showAdvanced: Boolean(props.sources?.confluence?.ca_file),
});

const voiceForm = reactive({
  sttUrl: props.sources?.voice?.stt_url ?? '',
  sttToken: '',
  sttModel: props.sources?.voice?.stt_model ?? 'whisper-1',
  sttLanguage: props.sources?.voice?.stt_language ?? 'ru',
  ttsUrl: props.sources?.voice?.tts_url ?? '',
  ttsModel: props.sources?.voice?.tts_model ?? 'tts-1',
  ttsVoice: props.sources?.voice?.tts_voice ?? 'alloy',
  wsEnabled: Boolean(props.sources?.voice?.ws_enabled),
  port: props.sources?.voice?.port ?? 0,
  personaName: props.sources?.voice?.persona_name ?? 'Серафима',
  showTts: Boolean(props.sources?.voice?.tts_url),
});

watch(
  () => props.sources,
  next => {
    if (!next) {
      return;
    }
    if (!gitlabDirty.value) {
      gitlabForm.baseUrl = next.gitlab?.instance_url ?? '';
      gitlabForm.watchEnabled = Boolean(next.gitlab?.watch?.enabled);
      gitlabForm.watchUrl = next.gitlab?.watch?.url ?? '';
    }
    if (!jiraDirty.value) {
      jiraForm.baseUrl = next.jira?.base_url ?? '';
      jiraForm.pollJql = next.jira?.poll_jql || DEFAULT_JQL;
      if (typeof next.jira?.poll_interval_seconds === 'number') {
        jiraForm.pollIntervalSeconds = next.jira.poll_interval_seconds;
      }
      jiraForm.caFile = next.jira?.ca_file ?? '';
    }
    if (!confluenceDirty.value && next.confluence) {
      confluenceForm.baseUrl = next.confluence.base_url ?? '';
      confluenceForm.defaultSpace = next.confluence.default_space ?? '';
      confluenceForm.caFile = next.confluence.ca_file ?? '';
    }
    if (!voiceDirty.value && next.voice) {
      voiceForm.sttUrl = next.voice.stt_url ?? '';
      voiceForm.sttModel = next.voice.stt_model || 'whisper-1';
      voiceForm.sttLanguage = next.voice.stt_language || 'ru';
      voiceForm.ttsUrl = next.voice.tts_url ?? '';
      voiceForm.ttsModel = next.voice.tts_model || 'tts-1';
      voiceForm.ttsVoice = next.voice.tts_voice || 'alloy';
      voiceForm.wsEnabled = Boolean(next.voice.ws_enabled);
      voiceForm.port = next.voice.port ?? 0;
      voiceForm.personaName = next.voice.persona_name || 'Серафима';
    }
  },
  {deep: true},
);

function onSaveGitLab(): Promise<void> {
  return gitlabStatus.run(async () => {
    await props.saveGitLab({
      base_url: gitlabForm.baseUrl.trim(),
      token: gitlabForm.token.trim(),
    });
    gitlabForm.token = '';
    gitlabDirty.value = false;
    return 'Подключение GitLab сохранено';
  });
}

function onCheckGitLab(): Promise<void> {
  return gitlabStatus.run(async () => {
    const res = await props.checkGitLab();
    const who = typeof res.username === 'string' ? res.username : '';
    return who ? `Связь есть (${who})` : 'Связь с GitLab подтверждена';
  });
}

function onRemoveGitLab(): Promise<void> {
  return gitlabStatus.run(async () => {
    await props.removeGitLab();
    gitlabForm.token = '';
    return 'Токен GitLab удалён';
  });
}

function watchReasonLabel(code: string): string {
  switch (code) {
    case 'account_changed': return 'Аккаунт GitLab изменился. Проверь подключение и включи наблюдение снова.';
    case 'not_configured': return 'Для наблюдения нужен токен GitLab.';
    case 'rate_limited': return 'GitLab ограничил частоту запросов. Наблюдение продолжится позже.';
    case 'gitlab_timeout': return 'GitLab не ответил при проверке новых запросов на слияние.';
    case 'watch_item_capacity': return 'Очередь наблюдения заполнена. Новые запросы появятся после обработки текущих.';
    default: return 'Не удалось обновить наблюдение. Проверь подключение к GitLab.';
  }
}

function onSaveWatch(): Promise<void> {
  return gitlabStatus.run(async () => {
    await props.configureGitLabWatch({
      enabled: gitlabForm.watchEnabled,
      url: gitlabForm.watchEnabled ? gitlabForm.watchUrl.trim() || null : null,
    });
    gitlabDirty.value = false;
    if (gitlabForm.watchEnabled) {
      return 'Наблюдение за запросами на слияние включено';
    }
    return gitlabForm.watchUrl.trim()
      ? 'Наблюдение выключено - поставь галочку выше, чтобы включить'
      : 'Наблюдение выключено';
  });
}

function onSaveJira(): Promise<void> {
  return jiraStatus.run(async () => {
    await props.saveJira({
      base_url: jiraForm.baseUrl.trim(),
      poll_jql: jiraForm.pollJql.trim(),
      poll_interval_seconds: jiraForm.pollIntervalSeconds,
      ca_file: jiraForm.caFile.trim() || null,
      token: jiraForm.token.trim() || null,
    });
    jiraForm.token = '';
    jiraDirty.value = false;
    return 'Настройки Jira сохранены';
  });
}

function onCheckJira(): Promise<void> {
  return jiraStatus.run(async () => {
    const res = await props.checkJira();
    const account = typeof res?.account === 'string' ? res.account : '';
    return account ? `Связь есть (${account})` : 'Связь с Jira подтверждена';
  });
}

function onPollJira(): Promise<void> {
  return jiraStatus.run(async () => {
    const res = await props.pollJiraNow();
    const polled = Number(res?.polled ?? 0);
    const published = Number(res?.published ?? 0);
    return `Проверено задач: ${polled}, в ленте: ${published}`;
  });
}

function onRemoveJiraToken(): Promise<void> {
  return jiraStatus.run(async () => {
    await props.removeJiraToken();
    jiraForm.token = '';
    return 'Токен Jira удалён';
  });
}

function onSaveConfluence(): Promise<void> {
  const saveFn = props.saveConfluence;
  if (!saveFn) {
    return Promise.resolve();
  }
  return confluenceStatus.run(async () => {
    await saveFn({
      base_url: confluenceForm.baseUrl.trim(),
      default_space: confluenceForm.defaultSpace.trim() || null,
      ca_file: confluenceForm.caFile.trim() || null,
      token: confluenceForm.token.trim() || null,
    });
    confluenceForm.token = '';
    confluenceDirty.value = false;
    return 'Настройки Confluence сохранены';
  });
}

function onCheckConfluence(): Promise<void> {
  const checkFn = props.checkConfluence;
  if (!checkFn) {
    return Promise.resolve();
  }
  return confluenceStatus.run(async () => {
    const res = await checkFn();
    const account = typeof res?.account === 'string' ? res.account : '';
    return account ? `Связь есть (${account})` : 'Связь с Confluence подтверждена';
  });
}

function onRemoveConfluenceToken(): Promise<void> {
  const removeFn = props.removeConfluenceToken;
  if (!removeFn) {
    return Promise.resolve();
  }
  return confluenceStatus.run(async () => {
    await removeFn();
    confluenceForm.token = '';
    return 'Токен Confluence удалён';
  });
}

function onVoiceWsToggle(): void {
  voiceDirty.value = true;
  if (voiceForm.wsEnabled && !(Number(voiceForm.port) > 0)) {
    voiceForm.port = DEFAULT_STACKCHAN_PORT;
  }
}

async function onSaveVoice(): Promise<void> {
  const saveFn = props.saveVoice;
  if (!saveFn) {
    return;
  }
  const rawPort = Number(voiceForm.port);
  if (voiceForm.wsEnabled && (!Number.isInteger(rawPort) || rawPort < 1024 || rawPort > 65535)) {
    voiceStatus.setValidationError('Укажи корректный порт WebSocket (1024-65535), например 8788');
    return;
  }
  const port =
    voiceForm.wsEnabled
      ? rawPort
      : Number.isInteger(rawPort) && rawPort >= 1024 && rawPort <= 65535
        ? rawPort
        : 0;
  await voiceStatus.run(async () => {
    await saveFn({
      stt_url: voiceForm.sttUrl.trim(),
      stt_model: voiceForm.sttModel.trim() || null,
      stt_language: voiceForm.sttLanguage.trim() || null,
      tts_url: voiceForm.ttsUrl.trim() || null,
      tts_model: voiceForm.ttsModel.trim() || null,
      tts_voice: voiceForm.ttsVoice.trim() || null,
      ws_enabled: voiceForm.wsEnabled,
      port,
      persona_name: voiceForm.personaName.trim() || null,
      stt_token: voiceForm.sttToken.trim() || null,
    });
    voiceForm.sttToken = '';
    voiceDirty.value = false;
    return 'Настройки голоса и Стакчана сохранены';
  });
}

function onCheckVoice(): Promise<void> {
  const checkFn = props.checkVoice;
  if (!checkFn) {
    return Promise.resolve();
  }
  return voiceStatus.run(async () => {
    const res = await checkFn();
    const latency = typeof res?.latency_ms === 'number' ? ` (${res.latency_ms} мс)` : '';
    return `Сервис распознавания отвечает${latency}`;
  });
}

function onRemoveVoiceToken(): Promise<void> {
  const removeFn = props.removeVoiceToken;
  if (!removeFn) {
    return Promise.resolve();
  }
  return voiceStatus.run(async () => {
    await removeFn();
    voiceForm.sttToken = '';
    return 'Токен речевого сервиса удалён';
  });
}
</script>

<template>
  <section class="tray-settings" aria-label="Настройки">
    <div class="tray-tabs" role="tablist">
      <button
        type="button"
        role="tab"
        :aria-selected="tab === 'sources'"
        :class="['tray-tab', {'tray-tab--active': tab === 'sources'}]"
        @click="emit('changeTab', 'sources')"
      >
        Источники
      </button>
      <button
        type="button"
        role="tab"
        :aria-selected="tab === 'general'"
        :class="['tray-tab', {'tray-tab--active': tab === 'general'}]"
        @click="emit('changeTab', 'general')"
      >
        Общее
      </button>
      <button
        type="button"
        role="tab"
        :aria-selected="tab === 'memory'"
        :class="['tray-tab', {'tray-tab--active': tab === 'memory'}]"
        @click="emit('changeTab', 'memory')"
      >
        Память
      </button>
    </div>

    <template v-if="tab === 'sources' && sources">
      <SourceConnectionCard
        title="GitLab"
        :connected="Boolean(sources?.gitlab?.configured)"
        :load-error="sourceErrors.gitlab"
        :message="gitlabStatus.state.message"
        :is-error="gitlabStatus.state.isError"
      >
        <label class="tray-settings-row">
          <span>Адрес GitLab</span>
          <input
            v-model="gitlabForm.baseUrl"
            type="url"
            class="tray-input"
            placeholder="https://gitlab.company.ru"
            @input="gitlabDirty = true"
          >
        </label>

        <label class="tray-settings-row">
          <span>Личный токен доступа</span>
          <input
            v-model="gitlabForm.token"
            type="password"
            class="tray-input tray-input--secret"
            :placeholder="sources?.gitlab?.configured ? 'Сохранён - введи новый для замены' : 'токен доступа GitLab'"
          >
        </label>

        <template #actions>
          <button
            type="button"
            class="tray-btn tray-btn--sm tray-btn--vault"
            :disabled="gitlabStatus.state.busy || !gitlabForm.baseUrl.trim() || !gitlabForm.token.trim()"
            @click="onSaveGitLab"
          >
            Сохранить
          </button>
          <button
            type="button"
            class="tray-btn tray-btn--sm tray-btn--ghost"
            :disabled="gitlabStatus.state.busy || !sources?.gitlab?.configured"
            @click="onCheckGitLab"
          >
            Проверить
          </button>
          <button
            v-if="sources?.gitlab?.configured"
            type="button"
            class="tray-btn tray-btn--sm tray-btn--ghost"
            :disabled="gitlabStatus.state.busy"
            @click="onRemoveGitLab"
          >
            Удалить токен
          </button>
        </template>

        <template #extra>
          <p v-if="sources.gitlab.watch.reason_code" class="tray-card-meta" role="status">
            {{ watchReasonLabel(sources.gitlab.watch.reason_code) }}
          </p>
          <label class="tray-settings-check">
            <span>Следить за входящими запросами на слияние</span>
            <input v-model="gitlabForm.watchEnabled" type="checkbox" @change="gitlabDirty = true">
          </label>
          <label class="tray-settings-row">
            <span>Ссылка на проект или запрос на слияние</span>
            <input
              v-model="gitlabForm.watchUrl"
              type="url"
              class="tray-input"
              placeholder="https://gitlab.company.ru/team/service"
              @input="gitlabDirty = true"
            >
          </label>
          <div class="tray-card-actions">
            <button
              type="button"
              class="tray-chip-btn"
              :disabled="gitlabStatus.state.busy || !sources.gitlab.watch.available || !sources.gitlab.configured"
              @click="onSaveWatch"
            >
              Сохранить наблюдение
            </button>
          </div>
        </template>
      </SourceConnectionCard>

      <SourceConnectionCard
        title="Jira Server / Data Center"
        :connected="Boolean(sources?.jira?.configured)"
        :load-error="sourceErrors.jira"
        :message="jiraStatus.state.message"
        :is-error="jiraStatus.state.isError"
      >
        <label class="tray-settings-row">
          <span>Адрес Jira</span>
          <input
            v-model="jiraForm.baseUrl"
            type="url"
            class="tray-input"
            placeholder="https://jira.company.ru"
            @input="jiraDirty = true"
          >
        </label>

        <label class="tray-settings-row">
          <span>Личный токен доступа</span>
          <input
            v-model="jiraForm.token"
            type="password"
            class="tray-input tray-input--secret"
            :placeholder="sources?.jira?.token_configured ? 'Сохранён - оставь пустым или введи новый' : 'Личный токен доступа'"
          >
        </label>

        <label class="tray-settings-row">
          <span>Поисковый запрос Jira (JQL)</span>
          <input
            v-model="jiraForm.pollJql"
            type="text"
            class="tray-input"
            @input="jiraDirty = true"
          >
        </label>

        <label class="tray-settings-row">
          <span>Опрос задач</span>
          <select v-model.number="jiraForm.pollIntervalSeconds" class="tray-input" @change="jiraDirty = true">
            <option :value="0">Только вручную</option>
            <option :value="300">Каждые 5 минут</option>
            <option :value="900">Каждые 15 минут</option>
            <option :value="1800">Каждые 30 минут</option>
          </select>
        </label>

        <div class="tray-card-actions">
          <button
            type="button"
            class="tray-quiet-link"
            @click="jiraForm.showAdvanced = !jiraForm.showAdvanced"
          >
            {{ jiraForm.showAdvanced ? 'Скрыть сертификат' : 'Корпоративный сертификат (CA)' }}
          </button>
        </div>
        <label v-if="jiraForm.showAdvanced" class="tray-settings-row">
          <span>Путь к PEM-сертификату на сервере</span>
          <input
            v-model="jiraForm.caFile"
            type="text"
            class="tray-input"
            placeholder="/etc/ssl/certs/corp-ca.pem"
            @input="jiraDirty = true"
          >
        </label>

        <template #actions>
          <button
            type="button"
            class="tray-btn tray-btn--sm tray-btn--vault"
            :disabled="jiraStatus.state.busy || !jiraForm.baseUrl.trim()"
            @click="onSaveJira"
          >
            Сохранить
          </button>
          <button
            type="button"
            class="tray-btn tray-btn--sm tray-btn--ghost"
            :disabled="jiraStatus.state.busy || !sources?.jira?.configured"
            @click="onCheckJira"
          >
            Проверить
          </button>
          <button
            type="button"
            class="tray-btn tray-btn--sm tray-btn--ghost"
            :disabled="jiraStatus.state.busy || !sources?.jira?.configured"
            @click="onPollJira"
          >
            Обновить сейчас
          </button>
          <button
            v-if="sources?.jira?.token_configured"
            type="button"
            class="tray-btn tray-btn--sm tray-btn--ghost"
            :disabled="jiraStatus.state.busy"
            @click="onRemoveJiraToken"
          >
            Удалить токен
          </button>
        </template>
      </SourceConnectionCard>

      <SourceConnectionCard
        v-if="sources?.confluence"
        title="Confluence"
        :connected="Boolean(sources?.confluence?.configured)"
        :load-error="sourceErrors.confluence"
        :message="confluenceStatus.state.message"
        :is-error="confluenceStatus.state.isError"
      >
        <label class="tray-settings-row">
          <span>Адрес Confluence</span>
          <input
            v-model="confluenceForm.baseUrl"
            type="url"
            class="tray-input"
            placeholder="https://confluence.company.ru"
            @input="confluenceDirty = true"
          >
        </label>

        <label class="tray-settings-row">
          <span>Личный токен доступа</span>
          <input
            v-model="confluenceForm.token"
            type="password"
            class="tray-input tray-input--secret"
            :placeholder="sources?.confluence?.token_configured ? 'Сохранён - оставь пустым или введи новый' : 'Личный токен доступа'"
          >
        </label>

        <label class="tray-settings-row">
          <span>Пространство по умолчанию (опционально)</span>
          <input
            v-model="confluenceForm.defaultSpace"
            type="text"
            class="tray-input"
            placeholder="DEV"
            @input="confluenceDirty = true"
          >
        </label>

        <div class="tray-card-actions">
          <button
            type="button"
            class="tray-quiet-link"
            @click="confluenceForm.showAdvanced = !confluenceForm.showAdvanced"
          >
            {{ confluenceForm.showAdvanced ? 'Скрыть сертификат' : 'Корпоративный сертификат (CA)' }}
          </button>
        </div>
        <label v-if="confluenceForm.showAdvanced" class="tray-settings-row">
          <span>Путь к PEM-сертификату на сервере</span>
          <input
            v-model="confluenceForm.caFile"
            type="text"
            class="tray-input"
            placeholder="/etc/ssl/certs/corp-ca.pem"
            @input="confluenceDirty = true"
          >
        </label>

        <template #actions>
          <button
            type="button"
            class="tray-btn tray-btn--sm tray-btn--vault"
            :disabled="confluenceStatus.state.busy || !confluenceForm.baseUrl.trim()"
            @click="onSaveConfluence"
          >
            Сохранить
          </button>
          <button
            type="button"
            class="tray-btn tray-btn--sm tray-btn--ghost"
            :disabled="confluenceStatus.state.busy || !sources?.confluence?.configured"
            @click="onCheckConfluence"
          >
            Проверить
          </button>
          <button
            v-if="sources?.confluence?.token_configured"
            type="button"
            class="tray-btn tray-btn--sm tray-btn--ghost"
            :disabled="confluenceStatus.state.busy"
            @click="onRemoveConfluenceToken"
          >
            Удалить токен
          </button>
        </template>
      </SourceConnectionCard>

      <TelegramChats
        v-if="sources.telegram && saveTelegram && !workSources"
        :key="serverId"
        :source="'error' in sources.telegram ? null : sources.telegram"
        :load-error="sourceErrors.telegram"
        :save="saveTelegram"
      />

      <WorkSourcesSettings
        v-if="workSources"
        :sources="sources"
        :actions="workSources"
        :server-id="serverId"
      />

      <SourceConnectionCard
        v-if="sources?.voice"
        title="Голос и Стакчан"
        :connected="Boolean(sources?.voice?.stt_configured)"
        connected-label="Распознавание настроено"
        disconnected-label="Распознавание не настроено"
        :load-error="sourceErrors.voice"
        :message="voiceStatus.state.message"
        :is-error="voiceStatus.state.isError"
      >
        <label class="tray-settings-row">
          <span>Адрес сервиса распознавания речи</span>
          <input
            v-model="voiceForm.sttUrl"
            type="url"
            class="tray-input"
            placeholder="http://127.0.0.1:8791/v1/audio/transcriptions"
            @input="voiceDirty = true"
          >
        </label>

        <label class="tray-settings-row">
          <span>Токен речевого сервиса (если нужен)</span>
          <input
            v-model="voiceForm.sttToken"
            type="password"
            class="tray-input tray-input--secret"
            :placeholder="sources?.voice?.stt_token_configured ? 'Сохранён - оставь пустым или введи новый' : 'Для локального Whisper не нужен'"
          >
        </label>

        <div class="tray-card-actions">
          <label class="tray-settings-row tray-settings-row--grow">
            <span>Модель распознавания</span>
            <input v-model="voiceForm.sttModel" type="text" class="tray-input" @input="voiceDirty = true">
          </label>
          <label class="tray-settings-row tray-settings-row--narrow">
            <span>Язык</span>
            <input v-model="voiceForm.sttLanguage" type="text" class="tray-input" @input="voiceDirty = true">
          </label>
        </div>

        <label class="tray-settings-check">
          <span>WebSocket Стакчана</span>
          <input v-model="voiceForm.wsEnabled" type="checkbox" @change="onVoiceWsToggle">
        </label>

        <div v-if="voiceForm.wsEnabled" class="tray-card-actions">
          <label class="tray-settings-row tray-settings-row--port">
            <span>Порт WebSocket</span>
            <input v-model.number="voiceForm.port" type="number" min="1024" max="65535" class="tray-input" @input="voiceDirty = true">
          </label>
          <label class="tray-settings-row tray-settings-row--grow">
            <span>Имя на экране</span>
            <input v-model="voiceForm.personaName" type="text" class="tray-input" @input="voiceDirty = true">
          </label>
        </div>

        <div class="tray-card-actions">
          <button
            type="button"
            class="tray-quiet-link"
            @click="voiceForm.showTts = !voiceForm.showTts"
          >
            {{ voiceForm.showTts ? 'Скрыть озвучку' : 'Озвучка для Стакчана' }}
          </button>
        </div>
        <template v-if="voiceForm.showTts">
          <label class="tray-settings-row">
            <span>Адрес сервиса озвучки</span>
            <input
              v-model="voiceForm.ttsUrl"
              type="url"
              class="tray-input"
              placeholder="http://127.0.0.1:8792/v1/audio/speech"
              @input="voiceDirty = true"
            >
          </label>
          <div class="tray-card-actions">
            <label class="tray-settings-row tray-settings-row--grow">
              <span>Модель озвучки</span>
              <input v-model="voiceForm.ttsModel" type="text" class="tray-input" @input="voiceDirty = true">
            </label>
            <label class="tray-settings-row tray-settings-row--port">
              <span>Голос</span>
              <input v-model="voiceForm.ttsVoice" type="text" class="tray-input" @input="voiceDirty = true">
            </label>
          </div>
        </template>

        <template #actions>
          <button
            type="button"
            class="tray-btn tray-btn--sm tray-btn--vault"
            :disabled="voiceStatus.state.busy"
            @click="onSaveVoice"
          >
            Сохранить
          </button>
          <button
            type="button"
            class="tray-btn tray-btn--sm tray-btn--ghost"
            :disabled="voiceStatus.state.busy || !sources?.voice?.stt_configured"
            @click="onCheckVoice"
          >
            Проверить распознавание
          </button>
          <button
            v-if="sources?.voice?.stt_token_configured"
            type="button"
            class="tray-btn tray-btn--sm tray-btn--ghost"
            :disabled="voiceStatus.state.busy"
            @click="onRemoveVoiceToken"
          >
            Удалить токен
          </button>
        </template>
      </SourceConnectionCard>
    </template>

    <MemoryTab v-else-if="tab === 'memory'" :key="serverId" :server-id="serverId ?? ''" />
    <TrayGeneralSettings
      v-else-if="tab === 'general'"
      :prefs="prefs"
      :hotkey="hotkey"
      :autostart-enabled="autostartEnabled"
      :quiet-until="quietUntil"
      :rules="rules"
      :add-rule="addRule"
      :mic-devices="micDevices"
      :app-version="appVersion"
      :diagnostics="diagnostics"
      :server-id="serverId"
      :connected="connected"
      :save-prefs="savePrefs"
      @set-quiet="mins => emit('setQuiet', mins)"
      :toggle-rule="toggleRule"
      @clear-diagnostics="emit('clearDiagnostics')"
    />
  </section>
</template>
