<script setup lang="ts">
import {onMounted, onUnmounted, reactive, watch} from 'vue';
import {
  createTauriTrayTransport,
  initialTrayState,
  TrayController,
  type TrayStoreState,
} from './client';
import {applyDocumentTheme, bindSystemThemeWatcher} from './presence';
import type {SettingsTab} from './types';
import TraySettings from './TraySettings.vue';
import './settings.css';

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
  [() => uiState.prefs, () => uiState.themeCatalog],
  ([prefs, catalog]) => applyDocumentTheme(prefs, catalog),
  {deep: true, immediate: true},
);

function onWindowKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && !event.defaultPrevented && !event.isComposing) {
    event.preventDefault();
    void controller.closeSettings();
  }
}

onMounted(async () => {
  applyDocumentTheme(uiState.prefs, uiState.themeCatalog);
  unbindThemeWatcher = bindSystemThemeWatcher(() => uiState.prefs, () => uiState.themeCatalog);
  if (typeof window !== 'undefined') {
    window.addEventListener('keydown', onWindowKeydown);
  }
  await controller.initSettings(props.initialTab);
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
    <header class="settings-titlebar" data-tauri-drag-region>
      <h1 class="tray-title" data-tauri-drag-region>Настройки</h1>
      <button type="button" class="settings-done" @click="controller.closeSettings()">Готово</button>
    </header>
      <TraySettings
        :tab="uiState.settingsTab"
        :prefs="uiState.prefs"
        :theme-catalog="uiState.themeCatalog"
        :hotkey="uiState.hotkey"
        :autostart-enabled="uiState.autostartEnabled"
        :quiet-until="uiState.quietUntil"
        :rules="uiState.rules"
        :sources="uiState.sources"
        :connections="controller.connections"
        :connection-refresh="uiState.connectionCatalogRefresh"
        :work-sources="controller.workSourcesActions()"
        :diagnostics="uiState.diagnostics"
        :server-id="uiState.serverId"
        :connected="uiState.connected"
        :save-git-lab="input => controller.saveGitLab(input)"
        :remove-git-lab="() => controller.removeGitLab()"
        :check-git-lab="() => controller.checkGitLab()"
        :confirm-git-lab-review="id => controller.confirmGitLabReview(id)"
        :configure-git-lab-watch="input => controller.configureGitLabWatch(input)"
        :save-telegram="input => controller.saveTelegram(input)"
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
        :save-prefs="next => controller.savePrefs(next)"
        :refresh-themes="() => controller.loadThemes(true).then(syncFromController)"
        :import-theme="raw => controller.importTheme(raw).then(ok => { syncFromController(); return ok; })"
        :delete-theme="id => controller.deleteTheme(id).then(ok => { syncFromController(); return ok; })"
        :open-themes-dir="() => controller.openThemesDir()"
        @set-quiet="mins => controller.setQuietMinutes(mins).then(syncFromController)"
        :toggle-rule="(id, enabled) => controller.toggleRule(id, enabled)"
        @clear-diagnostics="controller.clearDiagnostics().then(syncFromController)"
      >
        <template #status>
          <div v-if="uiState.eventsError" class="tray-banner tray-banner--error" role="status">
            Обновления приостановлены. {{ uiState.eventsError }}
            <button type="button" class="tray-quiet-link" @click="controller.subscribeEvents()">Подключить снова</button>
          </div>
          <div v-if="uiState.error" class="tray-banner tray-banner--error">
            {{ uiState.error }}
          </div>
          <div v-if="uiState.notice" class="tray-banner">
            {{ uiState.notice }}
          </div>

          <template v-if="uiState.settingsTab === 'sources'">
            <div v-if="uiState.sourcesLoad.kind === 'loading' || uiState.sourcesLoad.kind === 'idle'" class="tray-banner" role="status">
              Загружаю настройки сервисов…
            </div>
            <div v-else-if="uiState.sourcesLoad.kind === 'error'" class="tray-banner tray-banner--error" role="status">
              Не удалось обновить настройки сервисов. {{ uiState.sourcesLoad.message }}
              <button type="button" class="tray-quiet-link" @click="controller.loadSources()">Повторить</button>
            </div>
          </template>
        </template>
      </TraySettings>
  </main>
</template>
