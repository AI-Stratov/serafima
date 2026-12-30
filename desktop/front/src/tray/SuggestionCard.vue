<script setup lang="ts">
import {computed, nextTick, ref} from 'vue';
import TrayIcon from './TrayIcon.vue';
import MeetingTime from './MeetingTime.vue';
import {
  formatRelativeAge,
  formatGroupCount,
  sourceIconName,
  splitCardRefAndTitle,
  suggestionContent,
  suggestionLink,
} from './suggestionPresentation';
import {cardActionTarget} from './client';
import {formatSourceLabel} from './presence';
import type {ActionGateResponse, GitLabReactEmoji, SuggestionCard} from './types';
import {createSuggestionInteractions, type SaveSuggestionFeedback, type SuggestionInteractions} from './suggestionInteractions';

const props = withDefaults(defineProps<{
  card: SuggestionCard;
  clusterCards?: SuggestionCard[];
  clusterTotal?: number;
  interactions?: SuggestionInteractions;
  selectedId?: string | null;
  expandedId?: string | null;
  visible?: boolean;
  previewComment?: (card: SuggestionCard, body: string) => Promise<ActionGateResponse | null>;
  previewReact?: (card: SuggestionCard, emoji: GitLabReactEmoji) => Promise<ActionGateResponse | null>;
  saveFeedback?: SaveSuggestionFeedback;
}>(), {interactions: createSuggestionInteractions});

const emit = defineEmits<{
  openUrl: [url: string];
  ask: [card: SuggestionCard];
  act: [suggestionId: string, action: 'dismiss' | 'mark_acted' | 'snooze'];
  select: [suggestionId: string];
  toggleExpand: [suggestionId: string];
}>();

const localExpandedId = ref<string | null>(null);
const commentInput = ref<HTMLTextAreaElement | HTMLTextAreaElement[] | null>(null);
const feedbackInput = ref<HTMLInputElement | HTMLInputElement[] | null>(null);

function focusFirst<T extends {focus: () => void}>(target: T | T[] | null | undefined): void {
  const el = Array.isArray(target) ? target[0] : target;
  el?.focus?.();
}

const isCluster = computed(() => Boolean(props.clusterCards && props.clusterCards.length > 1));
const items = computed(() => (isCluster.value && props.clusterCards ? props.clusterCards : [props.card]));
const headContent = computed(() => suggestionContent(props.card));
const headSourceLabel = computed(() => formatSourceLabel(props.card.source_kind));
const headSourceIcon = computed(() => sourceIconName(props.card.source_kind));
const meetingClock = new Intl.DateTimeFormat('ru', {hour: '2-digit', minute: '2-digit'});
const countLabel = computed(() => {
  const visible = items.value.length;
  const total = props.clusterTotal ?? visible;
  return total > visible ? `${visible} из ${total}` : formatGroupCount(props.card.source_kind, total);
});

function rowExpanded(id: string): boolean {
  return props.expandedId !== undefined ? props.expandedId === id : localExpandedId.value === id;
}

function toggleRow(id: string): void {
  emit('select', id);
  emit('toggleExpand', id);
  if (props.expandedId === undefined) {
    localExpandedId.value = localExpandedId.value === id ? null : id;
  }
}

function ensureExpanded(id: string): void {
  if (!rowExpanded(id)) {
    toggleRow(id);
  }
}

const rows = computed(() =>
  items.value.map(target => {
    const content = suggestionContent(target);
    const split = splitCardRefAndTitle(content.title);
    return {
      card: target,
      edit: props.interactions.byId.get(target.suggestion_id),
      content,
      refCode: split.refCode,
      cleanTitle: split.rest,
      age: content.startsAt === null ? formatRelativeAge(target.created_at) : meetingClock.format(content.startsAt),
      link: suggestionLink(target),
      actionTarget: cardActionTarget(target),
      icon: sourceIconName(target.source_kind),
      sourceLabel: formatSourceLabel(target.source_kind),
    };
  }),
);

function openFeedbackNote(id: string): void {
  ensureExpanded(id);
  props.interactions.forCard(id).editor = 'feedback';
  void nextTick(() => focusFirst(feedbackInput.value));
}

async function submitFeedbackNote(target: SuggestionCard): Promise<void> {
  const edit = props.interactions.forCard(target.suggestion_id);
  const note = edit.note.trim();
  if (!note || edit.savingFeedback || !props.saveFeedback) return;
  edit.savingFeedback = true;
  try {
    if (await props.saveFeedback(target.suggestion_id, 'noise', note)) {
      edit.note = '';
      if (edit.editor === 'feedback') {
        edit.editor = null;
        edit.collapsed = true;
      }
    }
  } finally {
    edit.savingFeedback = false;
  }
}

function openReplyDrawer(target: SuggestionCard): void {
  ensureExpanded(target.suggestion_id);
  if (!props.previewComment) return;
  props.interactions.forCard(target.suggestion_id).editor = 'comment';
  void nextTick(() => focusFirst(commentInput.value));
}

function cancelEditor(id: string, event: MouseEvent): void {
  const mode = props.interactions.byId.get(id)?.editor;
  const row = (event.currentTarget as HTMLElement).closest('.tray-target');
  props.interactions.cancelEditor(id);
  void nextTick(() => Array.from(row?.querySelectorAll<HTMLButtonElement>('[data-editor-trigger]') ?? [])
    .find(button => button.dataset.editorTrigger === mode)?.focus());
}

async function submitCommentPreview(target: SuggestionCard): Promise<void> {
  const edit = props.interactions.forCard(target.suggestion_id);
  const body = edit.comment.trim();
  if (!body || !props.previewComment || edit.previewBusy) return;
  edit.previewBusy = true;
  try {
    if (await props.previewComment(target, body)) {
      edit.comment = '';
      if (edit.editor === 'comment') edit.editor = null;
    }
  } finally {
    edit.previewBusy = false;
  }
}

async function triggerReaction(target: SuggestionCard, emoji: GitLabReactEmoji): Promise<void> {
  const edit = props.interactions.forCard(target.suggestion_id);
  if (!props.previewReact || edit.previewBusy) return;
  edit.previewBusy = true;
  try {
    await props.previewReact(target, emoji);
  } finally {
    edit.previewBusy = false;
  }
}
</script>

<template>
  <article
    :class="['tray-card', 'signal', {'tray-cluster': isCluster, 'is-picked': !isCluster && selectedId === card.suggestion_id}]"
    :data-source="card.source_kind"
  >
    <button v-if="isCluster" type="button" class="tray-cluster-head" @click="toggleRow(rows[0]!.card.suggestion_id)">
      <span class="tray-meta-line">
        <TrayIcon :name="headSourceIcon" :size="15" class="tray-source-glyph" />
        <span class="tray-source-name">{{ headSourceLabel }}</span>
        <span v-if="card.source_kind === 'telegram' && headContent.context" class="tray-project-tag tray-card-context">{{ headContent.context }}</span>
        <span v-if="headContent.reason" class="tray-meta-dot" aria-hidden="true" />
        <span v-if="headContent.reason" class="tray-reason-text">{{ headContent.reason }}</span>
        <span v-if="card.urgency === 'urgent'" class="tray-urgent-label">Срочно</span>
        <span class="tray-age">{{ countLabel }}</span>
      </span>
    </button>

    <div
      v-for="row in rows"
      :key="row.card.suggestion_id"
      :data-row-id="row.card.suggestion_id"
      :class="[
        'tray-target',
        {'tray-child-target': isCluster, 'is-selected': selectedId === row.card.suggestion_id},
      ]"
    >
      <div v-if="row.edit?.collapsed" class="tray-card-reopen">
        <span>Отзыв сохранён</span>
        <button type="button" class="tray-quiet-link" @click="row.edit.collapsed = false">
          Показать сигнал
        </button>
      </div>

      <template v-else>
        <div class="tray-target-row">
          <button
            type="button"
            :class="['tray-row-hit', {'tray-child-hit': isCluster}]"
            :data-focus-card="row.card.suggestion_id"
            :aria-current="selectedId === row.card.suggestion_id || undefined"
            :aria-expanded="rowExpanded(row.card.suggestion_id)"
            @focus="emit('select', row.card.suggestion_id)"
            @click="toggleRow(row.card.suggestion_id)"
          >
            <template v-if="isCluster">
              <span v-if="row.refCode" class="tray-ref">{{ row.refCode }}</span>
              <span class="tray-card-title tray-child-name">{{ row.cleanTitle }}</span>
              <span v-if="row.age" class="tray-age">{{ row.age }}</span>
            </template>
            <template v-else>
              <span class="tray-meta-line">
                <TrayIcon :name="row.icon" :size="15" class="tray-source-glyph" />
                <span class="tray-source-name">{{ row.sourceLabel }}</span>
                <span v-if="row.card.source_kind === 'telegram' && row.content.context" class="tray-project-tag tray-card-context">{{ row.content.context }}</span>
                <span v-if="row.content.reason || row.content.startsAt !== null" class="tray-meta-dot" aria-hidden="true" />
                <MeetingTime
                  v-if="row.content.startsAt !== null"
                  :start="row.content.startsAt"
                  :visible="Boolean(visible)"
                  :show-clock="false"
                  class="tray-reason-text"
                />
                <span v-else-if="row.content.reason" class="tray-reason-text">{{ row.content.reason }}</span>
                <span v-if="row.card.urgency === 'urgent'" class="tray-urgent-label">Срочно</span>
                <span v-if="row.age" class="tray-age">{{ row.age }}</span>
              </span>

              <span class="tray-card-title">
                <span v-if="row.refCode" class="tray-ref">{{ row.refCode }}</span>
                {{ row.cleanTitle }}
              </span>

              <span v-if="row.content.participantLabel" class="tray-card-participants">
                {{ row.content.participantLabel }}
              </span>
              <span v-if="row.content.summary && !rowExpanded(row.card.suggestion_id)" class="tray-card-summary">
                {{ row.content.summary }}
              </span>
            </template>
          </button>

          <div class="tray-quick-dock" @click.stop>
            <button
              v-if="row.link"
              type="button"
              class="tray-dock-btn"
              :aria-label="row.link.label"
              :title="row.link.label"
              @click="emit('openUrl', row.link.url)"
            >
              <TrayIcon name="open" :size="13" />
              <span class="sr-only">{{ row.link.label }}</span>
            </button>
            <button
              v-if="row.actionTarget && (previewComment || previewReact)"
              type="button"
              class="tray-dock-btn"
              aria-label="Ответить"
              title="Ответить"
              @click="openReplyDrawer(row.card)"
            >
              <TrayIcon name="reply" :size="13" />
              <span class="sr-only">Ответить</span>
            </button>
            <button
              type="button"
              class="tray-dock-btn"
              aria-label="Отложить на 1 час"
              title="Отложить на 1 час"
              @click="emit('act', row.card.suggestion_id, 'snooze')"
            >
              <TrayIcon name="snooze" :size="13" />
              <span class="sr-only">На час</span>
            </button>
            <button
              type="button"
              class="tray-dock-btn"
              aria-label="Отметить выполненным"
              title="Отметить выполненным"
              @click="emit('act', row.card.suggestion_id, 'mark_acted')"
            >
              <TrayIcon name="done" :size="13" />
              <span class="sr-only">Готово</span>
            </button>
          </div>
        </div>

        <div v-if="rowExpanded(row.card.suggestion_id)" class="tray-card-expansion">
          <div class="tray-card-fold">
            <p v-if="row.card.source_kind !== 'telegram' && row.content.context" class="tray-project-tag">Проект {{ row.content.context }}</p>
            <p v-if="row.content.participants" class="tray-detail-text">
              Участники: {{ row.content.participants }}
            </p>
            <p v-if="row.content.summary" class="tray-detail-text">
              {{ row.content.summary }}
            </p>
            <div class="tray-card-footer">
              <div class="tray-card-actions">
                <button
                  v-if="row.actionTarget && previewComment"
                  data-editor-trigger="comment"
                  type="button"
                  class="tray-chip-btn"
                  @click="openReplyDrawer(row.card)"
                >
                  Черновик
                </button>
                <button type="button" class="tray-chip-btn" @click="emit('ask', row.card)">
                  {{ row.card.actions?.find(action => action.kind === 'prefill_prompt')?.label ?? 'Уточнить' }}
                </button>
                <button
                  v-if="row.link"
                  type="button"
                  class="tray-chip-btn"
                  @click="emit('openUrl', row.link.url)"
                >
                  {{ row.link.label }}
                </button>
                <template v-if="row.actionTarget?.kind === 'gitlab' && previewReact">
                  <button
                    type="button"
                    class="tray-chip-btn"
                    :disabled="row.edit?.previewBusy"
                    aria-label="Реакция +1"
                    @click="triggerReaction(row.card, 'thumbsup')"
                  >
                    +1 👍
                  </button>
                  <button
                    type="button"
                    class="tray-chip-btn"
                    :disabled="row.edit?.previewBusy"
                    aria-label="Реакция eyes"
                    @click="triggerReaction(row.card, 'eyes')"
                  >
                    👀
                  </button>
                </template>
              </div>

              <form
                v-if="row.edit?.editor === 'comment'"
                class="tray-inline-reply"
                @submit.prevent="submitCommentPreview(row.card)"
              >
                <textarea
                  ref="commentInput"
                  v-model="row.edit.comment"
                  :data-suggestion-editor="row.card.suggestion_id"
                  rows="2"
                  class="tray-textarea"
                  aria-label="Текст комментария"
                  placeholder="Напиши, что ответить..."
                  :disabled="row.edit?.previewBusy"
                />
                <div class="tray-card-actions">
                  <button type="button" class="tray-quiet-btn" :disabled="row.edit?.previewBusy" @click="cancelEditor(row.card.suggestion_id, $event)">
                    Отмена
                  </button>
                  <button
                    type="submit"
                    class="tray-btn tray-btn--primary"
                    :disabled="row.edit.previewBusy || !row.edit.comment.trim()"
                  >
                    {{ row.edit.previewBusy ? 'Готовлю...' : 'Подготовить' }}
                  </button>
                </div>
              </form>

              <form
                v-if="row.edit?.editor === 'feedback'"
                class="tray-rule-form"
                @submit.prevent="submitFeedbackNote(row.card)"
              >
                <input
                  ref="feedbackInput"
                  v-model="row.edit.note"
                  :data-suggestion-editor="row.card.suggestion_id"
                  :disabled="row.edit.savingFeedback"
                  type="text"
                  class="tray-rewrite-input"
                  aria-label="Как изменить показ таких сигналов?"
                  placeholder="Например, только упоминания меня"
                  maxlength="180"
                />
                <div class="tray-card-actions">
                  <button type="submit" class="tray-chip-btn" :disabled="row.edit.savingFeedback || !row.edit.note.trim()">
                    Сохранить правило
                  </button>
                  <button type="button" class="tray-quiet-btn" :disabled="row.edit.savingFeedback" @click="cancelEditor(row.card.suggestion_id, $event)">
                    Отмена
                  </button>
                </div>
              </form>
              <div v-else class="tray-feedback-row">
                <button
                  type="button"
                  class="tray-quiet-btn"
                  :disabled="row.edit?.savingFeedback"
                  :aria-disabled="row.edit?.useful || undefined"
                  :aria-label="row.edit?.useful ? 'Пригодилось, отметка сохранена' : undefined"
                  @click="interactions.markUseful(row.card.suggestion_id, saveFeedback)"
                >
                  <TrayIcon :name="row.edit?.useful ? 'useful-marked' : 'useful'" :size="13" />
                  Пригодилось
                </button>
                <button
                  type="button"
                  class="tray-quiet-btn"
                  :disabled="row.edit?.savingFeedback"
                  data-editor-trigger="feedback"
                  @click="openFeedbackNote(row.card.suggestion_id)"
                >
                  <TrayIcon name="adjust" :size="13" />
                  Настроить показ…
                </button>
                <button
                  type="button"
                  class="tray-quiet-btn tray-push-right"
                  @click="emit('act', row.card.suggestion_id, 'dismiss')"
                >
                  Скрыть
                </button>
              </div>
            </div>
          </div>
        </div>
      </template>
    </div>
  </article>
</template>
