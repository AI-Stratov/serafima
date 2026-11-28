<script setup lang="ts">
import {computed, nextTick, onMounted, onUnmounted, reactive, ref, watch} from 'vue';
import {
  anySourceConfigured,
  createTauriTrayTransport,
  initialTrayState,
  TrayController,
  type TrayStoreState,
} from './client';
import {formatDegradedReason} from './errors';
import {applyDocumentTheme, bindSystemThemeWatcher, presenceLabel} from './presence';
import type {SuggestionCard as SuggestionCardModel} from './types';
import ActionDraftCard from './ActionDraftCard.vue';
import ReplyCard from './ReplyCard.vue';
import SuggestionCard from './SuggestionCard.vue';

const props = defineProps<{
  controller?: TrayController;
}>();

const uiState = reactive<TrayStoreState>(initialTrayState());
const promptInput = ref<HTMLTextAreaElement | null>(null);
const controller = props.controller ?? new TrayController(createTauriTrayTransport(), uiState);
let unbindThemeWatcher: (() => void) | null = null;

function syncFromController(): void {
  Object.assign(uiState, controller.state);
}

syncFromController();
controller.setCallbacks({
  onChange: syncFromController,
  onOpened: () => {
    void nextTick(() => promptInput.value?.focus());
  },
});

watch(
  () => uiState.prefs.theme,
  theme => applyDocumentTheme(theme),
  {immediate: true},
);

const statusText = computed(() => presenceLabel(uiState));
const degradedText = computed(() => formatDegradedReason(uiState.degradedReason));
const isThinking = computed(() => uiState.activeTurnId !== null || uiState.presence === 'thinking');
const dotClass = computed(() => `tray-dot tray-dot--${uiState.presence}`);
const needsSourcesSetup = computed(
  () => uiState.connected && uiState.sourcesLoaded && !anySourceConfigured(uiState.sources),
);

async function submitPrompt(): Promise<void> {
  controller.state.draft = uiState.draft;
  await controller.submitPrompt(uiState.draft);
  syncFromController();
}

function handleAskCard(card: SuggestionCardModel): void {
  controller.prefillFromCard(card);
  syncFromController();
  void nextTick(() => promptInput.value?.focus());
}

function onPromptKeydown(event: KeyboardEvent): void {
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault();
    void submitPrompt();
  } else if (event.key === 'Escape') {
    event.preventDefault();
    void controller.hide();
  }
}

function onWindowKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    if (uiState.micRecording) {
      void controller.cancelVoiceInput().then(syncFromController);
      return;
    }
    if (uiState.actionDraft) {
      void controller.cancelActionDraft().then(syncFromController);
      return;
    }
    void controller.hide();
  }
}

const micPointerPressed = ref(false);

async function stopVoiceRecording(): Promise<void> {
  micPointerPressed.value = false;
  if (typeof window !== 'undefined') {
    window.removeEventListener('pointerup', onGlobalPointerUp);
    window.removeEventListener('pointercancel', onGlobalPointerUp);
  }
  const text = await controller.stopAndTranscribeVoice();
  syncFromController();
  if (text) {
    void nextTick(() => promptInput.value?.focus());
  }
}

function onGlobalPointerUp(): void {
  micPointerPressed.value = false;
  if (typeof window !== 'undefined') {
    window.removeEventListener('pointerup', onGlobalPointerUp);
    window.removeEventListener('pointercancel', onGlobalPointerUp);
  }
  if (uiState.micRecording) {
    void stopVoiceRecording();
  }
}

async function onMicPointerDown(): Promise<void> {
  if (uiState.micBusy || uiState.micRecording) {
    return;
  }
  micPointerPressed.value = true;
  if (typeof window !== 'undefined') {
    window.addEventListener('pointerup', onGlobalPointerUp, {once: true});
    window.addEventListener('pointercancel', onGlobalPointerUp, {once: true});
  }
  await controller.startVoiceInput();
  syncFromController();
  if (!micPointerPressed.value && uiState.micRecording) {
    await controller.cancelVoiceInput();
    syncFromController();
  }
}

function onMicToggle(): void {
  if (uiState.micBusy) {
    return;
  }
  if (uiState.micRecording) {
    void stopVoiceRecording();
  } else {
    void controller.startVoiceInput().then(syncFromController);
  }
}

onMounted(async () => {
  applyDocumentTheme(uiState.prefs.theme);
  unbindThemeWatcher = bindSystemThemeWatcher(() => uiState.prefs.theme);
  if (typeof window !== 'undefined') {
    window.addEventListener('keydown', onWindowKeydown);
  }
  await controller.init();
  syncFromController();
  await nextTick();
  promptInput.value?.focus();
});

onUnmounted(() => {
  unbindThemeWatcher?.();
  unbindThemeWatcher = null;
  if (typeof window !== 'undefined') {
    window.removeEventListener('keydown', onWindowKeydown);
    window.removeEventListener('pointerup', onGlobalPointerUp);
    window.removeEventListener('pointercancel', onGlobalPointerUp);
  }
  if (uiState.micRecording) {
    void controller.cancelVoiceInput();
  }
  controller.dispose();
});
</script>

<template>
  <main class="tray-root" aria-label="Серафима">
    <header class="tray-header">
      <div class="tray-identity">
        <span :class="dotClass" aria-hidden="true" />
        <span class="tray-title">Серафима</span>
        <span class="tray-status-text">{{ statusText }}</span>
      </div>
    </header>

    <section class="tray-prompt-wrap" aria-label="Быстрый запрос">
      <form class="tray-prompt-form" @submit.prevent="submitPrompt">
        <textarea
          ref="promptInput"
          v-model="uiState.draft"
          rows="2"
          class="tray-prompt-input"
          placeholder="Спроси по задаче, MR или правилам..."
          @keydown="onPromptKeydown"
        />
        <button
          v-if="!isThinking"
          type="button"
          :class="['tray-mic-btn', {'tray-mic-btn--recording': uiState.micRecording}]"
          :disabled="uiState.micBusy"
          :aria-pressed="uiState.micRecording"
          :title="uiState.micRecording ? 'Отпусти, чтобы распознать' : 'Удерживай для голосового ввода'"
          @pointerdown.prevent="onMicPointerDown"
          @keydown.enter.prevent="onMicToggle"
          @keydown.space.prevent="onMicToggle"
        >
          {{ uiState.micBusy ? '…' : uiState.micRecording ? 'Говори' : 'Мик' }}
        </button>
        <button
          v-if="isThinking"
          type="button"
          class="tray-btn tray-btn--danger"
          @click="controller.cancelPrompt().then(syncFromController)"
        >
          Остановить
        </button>
        <button
          v-else
          type="submit"
          class="tray-btn"
          :disabled="!uiState.draft.trim()"
        >
          Спросить
        </button>
      </form>
    </section>

    <section class="tray-body" aria-label="События и ответы">
      <div v-if="degradedText" class="tray-banner tray-banner--error">
        Проблема с источником: {{ degradedText }}
      </div>
      <div v-if="uiState.hotkey.conflict" class="tray-banner tray-banner--row">
        <span>{{ uiState.hotkey.conflict }}</span>
        <button
          type="button"
          class="tray-quiet-link"
          @click="controller.openSettings('general').then(syncFromController)"
        >
          Настроить
        </button>
      </div>
      <div v-if="uiState.error" class="tray-banner tray-banner--error">
        {{ uiState.error }}
      </div>
      <div v-if="uiState.notice" class="tray-banner">
        {{ uiState.notice }}
      </div>

      <ActionDraftCard
        v-if="uiState.actionDraft?.response.draft"
        :response="uiState.actionDraft.response"
        :busy="uiState.actionDraft.busy"
        :error="uiState.actionDraft.error"
        @rewrite="instruction => controller.rewriteActionDraft(instruction).then(syncFromController)"
        @confirm="controller.confirmActionDraft().then(syncFromController)"
        @cancel="controller.cancelActionDraft().then(syncFromController)"
      />

      <div v-for="task in uiState.activeTasks" :key="task.task_id" class="tray-task-row">
        <span class="tray-task-pulse" aria-hidden="true" />
        <span>{{ task.label }}</span>
      </div>

      <ReplyCard
        v-if="uiState.reply"
        :prompt="uiState.reply.prompt"
        :text="uiState.reply.text"
        @dismiss="() => { controller.clearReply(); syncFromController(); }"
        @open-url="url => controller.openCardUrl(url).then(syncFromController)"
      />

      <SuggestionCard
        v-for="card in uiState.cards"
        :key="card.suggestion_id"
        :card="card"
        @open-url="url => controller.openCardUrl(url).then(syncFromController)"
        @ask="handleAskCard"
        @act="(id, action) => controller.actOnCard(id, action).then(syncFromController)"
        @feedback="(id, verdict, note) => controller.sendFeedback(id, verdict, note).then(syncFromController)"
        @preview-comment="(targetCard, body) => controller.previewCardComment(targetCard, body).then(syncFromController)"
        @preview-react="(targetCard, emoji) => controller.previewGitLabReact(targetCard, emoji).then(syncFromController)"
      />

      <div v-if="!uiState.reply && !uiState.actionDraft && uiState.cards.length === 0" class="tray-empty">
        <template v-if="!uiState.connected || uiState.presence === 'offline'">
          Нет связи с сервером. Когда соединение восстановится, здесь появятся важные сигналы.
        </template>
        <template v-else-if="needsSourcesSetup">
          <span>Подключи GitLab или Jira, чтобы Сима следила за задачами и MR.</span>
          <button
            type="button"
            class="tray-btn tray-btn--sm"
            @click="controller.openSettings('sources').then(syncFromController)"
          >
            Настроить источники
          </button>
        </template>
        <template v-else-if="uiState.quietUntil">
          Включён тихий режим. Срочные бейджи скрыты, можно спокойно спросить выше.
        </template>
        <template v-else-if="uiState.quietSummary">
          {{ uiState.quietSummary }}
        </template>
        <template v-else>
          Всё спокойно. Срочного внимания сейчас ничего не требует.
        </template>
      </div>
    </section>
  </main>
</template>
