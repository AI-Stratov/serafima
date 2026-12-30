<script setup lang="ts">
import {computed, onMounted, onUnmounted, reactive, ref, watch} from 'vue';
import {formatDegradedReason} from './errors';
import {
  applyDocumentTheme,
  bindSystemThemeWatcher,
  formatSourceLabel,
  presenceFromFeedState,
  orbPresentation,
} from './presence';
import type {
  ActiveTask,
  SuggestionCard,
  ThemeCatalogResponse,
  TrayPrefs,
  TrayPresence,
} from './types';
import {getTrayApi, releaseTrayListener} from './tauriTransport';
import {formatCardCount, formatGroupCount, formatRelativeAge, groupSuggestionsForPopover, sourceIconName, splitCardRefAndTitle, suggestionContent} from './suggestionPresentation';
import MeetingTime from './MeetingTime.vue';
import TrayIcon, {type TrayIconName} from './TrayIcon.vue';
import {useTraySurface} from './useTraySurface';
import './widget.css';
import formats from './widgetFormats.json';

const widgetState = reactive({
  connected: false,
  presence: 'offline' as TrayPresence,
  prefs: {
    theme: 'auto',
    theme_surface: 'auto',
    theme_material: 'glass',
    theme_palette: 'default',
    widget_size: 'card',
  } as Pick<TrayPrefs, 'theme' | 'theme_surface' | 'theme_material' | 'theme_palette' | 'widget_size'>,
  themeCatalog: null as ThemeCatalogResponse | null,
  cards: [] as SuggestionCard[],
  totalOpen: 0,
  activeTasks: [] as ActiveTask[],
  quietUntil: null as string | null,
  degradedReason: null as string | null,
  error: null as string | null,
});

const unlisteners: Array<() => void> = [];
let unbindThemeWatcher: (() => void) | null = null;
let unmounted = false;

watch(
  [() => widgetState.prefs, () => widgetState.themeCatalog],
  ([prefs, catalog]) => applyDocumentTheme(prefs, catalog),
  {immediate: true},
);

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
    total_open?: number;
    active_tasks?: ActiveTask[];
    quiet_until?: string | null;
    degraded_reason?: string | null;
  };
  widgetState.cards = feed.cards ?? [];
  widgetState.totalOpen = feed.total_open ?? widgetState.cards.length;
  widgetState.activeTasks = feed.active_tasks ?? [];
  widgetState.quietUntil = feed.quiet_until ?? null;
  widgetState.degradedReason = feed.degraded_reason ?? null;
  const state = feed.presence_state ?? (widgetState.totalOpen > 0 ? 'attention' : 'idle');
  widgetState.presence = presenceFromFeedState(state, widgetState.connected);
}

const {surfaceVisible, voice} = useTraySurface();
const presence = computed(() => orbPresentation(widgetState, voice.value));
const format = computed(() => {
  const selected = widgetState.prefs.widget_size;
  return selected && Object.hasOwn(formats, selected) ? selected : 'card';
});
const geometry = computed(() => formats[format.value]);
const clock = new Intl.DateTimeFormat('ru-RU', {hour: '2-digit', minute: '2-digit'});
const now = ref(Date.now());
const minuteMs = 60_000;
watch(surfaceVisible, (visible, _, onCleanup) => {
  if (!visible) return;
  now.value = Date.now();
  const timer = window.setInterval(() => { now.value = Date.now(); }, minuteMs);
  onCleanup(() => window.clearInterval(timer));
}, {immediate: true});

const rows = computed(() => groupSuggestionsForPopover(widgetState.connected ? widgetState.cards : []).flatMap(group => {
  const card = group.kind === 'single' ? group.card : group.cards[0];
  if (!card) return [];
  const content = suggestionContent(card);
  const {rest: title} = splitCardRefAndTitle(content.title);
  const when = content.startsAt === null ? formatRelativeAge(card.created_at, now.value) : clock.format(content.startsAt);
  const reason = content.startsAt === null ? content.reason : '';
  const context = card.source_kind === 'telegram' ? content.context : '';
  return [{
    key: group.key,
    card,
    source: formatSourceLabel(card.source_kind),
    icon: sourceIconName(card.source_kind),
    title,
    summary: content.summary || content.participantLabel,
    reason: [context, reason].filter(Boolean).join(' · '),
    startsAt: content.startsAt,
    when,
    groupTitle: group.kind === 'cluster' && reason ? reason.charAt(0).toLocaleUpperCase('ru') + reason.slice(1) : title,
    groupAge: group.kind === 'cluster' ? formatGroupCount(card.source_kind, group.total) : when,
  }];
}));
const top = computed(() => {
  if (widgetState.error || presence.value.state !== 'attention') return null;
  return rows.value[0] ?? null;
});
const overview = computed(() => format.value === 'overview' && rows.value.length > 0 && !widgetState.error);

const notice = computed((): {title: string; detail: string; icon: TrayIconName} => {
  if (widgetState.error) return {title: widgetState.error, detail: 'Открыть панель', icon: 'ask'};
  if (presence.value.state === 'listening') return {title: 'Слушаю…', detail: 'Отпустите для проверки текста.', icon: 'mic'};
  if (!widgetState.connected) return {title: 'Нет связи', detail: 'Карточки появятся после подключения.', icon: 'offline'};
  if (presence.value.state === 'degraded') return {
    title: 'Задержка источника', detail: formatDegradedReason(widgetState.degradedReason) || 'Откройте подключения для проверки.', icon: 'snooze',
  };
  if (presence.value.state === 'working') return {
    title: voice.value === 'transcribing' ? 'Распознаю речь' : 'Готовлю ответ',
    detail: widgetState.activeTasks[0]?.label || 'Сверяю детали поручения.', icon: 'ask',
  };
  if (presence.value.state === 'attention') return {
    title: formatCardCount(widgetState.totalOpen), detail: 'Открыть панель', icon: 'ask',
  };
  return {title: 'Всё спокойно', detail: widgetState.totalOpen ? 'Карточки доступны в панели.' : 'Новых карточек пока нет.', icon: 'quiet'};
});

let drag: {x: number; y: number; pointer: number} | null = null;
let dragged = false;
const hideControl = ref<HTMLButtonElement | null>(null);
function pointerDown(event: PointerEvent): void {
  if (event.button !== 0) return;
  dragged = false;
  if ((event.target as Element).closest('.floating-close')) return;
  drag = {x: event.clientX, y: event.clientY, pointer: event.pointerId};
  const target = (event.target as Element).closest('button') ?? event.currentTarget as HTMLElement;
  target.setPointerCapture?.(event.pointerId);
}
function pointerMove(event: PointerEvent): void {
  if (!drag || event.pointerId !== drag.pointer || Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 5) return;
  drag = null;
  dragged = true;
  void getTrayApi()?.core.invoke('plugin:window|start_dragging').catch(() => {
    widgetState.error = 'Не удалось переместить виджет';
  });
}
function guardDragClick(event: MouseEvent): void {
  if (!dragged || !event.detail) return;
  event.preventDefault();
  event.stopPropagation();
}

async function openPopover(id?: string): Promise<void> {
  widgetState.error = null;
  try {
    await getTrayApi()?.core.invoke('ui_tray_show_popover', id ? {suggestionId: id} : undefined);
  } catch {
    widgetState.error = 'Не удалось открыть панель';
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
  unbindThemeWatcher = bindSystemThemeWatcher(
    () => widgetState.prefs,
    () => widgetState.themeCatalog,
  );
  const tauri = getTrayApi();
  if (!tauri) return;
  let feedVersion = 0;
  let prefsSeen = false;
  let catalogSeen = false;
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
      if (!widgetState.connected) {
        widgetState.presence = 'offline';
        widgetState.cards = [];
        widgetState.totalOpen = 0;
        widgetState.activeTasks = [];
      }
    }),
    subscribe('tray://prefs', raw => {
      const payload = raw as Partial<TrayPrefs>;
      if (payload?.theme || payload?.theme_surface || payload?.theme_material || payload?.theme_palette || payload?.widget_size) {
        prefsSeen = true;
        widgetState.prefs = {...widgetState.prefs, ...payload};
      }
    }),
    subscribe('tray://themes', raw => {
      if (raw && typeof raw === 'object') {
        catalogSeen = true;
        widgetState.themeCatalog = raw as ThemeCatalogResponse;
      }
    }),
  ]);
  if (unmounted) return;
  if (registrations.some(result => result.status === 'rejected')) {
    widgetState.error = 'Не удалось подключить обновления виджета';
  }
  try {
    const [runtime, catalog] = await Promise.all([
      tauri.core.invoke<{
        connected: boolean;
        presence: TrayPresence;
        prefs: TrayPrefs;
      }>('ui_tray_state'),
      tauri.core.invoke<ThemeCatalogResponse>('ui_tray_themes_list').catch(() => null),
    ]);
    if (unmounted) return;
    if (catalog && !catalogSeen) {
      widgetState.themeCatalog = catalog;
    }
    if (!feedVersion) {
      widgetState.connected = runtime.connected;
      widgetState.presence = runtime.presence;
    }
    if (!prefsSeen) {
      widgetState.prefs = runtime.prefs;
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
  <aside
    class="tray-widget-root" :data-size="format" aria-label="Мини-виджет Серафимы"
    :style="{'--floating-glass-radius': geometry.glassRadius + 'px', '--floating-matte-radius': geometry.matteRadius + 'px'}"
    @pointerdown="pointerDown" @pointermove="pointerMove" @pointerup="drag = null" @pointercancel="drag = null"
    @click.capture="guardDragClick" @contextmenu.prevent="hideControl?.focus()"
  >
    <span class="sr-only" role="status">{{ presence.label }}</span>
    <div v-if="overview" class="floating-agenda">
      <header class="floating-agenda-head">
        <strong>Сейчас</strong>
        <span class="floating-age">{{ presence.state === 'attention' ? formatCardCount(rows.length) : notice.title }}</span>
      </header>
      <button
        v-for="row in rows" :key="row.key" type="button" class="floating-row"
        :data-source="row.card.source_kind" :title="row.groupTitle" @click="openPopover(row.card.suggestion_id)"
      >
        <TrayIcon class="tray-source-glyph" :name="row.icon" :size="15" />
        <span class="floating-row-copy"><small>{{ row.source }}</small><strong>{{ row.groupTitle }}</strong></span>
        <span class="floating-age">{{ row.groupAge }}</span>
      </button>
    </div>
    <button
      v-else type="button" class="tray-widget-body" :data-source="top?.card.source_kind"
      :title="top?.title ?? notice.title" @click="openPopover(top?.card.suggestion_id)"
    >
      <span class="sr-only">Открыть панель. </span>
      <span v-if="format === 'strip'" class="floating-strip">
        <TrayIcon class="tray-source-glyph" :name="top?.icon ?? notice.icon" :size="15" />
        <span v-if="top" class="sr-only">{{ top.source }}</span>
        <strong>{{ top?.title ?? notice.title }}</strong>
        <span class="floating-age">{{ top?.when }}</span>
      </span>
      <span v-else class="floating-copy">
        <span class="floating-meta">
          <TrayIcon class="tray-source-glyph" :name="top?.icon ?? notice.icon" :size="15" />
          <span v-if="top" class="floating-source">{{ top.source }}</span>
          <template v-if="top && format !== 'square' && (top.reason || top.startsAt !== null)">
            <span class="floating-dot" aria-hidden="true" />
            <MeetingTime
              v-if="top.startsAt !== null" class="floating-qualifier" :start="top.startsAt"
              :visible="surfaceVisible" :show-clock="false"
            />
            <span v-else class="floating-qualifier">{{ top.reason }}</span>
          </template>
          <span class="floating-end">
            <span class="floating-age">{{ top?.when }}</span>
            <TrayIcon class="floating-open" name="open" :size="12" />
          </span>
        </span>
        <strong class="floating-title">{{ top?.title ?? notice.title }}</strong>
        <span v-if="top ? top.summary : notice.detail" class="floating-summary">{{ top?.summary ?? notice.detail }}</span>
      </span>
    </button>
    <button
      ref="hideControl" type="button" class="floating-close" aria-label="Скрыть виджет"
      @click="hideWidget" @keydown.esc.stop.prevent="hideControl?.blur()"
    >
      <TrayIcon name="close" :size="12" /><span>Скрыть виджет</span>
    </button>
  </aside>
</template>
