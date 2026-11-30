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
import {applyDocumentTheme, bindSystemThemeWatcher, orbPresentation} from './presence';
import type {SuggestionCard as SuggestionCardModel} from './types';
import {POPOVER_CARD_LIMIT} from './suggestionPresentation';
import ActionDraftCard from './ActionDraftCard.vue';
import ReplyCard from './ReplyCard.vue';
import PresenceOrb from './PresenceOrb.vue';
import TrayIcon from './TrayIcon.vue';
import {useTraySurface} from './useTraySurface';
import SuggestionCard from './SuggestionCard.vue';
import './trayMotion.css';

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

const {surfaceVisible, reducedMotion, voice, level} = useTraySurface();
const orb = computed(() => orbPresentation(uiState, voice.value));
const degradedText = computed(() => formatDegradedReason(uiState.degradedReason));
const isThinking = computed(() => uiState.activePrompt !== null);
const needsSourcesSetup = computed(
  () => uiState.connected && uiState.sourcesLoad.kind === 'ready' && !anySourceConfigured(uiState.sources),
);

const visibleCards = computed(() => uiState.cards.slice(0, POPOVER_CARD_LIMIT));

function leavingCard(element: Element) {
  if (typeof document === 'undefined') return;
  if (element.contains(document.activeElement)) promptInput.value?.focus();
  element.setAttribute('inert', '');
}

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
  }
}

function onWindowKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return;
  event.preventDefault();
  event.stopPropagation();
  if (event.repeat) return;
  if (uiState.micBusy || uiState.micRecording) {
    releasePointer();
    void controller.cancelVoiceInput();
  } else if (uiState.actionDraft) {
    void controller.cancelActionDraft();
  } else {
    void controller.hide();
  }
}

let micPointer: number | null = null;
const micLabel = computed(() => uiState.micRecording ? 'Завершить запись' : 'Голосовой ввод');

function releasePointer(): void {
  micPointer = null;
  window.removeEventListener('pointerup', onPointerUp);
  window.removeEventListener('pointercancel', onPointerCancel);
}

async function stopVoiceRecording(): Promise<void> {
  const text = await controller.stopAndTranscribeVoice();
  if (text && surfaceVisible.value) await nextTick(() => promptInput.value?.focus());
}

function onPointerUp(event: PointerEvent): void {
  if (event.pointerId !== micPointer) return;
  releasePointer();
  if (uiState.micRecording) void stopVoiceRecording();
  else void controller.cancelVoiceInput();
}

function onPointerCancel(event: PointerEvent): void {
  if (event.pointerId !== micPointer) return;
  releasePointer();
  void controller.cancelVoiceInput();
}

function onMicPointerDown(event: PointerEvent): void {
  if (event.button !== 0 || micPointer !== null || uiState.micBusy || uiState.micRecording) return;
  micPointer = event.pointerId;
  window.addEventListener('pointerup', onPointerUp);
  window.addEventListener('pointercancel', onPointerCancel);
  void controller.startVoiceInput();
}

function onMicToggle(): void {
  if (uiState.micBusy || micPointer !== null) return;
  if (uiState.micRecording) void stopVoiceRecording();
  else void controller.startVoiceInput();
}

watch(surfaceVisible, visible => {
  if (!visible) {
    releasePointer();
    void controller.cancelVoiceInput();
  }
});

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
    releasePointer();
  }
  void controller.cancelVoiceInput();
  controller.dispose();
});
</script>

<template>
  <main class="tray-root" :data-moving="surfaceVisible && !reducedMotion" aria-label="Серафима">
    <header class="tray-header">
      <div class="tray-identity">
        <PresenceOrb :state="orb.state" :level="level" :visible="surfaceVisible" :reduced-motion="reducedMotion" :size="28" />
        <span class="tray-title">Серафима</span>
        <span class="tray-status-text" role="status">{{ orb.label }}</span>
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
          :aria-label="micLabel"
          :aria-busy="uiState.micBusy"
          :aria-pressed="uiState.micRecording"
          :title="uiState.micRecording ? 'Отпусти, чтобы распознать' : 'Удерживай для голосового ввода'"
          @pointerdown.prevent="onMicPointerDown"
          @click="event => { if (event.detail === 0) onMicToggle(); }"
          @keydown.enter.prevent="event => { if (!event.repeat) onMicToggle(); }"
          @keydown.space.prevent="event => { if (!event.repeat) onMicToggle(); }"
        >
          <TrayIcon name="mic" />
        </button>
        <button
          v-if="isThinking"
          type="button"
          class="tray-btn tray-btn--danger"
          :disabled="!uiState.activeTurnId"
          @click="controller.cancelPrompt().then(syncFromController)"
        >
          {{ uiState.blockedPrompt ? 'В очереди' : uiState.activeTurnId ? 'Остановить' : 'Жду подтверждения…' }}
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
      <div v-if="uiState.eventsError" class="tray-banner tray-banner--error" role="status">
        Обновления приостановлены. {{ uiState.eventsError }}
        <button type="button" class="tray-quiet-link" @click="controller.subscribeEvents()">Подключить снова</button>
      </div>
      <div v-if="uiState.error" class="tray-banner tray-banner--error">
        {{ uiState.error }}
      </div>
      <div v-if="uiState.blockedPrompt" class="tray-banner tray-banner--error" role="status">
        Не удалось отправить запрос. {{ uiState.blockedPrompt.message }}
        <div class="tray-card-actions">
          <button type="button" class="tray-quiet-link" :disabled="Boolean(uiState.blockedPrompt.action)" @click="controller.resolveBlockedPrompt('retry')">
            Повторить отправку
          </button>
          <button type="button" class="tray-quiet-link" :disabled="Boolean(uiState.blockedPrompt.action)" @click="controller.resolveBlockedPrompt('discard')">
            Убрать из очереди
          </button>
        </div>
      </div>
      <div v-if="uiState.textPollError" class="tray-banner tray-banner--error" role="status">
        Не удалось проверить ответ. {{ uiState.textPollError }}
        <button type="button" class="tray-quiet-link" @click="controller.pollActiveTurn()">Проверить ответ</button>
      </div>
      <div v-if="uiState.feedLoad.kind === 'error'" class="tray-banner tray-banner--error" role="status">
        Не удалось обновить события. {{ uiState.feedLoad.message }}
        <button type="button" class="tray-quiet-link" @click="controller.refreshFeed()">Повторить</button>
      </div>
      <div v-if="uiState.notice" class="tray-banner">
        {{ uiState.notice }}
      </div>

      <ActionDraftCard
        v-if="uiState.actionDraft?.response.draft"
        :response="uiState.actionDraft.response"
        :pending="uiState.actionDraft.pending"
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

      <TransitionGroup
        name="tray-suggestion" tag="div" class="tray-cards"
        :css="surfaceVisible && !reducedMotion"
        @before-leave="leavingCard"
      >
        <div v-for="card in visibleCards" :key="card.suggestion_id" class="tray-card-slot">
          <div class="tray-slot-clip">
            <SuggestionCard
              :card="card"
              @open-url="url => controller.openCardUrl(url).then(syncFromController)"
              @ask="handleAskCard"
              @act="(id, action) => controller.actOnCard(id, action).then(syncFromController)"
              :visible="surfaceVisible"
              :save-feedback="(id, verdict, note) => controller.sendFeedback(id, verdict, note)"
              :preview-comment="controller.previewCardComment.bind(controller)"
              :preview-react="controller.previewGitLabReact.bind(controller)"
            />
          </div>
        </div>
      </TransitionGroup>

      <div v-if="!uiState.reply && !uiState.actionDraft && uiState.cards.length === 0 && uiState.feedLoad.kind !== 'error'" class="tray-empty">
        <template v-if="uiState.feedLoad.kind !== 'ready'">
          Загружаю события…
        </template>
        <template v-else-if="!uiState.connected || uiState.presence === 'offline'">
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
          Сейчас всё спокойно.
        </template>
      </div>
    </section>
  </main>
</template>
