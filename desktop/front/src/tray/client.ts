import {
  cancelActionDraftAction,
  confirmActionDraftAction,
  previewCardCommentAction,
  previewGitLabReactAction,
  rewriteActionDraftAction,
  type ActionGateHost,
} from './actionGateClient';
import {
  clearLocalDiagnostics,
  formatError,
  getLocalDiagnostics,
  isTransientDisconnectError,
  setDiagnosticReporter,
} from './errors';
import {presenceFromFeedState, presenceLabel} from './presence';
import {
  anySourceConfigured,
  cardActionTarget,
  DEFAULT_HOTKEY,
  initialTrayState,
  type TrayStoreState,
} from './state';
import {
  gitLabWatchActions,
  pollJiraNowSource,
  removeConfluenceTokenSource,
  removeGitLabSource,
  removeJiraTokenSource,
  removeVoiceTokenSource,
  saveConfluenceSource,
  saveGitLabSource,
  saveJiraSource,
  saveTelegramSource,
  saveVoiceSource,
  type SourcesHost,
} from './sourcesClient';
import {PromptRequest} from './text/promptRequest';
import {createTauriTrayTransport} from './tauriTransport';
import {createWorkSourcesActions} from './workSourcesClient';
import type {WorkSourcesActions} from './workSourcesTypes';
import type {
  ActionGateResponse,
  ConfluenceSourceStatus,
  ContextRule,
  GitLabReactEmoji,
  GitLabSourceStatus,
  HotkeyState,
  JiraSourceStatus,
  RuleUpsertInput,
  SettingsTab,
  SuggestionCard,
  TelegramSaveInput,
  TelegramSourceStatus,
  ThemeCatalogResponse,
  TrayFeedResponse,
  TrayFeedbackVerdict,
  TrayPrefs,
  TrayTransport,
  VoiceSourceStatus,
} from './types';
import {isSettingsTab} from './settingsSections';

export {
  anySourceConfigured,
  cardActionTarget,
  createTauriTrayTransport,
  DEFAULT_HOTKEY,
  formatError,
  initialTrayState,
  presenceLabel,
  type TrayStoreState,
};

const NOTICE_TTL_MS = 4_000;

export class TrayController {
  readonly state: TrayStoreState;
  private readonly transport: TrayTransport;
  private onChange: (() => void) | undefined;
  private onOpened: (() => void) | undefined;
  private onFocusCard: ((id: string) => void) | undefined;
  private unsubscribe: (() => void) | null = null;
  private subscribing: Promise<void> | null = null;
  private readonly prompt: PromptRequest;
  private feedSeq = 0;
  private sourcesSeq = 0;
  private themeCatalogSeq = 0;
  private prefsSeq = 0;
  private feedPresence: string | undefined;
  private noticeTimer: ReturnType<typeof setTimeout> | null = null;
  private disposed = false;
  private micSession: number | null = null;
  private lastEndedMic = 0;
  private micStartAttempt: {cancelled: boolean} | null = null;
  private previewSeq = 0;

  constructor(transport: TrayTransport, state?: TrayStoreState, onChange?: () => void) {
    this.transport = transport;
    this.state = state ?? initialTrayState();
    this.onChange = onChange;
    this.prompt = new PromptRequest(transport, this.state, () => this.notify(), text => this.setNotice(text), () => {
      this.state.presence = this.state.connected ? presenceFromFeedState(this.feedPresence, true) : 'offline';
    });
    if (this.transport.recordDiagnostic) {
      const recordFn = this.transport.recordDiagnostic;
      setDiagnosticReporter((source, code, detail) => {
        void recordFn(source, code, detail).catch(() => {});
      });
    }
  }

  get connections() { return this.transport.connections; }

  setCallbacks(callbacks: {onChange?: () => void; onOpened?: () => void; onFocusCard?: (id: string) => void}): void {
    if (callbacks.onChange) {
      this.onChange = callbacks.onChange;
    }
    if (callbacks.onOpened) {
      this.onOpened = callbacks.onOpened;
    }
    if (callbacks.onFocusCard) this.onFocusCard = callbacks.onFocusCard;
  }

  private notify(): void {
    if (!this.disposed) this.onChange?.();
  }

  private setNotice(text: string | null): void {
    if (this.noticeTimer !== null) {
      clearTimeout(this.noticeTimer);
      this.noticeTimer = null;
    }
    this.state.notice = text;
    if (text && !this.disposed) {
      this.noticeTimer = setTimeout(() => {
        this.noticeTimer = null;
        if (!this.disposed && this.state.notice === text) {
          this.state.notice = null;
          this.notify();
        }
      }, NOTICE_TTL_MS);
    }
  }

  private async syncPopoverPin(): Promise<void> {
    const shouldPin = this.state.actionDraft !== null;
    await Promise.resolve(this.transport.setPinned(shouldPin)).catch(() => {});
  }

  subscribeEvents(): Promise<void> {
    if (this.disposed || this.unsubscribe) return Promise.resolve();
    if (this.subscribing) return this.subscribing;
    this.subscribing = this.bindEvents().finally(() => { this.subscribing = null; });
    return this.subscribing;
  }

  private async bindEvents(): Promise<void> {
    try {
      const detach = await this.transport.onEvent((name, payload) => {
        if (!this.disposed) void this.handleEvent(name, payload);
      });
      if (this.disposed) {
        detach();
        return;
      }
      this.unsubscribe = detach;
      this.state.eventsError = null;
    } catch (error) {
      if (!this.disposed) this.state.eventsError = formatError(error);
    }
    this.notify();
  }

  async init(): Promise<void> {
    await this.subscribeEvents();
    if (this.disposed) return;
    await this.refreshState();
    if (this.disposed) {
      return;
    }
    await Promise.all([this.refreshFeed(), this.loadSources(), this.loadThemes()]);
  }

  async initSettings(initialTab: SettingsTab = 'general'): Promise<void> {
    this.state.settingsTab = initialTab;
    await this.subscribeEvents();
    if (this.disposed) return;
    await this.refreshState();
    if (this.disposed) {
      return;
    }
    await Promise.all([
      this.loadSources(),
      this.loadRules(),
      this.loadMicDevices(),
      this.loadDiagnostics(),
      this.loadThemes(),
    ]);
  }

  dispose(): void {
    this.disposed = true;
    this.unsubscribe?.();
    this.unsubscribe = null;
    this.prompt.dispose();
    if (this.noticeTimer !== null) {
      clearTimeout(this.noticeTimer);
      this.noticeTimer = null;
    }
    setDiagnosticReporter(null);
  }

  async refreshState(): Promise<void> {
    const feedSeq = this.feedSeq;
    const prefsSeq = this.prefsSeq;
    try {
      const runtime = await this.transport.getState();
      if (this.disposed) return;
      this.state.serverId = runtime.server_id;
      this.state.appVersion = runtime.app_version ?? '';
      if (prefsSeq === this.prefsSeq) {
        this.state.prefs = {...runtime.prefs, quiet_until: this.state.quietUntil};
      }
      if (feedSeq === this.feedSeq) {
        this.state.presence = this.state.activePrompt ? 'thinking' : runtime.presence;
        this.state.connected = runtime.connected;
        this.state.prefs.quiet_until = runtime.prefs.quiet_until;
        this.state.quietUntil = runtime.prefs.quiet_until;
      }
      this.state.hotkey = runtime.hotkey;
      this.state.autostartEnabled = runtime.autostart_enabled;

      const snap = await this.transport.textSnapshot().catch(() => null);
      if (snap?.default_conversation_id) {
        this.state.defaultConversationId = snap.default_conversation_id;
      }
      if (snap?.connected && feedSeq === this.feedSeq && !this.disposed) {
        this.state.connected = true;
      }
    } catch (err) {
      if (!isTransientDisconnectError(err)) {
        this.state.error = formatError(err);
      }
    }
    this.notify();
  }

  async refreshFeed(): Promise<void> {
    if (this.disposed) return;
    const seq = ++this.feedSeq;
    this.state.feedLoad = {kind: 'loading'};
    this.notify();
    try {
      const feed = await this.transport.getFeed();
      if (seq !== this.feedSeq || this.disposed) return;
      this.applyFeed(feed);
    } catch (error) {
      if (seq !== this.feedSeq || this.disposed) return;
      this.state.feedLoad = {kind: 'error', message: formatError(error)};
      if (isTransientDisconnectError(error)) {
        this.state.connected = false;
        this.state.presence = 'offline';
      }
    }
    this.notify();
  }

  async loadSources(): Promise<void> {
    if (this.disposed) return;
    const seq = ++this.sourcesSeq;
    this.state.sourcesLoad = {kind: 'loading'};
    this.notify();
    try {
      const sources = await this.transport.getSources();
      if (seq !== this.sourcesSeq || this.disposed) return;
      this.state.sources = sources;
      this.state.sourcesLoad = {kind: 'ready'};
    } catch (error) {
      if (seq !== this.sourcesSeq || this.disposed) return;
      this.state.sourcesLoad = {kind: 'error', message: formatError(error)};
    }
    this.notify();
  }

  async loadDiagnostics(): Promise<void> {
    try {
      if (this.transport.getDiagnostics) {
        const remote = await this.transport.getDiagnostics();
        this.state.diagnostics = remote.length > 0 ? remote : [...getLocalDiagnostics()];
      } else {
        this.state.diagnostics = [...getLocalDiagnostics()];
      }
    } catch {
      this.state.diagnostics = [...getLocalDiagnostics()];
    }
    this.notify();
  }

  async clearDiagnostics(): Promise<void> {
    clearLocalDiagnostics();
    await this.transport.clearDiagnostics?.().catch(() => {});
    this.state.diagnostics = [];
    this.notify();
  }

  private applyFeed(feed: TrayFeedResponse): void {
    ++this.feedSeq;
    this.state.feedLoad = {kind: 'ready'};
    this.state.connected = true;
    this.feedPresence = feed.presence_state;
    this.state.cards = feed.cards ?? [];
    this.state.totalOpen = feed.total_open ?? this.state.cards.length;
    this.state.activeTasks = feed.active_tasks ?? [];
    this.state.quietUntil = feed.quiet_until ?? null;
    this.state.prefs.quiet_until = this.state.quietUntil;
    this.state.quietSummary = feed.quiet_summary ?? null;
    this.state.degradedReason = feed.degraded_reason ?? null;
    this.state.presence = presenceFromFeedState(
      feed.presence_state,
      this.state.connected,
      this.state.activePrompt !== null,
    );
  }

  private async reconcileFeed(feed: TrayFeedResponse | void, previousSeq: number): Promise<void> {
    if (this.disposed) return;
    if (feed && Array.isArray(feed.cards) && this.feedSeq === previousSeq) {
      this.applyFeed(feed);
      this.notify();
    } else {
      await this.refreshFeed();
    }
  }

  prefillFromCard(card: SuggestionCard): void {
    if (card.source_kind === 'mail' && !/^mail:[0-9a-f]{64}:[0-9]+$/.test(card.dedupe_key ?? '')) {
      this.state.draft = `Найди письмо по теме «${card.title.replace(/^Письмо:\s*/i, '')}» в подключённом ящике. Покажи найденные варианты для выбора.`;
      this.notify();
      return;
    }
    const promptAction = card.actions?.find(action => action.kind === 'prefill_prompt' && action.prompt);
    const context = (card.source_kind === 'calendar' || card.source_kind === 'caldav') ? [card.why_now, card.summary].filter(Boolean).join('\n') : '';
    this.state.draft = promptAction?.prompt ?? [
      `Поясни по «${card.title}»: на что смотреть в первую очередь?`, context,
    ].filter(Boolean).join('\n');
    this.notify();
  }

  async submitPrompt(overrideText?: string): Promise<void> {
    await this.prompt.submit(overrideText ?? this.state.draft);
  }

  async cancelPrompt(): Promise<void> {
    await this.prompt.cancel();
  }

  async resolveBlockedPrompt(action: 'retry' | 'discard'): Promise<void> {
    await this.prompt.resolveBlocked(action);
  }

  async pollActiveTurn(): Promise<void> {
    await this.prompt.retry();
  }

  clearReply(): void {
    this.state.reply = null;
    this.notify();
  }

  async openCardUrl(url: string): Promise<void> {
    try {
      await this.transport.openUrl(url);
    } catch (err) {
      this.state.error = formatError(err);
      this.notify();
    }
  }

  async actOnCard(
    suggestionId: string,
    action: 'dismiss' | 'mark_acted' | 'snooze',
    snoozeMinutes = 60,
  ): Promise<void> {
    const seq = this.feedSeq;
    try {
      const maybeFeed = await this.transport.mutateCard(
        suggestionId,
        action,
        action === 'snooze' ? snoozeMinutes : undefined,
      );
      await this.reconcileFeed(maybeFeed, seq);
    } catch (err) {
      this.state.error = formatError(err);
      this.notify();
    }
  }

  async sendFeedback(suggestionId: string, verdict: TrayFeedbackVerdict, note?: string): Promise<boolean> {
    try {
      const res = await this.transport.sendFeedback(suggestionId, verdict, note);
      if ((verdict === 'noise' || verdict === 'wrong') && res.rule_id) {
        this.setNotice('Правило сохранено. Включить его можно в «Настройки → Общее → Правила показа».');
      } else if (verdict === 'useful') {
        this.setNotice('Отметка «Пригодилось» сохранена');
      } else {
        this.setNotice('Отзыв сохранён');
      }
      if (this.state.rulesLoaded) {
        await this.loadRules();
      }
      this.notify();
      return true;
    } catch (err) {
      this.state.error = formatError(err);
      this.notify();
      return false;
    }
  }

  async setQuietMinutes(minutes: number | null): Promise<void> {
    const seq = this.feedSeq;
    try {
      const res = await this.transport.setQuiet(minutes ?? 0);
      if (seq === this.feedSeq) {
        this.state.quietUntil = res.quiet_until;
        this.state.prefs.quiet_until = res.quiet_until;
      }
      await this.reconcileFeed(res.feed, seq);
    } catch (err) {
      this.state.error = formatError(err);
      this.notify();
    }
  }

  async openSettings(tab: SettingsTab = 'general'): Promise<void> {
    this.state.settingsTab = tab;
    if (this.transport.openSettings) {
      await this.transport.openSettings(tab);
    }
    this.notify();
  }

  async closeSettings(): Promise<void> {
    await this.transport.closeSettings?.();
  }

  async loadMicDevices(): Promise<void> {
    if (!this.transport.micDevices) {
      return;
    }
    try {
      this.state.micDevices = await this.transport.micDevices();
      this.notify();
    } catch {
      return;
    }
  }

  async startVoiceInput(): Promise<void> {
    if (!this.transport.micStart || this.state.micRecording || this.state.micBusy) {
      return;
    }
    const attempt = {cancelled: false};
    this.micStartAttempt = attempt;
    this.state.micBusy = true;
    this.state.error = null;
    this.notify();
    try {
      const session = await this.transport.micStart();
      if (session === null || session <= this.lastEndedMic) return;
      if (attempt.cancelled || this.disposed) {
        await this.transport.micCancel?.(session);
      } else {
        this.micSession = session;
        this.state.micRecording = true;
      }
    } catch (err) {
      if (!attempt.cancelled && !this.disposed) this.state.error = formatError(err);
    } finally {
      this.micStartAttempt = null;
      this.state.micBusy = false;
      this.notify();
    }
  }

  async stopAndTranscribeVoice(language?: string): Promise<string | null> {
    const session = this.micSession;
    if (session === null || !this.transport.micStopAndTranscribe) {
      return null;
    }
    this.micSession = null;
    this.state.micRecording = false;
    this.state.micBusy = true;
    this.notify();
    try {
      const res = await this.transport.micStopAndTranscribe(session, language);
      const text = (res.text ?? '').trim();
      if (text) {
        const prefix = this.state.draft.trimEnd();
        this.state.draft = prefix ? `${prefix} ${text}` : text;
      } else {
        this.setNotice('Речь не распознана');
      }
      return text;
    } catch (err) {
      this.state.error = formatError(err);
      return null;
    } finally {
      this.state.micBusy = false;
      this.notify();
    }
  }

  async cancelVoiceInput(): Promise<void> {
    if (this.micStartAttempt) this.micStartAttempt.cancelled = true;
    const session = this.micSession;
    if (session === null) return;
    this.micSession = null;
    this.state.micRecording = false;
    this.state.micBusy = true;
    this.notify();
    try {
      await this.transport.micCancel?.(session);
    } catch (err) {
      if (session > this.lastEndedMic && !this.disposed) {
        this.micSession = session;
        this.state.micRecording = true;
      }
      this.state.error = formatError(err);
    } finally {
      this.state.micBusy = false;
      this.notify();
    }
  }

  async loadRules(): Promise<void> {
    try {
      this.state.rules = await this.transport.listRules();
      this.state.rulesLoaded = true;
    } catch (err) {
      this.state.error = formatError(err);
    }
    this.notify();
  }

  async toggleRule(ruleId: string, enabled: boolean): Promise<void> {
    try {
      const updated = await this.transport.toggleRule(ruleId, enabled);
      this.state.rules = this.state.rules.map(rule => (rule.rule_id === ruleId ? updated : rule));
    } catch (err) {
      this.state.error = formatError(err);
    }
    this.notify();
  }

  async addRule(input: RuleUpsertInput): Promise<ContextRule> {
    this.state.error = null;
    const created = await this.transport.upsertRule(input);
    const exists = this.state.rules.some(rule => rule.rule_id === created.rule_id);
    this.state.rules = exists
      ? this.state.rules.map(rule => (rule.rule_id === created.rule_id ? created : rule))
      : [created, ...this.state.rules];
    this.state.rulesLoaded = true;
    this.setNotice('Правило добавлено');
    this.notify();
    return created;
  }

  private sourcesHost(): SourcesHost {
    const sourcesSeq = this.sourcesSeq;
    const feedSeq = this.feedSeq;
    return {
      transport: this.transport,
      state: this.state,
      loadSources: () => this.loadSources(),
      applySources: async patch => {
        if (this.disposed) return;
        if (!this.state.sources || sourcesSeq !== this.sourcesSeq) {
          await this.loadSources();
          return;
        }
        ++this.sourcesSeq;
        this.state.sources = {...this.state.sources, ...patch};
        this.state.sourcesLoad = {kind: 'ready'};
        this.notify();
      },
      applyFeed: feed => this.reconcileFeed(feed, feedSeq),
    };
  }

  async saveTelegram(input: TelegramSaveInput): Promise<TelegramSourceStatus> {
    return await saveTelegramSource(this.sourcesHost(), input);
  }

  workSourcesActions(): WorkSourcesActions {
    return createWorkSourcesActions(() => this.sourcesHost());
  }

  async saveGitLab(input: {base_url: string; token: string}): Promise<GitLabSourceStatus> {
    return await saveGitLabSource(this.sourcesHost(), input);
  }

  async removeGitLab(): Promise<GitLabSourceStatus> {
    return await removeGitLabSource(this.sourcesHost());
  }

  async checkGitLab(): Promise<Record<string, unknown>> {
    return await this.transport.checkGitLab();
  }

  private readonly watchActions = gitLabWatchActions(() => this.sourcesHost());
  readonly confirmGitLabReview = this.watchActions.confirm;
  readonly configureGitLabWatch = this.watchActions.configure;

  async saveJira(input: {
    base_url: string;
    poll_jql: string;
    poll_interval_seconds: number;
    ca_file: string | null;
    token: string | null;
  }): Promise<JiraSourceStatus> {
    return await saveJiraSource(this.sourcesHost(), input);
  }

  async removeJiraToken(): Promise<JiraSourceStatus> {
    return await removeJiraTokenSource(this.sourcesHost());
  }

  async checkJira(): Promise<Record<string, unknown>> {
    return await this.transport.checkJira();
  }

  async pollJiraNow(): Promise<Record<string, unknown>> {
    return await pollJiraNowSource(this.sourcesHost());
  }

  async saveConfluence(input: {
    base_url: string;
    default_space: string | null;
    ca_file: string | null;
    token: string | null;
  }): Promise<ConfluenceSourceStatus> {
    return await saveConfluenceSource(this.sourcesHost(), input);
  }

  async removeConfluenceToken(): Promise<ConfluenceSourceStatus> {
    return await removeConfluenceTokenSource(this.sourcesHost());
  }

  async checkConfluence(): Promise<Record<string, unknown>> {
    if (!this.transport.checkConfluence) {
      throw new Error('Проверка Confluence недоступна');
    }
    return await this.transport.checkConfluence();
  }

  async saveVoice(input: {
    stt_url: string;
    stt_model: string | null;
    stt_language: string | null;
    tts_url: string | null;
    tts_model: string | null;
    tts_voice: string | null;
    ws_enabled: boolean;
    port: number;
    persona_name: string | null;
    stt_token: string | null;
  }): Promise<VoiceSourceStatus> {
    return await saveVoiceSource(this.sourcesHost(), input);
  }

  async removeVoiceToken(): Promise<VoiceSourceStatus> {
    return await removeVoiceTokenSource(this.sourcesHost());
  }

  async checkVoice(): Promise<Record<string, unknown>> {
    if (!this.transport.checkVoice) {
      throw new Error('Проверка распознавания речи недоступна');
    }
    return await this.transport.checkVoice();
  }

  private actionGateHost(): ActionGateHost {
    return {
      transport: this.transport,
      state: this.state,
      beginPreview: () => ++this.previewSeq,
      currentPreview: seq => !this.disposed && seq === this.previewSeq,
      syncPopoverPin: () => this.syncPopoverPin(),
      setNotice: text => this.setNotice(text),
      notify: () => this.notify(),
    };
  }

  async previewCardComment(card: SuggestionCard, body: string): Promise<ActionGateResponse | null> {
    return await previewCardCommentAction(this.actionGateHost(), card, body);
  }

  async previewGitLabReact(
    card: SuggestionCard,
    emoji: GitLabReactEmoji,
  ): Promise<ActionGateResponse | null> {
    return await previewGitLabReactAction(this.actionGateHost(), card, emoji);
  }

  async rewriteActionDraft(instruction: string): Promise<ActionGateResponse | null> {
    return await rewriteActionDraftAction(this.actionGateHost(), instruction);
  }

  async confirmActionDraft(): Promise<ActionGateResponse | null> {
    return await confirmActionDraftAction(this.actionGateHost());
  }

  async cancelActionDraft(): Promise<void> {
    if (!this.state.actionDraft?.pending) ++this.previewSeq;
    await cancelActionDraftAction(this.actionGateHost());
  }

  async savePrefs(next: Parameters<TrayTransport['savePrefs']>[0]): Promise<boolean> {
    try {
      const prefsSeq = this.prefsSeq;
      const res = await this.transport.savePrefs(next);
      if (this.disposed) return false;
      if (prefsSeq === this.prefsSeq) {
        ++this.prefsSeq;
        this.state.prefs = res.prefs;
      }
      this.state.hotkey = res.hotkey;
      this.state.autostartEnabled = res.autostart_enabled;
      this.setNotice(res.hotkey.conflict ? null : 'Настройки сохранены');
      this.state.error = null;
      this.notify();
      return true;
    } catch (err) {
      this.state.error = formatError(err);
      this.notify();
      return false;
    }
  }

  async loadThemes(refresh = false): Promise<void> {
    if (!this.transport.listThemes) return;
    const seq = ++this.themeCatalogSeq;
    try {
      const catalog = await this.transport.listThemes(refresh);
      if (this.disposed || seq !== this.themeCatalogSeq) return;
      this.state.themeCatalog = catalog;
      this.notify();
    } catch (err) {
      if (this.disposed || seq !== this.themeCatalogSeq) return;
      this.state.error = formatError(err);
      this.notify();
    }
  }

  async importTheme(rawJson: string): Promise<boolean> {
    if (!this.transport.importTheme) return false;
    const prefsSeq = this.prefsSeq;
    try {
      const imported = await this.transport.importTheme(rawJson);
      if (this.disposed) return false;
      if (prefsSeq === this.prefsSeq) {
        ++this.prefsSeq;
        this.state.prefs = {...this.state.prefs, theme_palette: `custom:${imported.id}`};
      }
      this.state.error = null;
      await this.loadThemes();
      this.setNotice(`Тема «${imported.name}» добавлена`);
      this.notify();
      return true;
    } catch (err) {
      this.state.error = formatError(err);
      this.notify();
      return false;
    }
  }

  async deleteTheme(themeId: string): Promise<boolean> {
    if (!this.transport.deleteTheme) return false;
    const seq = ++this.themeCatalogSeq;
    const prefsSeq = this.prefsSeq;
    try {
      const catalog = await this.transport.deleteTheme(themeId);
      if (this.disposed) return false;
      if (seq === this.themeCatalogSeq) this.state.themeCatalog = catalog;
      if (prefsSeq === this.prefsSeq && this.state.prefs.theme_palette === `custom:${themeId}`) {
        ++this.prefsSeq;
        this.state.prefs = {...this.state.prefs, theme_palette: 'default'};
      }
      this.state.error = null;
      this.setNotice('Тема удалена');
      this.notify();
      return true;
    } catch (err) {
      this.state.error = formatError(err);
      this.notify();
      return false;
    }
  }

  async openThemesDir(): Promise<void> {
    if (!this.transport.openThemesDir) return;
    try {
      await this.transport.openThemesDir();
    } catch (err) {
      this.state.error = formatError(err);
      this.notify();
    }
  }

  async hide(): Promise<void> {
    this.setNotice(null);
    await this.transport.hide();
  }

  async handleEvent(name: string, payload: unknown): Promise<void> {
    if (name === 'tray://focus-card' && typeof payload === 'string' && payload) {
      this.onFocusCard?.(payload);
      return;
    }
    if (name === 'tray://feed' && payload && typeof payload === 'object') {
      this.applyFeed(payload as TrayFeedResponse);
      this.notify();
      return;
    }
    if (name === 'tray://connection' && payload && typeof payload === 'object') {
      const wasConnected = this.state.connected;
      const connected = Boolean((payload as {connected?: boolean}).connected);
      this.state.connected = connected;
      if (connected !== wasConnected) ++this.state.connectionCatalogRefresh;
      if (!connected) {
        ++this.feedSeq;
        ++this.sourcesSeq;
        this.state.feedLoad = {kind: 'error', message: 'Нет связи с сервером'};
        this.state.sourcesLoad = {kind: 'error', message: 'Нет связи с сервером'};
        this.state.presence = 'offline';
      } else if (!wasConnected) {
        await Promise.all([this.refreshFeed(), this.loadSources()]);
      }
      this.notify();
      return;
    }
    if (name === 'tray://prefs' && payload && typeof payload === 'object') {
      ++this.prefsSeq;
      this.state.prefs = {...this.state.prefs, ...(payload as Partial<TrayPrefs>)};
      this.notify();
      return;
    }
    if (name === 'tray://themes' && payload && typeof payload === 'object') {
      ++this.themeCatalogSeq;
      this.state.themeCatalog = payload as ThemeCatalogResponse;
      this.notify();
      return;
    }
    if (name === 'tray://hotkey' && payload && typeof payload === 'object') {
      this.state.hotkey = {...this.state.hotkey, ...(payload as Partial<HotkeyState>)};
      this.notify();
      return;
    }
    if (name === 'tray://sources-changed') {
      ++this.state.connectionCatalogRefresh;
      await this.loadSources();
      return;
    }
    if (name === 'tray://settings-tab' && payload && typeof payload === 'object') {
      ++this.state.connectionCatalogRefresh;
      const tab = (payload as {tab?: string}).tab;
      this.state.settingsTab = isSettingsTab(tab) ? tab : 'general';
      await Promise.all([this.loadSources(), this.loadRules(), this.loadDiagnostics()]);
      this.notify();
      return;
    }
    if (name === 'tray://mic-ended' && typeof payload === 'number') {
      this.lastEndedMic = Math.max(this.lastEndedMic, payload);
      if (this.micSession === payload) {
        this.micSession = null;
        this.state.micRecording = false;
        this.notify();
      }
      return;
    }
    if (name === 'tray://quiet-hour') {
      await this.setQuietMinutes(60);
      return;
    }
    if (name === 'tray://opened') {
      this.setNotice(null);
      void this.refreshFeed();
      this.onOpened?.();
      return;
    }
    if (name === 'ui://text-event') {
      await this.prompt.handleEvent(payload);
    }
  }
}
