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
  configureGitLabWatchSource,
  pollJiraNowSource,
  removeConfluenceTokenSource,
  removeGitLabSource,
  removeJiraTokenSource,
  removeVoiceTokenSource,
  saveConfluenceSource,
  saveGitLabSource,
  saveJiraSource,
  saveVoiceSource,
  type SourcesHost,
} from './sourcesClient';
import {createTauriTrayTransport} from './tauriTransport';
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
  TextTurnRecord,
  ThemePreference,
  TrayFeedResponse,
  TrayFeedbackVerdict,
  TrayPrefs,
  TrayTransport,
  VoiceSourceStatus,
} from './types';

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
  private unsubscribe: (() => void) | null = null;
  private pollTimer: ReturnType<typeof setInterval> | null = null;
  private noticeTimer: ReturnType<typeof setTimeout> | null = null;
  private disposed = false;
  private submitting = false;
  private pendingLocalId: string | null = null;

  constructor(transport: TrayTransport, state?: TrayStoreState, onChange?: () => void) {
    this.transport = transport;
    this.state = state ?? initialTrayState();
    this.onChange = onChange;
    if (this.transport.recordDiagnostic) {
      const recordFn = this.transport.recordDiagnostic;
      setDiagnosticReporter((source, code, detail) => {
        void recordFn(source, code, detail).catch(() => {});
      });
    }
  }

  setCallbacks(callbacks: {onChange?: () => void; onOpened?: () => void}): void {
    if (callbacks.onChange) {
      this.onChange = callbacks.onChange;
    }
    if (callbacks.onOpened) {
      this.onOpened = callbacks.onOpened;
    }
  }

  private notify(): void {
    this.onChange?.();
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

  async init(): Promise<void> {
    const unsub = await this.transport.onEvent((name, payload) => {
      if (!this.disposed) {
        void this.handleEvent(name, payload);
      }
    });
    if (this.disposed) {
      unsub();
      return;
    }
    this.unsubscribe = unsub;
    await this.refreshState();
    if (this.disposed) {
      return;
    }
    await Promise.all([this.refreshFeed(), this.loadSources()]);
  }

  async initSettings(initialTab: SettingsTab = 'sources'): Promise<void> {
    this.state.settingsTab = initialTab;
    const unsub = await this.transport.onEvent((name, payload) => {
      if (!this.disposed) {
        void this.handleEvent(name, payload);
      }
    });
    if (this.disposed) {
      unsub();
      return;
    }
    this.unsubscribe = unsub;
    await this.refreshState();
    if (this.disposed) {
      return;
    }
    await Promise.all([
      this.loadSources(),
      this.loadRules(),
      this.loadMicDevices(),
      this.loadDiagnostics(),
    ]);
  }

  dispose(): void {
    this.disposed = true;
    this.unsubscribe?.();
    this.unsubscribe = null;
    if (this.pollTimer !== null) {
      clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
    if (this.noticeTimer !== null) {
      clearTimeout(this.noticeTimer);
      this.noticeTimer = null;
    }
    setDiagnosticReporter(null);
  }

  async refreshState(): Promise<void> {
    try {
      const runtime = await this.transport.getState();
      this.state.serverId = runtime.server_id;
      this.state.appVersion = runtime.app_version ?? '';
      this.state.presence = runtime.presence;
      this.state.connected = runtime.connected;
      this.state.prefs = runtime.prefs;
      this.state.hotkey = runtime.hotkey;
      this.state.autostartEnabled = runtime.autostart_enabled;
      this.state.quietUntil = runtime.prefs.quiet_until;

      const snap = await this.transport.textSnapshot().catch(() => null);
      if (snap?.default_conversation_id) {
        this.state.defaultConversationId = snap.default_conversation_id;
      }
      if (snap?.connected) {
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
    try {
      const feed = await this.transport.getFeed();
      this.state.connected = true;
      this.applyFeed(feed);
      this.state.error = null;
    } catch (err) {
      if (isTransientDisconnectError(err)) {
        this.state.connected = false;
        this.state.presence = 'offline';
        this.state.error = null;
      } else {
        if (!this.state.connected) {
          this.state.presence = 'offline';
        }
        this.state.error = formatError(err);
      }
    }
    this.notify();
  }

  async loadSources(): Promise<void> {
    try {
      this.state.sources = await this.transport.getSources();
      this.state.sourcesLoaded = true;
    } catch {
      return;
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
    this.state.cards = feed.cards ?? [];
    this.state.activeTasks = feed.active_tasks ?? [];
    this.state.quietUntil = feed.quiet_until ?? null;
    this.state.quietSummary = feed.quiet_summary ?? null;
    this.state.degradedReason = feed.degraded_reason ?? null;
    this.state.presence = presenceFromFeedState(
      feed.presence_state,
      this.state.connected,
      this.state.activeTurnId !== null,
    );
  }

  prefillFromCard(card: SuggestionCard): void {
    const promptAction = card.actions?.find(action => action.kind === 'prefill_prompt' && action.prompt);
    this.state.draft = promptAction?.prompt ?? `Поясни по «${card.title}»: на что смотреть в первую очередь?`;
    this.notify();
  }

  async submitPrompt(overrideText?: string): Promise<void> {
    const raw = (overrideText ?? this.state.draft).trim();
    if (!raw || this.submitting || this.state.activeTurnId !== null) {
      return;
    }
    this.submitting = true;
    this.state.error = null;
    this.setNotice(null);
    this.state.activePrompt = raw;
    this.state.presence = 'thinking';
    this.notify();

    try {
      const submitted = await this.transport.textSubmit(this.state.defaultConversationId, raw);
      this.pendingLocalId = submitted.local_id;
      this.state.draft = '';
      await this.syncLatestTurn(submitted.local_id);
      this.startPolling();
    } catch (err) {
      this.state.presence = this.state.connected ? 'idle' : 'offline';
      this.state.error = formatError(err);
      this.notify();
    } finally {
      this.submitting = false;
    }
  }

  async cancelPrompt(): Promise<void> {
    if (!this.state.activeTurnId) {
      return;
    }
    try {
      await this.transport.textCancel(this.state.defaultConversationId, this.state.activeTurnId);
      this.setNotice('Останавливаю выполнение');
    } catch (err) {
      this.state.error = formatError(err);
    }
    this.notify();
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
    try {
      const maybeFeed = await this.transport.mutateCard(
        suggestionId,
        action,
        action === 'snooze' ? snoozeMinutes : undefined,
      );
      if (maybeFeed && Array.isArray(maybeFeed.cards)) {
        this.state.connected = true;
        this.applyFeed(maybeFeed);
        this.state.error = null;
        this.notify();
      } else {
        await this.refreshFeed();
      }
    } catch (err) {
      this.state.error = formatError(err);
      this.notify();
    }
  }

  async sendFeedback(suggestionId: string, verdict: TrayFeedbackVerdict, note?: string): Promise<void> {
    try {
      const res = await this.transport.sendFeedback(suggestionId, verdict, note);
      if ((verdict === 'noise' || verdict === 'wrong') && res.rule_id) {
        this.setNotice('Правило-исключение сохранено (выключено по умолчанию)');
      } else {
        this.setNotice('Отзыв сохранён');
      }
      if (this.state.rulesLoaded) {
        await this.loadRules();
      }
      this.notify();
    } catch (err) {
      this.state.error = formatError(err);
      this.notify();
    }
  }

  async setQuietMinutes(minutes: number | null): Promise<void> {
    try {
      const res = await this.transport.setQuiet(minutes ?? 0);
      this.state.quietUntil = res.quiet_until;
      this.state.prefs.quiet_until = res.quiet_until;
      if (res.feed && Array.isArray(res.feed.cards)) {
        this.state.connected = true;
        this.applyFeed(res.feed);
        this.notify();
      } else {
        await this.refreshFeed();
      }
    } catch (err) {
      this.state.error = formatError(err);
      this.notify();
    }
  }

  async openSettings(tab: SettingsTab = 'sources'): Promise<void> {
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
    this.state.error = null;
    try {
      await this.transport.micStart();
      this.state.micRecording = true;
    } catch (err) {
      this.state.micRecording = false;
      this.state.error = formatError(err);
    }
    this.notify();
  }

  async stopAndTranscribeVoice(language?: string): Promise<string | null> {
    if (!this.state.micRecording || !this.transport.micStopAndTranscribe) {
      return null;
    }
    this.state.micRecording = false;
    this.state.micBusy = true;
    this.notify();
    try {
      const res = await this.transport.micStopAndTranscribe(language);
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
      await this.syncPopoverPin();
      this.notify();
    }
  }

  async cancelVoiceInput(): Promise<void> {
    if (!this.state.micRecording) {
      return;
    }
    this.state.micRecording = false;
    await this.transport.micCancel?.().catch(() => {});
    await this.syncPopoverPin();
    this.notify();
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
    return {
      transport: this.transport,
      state: this.state,
      loadSources: () => this.loadSources(),
      applyFeed: feed => this.applyFeed(feed),
      notify: () => this.notify(),
    };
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

  async configureGitLabWatch(input: {enabled: boolean; url: string | null}): Promise<GitLabSourceStatus> {
    return await configureGitLabWatchSource(this.sourcesHost(), input);
  }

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
      throw new Error('Проверка STT недоступна');
    }
    return await this.transport.checkVoice();
  }

  private actionGateHost(): ActionGateHost {
    return {
      transport: this.transport,
      state: this.state,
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
    await cancelActionDraftAction(this.actionGateHost());
  }

  async savePrefs(next: {
    hotkey: string;
    sound_enabled: boolean;
    autostart: boolean;
    theme: ThemePreference;
    widget_enabled?: boolean;
    mic_device?: string | null;
  }): Promise<void> {
    try {
      const res = await this.transport.savePrefs(next);
      this.state.prefs = res.prefs;
      this.state.hotkey = res.hotkey;
      this.state.autostartEnabled = res.autostart_enabled;
      this.setNotice(res.hotkey.conflict ? null : 'Настройки сохранены');
      this.state.error = null;
    } catch (err) {
      this.state.error = formatError(err);
    }
    this.notify();
  }

  async hide(): Promise<void> {
    this.setNotice(null);
    await this.transport.hide();
  }

  async handleEvent(name: string, payload: unknown): Promise<void> {
    if (name === 'tray://feed' && payload && typeof payload === 'object') {
      this.state.connected = true;
      this.state.error = null;
      this.applyFeed(payload as TrayFeedResponse);
      this.notify();
      return;
    }
    if (name === 'tray://connection' && payload && typeof payload === 'object') {
      const wasConnected = this.state.connected;
      const connected = Boolean((payload as {connected?: boolean}).connected);
      this.state.connected = connected;
      if (!connected) {
        this.state.presence = 'offline';
      } else if (!wasConnected) {
        await Promise.all([this.refreshFeed(), this.loadSources()]);
      }
      this.notify();
      return;
    }
    if (name === 'tray://prefs' && payload && typeof payload === 'object') {
      this.state.prefs = {...this.state.prefs, ...(payload as Partial<TrayPrefs>)};
      this.notify();
      return;
    }
    if (name === 'tray://hotkey' && payload && typeof payload === 'object') {
      this.state.hotkey = {...this.state.hotkey, ...(payload as Partial<HotkeyState>)};
      this.notify();
      return;
    }
    if (name === 'tray://sources-changed') {
      await this.loadSources();
      return;
    }
    if (name === 'tray://settings-tab' && payload && typeof payload === 'object') {
      const tab = (payload as {tab?: string}).tab;
      if (tab === 'general' || tab === 'sources') {
        this.state.settingsTab = tab;
      }
      await Promise.all([this.loadSources(), this.loadRules(), this.loadDiagnostics()]);
      this.notify();
      return;
    }
    if (name === 'tray://mic-ended') {
      this.state.micRecording = false;
      await this.syncPopoverPin();
      this.notify();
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
      if (!this.state.activeTurnId && !this.pendingLocalId) {
        return;
      }
      if (payload && typeof payload === 'object') {
        const ev = payload as {
          kind?: string;
          local_id?: string;
          receipt?: {turn_id?: string};
        };
        if (
          ev.kind === 'confirmed' &&
          this.pendingLocalId &&
          ev.local_id === this.pendingLocalId &&
          ev.receipt?.turn_id
        ) {
          this.state.activeTurnId = ev.receipt.turn_id;
          this.pendingLocalId = null;
        }
      }
      await this.pollActiveTurn();
    }
  }

  private startPolling(): void {
    if (this.disposed || this.pollTimer !== null) {
      return;
    }
    this.pollTimer = setInterval(() => {
      void this.pollActiveTurn();
    }, 350);
  }

  private stopPolling(): void {
    if (this.pollTimer !== null) {
      clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
  }

  private async syncLatestTurn(localId?: string): Promise<void> {
    const targetId = localId ?? this.pendingLocalId ?? undefined;
    const entries = await this.transport.textReadHistory(this.state.defaultConversationId, 5);
    const matched = entries.find(row => {
      if (targetId) {
        const rowInputId = row.trigger?.input_id ?? (row as {input_id?: string}).input_id;
        if (rowInputId === targetId) {
          return true;
        }
      }
      if (row.state === 'accepted' || row.state === 'running') {
        return true;
      }
      return false;
    });
    const latest =
      matched ??
      (!targetId || (entries[0]?.prompt && entries[0].prompt === this.state.activePrompt)
        ? entries[0]
        : undefined);
    if (latest) {
      this.applyTurnRecord(latest);
    }
  }

  async pollActiveTurn(): Promise<void> {
    if (!this.state.activeTurnId) {
      try {
        await this.syncLatestTurn();
        if (!this.state.activeTurnId) {
          this.stopPolling();
        }
      } catch (err) {
        this.state.error = formatError(err);
        this.stopPolling();
      }
      this.notify();
      return;
    }
    try {
      const record = await this.transport.textReadTurn(this.state.defaultConversationId, this.state.activeTurnId);
      if (record) {
        this.applyTurnRecord(record);
      }
    } catch (err) {
      this.state.error = formatError(err);
    }
    this.notify();
  }

  private applyTurnRecord(record: TextTurnRecord): void {
    if (record.state === 'accepted' || record.state === 'running') {
      this.state.activeTurnId = record.turn_id;
      this.pendingLocalId = null;
      this.state.presence = 'thinking';
      return;
    }
    this.state.activeTurnId = null;
    this.pendingLocalId = null;
    this.stopPolling();
    const isQuiet = Boolean(this.state.quietUntil && this.state.quietUntil > new Date().toISOString());
    this.state.presence =
      this.state.degradedReason
        ? 'degraded'
        : this.state.cards.length > 0 && !isQuiet
          ? 'attention'
          : this.state.connected
            ? 'idle'
            : 'offline';

    if (record.state === 'answered' && record.reply) {
      this.state.reply = {
        turnId: record.turn_id,
        prompt: record.prompt ?? this.state.activePrompt ?? '',
        text: record.reply.text,
        state: 'answered',
      };
    } else if (record.state === 'failed') {
      this.state.error = record.error ? formatError(record.error) : 'Не удалось получить ответ';
    } else if (record.state === 'cancelled') {
      this.setNotice('Запрос остановлен');
    }
  }
}
