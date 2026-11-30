<script setup lang="ts">
import {computed, ref, watch} from 'vue';
import {formatSourceLabel} from './presence';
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
const busy = computed(() => Boolean(props.pending));
watch(() => props.response.draft?.preview_token, () => { rewriteInstruction.value = ''; });

const draft = computed(() => props.response.draft);
const sourceLabel = computed(() => (draft.value ? formatSourceLabel(draft.value.source_kind) : ''));
const isEscalated = computed(() => props.response.status === 'escalated');
const escalationNote = computed(() => {
  if (!isEscalated.value) {
    return null;
  }
  const direct = props.response.escalation_reason?.trim();
  if (direct) {
    return direct;
  }
  const firstIssue = props.response.critic?.issues?.[0]?.trim();
  if (firstIssue) {
    return firstIssue;
  }
  return 'Нужна твоя проверка перед отправкой';
});

const canRewrite = computed(() => Boolean(draft.value?.preview_token && draft.value.action_kind !== 'mr_react'));
const canConfirm = computed(() => Boolean(draft.value?.preview_token && draft.value?.content_hash && !busy.value));

function onRewriteSubmit(): void {
  const clean = rewriteInstruction.value.trim();
  if (!clean || busy.value || !canRewrite.value) {
    return;
  }
  emit('rewrite', clean);
}

function onConfirm(): void {
  const current = draft.value;
  if (!current?.preview_token || !current.content_hash || busy.value) {
    return;
  }
  emit('confirm', {
    preview_token: current.preview_token,
    content_hash: current.content_hash,
  });
}
</script>

<template>
  <section
    v-if="draft"
    :class="['tray-draft-card', {'tray-draft-card--escalated': isEscalated, 'tray-draft-card--rewriting': pending === 'rewrite'}]"
    :aria-busy="busy"
    aria-label="Черновик действия"
  >
    <div class="tray-draft-head">
      <div class="tray-card-tags">
        <span :class="['tray-source-tag', {'tray-source-tag--jira': draft.source_kind === 'jira'}]">
          {{ sourceLabel }}
        </span>
        <span class="tray-draft-target">{{ draft.target_label || draft.target }}</span>
      </div>
      <span class="tray-draft-action">{{ draft.action_label }}</span>
    </div>

    <div v-if="escalationNote" class="tray-draft-escalation">
      {{ escalationNote }}
    </div>

    <div class="tray-draft-preview">
      {{ draft.preview_text }}
    </div>

    <form
      v-if="canRewrite"
      class="tray-draft-rewrite"
      @submit.prevent="onRewriteSubmit"
      @keydown.esc.stop.prevent="rewriteInstruction = ''"
    >
      <input
        v-model="rewriteInstruction"
        type="text"
        class="tray-input tray-draft-rewrite-input"
        placeholder="Поправить: короче, мягче тон..."
        :disabled="busy"
        aria-label="Правка черновика"
      >
      <button
        type="submit"
        class="tray-chip-btn"
        :disabled="busy || !rewriteInstruction.trim()"
      >
        {{ pending === 'rewrite' ? 'Пересобираю…' : 'Пересобрать' }}
      </button>
    </form>

    <div v-if="error" class="tray-banner tray-banner--error">
      {{ error }}
    </div>

    <div class="tray-draft-actions">
      <button
        type="button"
        class="tray-btn tray-btn--sm"
        :disabled="!canConfirm"
        @click="onConfirm"
      >
        {{ pending === 'confirm' ? 'Отправляю…' : 'Отправить' }}
      </button>
      <button
        type="button"
        class="tray-btn tray-btn--sm tray-btn--ghost"
        :disabled="busy"
        @click="emit('cancel')"
      >
        Отмена
      </button>
    </div>
  </section>
</template>
