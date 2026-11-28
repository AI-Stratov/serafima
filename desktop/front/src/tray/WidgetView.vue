<script setup lang="ts">
import {computed, onMounted, onUnmounted, reactive} from 'vue';
import {formatDegradedReason} from './errors';
import {
  applyDocumentTheme,
  bindSystemThemeWatcher,
  formatSourceLabel,
  presenceFromFeedState,
  widgetStatusLabel,
} from './presence';
import type {SuggestionCard, ThemePreference, TrayPresence} from './types';

interface TauriCore {
  core: {invoke: <T>(cmd: string, args?: Record<string, unknown>) => Promise<T>};
  event: {listen: (name: string, cb: (ev: {payload: unknown}) => void) => Promise<() => void>};
}

const widgetState = reactive({
  connected: false,
  presence: 'offline' as TrayPresence,
  theme: 'auto' as ThemePreference,
  cards: [] as SuggestionCard[],
  quietUntil: null as string | null,
  degradedReason: null as string | null,
});

let unlisteners: Array<() => void> = [];
let unbindThemeWatcher: (() => void) | null = null;
let unmounted = false;

function api(): TauriCore | null {
  return (window as unknown as {__TAURI__?: TauriCore}).__TAURI__ ?? null;
}

function applyFeed(raw: unknown, markConnected = false): void {
  if (!raw || typeof raw !== 'object') {
    return;
  }
  if (markConnected) {
    widgetState.connected = true;
  }
  const feed = raw as {
    presence_state?: string;
    cards?: SuggestionCard[];
    quiet_until?: string | null;
    degraded_reason?: string | null;
  };
  widgetState.cards = feed.cards ?? [];
  widgetState.quietUntil = feed.quiet_until ?? null;
  widgetState.degradedReason = feed.degraded_reason ?? null;
  widgetState.presence = presenceFromFeedState(feed.presence_state, widgetState.connected);
}

const topCard = computed(() => widgetState.cards[0] ?? null);

const statusLine = computed(() =>
  widgetStatusLabel({
    connected: widgetState.connected,
    presence: widgetState.presence,
    quietUntil: widgetState.quietUntil,
    cardCount: widgetState.cards.length,
  }),
);

const bodyLine = computed(() => {
  if (topCard.value) {
    return `[${formatSourceLabel(topCard.value.source_kind)}] ${topCard.value.title}`;
  }
  const reason = formatDegradedReason(widgetState.degradedReason);
  if (reason) {
    return reason;
  }
  return 'Нажми, чтобы открыть окно Серафимы';
});

async function openPopover(): Promise<void> {
  await api()?.core.invoke('ui_tray_show_popover');
}

async function hideWidget(): Promise<void> {
  await api()?.core.invoke('ui_tray_set_widget_visible', {visible: false});
}

onMounted(async () => {
  unbindThemeWatcher = bindSystemThemeWatcher(() => widgetState.theme);
  const tauri = api();
  if (!tauri) {
    return;
  }
  const registered = await Promise.all([
    tauri.event.listen('tray://feed', ev => applyFeed(ev.payload, true)),
    tauri.event.listen('tray://connection', ev => {
      const payload = ev.payload as {connected?: boolean};
      widgetState.connected = Boolean(payload?.connected);
      if (!widgetState.connected) {
        widgetState.presence = 'offline';
      }
    }),
    tauri.event.listen('tray://prefs', ev => {
      const payload = ev.payload as {theme?: ThemePreference};
      if (payload?.theme) {
        widgetState.theme = payload.theme;
        applyDocumentTheme(widgetState.theme);
      }
    }),
  ]);
  if (unmounted) {
    for (const unlisten of registered) {
      unlisten();
    }
    return;
  }
  unlisteners = registered;
  const runtime = await tauri.core.invoke<{
    connected: boolean;
    presence: TrayPresence;
    prefs: {theme: ThemePreference};
  }>('ui_tray_state');
  if (unmounted) {
    return;
  }
  widgetState.connected = runtime.connected;
  widgetState.presence = runtime.presence;
  widgetState.theme = runtime.prefs.theme;
  applyDocumentTheme(widgetState.theme);
  const feed = await tauri.core.invoke('ui_tray_feed').catch(() => null);
  if (feed && !unmounted) {
    applyFeed(feed, true);
  }
});

onUnmounted(() => {
  unmounted = true;
  unbindThemeWatcher?.();
  unbindThemeWatcher = null;
  for (const unlisten of unlisteners) {
    unlisten();
  }
  unlisteners = [];
});
</script>

<template>
  <aside class="tray-widget-root" aria-label="Мини-виджет Серафимы">
    <div class="tray-widget-head" data-tauri-drag-region>
      <div class="tray-identity" data-tauri-drag-region>
        <span :class="['tray-dot', `tray-dot--${widgetState.presence}`]" aria-hidden="true" />
        <span class="tray-widget-title" data-tauri-drag-region>Серафима</span>
        <span class="tray-card-meta" data-tauri-drag-region>{{ statusLine }}</span>
      </div>
      <button
        type="button"
        class="tray-dismiss-btn"
        title="Скрыть виджет"
        aria-label="Скрыть виджет"
        @click="hideWidget"
      >
        x
      </button>
    </div>
    <button type="button" class="tray-widget-body" @click="openPopover">
      <span class="tray-widget-line">{{ bodyLine }}</span>
      <span v-if="topCard" class="tray-card-meta">{{ topCard.why_now }}</span>
    </button>
  </aside>
</template>
