<script setup lang="ts">
import {computed, onMounted, onUnmounted, reactive} from 'vue';
import {formatDegradedReason} from './errors';
import {
  applyDocumentTheme,
  bindSystemThemeWatcher,
  formatSourceLabel,
  presenceFromFeedState,
  orbPresentation,
} from './presence';
import type {ActiveTask, SuggestionCard, ThemePreference, TrayPresence} from './types';
import {getTrayApi, releaseTrayListener} from './tauriTransport';
import {suggestionContent} from './suggestionPresentation';
import MeetingTime from './MeetingTime.vue';
import TrayIcon from './TrayIcon.vue';
import {useTraySurface} from './useTraySurface';
import PresenceOrb from './PresenceOrb.vue';

const widgetState = reactive({
  connected: false,
  presence: 'offline' as TrayPresence,
  theme: 'auto' as ThemePreference,
  cards: [] as SuggestionCard[],
  activeTasks: [] as ActiveTask[],
  quietUntil: null as string | null,
  degradedReason: null as string | null,
  error: null as string | null,
});

const unlisteners: Array<() => void> = [];
let unbindThemeWatcher: (() => void) | null = null;
let unmounted = false;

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
    active_tasks?: ActiveTask[];
    quiet_until?: string | null;
    degraded_reason?: string | null;
  };
  widgetState.cards = feed.cards ?? [];
  widgetState.activeTasks = feed.active_tasks ?? [];
  widgetState.quietUntil = feed.quiet_until ?? null;
  widgetState.degradedReason = feed.degraded_reason ?? null;
  widgetState.presence = presenceFromFeedState(feed.presence_state, widgetState.connected);
}

const topCard = computed(() => widgetState.cards[0] ?? null);
const content = computed(() => topCard.value ? suggestionContent(topCard.value) : null);
const meta = computed(() => content.value ? [content.value.context, content.value.reason].filter(Boolean).join(' · ') : '');

const {surfaceVisible, reducedMotion, voice, level} = useTraySurface();
const orb = computed(() => orbPresentation(widgetState, voice.value));

const bodyLine = computed(() => {
  if (widgetState.error) return widgetState.error;
  if (topCard.value && content.value) {
    return `[${formatSourceLabel(topCard.value.source_kind)}] ${content.value.title}`;
  }
  const reason = formatDegradedReason(widgetState.degradedReason);
  if (reason) {
    return reason;
  }
  return 'Нажми, чтобы открыть окно Серафимы';
});

async function openPopover(): Promise<void> {
  widgetState.error = null;
  try {
    await getTrayApi()?.core.invoke('ui_tray_show_popover');
  } catch {
    widgetState.error = 'Не удалось открыть окно Серафимы';
  }
}

async function hideWidget(): Promise<void> {
  widgetState.error = null;
  try {
    await getTrayApi()?.core.invoke('ui_tray_set_widget_visible', {visible: false});
  } catch {
    widgetState.error = 'Не удалось скрыть виджет';
  }
}

onMounted(async () => {
  unbindThemeWatcher = bindSystemThemeWatcher(() => widgetState.theme);
  const tauri = getTrayApi();
  if (!tauri) return;
  let feedVersion = 0;
  let prefsSeen = false;
  const subscribe = async (event: string, handler: (payload: unknown) => void) => {
    const unlisten = await tauri.event.listen(event, ({payload}) => {
      if (!unmounted) handler(payload);
    });
    if (unmounted) await releaseTrayListener(unlisten);
    else unlisteners.push(unlisten);
  };
  const registrations = await Promise.allSettled([
    subscribe('tray://feed', raw => {
      feedVersion++;
      widgetState.error = null;
      applyFeed(raw, true);
    }),
    subscribe('tray://connection', raw => {
      const payload = raw as {connected?: boolean};
      feedVersion++;
      widgetState.connected = Boolean(payload?.connected);
      if (!widgetState.connected) widgetState.presence = 'offline';
    }),
    subscribe('tray://prefs', raw => {
      const payload = raw as {theme?: ThemePreference};
      if (payload?.theme) {
        prefsSeen = true;
        widgetState.theme = payload.theme;
        applyDocumentTheme(widgetState.theme);
      }
    }),
  ]);
  if (unmounted) return;
  if (registrations.some(result => result.status === 'rejected')) widgetState.error = 'Не удалось подключить обновления виджета';
  try {
    const runtime = await tauri.core.invoke<{
      connected: boolean; presence: TrayPresence; prefs: {theme: ThemePreference};
    }>('ui_tray_state');
    if (unmounted) return;
    if (!feedVersion) {
      widgetState.connected = runtime.connected;
      widgetState.presence = runtime.presence;
    }
    if (!prefsSeen) {
      widgetState.theme = runtime.prefs.theme;
      applyDocumentTheme(widgetState.theme);
    }
    const version = feedVersion;
    const feed = await tauri.core.invoke('ui_tray_feed');
    if (!unmounted && version === feedVersion) applyFeed(feed, true);
  } catch {
    if (!unmounted && !feedVersion) widgetState.error = 'Не удалось загрузить состояние виджета';
  }
});

onUnmounted(() => {
  unmounted = true;
  unbindThemeWatcher?.();
  unbindThemeWatcher = null;
  for (const unlisten of unlisteners.splice(0)) void releaseTrayListener(unlisten);
});
</script>

<template>
  <aside class="tray-widget-root" aria-label="Мини-виджет Серафимы">
    <div class="tray-widget-head" data-tauri-drag-region>
      <div class="tray-identity" data-tauri-drag-region>
        <PresenceOrb :state="orb.state" :level="level" :visible="surfaceVisible" :reduced-motion="reducedMotion" :size="20" />
        <span class="tray-widget-title" data-tauri-drag-region>Серафима</span>
        <span class="tray-status-text" role="status" data-tauri-drag-region>{{ orb.label }}</span>
      </div>
      <button
        type="button"
        class="tray-dismiss-btn"
        title="Скрыть виджет"
        aria-label="Скрыть виджет"
        @click="hideWidget"
      >
        <TrayIcon name="close" />
      </button>
    </div>
    <button type="button" class="tray-widget-body" @click="openPopover">
      <span class="tray-widget-line" :title="bodyLine">{{ bodyLine }}</span>
      <template v-if="content && !widgetState.error">
        <MeetingTime v-if="content.startsAt !== null" class="tray-card-meta" :start="content.startsAt" :visible="surfaceVisible" />
        <span v-else-if="meta" class="tray-card-meta" :title="meta">{{ meta }}</span>
      </template>
    </button>
  </aside>
</template>
