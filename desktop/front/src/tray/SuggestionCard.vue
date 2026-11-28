<script setup lang="ts">
import {computed, ref} from 'vue';
import {cardActionTarget} from './client';
import {formatSourceLabel} from './presence';
import type {GitLabReactEmoji, SuggestionCard, TrayFeedbackVerdict} from './types';

const props = defineProps<{
  card: SuggestionCard;
}>();

const emit = defineEmits<{
  openUrl: [url: string];
  ask: [card: SuggestionCard];
  act: [suggestionId: string, action: 'dismiss' | 'mark_acted' | 'snooze'];
  feedback: [suggestionId: string, verdict: TrayFeedbackVerdict, note?: string];
  previewComment: [card: SuggestionCard, body: string];
  previewReact: [card: SuggestionCard, emoji: GitLabReactEmoji];
}>();

const feedbackDraftOpen = ref(false);
const pendingVerdict = ref<'noise' | 'wrong'>('noise');
const feedbackNote = ref('');

const replyDrawerOpen = ref(false);
const commentDraft = ref('');

const primaryAction = computed(
  () => props.card.actions?.find(action => action.kind === 'open_url' && action.url) ?? null,
);

const primaryOpenUrl = computed(
  () => primaryAction.value?.url ?? props.card.evidence_links?.[0]?.url ?? null,
);

const primaryLabel = computed(() => primaryAction.value?.label || 'Открыть');
const actionTarget = computed(() => cardActionTarget(props.card));
const sourceLabel = computed(() => formatSourceLabel(props.card.source_kind));

function openFeedbackNote(): void {
  pendingVerdict.value = 'noise';
  replyDrawerOpen.value = false;
  feedbackDraftOpen.value = true;
}

function submitNote(): void {
  emit(
    'feedback',
    props.card.suggestion_id,
    pendingVerdict.value,
    feedbackNote.value.trim() || undefined,
  );
  feedbackDraftOpen.value = false;
  feedbackNote.value = '';
}

function toggleReplyDrawer(): void {
  feedbackDraftOpen.value = false;
  replyDrawerOpen.value = !replyDrawerOpen.value;
}

function submitCommentDraft(): void {
  const clean = commentDraft.value.trim();
  if (!clean) {
    return;
  }
  emit('previewComment', props.card, clean);
  commentDraft.value = '';
  replyDrawerOpen.value = false;
}

function requestReactPreview(emoji: GitLabReactEmoji): void {
  emit('previewReact', props.card, emoji);
  replyDrawerOpen.value = false;
}
</script>

<template>
  <article :class="['tray-card', {'tray-card--urgent': card.urgency === 'urgent'}]">
    <div class="tray-card-top">
      <div class="tray-card-tags">
        <span :class="['tray-source-tag', {'tray-source-tag--jira': card.source_kind === 'jira'}]">
          {{ sourceLabel }}
        </span>
        <span v-if="card.project_key" class="tray-card-meta">{{ card.project_key }}</span>
        <span class="tray-card-meta">- {{ card.why_now }}</span>
      </div>
      <button
        type="button"
        class="tray-dismiss-btn"
        title="Скрыть карточку"
        aria-label="Скрыть"
        @click="emit('act', card.suggestion_id, 'dismiss')"
      >
        x
      </button>
    </div>

    <h3 class="tray-card-title">{{ card.title }}</h3>
    <p class="tray-card-summary">{{ card.summary }}</p>

    <div class="tray-card-footer">
      <div class="tray-card-primary">
        <button
          v-if="primaryOpenUrl"
          type="button"
          class="tray-btn tray-btn--sm"
          @click="emit('openUrl', primaryOpenUrl)"
        >
          {{ primaryLabel }}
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
          @click="emit('act', card.suggestion_id, 'snooze')"
        >
          1ч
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
          @click="emit('feedback', card.suggestion_id, 'useful')"
        >
          Полезно
        </button>
        <button
          type="button"
          class="tray-quiet-link"
          @click="openFeedbackNote()"
        >
          Мимо
        </button>
      </div>
    </div>

    <div v-if="replyDrawerOpen && actionTarget" class="tray-feedback-form" aria-label="Быстрый ответ">
      <div class="tray-card-meta">
        Внешнее действие: {{ actionTarget.label }}
      </div>

      <div v-if="actionTarget.kind === 'gitlab'" class="tray-card-actions">
        <button
          type="button"
          class="tray-chip-btn"
          @click="requestReactPreview('thumbsup')"
        >
          +1
        </button>
        <button
          type="button"
          class="tray-chip-btn"
          @click="requestReactPreview('eyes')"
        >
          Смотрю
        </button>
        <button
          type="button"
          class="tray-chip-btn"
          @click="requestReactPreview('white_check_mark')"
        >
          Готово
        </button>
      </div>

      <form class="tray-feedback-form" @submit.prevent="submitCommentDraft">
        <textarea
          v-model="commentDraft"
          rows="2"
          class="tray-input"
          placeholder="Текст комментария..."
        />
        <div class="tray-card-actions">
          <button type="submit" class="tray-btn tray-btn--sm" :disabled="!commentDraft.trim()">
            Черновик
          </button>
          <button
            type="button"
            class="tray-btn tray-btn--sm tray-btn--ghost"
            @click="replyDrawerOpen = false"
          >
            Отмена
          </button>
        </div>
      </form>
    </div>

    <form v-if="feedbackDraftOpen" class="tray-feedback-form" @submit.prevent="submitNote">
      <div class="tray-card-actions">
        <button
          type="button"
          :class="['tray-chip-btn', {'tray-chip-btn--active': pendingVerdict === 'noise'}]"
          @click="pendingVerdict = 'noise'"
        >
          Шум
        </button>
        <button
          type="button"
          :class="['tray-chip-btn', {'tray-chip-btn--active': pendingVerdict === 'wrong'}]"
          @click="pendingVerdict = 'wrong'"
        >
          Ошибка
        </button>
      </div>
      <div class="tray-prompt-form">
        <input
          v-model="feedbackNote"
          type="text"
          class="tray-input"
          placeholder="Что учесть на будущее? (необязательно)"
        >
        <button type="submit" class="tray-btn tray-btn--sm">Сохранить</button>
        <button
          type="button"
          class="tray-btn tray-btn--sm tray-btn--ghost"
          @click="feedbackDraftOpen = false"
        >
          Отмена
        </button>
      </div>
    </form>
  </article>
</template>
