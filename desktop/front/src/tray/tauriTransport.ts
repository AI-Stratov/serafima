import type {
  ActionGateResponse,
  ConfluenceSourceStatus,
  ContextRule,
  CustomThemePack,
  OutboxCommand,
  DiagnosticEntry,
  GitLabSourceStatus,
  JiraSourceStatus,
  MailCalendarCheckResult,
  MailCalendarSourceStatus,
  SentryCheckResult,
  SentrySourceStatus,
  SourcesStatus,
  TelegramCheckResult,
  TelegramFullSourceStatus,
  TelegramSourceStatus,
  TextTurnRecord,
  ThemeCatalogResponse,
  TrayFeedResponse,
  TrayRuntimeState,
  TrayTransport,
  VoiceSourceStatus,
  WorkSourcePollResponse,
} from './types';

interface GlobalTauriApi {
  readonly core: {
    readonly invoke: <T>(command: string, args?: Record<string, unknown>) => Promise<T>;
  };
  readonly event: {
    readonly listen: (
      event: string,
      handler: (event: {readonly payload: unknown}) => void,
    ) => Promise<() => void>;
  };
}

export function getTrayApi(): GlobalTauriApi | undefined {
  if (typeof window === 'undefined') return undefined;
  return (window as unknown as {readonly __TAURI__?: GlobalTauriApi}).__TAURI__;
}

export async function releaseTrayListener(unlisten: () => void): Promise<void> {
  try {
    await unlisten();
  } catch {
    return;
  }
}

function tauriApi(): GlobalTauriApi {
  const api = getTrayApi();
  if (!api) {
    throw new Error('desktop_unavailable');
  }
  return api;
}

export async function invoke<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  return tauriApi().core.invoke<T>(command, args);
}

function listen(
  event: string,
  handler: (event: {readonly payload: unknown}) => void,
): Promise<() => void> {
  return tauriApi().event.listen(event, handler);
}

export function createTauriTrayTransport(): TrayTransport {
  return {
    getState: () => invoke<TrayRuntimeState>('ui_tray_state'),
    getFeed: () => invoke<TrayFeedResponse>('ui_tray_feed'),
    connections: {
      list: () => invoke('ui_tray_connections_list'),
      read: view => invoke('ui_tray_connection_read', {view}),
      apply: (view, actionId, input, expectedRevision) => invoke('ui_tray_connection_apply', {view, actionId, input, expectedRevision}),
    },
    getSources: () => invoke<SourcesStatus>('ui_tray_sources_status'),
    saveTelegram: input => invoke<TelegramSourceStatus>('ui_tray_telegram_save', {input}),
    saveGitLab: ({base_url, token, expected_revision}) =>
      invoke<GitLabSourceStatus>('ui_tray_gitlab_save', {
        baseUrl: base_url,
        token,
        expectedRevision: expected_revision,
      }),
    removeGitLab: expected_revision =>
      invoke<GitLabSourceStatus>('ui_tray_gitlab_remove', {
        expectedRevision: expected_revision,
      }),
    checkGitLab: () => invoke<Record<string, unknown>>('ui_tray_gitlab_check'),
    confirmGitLabReview: (inboxId, expectedRevision) => invoke('ui_tray_gitlab_confirm', {inboxId, expectedRevision}),
    configureGitLabWatch: ({enabled, url, scope, expected_revision}) =>
      invoke<GitLabSourceStatus>('ui_tray_gitlab_watch', {
        enabled,
        url,
        scope,
        expectedRevision: expected_revision,
      }),
    saveJira: input => invoke<JiraSourceStatus>('ui_tray_jira_save', {input}),
    removeJiraToken: token_revision =>
      invoke<JiraSourceStatus>('ui_tray_jira_remove_token', {
        tokenRevision: token_revision,
      }),
    checkJira: () => invoke<Record<string, unknown>>('ui_tray_jira_check'),
    pollJiraNow: () =>
      invoke<{poll: Record<string, unknown>; feed: TrayFeedResponse}>('ui_tray_jira_poll'),
    saveConfluence: input =>
      invoke<ConfluenceSourceStatus>('ui_tray_confluence_save', {input}),
    removeConfluenceToken: token_revision =>
      invoke<ConfluenceSourceStatus>('ui_tray_confluence_remove_token', {
        tokenRevision: token_revision,
      }),
    checkConfluence: () => invoke<Record<string, unknown>>('ui_tray_confluence_check'),
    saveVoice: input => invoke<VoiceSourceStatus>('ui_tray_voice_save', {input}),
    removeVoiceToken: token_revision =>
      invoke<VoiceSourceStatus>('ui_tray_voice_remove_token', {
        tokenRevision: token_revision,
      }),
    checkVoice: () => invoke<Record<string, unknown>>('ui_tray_voice_check'),
    saveSentry: input => invoke<SentrySourceStatus>('ui_tray_sentry_save', {input}),
    removeSentryToken: token_revision =>
      invoke<SentrySourceStatus>('ui_tray_sentry_remove_token', {
        tokenRevision: token_revision,
      }),
    checkSentry: () => invoke<SentryCheckResult>('ui_tray_sentry_check'),
    pollSentryNow: () => invoke<WorkSourcePollResponse>('ui_tray_sentry_poll'),
    saveMailCalendar: input =>
      invoke<MailCalendarSourceStatus>('ui_tray_mail_calendar_save', {input}),
    removeMailCalendarSecret: token_revision =>
      invoke<MailCalendarSourceStatus>('ui_tray_mail_calendar_remove_secret', {
        tokenRevision: token_revision,
      }),
    checkMailCalendar: () => invoke<MailCalendarCheckResult>('ui_tray_mail_calendar_check'),
    pollMailCalendarNow: () => invoke<WorkSourcePollResponse>('ui_tray_mail_calendar_poll'),
    saveTelegramFull: input =>
      invoke<TelegramFullSourceStatus>('ui_tray_telegram_full_save', {input}),
    removeTelegramSession: token_revision =>
      invoke<TelegramFullSourceStatus>('ui_tray_telegram_remove_session', {
        tokenRevision: token_revision,
      }),
    checkTelegram: () => invoke<TelegramCheckResult>('ui_tray_telegram_check'),
    pollTelegramNow: () => invoke<WorkSourcePollResponse>('ui_tray_telegram_poll'),
    actionGate: input => invoke<ActionGateResponse>('ui_tray_action_gate', {input}),
    postSourceComment: ({source_kind, target, body, confirmed, preview_token, content_hash}) =>
      invoke<Record<string, unknown>>('ui_tray_source_comment', {
        input: {
          source_kind,
          target,
          body,
          confirmed,
          preview_token: preview_token ?? null,
          content_hash: content_hash ?? null,
        },
      }),
    postGitLabReact: ({mr_url, emoji, confirmed, preview_token, content_hash}) =>
      invoke<Record<string, unknown>>('ui_tray_gitlab_react', {
        mrUrl: mr_url,
        emoji,
        confirmed,
        previewToken: preview_token ?? null,
        contentHash: content_hash ?? null,
      }),
    mutateCard: async (suggestionId, action, snoozeMinutes) => {
      const res = await invoke<{feed?: TrayFeedResponse}>('ui_tray_mutate', {
        suggestionId,
        action,
        snoozeMinutes: snoozeMinutes ?? null,
      });
      return res?.feed;
    },
    sendFeedback: async (suggestionId, verdict, note) => {
      const out = await invoke<{feedback?: {rule_candidate_id?: string | null}}>(
        'ui_tray_feedback',
        {suggestionId, verdict, note: note ?? null},
      );
      return {rule_id: out?.feedback?.rule_candidate_id ?? undefined};
    },
    setQuiet: minutes =>
      invoke<{quiet_until: string | null; feed?: TrayFeedResponse}>('ui_tray_set_quiet', {
        minutes,
      }),
    listRules: async () => {
      const res = await invoke<{rules?: ContextRule[]}>('ui_tray_rules_list', {includeDisabled: true});
      return res?.rules ?? [];
    },
    toggleRule: async (ruleId, enabled) => {
      const res = await invoke<{rule: ContextRule}>('ui_tray_rule_toggle', {ruleId, enabled});
      return res.rule;
    },
    upsertRule: async input => {
      const payload: Record<string, unknown> = {
        scope_kind: input.scope_kind,
        text: input.text.trim(),
        source: 'owner',
        enabled: input.enabled ?? true,
      };
      const projectKey = input.project_key?.trim();
      if (input.scope_kind === 'project' && projectKey) {
        payload.project_key = projectKey;
      }
      const res = await invoke<{rule: ContextRule}>('ui_tray_rule_upsert', {input: payload});
      return res.rule;
    },
    savePrefs: input => invoke('ui_tray_save_prefs', {input}),
    listThemes: refresh => invoke<ThemeCatalogResponse>('ui_tray_themes_list', {refresh: Boolean(refresh)}),
    importTheme: rawJson => invoke<CustomThemePack>('ui_tray_theme_import', {rawJson}),
    deleteTheme: themeId => invoke<ThemeCatalogResponse>('ui_tray_theme_delete', {themeId}),
    openThemesDir: () => invoke<void>('ui_tray_open_themes_dir'),
    micDevices: () => invoke<string[]>('ui_tray_mic_devices'),
    micStart: () => invoke<number | null>('ui_tray_mic_start'),
    micCancel: session => invoke<void>('ui_tray_mic_cancel', {session}),
    micStopAndTranscribe: (session, language) =>
      invoke<{status: string; text: string}>('ui_tray_mic_stop_and_transcribe', {
        session, language: language ?? null,
      }),
    openSettings: tab => invoke<void>('ui_tray_open_settings', {tab: tab ?? null}),
    closeSettings: () => invoke<void>('ui_tray_hide_settings'),
    getDiagnostics: async () => {
      const res = await invoke<{entries?: DiagnosticEntry[]}>('ui_tray_diagnostics');
      return res?.entries ?? [];
    },
    recordDiagnostic: (source, code, detail) =>
      invoke<void>('ui_tray_record_diagnostic', {source, code, detail}),
    clearDiagnostics: () => invoke<void>('ui_tray_clear_diagnostics'),
    openUrl: url => invoke<void>('ui_tray_open_url', {url}),
    hide: () => invoke<void>('ui_tray_hide'),
    setPinned: pinned => invoke<void>('ui_tray_set_pinned', {pinned}),
    textSnapshot: async () => {
      const snap = await invoke<{connected: boolean; hello?: {default_conversation_id?: string}; commands: OutboxCommand[]}>(
        'ui_text_snapshot',
      );
      return {
        connected: Boolean(snap.connected),
        default_conversation_id: snap.hello?.default_conversation_id,
        commands: snap.commands,
      };
    },
    textSubmit: (conversationId, text) =>
      invoke<{local_id: string}>('ui_text_submit', {
        conversationId,
        text,
        mode: null,
        targetTurnId: null,
        modelRef: null,
        operationKey: null,
      }),
    textCancel: (conversationId, turnId) =>
      invoke<void>('ui_text_cancel', {conversationId, turnId}),
    textRetry: localId => invoke<void>('ui_text_retry', {localId}),
    textDiscard: localId => invoke<void>('ui_text_discard', {localId}),
    textReadTurn: async (conversationId, turnId) => {
      const res = await invoke<{entries?: TextTurnRecord[]}>('ui_text_read', {
        kind: 'get',
        conversationId,
        turnId,
        beforeSeq: null,
        limit: null,
      });
      return res?.entries?.[0] ?? null;
    },
    onEvent: async handler => {
      const names = [
        'tray://feed',
        'tray://connection',
        'tray://prefs',
        'tray://themes',
        'tray://hotkey',
        'tray://sources-changed',
        'tray://settings-tab',
        'tray://mic-ended',
        'tray://quiet-hour',
        'tray://opened',
        'tray://focus-card',
        'ui://text-event',
      ];
      const settled = await Promise.allSettled(
        names.map(async eventName => listen(eventName, ev => handler(eventName, ev.payload))),
      );
      const detach = () => {
        for (const sub of settled) {
          if (sub.status === 'fulfilled') sub.value();
        }
      };
      const failure = settled.find(sub => sub.status === 'rejected');
      if (failure) {
        detach();
        throw failure.reason;
      }
      return detach;
    },
  };
}
