import type {
  ActionGateResponse,
  ConfluenceSourceStatus,
  ContextRule,
  DiagnosticEntry,
  GitLabSourceStatus,
  JiraSourceStatus,
  SourcesStatus,
  TextTurnRecord,
  TrayFeedResponse,
  TrayRuntimeState,
  TrayTransport,
  VoiceSourceStatus,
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

function tauriApi(): GlobalTauriApi {
  const api = (window as unknown as {readonly __TAURI__?: GlobalTauriApi}).__TAURI__;
  if (!api) {
    throw new Error('Окружение Tauri недоступно');
  }
  return api;
}

function invoke<T>(command: string, args?: Record<string, unknown>): Promise<T> {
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
    getSources: () => invoke<SourcesStatus>('ui_tray_sources_status'),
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
    configureGitLabWatch: ({enabled, url, expected_revision}) =>
      invoke<GitLabSourceStatus>('ui_tray_gitlab_watch', {
        enabled,
        url,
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
    savePrefs: prefs =>
      invoke('ui_tray_save_prefs', {
        input: {
          hotkey: prefs.hotkey,
          sound_enabled: prefs.sound_enabled,
          autostart: prefs.autostart,
          theme: prefs.theme,
          widget_enabled: prefs.widget_enabled ?? null,
          mic_device: prefs.mic_device ?? null,
        },
      }),
    micDevices: () => invoke<string[]>('ui_tray_mic_devices'),
    micStart: () => invoke<void>('ui_tray_mic_start'),
    micCancel: () => invoke<void>('ui_tray_mic_cancel'),
    micStopAndTranscribe: language =>
      invoke<{status: string; text: string}>('ui_tray_mic_stop_and_transcribe', {
        language: language ?? null,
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
      const snap = await invoke<{connected: boolean; hello?: {default_conversation_id?: string}}>(
        'ui_text_snapshot',
      );
      return {
        connected: Boolean(snap.connected),
        default_conversation_id: snap.hello?.default_conversation_id,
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
    textReadHistory: async (conversationId, limit = 5) => {
      const res = await invoke<{entries?: TextTurnRecord[]}>('ui_text_read', {
        kind: 'history',
        conversationId,
        turnId: null,
        beforeSeq: null,
        limit,
      });
      return res?.entries ?? [];
    },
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
        'tray://hotkey',
        'tray://sources-changed',
        'tray://settings-tab',
        'tray://mic-ended',
        'tray://quiet-hour',
        'tray://opened',
        'ui://text-event',
      ];
      const unlisteners = await Promise.all(
        names.map(eventName => listen(eventName, ev => handler(eventName, ev.payload))),
      );
      return () => {
        for (const unlisten of unlisteners) {
          unlisten();
        }
      };
    },
  };
}
