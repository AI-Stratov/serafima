<script setup lang="ts">
import {computed, ref, watch} from 'vue';
import {draftDestination, sourceIconName} from './suggestionPresentation';
import TrayIcon from './TrayIcon.vue';
import type {ActionGateResponse, ActiveActionDraft} from './types';

const props = defineProps<{
  response: ActionGateResponse;
  pending?: ActiveActionDraft['pending'];
  error?: string | null;
}>();

const emit = defineEmits<{
  rewrite: [instruction: string];
  confirm: [payload: {preview_token: string; content_hash: string}];
  cancel: [];
}>();

const rewriteInstruction = ref('');
const rewriteInput = ref<HTMLInputElement | null>(null);
const busy = computed(() => Boolean(props.pending));
watch(() => props.response.draft?.preview_token, () => {
  rewriteInstruction.value = '';
});

const draft = computed(() => props.response.draft);
const sourceIcon = computed(() => (draft.value ? sourceIconName(draft.value.source_kind) : 'ask'));
const isEscalated = computed(() => props.response.status === 'escalated');
const escalationNote = computed(() => {
  if (!isEscalated.value) return null;
  const direct = props.response.escalation_reason?.trim();
  if (direct) return direct;
  const firstIssue = props.response.critic?.issues?.[0]?.trim();
  if (firstIssue) return firstIssue;
  return 'Нужна твоя проверка перед отправкой';
});

const canRewrite = computed(() => Boolean(draft.value?.preview_token && draft.value.action_kind !== 'mr_react'));
const canConfirm = computed(() => Boolean(draft.value?.preview_token && draft.value?.content_hash && !busy.value));

function onRewriteSubmit(): void {
  const clean = rewriteInstruction.value.trim();
  if (!clean || busy.value || !canRewrite.value) return;
  emit('rewrite', clean);
}

function quickRewrite(instruction: string): void {
  if (busy.value || !canRewrite.value) return;
  emit('rewrite', instruction);
}

function shorten(): void {
  quickRewrite('Сделай короче');
}

defineExpose({canRewrite, focusRewrite: () => rewriteInput.value?.focus(), shorten});

function onConfirm(): void {
  const current = draft.value;
  if (!current?.preview_token || !current.content_hash || busy.value) return;
  emit('confirm', {
    preview_token: current.preview_token,
    content_hash: current.content_hash,
  });
}
</script>

<template>
  <section
    v-if="draft"
    :class="[
      'tray-sheet',
      'tray-draft-card',
      {'tray-draft-card--escalated': isEscalated, 'tray-draft-card--rewriting': pending === 'rewrite'},
    ]"
    :aria-busy="busy"
    aria-label="Черновик действия"
  >
    <div class="tray-sheet-head">
      <h2 class="tray-sheet-heading">
        <TrayIcon name="reply" :size="14" />
        {{ draft.action_label || 'Черновик ответа' }}
      </h2>
      <span class="tray-draft-dest">
        <TrayIcon :name="sourceIcon" :size="13" />
        <span class="tray-draft-target">{{ draftDestination(draft) }}</span>
      </span>
    </div>

    <div v-if="escalationNote" class="tray-draft-escalation" role="note">
      {{ escalationNote }}
    </div>
    <div v-if="error" class="tray-banner tray-banner--error" role="status">
      {{ error }}
    </div>

    <div class="tray-draft-preview">
      <p class="tray-draft-text">{{ draft.preview_text }}</p>
    </div>

    <div v-if="canRewrite" class="tray-rewrite-bar">
      <form class="tray-draft-rewrite" @submit.prevent="onRewriteSubmit">
        <input
          ref="rewriteInput"
          v-model="rewriteInstruction"
          type="text"
          class="tray-rewrite-input"
          aria-label="Правка черновика"
          placeholder="Как поправить?"
          :disabled="busy"
        />
        <button
          type="submit"
          class="tray-dock-btn"
          aria-label="Применить правку"
          :disabled="busy || !rewriteInstruction.trim()"
        >
          <TrayIcon name="send" :size="13" />
        </button>
      </form>
      <button type="button" class="tray-chip-btn" :disabled="busy" @click="shorten">
        Короче
      </button>
      <button type="button" class="tray-chip-btn" :disabled="busy" @click="quickRewrite('Сделай мягче')">
        Мягче
      </button>
    </div>

    <div class="tray-sheet-actions">
      <button type="button" class="tray-btn" :disabled="busy" @click="emit('cancel')">
        Отмена
      </button>
      <button type="button" class="tray-btn tray-btn--primary" :disabled="!canConfirm" @click="onConfirm">
        {{ pending === 'confirm' ? 'Отправляю…' : 'Отправить' }}
      </button>
    </div>
  </section>
</template>
