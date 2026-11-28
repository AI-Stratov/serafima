<script setup lang="ts">
import {computed, onMounted, onUnmounted, reactive, watch} from 'vue';
import {
  createTauriTrayTransport,
  initialTrayState,
  TrayController,
  type TrayStoreState,
} from './client';
import {applyDocumentTheme, bindSystemThemeWatcher, presenceLabel} from './presence';
import type {SettingsTab} from './types';
import TraySettings from './TraySettings.vue';

const props = defineProps<{
  controller?: TrayController;
  initialTab?: SettingsTab;
}>();

const uiState = reactive<TrayStoreState>(initialTrayState());
const controller = props.controller ?? new TrayController(createTauriTrayTransport(), uiState);
let unbindThemeWatcher: (() => void) | null = null;

function syncFromController(): void {
  Object.assign(uiState, controller.state);
}

syncFromController();
controller.setCallbacks({
  onChange: syncFromController,
});

watch(
  () => uiState.prefs.theme,
  theme => applyDocumentTheme(theme),
  {immediate: true},
);

const statusText = computed(() => presenceLabel(uiState));
const dotClass = computed(() => `tray-dot tray-dot--${uiState.presence}`);

function onWindowKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    event.preventDefault();
    void controller.closeSettings();
  }
}

onMounted(async () => {
  applyDocumentTheme(uiState.prefs.theme);
  unbindThemeWatcher = bindSystemThemeWatcher(() => uiState.prefs.theme);
  if (typeof window !== 'undefined') {
    window.addEventListener('keydown', onWindowKeydown);
  }
  await controller.initSettings(props.initialTab ?? 'sources');
  syncFromController();
});

onUnmounted(() => {
  unbindThemeWatcher?.();
  unbindThemeWatcher = null;
  if (typeof window !== 'undefined') {
    window.removeEventListener('keydown', onWindowKeydown);
  }
  controller.dispose();
});
</script>

<template>
  <main class="tray-settings-window" aria-label="Настройки Серафимы">
    <header class="tray-header">
      <div class="tray-identity">
        <span :class="dotClass" aria-hidden="true" />
        <span class="tray-title">Настройки Серафимы</span>
        <span class="tray-status-text">{{ statusText }}</span>
      </div>
      <button
        type="button"
        class="tray-icon-btn"
        @click="controller.closeSettings()"
      >
        Готово
      </button>
    </header>

    <section class="tray-body" aria-label="Параметры подключений и приложения">
      <div v-if="uiState.error" class="tray-banner tray-banner--error">
        {{ uiState.error }}
      </div>
      <div v-if="uiState.notice" class="tray-banner">
        {{ uiState.notice }}
      </div>

      <TraySettings
        :tab="uiState.settingsTab"
        :prefs="uiState.prefs"
        :hotkey="uiState.hotkey"
        :autostart-enabled="uiState.autostartEnabled"
        :quiet-until="uiState.quietUntil"
        :rules="uiState.rules"
        :sources="uiState.sources"
        :diagnostics="uiState.diagnostics"
        :server-id="uiState.serverId"
        :connected="uiState.connected"
        :save-git-lab="input => controller.saveGitLab(input)"
        :remove-git-lab="() => controller.removeGitLab()"
        :check-git-lab="() => controller.checkGitLab()"
        :configure-git-lab-watch="input => controller.configureGitLabWatch(input)"
        :save-jira="input => controller.saveJira(input)"
        :remove-jira-token="() => controller.removeJiraToken()"
        :check-jira="() => controller.checkJira()"
        :poll-jira-now="() => controller.pollJiraNow()"
        :save-confluence="input => controller.saveConfluence(input)"
        :remove-confluence-token="() => controller.removeConfluenceToken()"
        :check-confluence="() => controller.checkConfluence()"
        :save-voice="input => controller.saveVoice(input)"
        :remove-voice-token="() => controller.removeVoiceToken()"
        :check-voice="() => controller.checkVoice()"
        :add-rule="input => controller.addRule(input).then(rule => { syncFromController(); return rule; })"
        :mic-devices="uiState.micDevices"
        :app-version="uiState.appVersion"
        @change-tab="tab => { controller.state.settingsTab = tab; syncFromController(); }"
        @save-prefs="next => controller.savePrefs(next).then(syncFromController)"
        @set-quiet="mins => controller.setQuietMinutes(mins).then(syncFromController)"
        @toggle-rule="(id, enabled) => controller.toggleRule(id, enabled).then(syncFromController)"
        @clear-diagnostics="controller.clearDiagnostics().then(syncFromController)"
        @close="controller.closeSettings()"
      />
    </section>
  </main>
</template>
