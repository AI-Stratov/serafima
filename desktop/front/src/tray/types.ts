import type {ConnectionTransport} from './connections/types';
import type {SettingsTab} from './settingsSections';
import type widgetFormats from './widgetFormats.json';
import type {
  MailCalendarSourceStatus,
  SentrySourceStatus,
  TelegramFullSourceStatus,
  WorkSourcesTransportSlice,
} from './workSourcesTypes';

export * from './workSourcesTypes';

export type TrayPresence = 'idle' | 'thinking' | 'attention' | 'degraded' | 'offline';
export type WidgetSize = keyof typeof widgetFormats;
export type ThemePreference = 'auto' | 'light' | 'dark';
export type PanelMaterial = 'glass' | 'matte';
export type TrayFeedbackVerdict = 'useful' | 'noise' | 'wrong';
export type {SettingsTab} from './settingsSections';

export type ActionGateOperation = 'preview' | 'rewrite' | 'confirm' | 'cancel';
export type ActionGateStatus = 'preview' | 'escalated' | 'executed' | 'cancelled';
export type ActionGatePolicyMode = 'confirm' | 'auto' | 'direct';
export type ActionGateActionKind = 'mr_comment' | 'mr_react' | 'issue_comment';
export type GitLabReactEmoji = 'thumbsup' | 'eyes' | 'white_check_mark';

export interface ActionGateDraft {
  preview_token: string | null;
  content_hash: string;
  revision: number;
  source_kind: 'gitlab' | 'jira';
  action_kind: ActionGateActionKind;
  project_key: string;
  target: string;
  target_label: string;
  action_label: string;
  preview_text: string;
  payload: {
    body?: string;
    emoji?: GitLabReactEmoji;
  };
  created_at: string;
  expires_at: string | null;
  ttl_seconds: number;
}

export interface ActionGateCritic {
  rounds: number;
  max_rounds: number;
  verdict: 'approved' | 'escalate';
  issues: string[];
  applied_rule_ids: string[];
}

export interface ActionGateResponse {
  status: ActionGateStatus;
  policy_mode: ActionGatePolicyMode;
  executed: boolean;
  draft: ActionGateDraft | null;
  critic: ActionGateCritic | null;
  escalation_reason: string | null;
  receipt: Record<string, unknown> | null;
}

export interface ActionGateRequest {
  source_kind: 'gitlab' | 'jira';
  action_kind: ActionGateActionKind;
  operation: ActionGateOperation;
  target: string;
  body?: string;
  emoji?: GitLabReactEmoji;
  preview_token?: string;
  content_hash?: string;
  rewrite_instruction?: string;
  project_key?: string;
}

export interface ActiveActionDraft {
  cardId: string;
  response: ActionGateResponse;
  pending: 'rewrite' | 'confirm' | null;
  error: string | null;
}

export interface DiagnosticEntry {
  ts_ms: number;
  source: string;
  code: string;
  detail: string;
}

export interface SuggestionAction {
  kind: 'open_url' | 'prefill_prompt' | 'run_source_action';
  label: string;
  url?: string;
  prompt?: string;
}

export interface SuggestionLink {
  label: string;
  url: string;
}

export interface ActiveTask {
  task_id: string;
  source_kind: string;
  label: string;
}

export interface TrayPrefs {
  hotkey: string;
  sound_enabled: boolean;
  autostart: boolean;
  theme: ThemePreference;
  theme_material?: PanelMaterial;
  theme_surface?: ThemeSurface;
  theme_palette?: ThemePaletteId | string;
  quiet_until: string | null;
  widget_enabled?: boolean;
  widget_size?: WidgetSize;
  mic_device?: string | null;
}

export type ThemeSurface = 'auto' | 'macos' | 'windows' | 'linux' | 'omarchy';
export type ThemePaletteId = 'default' | 'omarchy-live' | `custom:${string}`;

export interface ThemeModeTokens {
  glass?: string | null;
  widget_glass?: string | null;
  solid?: string | null;
  ink?: string | null;
  sub?: string | null;
  meta?: string | null;
  hair?: string | null;
  soft_line?: string | null;
  wash?: string | null;
  hover?: string | null;
  selected?: string | null;
  paper?: string | null;
  base?: string | null;
  dock?: string | null;
  key?: string | null;
  rim?: string | null;
  card_edge?: string | null;
  cta?: string | null;
  on_cta?: string | null;
  link?: string | null;
  amber?: string | null;
  focus?: string | null;
  gitlab?: string | null;
  jira?: string | null;
  calendar?: string | null;
  sentry?: string | null;
  telegram?: string | null;
  confluence?: string | null;
  mail?: string | null;
  danger?: string | null;
  orb_light?: string | null;
  orb_mid?: string | null;
  orb_deep?: string | null;
  orb_line?: string | null;
  shadow?: string | null;
}

export interface CustomThemePack {
  id: string;
  name: string;
  description?: string | null;
  font_sans?: string | null;
  font_mono?: string | null;
  light: ThemeModeTokens;
  dark: ThemeModeTokens;
  readonly: boolean;
  preview_swatches: string[];
}

export interface OmarchyThemeSnapshot {
  theme_name?: string | null;
  detected: boolean;
  appearance: 'light' | 'dark';
  tokens: ThemeModeTokens;
  preview_swatches: string[];
}

export interface ThemeCatalogResponse {
  host_os: 'macos' | 'windows' | 'linux';
  themes_dir: string;
  custom_themes: CustomThemePack[];
  omarchy: OmarchyThemeSnapshot;
}

export interface HotkeyState {
  requested: string;
  active: string | null;
  conflict: string | null;
}

export interface TrayRuntimeState {
  server_id: string;
  app_version?: string;
  presence: TrayPresence;
  connected: boolean;
  prefs: TrayPrefs;
  hotkey: HotkeyState;
  autostart_enabled: boolean;
}

export interface SuggestionCard {
  dedupe_key?: string;
  meeting?: {starts_at: string; attendees: string[]};
  suggestion_id: string;
  title: string;
  summary: string;
  why_now: string;
  urgency: 'normal' | 'urgent';
  source_kind: string;
  project_key?: string | null;
  evidence_links?: SuggestionLink[];
  actions?: SuggestionAction[];
  created_at?: string;
}

export interface TrayFeedResponse {
  presence_state: string;
  quiet_until: string | null;
  quiet_summary?: string | null;
  degraded_reason?: string | null;
  total_open: number;
  active_tasks?: ActiveTask[];
  cards: SuggestionCard[];
}

export interface GitLabWatchInput {
  enabled: boolean;
  url: string | null;
  scope?: {urls: string[]; discover_account: boolean; auto_publish: boolean};
}

export interface GitLabWatchState {
  projects?: Array<{instance_url: string; path_with_namespace: string}> | null;
  auto_publish?: boolean;
  discover_account?: boolean;
  awaiting_confirmation?: Array<{inbox_id: string; title: string; mr_url: string; revision_sha256: string}> | null;
  available: boolean;
  enabled?: boolean;
  url?: string | null;
  resource_revision?: string;
  account?: unknown;
  reason_code?: string | null;
}

export interface GitLabSourceStatus {
  available: boolean;
  configured: boolean;
  instance_url: string | null;
  resource_revision: string;
  watch: GitLabWatchState;
  error: string | null;
}

export interface JiraSourceStatus {
  available: boolean;
  managed: boolean;
  configured: boolean;
  token_configured: boolean;
  base_url: string | null;
  ca_file: string | null;
  poll_jql: string;
  poll_interval_seconds: number;
  token_revision: string;
  settings_revision: string;
  error: string | null;
}

export interface ConfluenceSourceStatus {
  available: boolean;
  managed: boolean;
  configured: boolean;
  token_configured: boolean;
  base_url: string | null;
  ca_file: string | null;
  default_space: string | null;
  token_revision: string;
  settings_revision: string;
  error: string | null;
}

export interface VoiceSourceStatus {
  available: boolean;
  managed: boolean;
  stt_configured: boolean;
  tts_configured: boolean;
  stt_token_configured: boolean;
  stt_url: string | null;
  stt_model: string;
  stt_language: string;
  tts_url: string | null;
  tts_model: string;
  tts_voice: string;
  ws_enabled: boolean;
  listening: boolean;
  port: number;
  ws_path: string;
  persona_name: string;
  connected_clients: number;
  token_revision: string;
  settings_revision: string;
  error: string | null;
}

export type TelegramChatMode = 'urgent' | 'digest';

export interface TelegramChat {
  chat_id: string;
  mode: TelegramChatMode;
  title?: string;
}

export interface TelegramSaveInput {
  settings_revision: string;
  allowed_chats: TelegramChat[];
}

export interface TelegramSourceStatus extends TelegramSaveInput {
  managed: boolean;
  configured: boolean;
}

export interface SourcesStatus {
  telegram?: TelegramFullSourceStatus | {error: {code: string; message: string}};
  gitlab?: GitLabSourceStatus;
  jira?: JiraSourceStatus;
  confluence?: ConfluenceSourceStatus;
  voice?: VoiceSourceStatus;
  sentry?: SentrySourceStatus;
  mail_calendar?: MailCalendarSourceStatus;
}

export interface ContextRule {
  rule_id: string;
  scope_kind: 'global' | 'project' | 'task';
  project_key?: string | null;
  task_kind?: string | null;
  text: string;
  source?: string;
  enabled: boolean;
}

export interface RuleUpsertInput {
  scope_kind: 'global' | 'project';
  project_key?: string | null;
  text: string;
  enabled?: boolean;
}

export interface OutboxCommand {
  local_id: string;
  state: 'pending' | 'confirmed' | 'blocked';
  receipt?: {turn_id?: string} | null;
  error?: string | null;
}

export interface TextReply {
  reply_id: string;
  text: string;
  handoff?: boolean;
}

export interface TextTurnRecord {
  turn_id: string;
  state: 'accepted' | 'running' | 'answered' | 'failed' | 'cancelled' | string;
  prompt?: string;
  trigger?: {kind?: string; input_id?: string; text?: string} | null;
  reply?: TextReply | null;
  error?: {code?: string; message?: string} | null;
}

export interface TrayTransport extends WorkSourcesTransportSlice {
  connections?: ConnectionTransport;
  getState(): Promise<TrayRuntimeState>;
  getFeed(): Promise<TrayFeedResponse>;
  getSources(): Promise<SourcesStatus>;
  saveTelegram?(input: TelegramSaveInput): Promise<TelegramSourceStatus>;
  saveGitLab(input: {
    base_url: string;
    token: string;
    expected_revision: string;
  }): Promise<GitLabSourceStatus>;
  removeGitLab(expected_revision: string): Promise<GitLabSourceStatus>;
  checkGitLab(): Promise<Record<string, unknown>>;
  configureGitLabWatch(input: GitLabWatchInput & {expected_revision: string}): Promise<GitLabSourceStatus>;
  confirmGitLabReview(inboxId: string, expectedRevision: string): Promise<unknown>;
  saveJira(input: {
    base_url: string;
    poll_jql: string;
    poll_interval_seconds: number;
    ca_file: string | null;
    settings_revision: string;
    token: string | null;
    token_revision: string;
  }): Promise<JiraSourceStatus>;
  removeJiraToken(token_revision: string): Promise<JiraSourceStatus>;
  checkJira(): Promise<Record<string, unknown>>;
  pollJiraNow(): Promise<{poll: Record<string, unknown>; feed: TrayFeedResponse}>;
  saveConfluence?: (input: {
    base_url: string;
    default_space: string | null;
    ca_file: string | null;
    settings_revision: string;
    token: string | null;
    token_revision: string;
  }) => Promise<ConfluenceSourceStatus>;
  removeConfluenceToken?: (token_revision: string) => Promise<ConfluenceSourceStatus>;
  checkConfluence?: () => Promise<Record<string, unknown>>;
  saveVoice?: (input: {
    stt_url: string;
    stt_model: string | null;
    stt_language: string | null;
    tts_url: string | null;
    tts_model: string | null;
    tts_voice: string | null;
    ws_enabled: boolean;
    port: number;
    persona_name: string | null;
    settings_revision: string;
    stt_token: string | null;
    token_revision: string;
  }) => Promise<VoiceSourceStatus>;
  removeVoiceToken?: (token_revision: string) => Promise<VoiceSourceStatus>;
  checkVoice?: () => Promise<Record<string, unknown>>;
  actionGate?: (input: ActionGateRequest) => Promise<ActionGateResponse>;
  postSourceComment?: (input: {
    source_kind: 'jira' | 'gitlab';
    target: string;
    body: string;
    confirmed: boolean;
    preview_token?: string;
    content_hash?: string;
  }) => Promise<Record<string, unknown>>;
  postGitLabReact?: (input: {
    mr_url: string;
    emoji: GitLabReactEmoji;
    confirmed: boolean;
    preview_token?: string;
    content_hash?: string;
  }) => Promise<Record<string, unknown>>;
  mutateCard(
    suggestionId: string,
    action: 'dismiss' | 'mark_acted' | 'snooze',
    snoozeMinutes?: number,
  ): Promise<TrayFeedResponse | void>;
  sendFeedback(
    suggestionId: string,
    verdict: TrayFeedbackVerdict,
    note?: string,
  ): Promise<{rule_id?: string}>;
  setQuiet(minutes: number): Promise<{quiet_until: string | null; feed?: TrayFeedResponse}>;
  listRules(): Promise<ContextRule[]>;
  toggleRule(ruleId: string, enabled: boolean): Promise<ContextRule>;
  upsertRule(input: RuleUpsertInput): Promise<ContextRule>;
  savePrefs(
    prefs: Partial<Omit<TrayPrefs, 'quiet_until'>>,
  ): Promise<{
    prefs: TrayPrefs;
    hotkey: HotkeyState;
    autostart_enabled: boolean;
  }>;
  listThemes?: (refresh?: boolean) => Promise<ThemeCatalogResponse>;
  importTheme?: (rawJson: string) => Promise<CustomThemePack>;
  deleteTheme?: (themeId: string) => Promise<ThemeCatalogResponse>;
  openThemesDir?: () => Promise<void>;
  micDevices?: () => Promise<string[]>;
  micStart?: () => Promise<number | null>;
  micCancel?: (session: number) => Promise<void>;
  micStopAndTranscribe?: (session: number, language?: string) => Promise<{status: string; text: string}>;
  openSettings?: (tab?: SettingsTab) => Promise<void>;
  closeSettings?: () => Promise<void>;
  getDiagnostics?: () => Promise<DiagnosticEntry[]>;
  recordDiagnostic?: (source: string, code: string, detail: string) => Promise<void>;
  clearDiagnostics?: () => Promise<void>;
  openUrl(url: string): Promise<void>;
  hide(): Promise<void>;
  setPinned(pinned: boolean): Promise<void>;
  textSnapshot(): Promise<{connected: boolean; default_conversation_id?: string; commands?: OutboxCommand[]}>;
  textSubmit(conversationId: string, text: string): Promise<{local_id: string}>;
  textCancel(conversationId: string, turnId: string): Promise<void>;
  textRetry(localId: string): Promise<void>;
  textDiscard(localId: string): Promise<void>;
  textReadTurn(conversationId: string, turnId: string): Promise<TextTurnRecord | null>;
  onEvent(handler: (name: string, payload: unknown) => void): Promise<() => void>;
}
