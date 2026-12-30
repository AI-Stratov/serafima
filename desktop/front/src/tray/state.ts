import type {
  ActiveActionDraft,
  ActiveTask,
  ContextRule,
  DiagnosticEntry,
  HotkeyState,
  SettingsTab,
  SourcesStatus,
  SuggestionCard,
  ThemeCatalogResponse,
  TrayPrefs,
  TrayPresence,
} from './types';

export type LoadState = {kind: 'idle' | 'loading' | 'ready'} | {kind: 'error'; message: string};

export interface TrayStoreState {
  serverId: string;
  appVersion: string;
  presence: TrayPresence;
  connected: boolean;
  prefs: TrayPrefs;
  themeCatalog: ThemeCatalogResponse | null;
  hotkey: HotkeyState;
  autostartEnabled: boolean;
  activeTasks: ActiveTask[];
  cards: SuggestionCard[];
  totalOpen: number;
  quietUntil: string | null;
  quietSummary: string | null;
  degradedReason: string | null;
  micRecording: boolean;
  micBusy: boolean;
  micDevices: string[];
  sources: SourcesStatus | null;
  connectionCatalogRefresh: number;
  eventsError: string | null;
  feedLoad: LoadState;
  sourcesLoad: LoadState;
  textPollError: string | null;
  blockedPrompt: {message: string; action: 'retry' | 'discard' | null} | null;
  settingsTab: SettingsTab;
  draft: string;
  activeTurnId: string | null;
  activePrompt: string | null;
  reply: {turnId: string; prompt: string; text: string; state: string} | null;
  actionDraft: ActiveActionDraft | null;
  rules: ContextRule[];
  rulesLoaded: boolean;
  diagnostics: DiagnosticEntry[];
  notice: string | null;
  error: string | null;
  defaultConversationId: string;
}

export const DEFAULT_HOTKEY = 'Alt+Space';

export function initialTrayState(): TrayStoreState {
  return {
    serverId: '',
    appVersion: '',
    presence: 'offline',
    connected: false,
    prefs: {
      hotkey: DEFAULT_HOTKEY,
      sound_enabled: false,
      autostart: false,
      theme: 'auto',
      theme_surface: 'auto',
      theme_material: 'glass',
      theme_palette: 'default',
      quiet_until: null,
      widget_enabled: false,
      widget_size: 'card',
      mic_device: null,
    },
    themeCatalog: null,
    hotkey: {
      requested: DEFAULT_HOTKEY,
      active: null,
      conflict: null,
    },
    autostartEnabled: false,
    activeTasks: [],
    cards: [],
    totalOpen: 0,
    quietUntil: null,
    quietSummary: null,
    degradedReason: null,
    micRecording: false,
    micBusy: false,
    micDevices: [],
    sources: null,
    connectionCatalogRefresh: 0,
    eventsError: null,
    feedLoad: {kind: 'idle'},
    sourcesLoad: {kind: 'idle'},
    textPollError: null,
    blockedPrompt: null,
    settingsTab: 'general',
    draft: '',
    activeTurnId: null,
    activePrompt: null,
    reply: null,
    actionDraft: null,
    rules: [],
    rulesLoaded: false,
    diagnostics: [],
    notice: null,
    error: null,
    defaultConversationId: 'default',
  };
}

export function anySourceConfigured(sources: SourcesStatus | null): boolean {
  if (!sources) {
    return false;
  }
  return Boolean(
    sources.gitlab?.configured ||
    sources.jira?.configured ||
    sources.confluence?.configured ||
    sources.sentry?.configured ||
    sources.mail_calendar?.configured ||
    (sources.telegram && 'configured' in sources.telegram && sources.telegram.configured),
  );
}

const JIRA_KEY_RE = /\b([A-Z][A-Z0-9]{1,15}-\d+)\b/;
const GITLAB_MR_URL_RE = /^https?:\/\/.+\/-\/merge_requests\/[1-9]\d*(?:\/|\?|#|$)/;

export function cardActionTarget(
  card: SuggestionCard,
): {kind: 'jira' | 'gitlab'; target: string; label: string} | null {
  if (card.source_kind === 'jira') {
    const urls = [
      ...(card.evidence_links ?? []).map(link => link.url),
      ...(card.actions ?? []).map(action => action.url ?? ''),
    ];
    for (const url of urls) {
      const browseMatch = url.match(/\/browse\/([A-Z][A-Z0-9]{1,15}-\d+)/);
      if (browseMatch?.[1]) {
        return {kind: 'jira', target: browseMatch[1], label: `Jira ${browseMatch[1]}`};
      }
    }
    const titleMatch = card.title.match(JIRA_KEY_RE);
    if (titleMatch?.[1]) {
      return {kind: 'jira', target: titleMatch[1], label: `Jira ${titleMatch[1]}`};
    }
    return null;
  }
  if (card.source_kind === 'gitlab') {
    const urls = [
      ...(card.evidence_links ?? []).map(link => link.url),
      ...(card.actions ?? []).map(action => action.url ?? ''),
    ];
    for (const rawUrl of urls) {
      if (GITLAB_MR_URL_RE.test(rawUrl)) {
        const mrUrl = rawUrl.split(/[?#]/, 1)[0] ?? rawUrl;
        return {kind: 'gitlab', target: mrUrl, label: card.title};
      }
    }
  }
  return null;
}
