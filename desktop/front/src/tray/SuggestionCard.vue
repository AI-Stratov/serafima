<script setup lang="ts">
import {computed, nextTick, ref} from 'vue';
import TrayIcon from './TrayIcon.vue';
import MeetingTime from './MeetingTime.vue';
import {suggestionContent, suggestionLink} from './suggestionPresentation';
import {cardActionTarget} from './client';
import {formatSourceLabel} from './presence';
import type {ActionGateResponse, GitLabReactEmoji, SuggestionCard, TrayFeedbackVerdict} from './types';

const props = defineProps<{
  card: SuggestionCard;
  visible?: boolean;
  previewComment?: (card: SuggestionCard, body: string) => Promise<ActionGateResponse | null>;
  previewReact?: (card: SuggestionCard, emoji: GitLabReactEmoji) => Promise<ActionGateResponse | null>;
  saveFeedback?: (id: string, verdict: TrayFeedbackVerdict, note?: string) => Promise<boolean>;
}>();

const emit = defineEmits<{
  openUrl: [url: string];
  ask: [card: SuggestionCard];
  act: [suggestionId: string, action: 'dismiss' | 'mark_acted' | 'snooze'];
}>();

const feedbackDraftOpen = ref(false);
const pendingVerdict = ref<'noise' | 'wrong'>('noise');
const feedbackNote = ref('');

const replyDrawerOpen = ref(false);
const commentDraft = ref('');
const previewBusy = ref(false);
const replyButton = ref<HTMLButtonElement>();
const commentInput = ref<HTMLTextAreaElement>();
const feedbackInput = ref<HTMLInputElement>();

const link = computed(() => suggestionLink(props.card));
const content = computed(() => suggestionContent(props.card));
const savingFeedback = ref(false);
const collapsed = ref(false);
const reopenButton = ref<HTMLButtonElement>();
const feedbackButton = ref<HTMLButtonElement>();

const actionTarget = computed(() => cardActionTarget(props.card));
const sourceLabel = computed(() => formatSourceLabel(props.card.source_kind));

function openFeedbackNote(): void {
  pendingVerdict.value = 'noise';
  replyDrawerOpen.value = false;
  feedbackDraftOpen.value = true;
  void nextTick(() => feedbackInput.value?.focus());
}

async function saveVerdict(verdict: TrayFeedbackVerdict) {
  if (savingFeedback.value || !props.saveFeedback) return;
  savingFeedback.value = true;
  try {
    const note = verdict === 'useful' ? undefined : feedbackNote.value.trim() || undefined;
    const ok = await props.saveFeedback(props.card.suggestion_id, verdict, note);
    if (!ok || verdict === 'useful') return;
    feedbackDraftOpen.value = false;
    feedbackNote.value = '';
    collapsed.value = true;
    await nextTick();
    reopenButton.value?.focus();
  } finally {
    savingFeedback.value = false;
  }
}

async function restoreCard() {
  collapsed.value = false;
  await nextTick();
  feedbackButton.value?.focus();
}

function toggleReplyDrawer(): void {
  feedbackDraftOpen.value = false;
  replyDrawerOpen.value = !replyDrawerOpen.value;
  if (replyDrawerOpen.value) void nextTick(() => commentInput.value?.focus());
}

async function requestPreview(emoji?: GitLabReactEmoji) {
  if (previewBusy.value) return;
  const body = commentDraft.value.trim();
  if (!emoji && !body) return;
  previewBusy.value = true;
  try {
    const response = emoji
      ? await props.previewReact?.(props.card, emoji)
      : await props.previewComment?.(props.card, body);
    if (response) {
      if (!emoji) commentDraft.value = '';
      replyDrawerOpen.value = false;
    }
  } finally {
    previewBusy.value = false;
  }
}

function closeLocalForm() {
  if (replyDrawerOpen.value) {
    replyDrawerOpen.value = false;
    replyButton.value?.focus();
  } else {
    feedbackDraftOpen.value = false;
    feedbackButton.value?.focus();
  }
}
</script>

<template>
  <div class="tray-card-fold" :class="{'tray-card-fold--closed': collapsed}">
    <div class="tray-card-reopen" v-if="collapsed">
      <span>Отзыв сохранён</span>
      <button ref="reopenButton" type="button" class="tray-quiet-link" @click="restoreCard">Развернуть</button>
    </div>
    <div class="tray-card-expansion" :inert="collapsed">
      <div class="tray-card-clip">
        <article :class="['tray-card', {'tray-card--urgent': card.urgency === 'urgent'}]">
          <div class="tray-card-top">
            <div class="tray-card-tags">
              <span :class="['tray-source-tag', {'tray-source-tag--jira': card.source_kind === 'jira'}]">
                {{ sourceLabel }}
              </span>
              <span v-if="content.context" class="tray-card-context" :title="content.context">{{ content.context }}</span>
              <MeetingTime v-if="content.startsAt !== null" :start="content.startsAt" :visible="visible ?? true" />
              <span v-else-if="content.reason" class="tray-card-reason" :title="content.reason">{{ content.reason }}</span>
            </div>
            <button
              type="button"
              class="tray-dismiss-btn"
              title="Скрыть карточку"
              aria-label="Скрыть"
              @click="emit('act', card.suggestion_id, 'dismiss')"
            >
              <TrayIcon name="close" />
            </button>
          </div>

          <h3 class="tray-card-title" :title="content.title">{{ content.title }}</h3>
          <div v-if="content.participants" class="tray-card-context" :title="content.participants">{{ content.participantLabel }}</div>
          <p v-if="content.summary" class="tray-card-summary" :title="content.summary">{{ content.summary }}</p>

          <div class="tray-card-footer">
            <div class="tray-card-primary">
              <button
                v-if="link"
                type="button"
                class="tray-btn tray-btn--sm"
                @click="emit('openUrl', link.url)"
              >
                {{ link.label }}
              </button>
              <button
                type="button"
                class="tray-btn tray-btn--sm tray-btn--ghost"
                @click="emit('ask', card)"
              >
                Спросить
              </button>
              <button
                v-if="actionTarget"
                type="button"
                class="tray-btn tray-btn--sm tray-btn--ghost"
                ref="replyButton"
                :aria-expanded="replyDrawerOpen"
                @click="toggleReplyDrawer"
              >
                Ответить
              </button>
            </div>

            <div class="tray-card-feedback">
              <button
                type="button"
                class="tray-quiet-link"
                title="Отложить на 1 час"
                aria-label="Отложить на час"
                @click="emit('act', card.suggestion_id, 'snooze')"
              >
                На час
              </button>
              <button
                type="button"
                class="tray-quiet-link"
                title="Отметить выполненным"
                @click="emit('act', card.suggestion_id, 'mark_acted')"
              >
                Готово
              </button>
              <button
                type="button"
                class="tray-quiet-link"
                :disabled="savingFeedback"
                @click="saveVerdict('useful')"
              >
                Полезно
              </button>
              <button
                type="button"
                class="tray-quiet-link"
                ref="feedbackButton"
                :disabled="savingFeedback"
                @click="openFeedbackNote()"
              >
                Мимо
              </button>
            </div>
          </div>

          <div v-if="replyDrawerOpen && actionTarget" class="tray-feedback-form" aria-label="Быстрый ответ" @keydown.esc.stop.prevent="closeLocalForm">
            <div class="tray-card-meta">
              Внешнее действие: {{ actionTarget.label }}
            </div>

            <div v-if="actionTarget.kind === 'gitlab'" class="tray-card-actions">
              <button
                type="button"
                class="tray-chip-btn"
                :disabled="previewBusy"
                @click="requestPreview('thumbsup')"
              >
                +1
              </button>
              <button
                type="button"
                class="tray-chip-btn"
                :disabled="previewBusy"
                @click="requestPreview('eyes')"
              >
                Смотрю
              </button>
              <button
                type="button"
                class="tray-chip-btn"
                :disabled="previewBusy"
                @click="requestPreview('white_check_mark')"
              >
                Готово в GitLab
              </button>
            </div>

            <form class="tray-feedback-form" @submit.prevent="requestPreview()">
              <textarea
                ref="commentInput"
                v-model="commentDraft"
                :disabled="previewBusy"
                rows="2"
                class="tray-input"
                placeholder="Текст комментария..."
              />
              <div class="tray-card-actions">
                <button type="submit" class="tray-btn tray-btn--sm" :disabled="previewBusy || !commentDraft.trim()">
                  Черновик
                </button>
                <button
                  type="button"
                  class="tray-btn tray-btn--sm tray-btn--ghost"
                  @click="closeLocalForm"
                >
                  Отмена
                </button>
              </div>
            </form>
          </div>

          <form v-if="feedbackDraftOpen" class="tray-feedback-form" @submit.prevent="saveVerdict(pendingVerdict)" @keydown.esc.stop.prevent="closeLocalForm">
            <div class="tray-card-actions">
              <button
                type="button"
                :class="['tray-chip-btn', {'tray-chip-btn--active': pendingVerdict === 'noise'}]"
                :disabled="savingFeedback"
                @click="pendingVerdict = 'noise'"
              >
                Шум
              </button>
              <button
                type="button"
                :class="['tray-chip-btn', {'tray-chip-btn--active': pendingVerdict === 'wrong'}]"
                :disabled="savingFeedback"
                @click="pendingVerdict = 'wrong'"
              >
                Ошибка
              </button>
            </div>
            <input
              ref="feedbackInput"
              v-model="feedbackNote"
              :disabled="savingFeedback"
              maxlength="500"
              type="text"
              class="tray-input"
              placeholder="Что учесть на будущее? (необязательно)"
            >
            <div class="tray-card-actions">
              <button type="submit" class="tray-btn tray-btn--sm" :disabled="savingFeedback">Сохранить</button>
              <button
                type="button"
                class="tray-btn tray-btn--sm tray-btn--ghost"
                :disabled="savingFeedback"
                @click="closeLocalForm"
              >
                Отмена
              </button>
            </div>
          </form>
        </article>
      </div>
    </div>
  </div>
</template>
