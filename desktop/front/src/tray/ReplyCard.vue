<script setup lang="ts">
import {computed, ref} from 'vue';
import DOMPurify from 'dompurify';
import {Marked} from 'marked';
import TrayIcon from './TrayIcon.vue';

const props = defineProps<{
  prompt: string;
  text: string;
}>();

const emit = defineEmits<{
  dismiss: [];
  openUrl: [url: string];
}>();

const expanded = ref(false);

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

function sanitizeLinkHref(rawHref: string | null | undefined): string | null {
  const trimmed = (rawHref ?? '').trim();
  if (!trimmed || !/^https?:\/\//i.test(trimmed)) {
    return null;
  }
  return trimmed
    .replace(/&/g, '&amp;')
    .replace(/"/g, '&quot;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

const safeMarked = new Marked({
  renderer: {
    html({text}) {
      return escapeHtml(text);
    },
    link({href, tokens}) {
      const label = this.parser.parseInline(tokens);
      const safeHref = sanitizeLinkHref(href);
      if (!safeHref) {
        return label;
      }
      return `<a href="${safeHref}">${label}</a>`;
    },
  },
});

function stripAllTagsAndEscape(html: string): string {
  return html
    .replace(/<[^>]*>/g, '')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

const renderedHtml = computed(() => {
  const raw = safeMarked.parse(props.text, {async: false});
  const html = typeof raw === 'string' ? raw : '';
  if (typeof DOMPurify?.sanitize === 'function' && DOMPurify.isSupported) {
    return DOMPurify.sanitize(html, {ALLOWED_URI_REGEXP: /^https?:\/\//i});
  }
  return stripAllTagsAndEscape(html);
});

const isLong = computed(() => props.text.split('\n').length > 14 || props.text.length > 900);

function onBodyClick(event: MouseEvent): void {
  const target = event.target as HTMLElement | null;
  const anchor = target?.closest?.('a');
  const href = anchor?.getAttribute?.('href');
  if (href && /^https?:\/\//i.test(href)) {
    event.preventDefault();
    emit('openUrl', href);
  }
}
</script>

<template>
  <section class="tray-sheet tray-reply-card" aria-label="Ответ Серафимы">
    <div class="tray-sheet-head">
      <h2 class="tray-sheet-heading">
        <TrayIcon name="ask" :size="14" />
        {{ prompt || 'Ответ' }}
      </h2>
      <button type="button" class="tray-dock-btn" aria-label="Скрыть ответ" title="Скрыть ответ · Esc" @click="emit('dismiss')">
        <TrayIcon name="close" :size="13" />
      </button>
    </div>
    <div
      :class="['tray-reply-body', {'tray-reply-body--clamped': isLong && !expanded}]"
      @click="onBodyClick"
      v-html="renderedHtml"
    />
    <div v-if="isLong" class="tray-sheet-actions">
      <button type="button" class="tray-chip-btn" @click="expanded = !expanded">
        {{ expanded ? 'Свернуть' : 'Показать полностью' }}
      </button>
    </div>
  </section>
</template>
