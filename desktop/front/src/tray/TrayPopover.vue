<script setup lang="ts">
import {computed, nextTick, onMounted, onUnmounted, reactive, ref, watch} from 'vue';
import {
  anySourceConfigured,
  cardActionTarget,
  createTauriTrayTransport,
  initialTrayState,
  TrayController,
  type TrayStoreState,
} from './client';
import {formatDegradedReason} from './errors';
import {applyDocumentTheme, bindSystemThemeWatcher, formatSourceLabel, orbPresentation} from './presence';
import type {SettingsTab, SuggestionCard as SuggestionCardModel} from './types';
import {
  groupSuggestionsForPopover,
  draftDestination,
  formatCardCount,
  sourceIconName,
  splitCardRefAndTitle,
  suggestionContent,
  suggestionLink,
} from './suggestionPresentation';
import ActionDraftCard from './ActionDraftCard.vue';
import ReplyCard from './ReplyCard.vue';
import TrayIcon from './TrayIcon.vue';
import {useTraySurface} from './useTraySurface';
import SuggestionCard from './SuggestionCard.vue';
import TrayFeedSearch from './TrayFeedSearch.vue';
import {createSuggestionInteractions} from './suggestionInteractions';
import './trayPopover.css';
import './trayMotion.css';

const props = defineProps<{
  controller?: TrayController;
}>();

const uiState = reactive<TrayStoreState>(initialTrayState());
const popover = ref<HTMLElement | null>(null);
const promptInput = ref<HTMLTextAreaElement | null>(null);
const interactions = createSuggestionInteractions();
const selectedId = ref<string | null>(null);
const expandedId = ref<string | null>(null);
const actionsMenuOpen = ref(false);
const menuTrigger = ref<HTMLButtonElement | null>(null);
const libraryOpen = ref(false);
const libraryCardId = ref<string | null>(null);
const librarySearch = ref<InstanceType<typeof TrayFeedSearch> | null>(null);
const draftEditor = ref<InstanceType<typeof ActionDraftCard> | null>(null);
const pendingFocusCard = ref<string | null>(null);
const libraryOrigin = ref<HTMLElement | null>(null);
const controller = props.controller ?? new TrayController(createTauriTrayTransport(), uiState);
let unbindThemeWatcher: (() => void) | null = null;

function syncFromController(): void {
  Object.assign(uiState, controller.state);
}

syncFromController();
controller.setCallbacks({
  onChange: syncFromController,
  onOpened: () => {
    actionsMenuOpen.value = false;
    void nextTick(() => {
      resizeComposer();
      focusCurrentPane();
    });
  },
  onFocusCard: id => { pendingFocusCard.value = id; },
});

watch(
  [() => uiState.prefs, () => uiState.themeCatalog],
  ([prefs, catalog]) => applyDocumentTheme(prefs, catalog),
  {deep: true, immediate: true},
);

const {surfaceVisible, reducedMotion, voice, level} = useTraySurface();
const statusLabel = computed(() => orbPresentation(uiState, voice.value).label);
const degradedText = computed(() => formatDegradedReason(uiState.degradedReason));
const isThinking = computed(() => uiState.activePrompt !== null);
const needsSourcesSetup = computed(
  () => uiState.connected && uiState.sourcesLoad.kind === 'ready' && !anySourceConfigured(uiState.sources),
);

const nowRows = computed(() => {
  const draft = uiState.actionDraft;
  return groupSuggestionsForPopover(draft ? uiState.cards.filter(card => card.suggestion_id !== draft.cardId) : uiState.cards);
});
const groupedRows = computed(() => {
  if (!libraryCardId.value) return nowRows.value;
  const card = uiState.cards.find(item => item.suggestion_id === libraryCardId.value);
  return card ? [{kind: 'single' as const, key: card.suggestion_id, card}] : [];
});
const libraryTitle = computed(() => uiState.totalOpen > uiState.cards.length ? 'Поиск в ленте' : 'Все сигналы');
const hasSheet = computed(() => Boolean(uiState.actionDraft || uiState.reply));
const flatVisibleCards = computed(() =>
  groupedRows.value.flatMap(row => (row.kind === 'cluster' ? row.cards : [row.card])),
);
const activeCard = computed<SuggestionCardModel | null>(
  () => flatVisibleCards.value.find(c => c.suggestion_id === selectedId.value) ?? flatVisibleCards.value[0] ?? null,
);
const activeInteraction = computed(() => activeCard.value && interactions.byId.get(activeCard.value.suggestion_id));
const activeAnchorText = computed(() => {
  const draft = !libraryCardId.value && uiState.actionDraft?.response.draft;
  if (draft) return draftDestination(draft);
  const card = activeCard.value;
  if (!card) return statusLabel.value;
  const parsed = suggestionContent(card);
  const split = splitCardRefAndTitle(parsed.title);
  const label = formatSourceLabel(card.source_kind);
  return split.refCode ? `${label} ${split.refCode}` : `${label} - ${split.rest}`;
});
const activeLink = computed(() => activeCard.value && suggestionLink(activeCard.value));

function focusCard(id: string): void {
  const buttons = popover.value?.querySelectorAll<HTMLButtonElement>('[data-focus-card]');
  Array.from(buttons ?? []).find(button => button.dataset.focusCard === id && !button.closest('[inert]'))?.focus();
}

function focusCurrentPane(): void {
  if (libraryOpen.value && !libraryCardId.value) librarySearch.value?.focusQuery();
  else if (expandedId.value) focusCard(expandedId.value);
  else promptInput.value?.focus();
}

function selectPointedCard(event: PointerEvent): void {
  const editingCard = isEditingTarget(document.activeElement) && document.activeElement !== promptInput.value;
  if (event.pointerType !== 'mouse' || actionsMenuOpen.value || editingCard) return;
  const id = event.target instanceof Element ? event.target.closest<HTMLElement>('[data-row-id]')?.dataset.rowId : null;
  if (id) selectedId.value = id;
}

function menuItems(): HTMLButtonElement[] {
  return Array.from(popover.value?.querySelectorAll<HTMLButtonElement>('#tray-actions-menu [role="menuitem"]:not(:disabled, [aria-disabled="true"])') ?? []);
}

watch(actionsMenuOpen, open => {
  if (open) void nextTick(() => menuItems()[0]?.focus());
});

function closeMenuOnPointer(event: PointerEvent): void {
  if (actionsMenuOpen.value && event.target instanceof Element && !event.target.closest('#tray-actions-menu,[aria-controls="tray-actions-menu"]')) {
    actionsMenuOpen.value = false;
  }
}

function openLibrary(): void {
  actionsMenuOpen.value = false;
  if (!libraryOpen.value && document.activeElement instanceof HTMLElement) libraryOrigin.value = document.activeElement;
  libraryCardId.value = null;
  libraryOpen.value = true;
  void nextTick(() => librarySearch.value?.focusQuery());
}

function leaveLibrary(): void {
  actionsMenuOpen.value = false;
  if (libraryCardId.value) {
    libraryCardId.value = null;
    void nextTick(() => librarySearch.value?.focusResult());
  } else {
    libraryOpen.value = false;
    void nextTick(() => {
      if (libraryOrigin.value?.isConnected) libraryOrigin.value.focus();
      else promptInput.value?.focus();
      libraryOrigin.value = null;
    });
  }
}

function openLibraryCard(id: string): void {
  libraryOpen.value = true;
  libraryCardId.value = selectedId.value = expandedId.value = id;
  void nextTick(() => focusCard(id));
}

watch([pendingFocusCard, () => uiState.cards], ([id, cards], [, previousCards]) => {
  if (id && cards.some(card => card.suggestion_id === id)) {
    pendingFocusCard.value = null;
    actionsMenuOpen.value = false;
    const visible = nowRows.value.some(row => row.kind === 'single' ? row.card.suggestion_id === id : row.cards.some(card => card.suggestion_id === id));
    if (!visible) { openLibraryCard(id); return; }
    libraryOpen.value = false;
    libraryCardId.value = null;
    selectedId.value = expandedId.value = id;
    void nextTick(() => focusCard(id));
  } else {
    if (id && previousCards !== cards) pendingFocusCard.value = null;
    if (libraryCardId.value && !cards.some(card => card.suggestion_id === libraryCardId.value)) leaveLibrary();
  }
});

watch(() => uiState.cards, cards => {
  const ids = new Set(cards.map(card => card.suggestion_id));
  for (const [id, edit] of interactions.byId) {
    if (!ids.has(id) && !edit.comment && !edit.note && !edit.savingFeedback && !edit.previewBusy) {
      interactions.byId.delete(id);
    }
  }
});

function editorElement(id: string, tag: string): HTMLInputElement | HTMLTextAreaElement | undefined {
  const fields = popover.value?.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>('[data-suggestion-editor]');
  return Array.from(fields ?? []).find(field => field.dataset.suggestionEditor === id && field.tagName === tag && !field.closest('[inert]'));
}

watch(groupedRows, async () => {
  if (!surfaceVisible.value || !popover.value) return;
  const field = document.activeElement;
  if (!(field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement)) return;
  const id = field.dataset.suggestionEditor;
  if (!id || !popover.value.contains(field)) return;
  const {selectionStart, selectionEnd, selectionDirection} = field;
  await nextTick();
  if (field.isConnected && !field.closest('[inert]')) return;
  const current = document.activeElement;
  if (current !== document.body && current !== promptInput.value && current !== field) return;
  const replacement = editorElement(id, field.tagName);
  if (replacement && !replacement.disabled) {
    replacement.focus({preventScroll: true});
    replacement.setSelectionRange(selectionStart, selectionEnd, selectionDirection ?? undefined);
  }
});

watch(flatVisibleCards, cards => {
  if (!cards.length) {
    selectedId.value = null;
    expandedId.value = null;
    return;
  }
  if (!cards.some(c => c.suggestion_id === selectedId.value)) {
    selectedId.value = cards[0]!.suggestion_id;
  }
  if (expandedId.value && !cards.some(c => c.suggestion_id === expandedId.value)) {
    expandedId.value = null;
  }
}, {immediate: true});

watch(() => uiState.actionDraft, draft => {
  if (draft && libraryCardId.value) {
    libraryOpen.value = false;
    libraryCardId.value = null;
  }
});

function resizeComposer(): void {
  const el = promptInput.value;
  if (!el) return;
  el.style.height = '18px';
  const measured = el.scrollHeight || 18;
  el.style.height = `${Math.min(54, Math.max(18, measured))}px`;
}

watch(() => uiState.draft, () => void nextTick(resizeComposer));

function leavingCard(element: Element) {
  if (typeof document === 'undefined') return;
  if (element.contains(document.activeElement)) promptInput.value?.focus();
  element.setAttribute('inert', '');
}

async function submitPrompt(): Promise<void> {
  actionsMenuOpen.value = false;
  controller.state.draft = uiState.draft;
  await controller.submitPrompt(uiState.draft);
  syncFromController();
}

function handleAskCard(card: SuggestionCardModel): void {
  actionsMenuOpen.value = false;
  libraryOpen.value = false;
  libraryCardId.value = null;
  controller.prefillFromCard(card);
  syncFromController();
  void nextTick(() => promptInput.value?.focus());
}

function moveSelection(delta: number): void {
  const cards = flatVisibleCards.value;
  if (!cards.length) return;
  const idx = cards.findIndex(c => c.suggestion_id === selectedId.value);
  const next = idx < 0 ? 0 : (idx + delta + cards.length) % cards.length;
  selectedId.value = cards[next]!.suggestion_id;
  focusCard(selectedId.value);
}

function toggleExpandCard(id: string): void {
  selectedId.value = id;
  expandedId.value = expandedId.value === id ? null : id;
}

function onPromptKeydown(event: KeyboardEvent): void {
  if (event.isComposing) return;
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault();
    if (uiState.draft.trim()) void submitPrompt();
    else if (!isThinking.value && !hasSheet.value && activeLink.value) runMenuAction('open');
  } else if (event.key === 'ArrowDown' && !uiState.draft && !hasSheet.value && activeCard.value) {
    event.preventDefault();
    focusCard(activeCard.value.suggestion_id);
  }
}

function isEditingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName.toLowerCase();
  return tag === 'textarea' || tag === 'input' || target.isContentEditable;
}

function onWindowKeydown(event: KeyboardEvent): void {
  if (event.defaultPrevented || event.isComposing) return;
  const mod = event.metaKey || event.ctrlKey;
  if (mod && (event.code === 'Comma' || event.key === ',')) { event.preventDefault(); openSettings(); return; }
  if (mod && (event.code === 'KeyF' || event.key.toLowerCase() === 'f')) { event.preventDefault(); openLibrary(); return; }
  if (mod && !libraryOpen.value && draftEditor.value?.canRewrite && !uiState.actionDraft?.pending) {
    if (event.code === 'KeyJ') { event.preventDefault(); draftEditor.value.focusRewrite(); return; }
    if (event.code === 'Digit1') { event.preventDefault(); if (!event.repeat) draftEditor.value.shorten(); return; }
  }

  if (!(libraryOpen.value && !libraryCardId.value) && !uiState.actionDraft && mod && (event.code === 'KeyK' || event.key.toLowerCase() === 'k')) {
    event.preventDefault();
    actionsMenuOpen.value = !actionsMenuOpen.value;
    return;
  }

  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    if (event.repeat) return;
    if (uiState.micBusy || uiState.micRecording) {
      releasePointer();
      void controller.cancelVoiceInput();
    } else if (actionsMenuOpen.value) {
      actionsMenuOpen.value = false;
      menuTrigger.value?.focus();
    } else if (libraryOpen.value) {
      leaveLibrary();
    } else if (uiState.actionDraft) {
      void controller.cancelActionDraft();
    } else if (uiState.reply) {
      controller.clearReply();
      syncFromController();
    } else if (expandedId.value) {
      expandedId.value = null;
    } else {
      void controller.hide();
    }
    return;
  }

  if (actionsMenuOpen.value) {
    if (event.key === 'Tab') actionsMenuOpen.value = false;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const items = menuItems();
      const index = items.indexOf(document.activeElement as HTMLButtonElement);
      items[(index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length]?.focus();
    }
    return;
  }
  if ((libraryOpen.value && !libraryCardId.value) || (uiState.actionDraft && !libraryCardId.value) || isEditingTarget(event.target) || mod || event.altKey) return;
  const current = activeCard.value;
  if (!current) return;

  if (event.shiftKey && !event.metaKey && !event.ctrlKey && !event.altKey) {
    if (event.code === 'KeyU' || event.code === 'KeyM') {
      event.preventDefault();
      if (!event.repeat) runMenuAction(event.code === 'KeyU' ? 'useful' : 'feedback');
      return;
    }
  }
  const key = event.key.toLowerCase();
  if (key === 'enter' && activeLink.value && (!(event.target instanceof HTMLElement) || !event.target.closest('button') || event.target.closest('.tray-row-hit'))) {
    event.preventDefault();
    runMenuAction('open');
  } else if (key === 'j' || event.key === 'ArrowDown') {
    event.preventDefault();
    moveSelection(1);
  } else if (key === 'k' || event.key === 'ArrowUp') {
    event.preventDefault();
    moveSelection(-1);
  } else if (event.key === ' ') {
    event.preventDefault();
    toggleExpandCard(current.suggestion_id);
  } else if (key === 'h') {
    event.preventDefault();
    void controller.actOnCard(current.suggestion_id, 'snooze', 60);
  } else if (key === 'e') {
    event.preventDefault();
    void controller.actOnCard(current.suggestion_id, 'mark_acted');
  } else if (key === 'a') {
    event.preventDefault();
    handleAskCard(current);
  }
}

let micPointer: number | null = null;
const micLabel = computed(() => (uiState.micRecording ? 'Завершить запись' : 'Голосовой ввод'));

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

function openSettings(tab: SettingsTab = 'general'): void {
  actionsMenuOpen.value = false;
  void controller.openSettings(tab);
}

function runMenuAction(action: 'open' | 'ask' | 'snooze' | 'done' | 'dismiss' | 'quiet' | 'useful' | 'feedback'): void {
  actionsMenuOpen.value = false;
  const card = activeCard.value;
  if (action === 'quiet') {
    void controller.setQuietMinutes(uiState.quietUntil ? 0 : 60);
    return;
  }
  if (!card) return;
  if (action === 'open') {
    const link = suggestionLink(card);
    if (link) void controller.openCardUrl(link.url);
  } else if (action === 'ask') {
    handleAskCard(card);
  } else if (action === 'snooze') {
    void controller.actOnCard(card.suggestion_id, 'snooze', 60);
  } else if (action === 'done') {
    void controller.actOnCard(card.suggestion_id, 'mark_acted');
  } else if (action === 'dismiss') {
    void controller.actOnCard(card.suggestion_id, 'dismiss');
  } else if (action === 'useful') {
    void interactions.markUseful(card.suggestion_id, (id, verdict) => controller.sendFeedback(id, verdict));
  } else if (action === 'feedback') {
    selectedId.value = expandedId.value = card.suggestion_id;
    const edit = interactions.forCard(card.suggestion_id);
    edit.collapsed = false;
    edit.editor = 'feedback';
    void nextTick(() => editorElement(card.suggestion_id, 'INPUT')?.focus());
  }
}

watch(surfaceVisible, visible => {
  if (!visible) {
    actionsMenuOpen.value = false;
    pendingFocusCard.value = null;
    releasePointer();
    void controller.cancelVoiceInput();
  }
});

onMounted(async () => {
  applyDocumentTheme(uiState.prefs, uiState.themeCatalog);
  unbindThemeWatcher = bindSystemThemeWatcher(() => uiState.prefs, () => uiState.themeCatalog);
  if (typeof window !== 'undefined') {
    window.addEventListener('keydown', onWindowKeydown);
  }
  await controller.init();
  syncFromController();
  await nextTick();
  resizeComposer();
  focusCurrentPane();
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
  <main ref="popover" class="tray-root" :data-moving="surfaceVisible && !reducedMotion" aria-label="Серафима" @pointerdown="closeMenuOnPointer">
    <TrayFeedSearch v-if="libraryOpen" v-show="!libraryCardId" ref="librarySearch" :cards="uiState.cards"
      :total-open="uiState.totalOpen" :title="libraryTitle" @back="leaveLibrary" @open="openLibraryCard" @settings="openSettings()" />
    <div v-show="!libraryOpen || libraryCardId" class="tray-route" :inert="libraryOpen && !libraryCardId">
      <header v-if="libraryCardId" class="tray-library-head">
        <button type="button" class="tray-library-entry" @click="leaveLibrary"><TrayIcon name="back" :size="13" /> К списку</button>
        <h2>Сигнал</h2>
        <button type="button" class="tray-dock-btn" aria-label="Открыть настройки" @click="openSettings()"><TrayIcon name="settings" /></button>
      </header>
      <header v-else class="tray-prompt-wrap compose-wrap" aria-label="Быстрый запрос">
        <span class="sr-only" role="status">{{ statusLabel }}</span>
        <form class="tray-prompt-form compose" @submit.prevent="submitPrompt">
          <div class="compose-inner">
            <textarea
              ref="promptInput"
              v-model="uiState.draft"
              rows="1"
              class="tray-prompt-input"
              placeholder="Спросите или поручите…"
              aria-label="Спросите или поручите"
              @keydown="onPromptKeydown"
            />
          </div>
          <div v-if="uiState.micRecording" class="tray-wave" :style="{'--voice-scale': reducedMotion ? 1 : 0.4 + 0.6 * level}" aria-hidden="true">
            <span /><span /><span /><span /><span />
          </div>
          <button
            v-if="isThinking"
            type="button"
            class="tray-mic-btn tray-stop-btn"
            aria-label="Остановить"
            title="Остановить"
            @click="controller.cancelPrompt()"
          >
            <TrayIcon name="stop" :size="15" />
          </button>
          <button
            v-else-if="!uiState.draft.trim() || uiState.micRecording || uiState.micBusy"
            type="button"
            :class="['tray-mic-btn', {'tray-mic-btn--recording': uiState.micRecording}]"
            :aria-label="micLabel"
            :aria-pressed="uiState.micRecording"
            :disabled="uiState.micBusy"
            @pointerdown="onMicPointerDown"
            @click="onMicToggle"
          >
            <TrayIcon name="mic" :size="15" />
          </button>
          <button
            v-else
            type="submit"
            class="tray-send-circle"
            aria-label="Спросить"
            title="Отправить · Enter"
            :disabled="!uiState.connected"
          >
            <TrayIcon name="send" :size="14" />
          </button>
        </form>
        <div class="tray-head-actions">
          <span v-if="uiState.quietUntil" class="tray-quiet-pill" title="Тихий режим">
            <TrayIcon name="quiet" :size="12" />
          </span>
          <button v-if="hasSheet" type="button" class="tray-dock-btn" :aria-label="libraryTitle" title="Найти сигнал · ⌘F" @click="openLibrary">
            <TrayIcon name="search" :size="15" />
          </button>
          <button
            type="button"
            class="tray-dock-btn"
            aria-label="Открыть настройки"
            title="Настройки · ⌘,"
            @click="openSettings('general')"
          >
            <TrayIcon name="settings" :size="15" />
          </button>
        </div>
      </header>

      <section class="tray-body" aria-label="Сигналы и ответы" @pointermove="selectPointedCard">
        <div v-if="uiState.eventsError" class="tray-banner tray-banner--error" role="status">
          Обновления приостановлены. {{ uiState.eventsError }}
          <button type="button" class="tray-quiet-link" @click="controller.subscribeEvents()">Повторить</button>
        </div>
        <div v-if="uiState.hotkey.conflict" class="tray-banner tray-banner--error tray-banner--row" role="status">
          <span>{{ uiState.hotkey.conflict }}</span>
          <button type="button" class="tray-quiet-link" @click="openSettings('voice')">Настроить</button>
        </div>
        <div v-if="degradedText" class="tray-banner" role="status">
          Проблема с источником: {{ degradedText }}
        </div>
        <div v-if="uiState.blockedPrompt" class="tray-banner tray-banner--error" role="status">
          {{ uiState.blockedPrompt.message }}
          <button
            type="button"
            class="tray-quiet-link"
            :disabled="Boolean(uiState.blockedPrompt.action)"
            @click="controller.resolveBlockedPrompt('retry')"
          >
            Повторить
          </button>
          <button
            type="button"
            class="tray-quiet-link"
            :disabled="Boolean(uiState.blockedPrompt.action)"
            @click="controller.resolveBlockedPrompt('discard')"
          >
            Сбросить
          </button>
        </div>
        <div v-if="uiState.textPollError" class="tray-banner tray-banner--error" role="status">
          Не удалось обновить статус ответа. {{ uiState.textPollError }}
          <button type="button" class="tray-quiet-link" @click="controller.pollActiveTurn()">
            Повторить
          </button>
        </div>
        <div v-if="uiState.error" class="tray-banner tray-banner--error" role="status">
          {{ uiState.error }}
        </div>

        <ActionDraftCard
          v-if="uiState.actionDraft"
          v-show="!libraryCardId"
          ref="draftEditor"
          :response="uiState.actionDraft.response"
          :pending="uiState.actionDraft.pending"
          :error="uiState.actionDraft.error"
          @rewrite="instruction => controller.rewriteActionDraft(instruction)"
          @confirm="() => controller.confirmActionDraft()"
          @cancel="() => controller.cancelActionDraft()"
        />

        <ReplyCard
          v-if="uiState.reply"
          v-show="!libraryCardId"
          :prompt="uiState.reply.prompt"
          :text="uiState.reply.text"
          @dismiss="controller.clearReply()"
          @open-url="url => controller.openCardUrl(url)"
        />

        <div v-if="!libraryCardId && !uiState.reply && (!uiState.actionDraft || groupedRows.length)" class="tray-section-head" :class="{'tray-section-head--secondary': uiState.actionDraft}">
          <h1>{{ uiState.actionDraft ? 'Другие сигналы' : 'Сейчас' }}</h1>
          <span class="tray-section-tools">
            <span v-if="groupedRows.length" class="tray-section-count">{{ formatCardCount(groupedRows.length) }}</span>
            <button v-if="!hasSheet" type="button" class="tray-library-entry" title="Найти сигнал · ⌘F" @click="openLibrary">
              <TrayIcon name="search" :size="13" />{{ libraryTitle }}
            </button>
          </span>
        </div>
        <div v-if="groupedRows.length > 0" class="tray-feed" :inert="Boolean(uiState.actionDraft && !libraryCardId)">
          <TransitionGroup
            name="tray-suggestion"
            tag="div"
            class="tray-cards"
            @leave="leavingCard"
          >
            <div v-for="row in groupedRows" :key="row.key" class="tray-card-slot">
              <div class="tray-slot-clip">
                <SuggestionCard
                  :card="row.kind === 'cluster' ? row.cards[0]! : row.card"
                  :cluster-cards="row.kind === 'cluster' ? row.cards : undefined"
                  :cluster-total="row.kind === 'cluster' ? row.total : undefined"
                  :interactions="interactions"
                  :selected-id="selectedId"
                  :expanded-id="expandedId"
                  :visible="surfaceVisible"
                  :preview-comment="(card, body) => controller.previewCardComment(card, body)"
                  :preview-react="(card, emoji) => controller.previewGitLabReact(card, emoji)"
                  :save-feedback="(id, verdict, note) => controller.sendFeedback(id, verdict, note)"
                  @select="id => selectedId = id"
                  @toggle-expand="toggleExpandCard"
                  @open-url="url => controller.openCardUrl(url)"
                  @ask="handleAskCard"
                  @act="(id, action) => controller.actOnCard(id, action, action === 'snooze' ? 60 : undefined)"
                />
              </div>
            </div>
          </TransitionGroup>
        </div>

        <div v-else-if="!uiState.reply && !uiState.actionDraft" class="tray-empty">
          <template v-if="!uiState.connected">
            Сервер не отвечает. Подключение восстановится автоматически.
          </template>
          <template v-else-if="uiState.feedLoad.kind === 'error'">
            {{ uiState.feedLoad.message }}
            <button type="button" class="tray-chip-btn" @click="controller.refreshFeed()">Обновить</button>
          </template>
          <template v-else-if="needsSourcesSetup">
            <span>Здесь появятся записи из подключённых сервисов.</span>
            <button type="button" class="tray-btn tray-btn--primary" @click="openSettings('sources')">
              Открыть подключения
            </button>
          </template>
          <template v-else-if="uiState.quietUntil">
            <div class="tray-empty-title">Тихий режим</div>
            <div class="tray-empty-sub">{{ uiState.quietSummary || 'Новые сигналы временно скрыты.' }}</div>
            <button type="button" class="tray-chip-btn" @click="controller.setQuietMinutes(0)">Выключить</button>
          </template>
          <template v-else>
            <div class="tray-empty-title">Всё спокойно</div>
            <div class="tray-empty-sub">Новых сигналов пока нет.</div>
          </template>
        </div>
      </section>

      <div v-if="uiState.notice" class="tray-notice" role="status">{{ uiState.notice }}</div>
      <footer class="tray-action-bar">
        <span class="tray-bar-anchor" :title="activeAnchorText">
          <TrayIcon :name="uiState.actionDraft && !libraryCardId ? 'reply' : activeCard ? sourceIconName(activeCard.source_kind) : 'ask'" :size="12" />
          <span>{{ activeAnchorText }}</span>
        </span>
        <div v-if="uiState.actionDraft && !libraryCardId" class="tray-bar-right">
          <template v-if="draftEditor?.canRewrite">
            <button type="button" class="tray-bar-trigger" :disabled="Boolean(uiState.actionDraft.pending)" @click="draftEditor?.focusRewrite()">Править <kbd class="tray-kbd">⌘J</kbd></button>
            <span class="tray-bar-divider" aria-hidden="true" />
            <button type="button" class="tray-bar-trigger" :disabled="Boolean(uiState.actionDraft.pending)" @click="draftEditor?.shorten()">Короче <kbd class="tray-kbd">⌘1</kbd></button>
          </template>
        </div>
        <div v-else class="tray-bar-right">
          <template v-if="activeLink">
            <button type="button" class="tray-bar-trigger" :title="activeLink.label" @click="runMenuAction('open')">
              Открыть <kbd class="tray-kbd">↵</kbd>
            </button>
            <span class="tray-bar-divider" aria-hidden="true" />
          </template>
          <button
            ref="menuTrigger"
            type="button"
            class="tray-bar-trigger"
            aria-haspopup="menu"
            :aria-expanded="actionsMenuOpen"
            aria-controls="tray-actions-menu"
            @click="actionsMenuOpen = !actionsMenuOpen"
          >
            Действия <kbd class="tray-kbd">⌘K</kbd>
          </button>
        </div>
        <div
          v-if="actionsMenuOpen"
          id="tray-actions-menu"
          class="tray-actions-menu"
          role="menu"
          aria-label="Действия"
        >
          <template v-if="activeCard">
            <button
              v-if="suggestionLink(activeCard)"
              type="button"
              class="tray-menu-item"
              role="menuitem"
              @click="runMenuAction('open')"
            >
              <span>Открыть источник</span><kbd class="tray-kbd">↵</kbd>
            </button>
            <button type="button" class="tray-menu-item" role="menuitem" @click="runMenuAction('ask')">
              <span>Уточнить</span><kbd class="tray-kbd">A</kbd>
            </button>
            <button type="button" class="tray-menu-item" role="menuitem" @click="runMenuAction('snooze')">
              <span>Отложить на час</span><kbd class="tray-kbd">H</kbd>
            </button>
            <button type="button" class="tray-menu-item" role="menuitem" @click="runMenuAction('done')">
              <span>Готово</span><kbd class="tray-kbd">E</kbd>
            </button>
            <button type="button" class="tray-menu-item" role="menuitem" @click="runMenuAction('dismiss')">
              <span>Скрыть</span><kbd class="tray-kbd">⌫</kbd>
            </button>
            <div class="tray-menu-sep" />
            <button
              type="button" class="tray-menu-item" role="menuitem"
              :aria-disabled="activeInteraction?.useful || undefined"
              :disabled="activeInteraction?.savingFeedback"
              @click="runMenuAction('useful')"
            >
              <span class="tray-menu-label"><TrayIcon :name="activeInteraction?.useful ? 'useful-marked' : 'useful'" :size="13" />Пригодилось</span>
              <kbd class="tray-kbd">⇧U</kbd>
            </button>
            <button type="button" class="tray-menu-item" role="menuitem" @click="runMenuAction('feedback')">
              <span class="tray-menu-label"><TrayIcon name="adjust" :size="13" />Настроить показ…</span>
              <kbd class="tray-kbd">⇧M</kbd>
            </button>
            <div class="tray-menu-sep" />
          </template>
          <button type="button" class="tray-menu-item" role="menuitem" @click="runMenuAction('quiet')">
            <span>{{ uiState.quietUntil ? 'Выключить тихий режим' : 'Тихий режим на час' }}</span>
          </button>
          <button type="button" class="tray-menu-item" role="menuitem" @click="openSettings('sources')">
            <span>Подключения</span>
          </button>
        </div>
      </footer>
    </div>
  </main>
</template>
