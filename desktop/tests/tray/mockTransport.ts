import type {SourceFixture} from './sourcesFixture';
import {DEFAULT_HOTKEY} from '../../front/src/tray/client';
import type {
  ActionGateRequest,
  ActionGateResponse,
  ContextRule,
  CustomThemePack,
  GitLabSourceStatus,
  JiraSourceStatus,
  SuggestionCard,
  TextTurnRecord,
  ThemeCatalogResponse,
  TrayFeedResponse,
  TrayRuntimeState,
  TrayTransport,
} from '../../front/src/tray/types';

export function makeMockTransport(overrides: Partial<TrayTransport> = {}) {
  const calls: Array<{method: string; args: unknown[]}> = [];
  let cards: SuggestionCard[] = [];
  let quietUntil: string | null = null;
  let sources: SourceFixture = {
    gitlab: {
      available: true,
      configured: true,
      instance_url: 'https://gitlab.example.com',
      resource_revision: 'g1',
      watch: {available: true, enabled: false, url: null, resource_revision: 'w1'},
      error: null,
    },
    jira: {
      available: true,
      managed: true,
      configured: false,
      token_configured: false,
      base_url: null,
      ca_file: null,
      poll_jql: '',
      poll_interval_seconds: 0,
      token_revision: 'j1',
      settings_revision: 's1',
      error: null,
    },
  };
  let rules: ContextRule[] = [
    {
      rule_id: 'rule-1',
      scope_kind: 'project',
      project_key: 'sample-web',
      text: 'Проверяй миграции Postgres на блокировки',
      enabled: true,
    },
  ];
  let turnById: Record<string, TextTurnRecord> = {};
  let eventHandler: ((name: string, payload: unknown) => void) | null = null;

  const baseState: TrayRuntimeState = {
    server_id: 'personal-local',
    app_version: '0.3.0-beta.3 (abc1234)',
    presence: 'idle',
    connected: true,
    prefs: {
      hotkey: DEFAULT_HOTKEY,
      sound_enabled: false,
      autostart: false,
      theme: 'auto',
      quiet_until: null,
      widget_enabled: false,
      mic_device: null,
    },
    hotkey: {
      requested: DEFAULT_HOTKEY,
      active: DEFAULT_HOTKEY,
      conflict: null,
    },
    autostart_enabled: false,
  };

  const transport: TrayTransport = {
    getState: async () => baseState,
    getFeed: async (): Promise<TrayFeedResponse> => ({
      presence_state: cards.length > 0 ? 'attention' : 'idle',
      quiet_until: quietUntil,
      total_open: cards.length,
      active_tasks: [],
      cards,
    }),
    getSources: async () => sources,
    saveGitLab: async ({base_url, token, expected_revision}): Promise<GitLabSourceStatus> => {
      calls.push({method: 'saveGitLab', args: [base_url, token, expected_revision]});
      sources = {
        ...sources,
        gitlab: {
          ...sources.gitlab,
          configured: true,
          instance_url: base_url,
          resource_revision: 'g2',
        },
      };
      return sources.gitlab;
    },
    removeGitLab: async (expected_revision): Promise<GitLabSourceStatus> => {
      calls.push({method: 'removeGitLab', args: [expected_revision]});
      sources = {
        ...sources,
        gitlab: {
          ...sources.gitlab,
          configured: false,
          instance_url: null,
          resource_revision: 'g3',
        },
      };
      return sources.gitlab;
    },
    checkGitLab: async () => ({ok: true, account: {username: 'aistratov'}}),
    confirmGitLabReview: async () => ({}),
    configureGitLabWatch: async ({enabled, url, expected_revision}) => {
      calls.push({method: 'configureGitLabWatch', args: [enabled, url, expected_revision]});
      sources = {
        ...sources,
        gitlab: {
          ...sources.gitlab,
          watch: {available: true, enabled, url, resource_revision: 'w2'},
        },
      };
      return sources.gitlab;
    },
    saveJira: async (input): Promise<JiraSourceStatus> => {
      calls.push({method: 'saveJira', args: [input]});
      sources = {
        ...sources,
        jira: {
          ...sources.jira,
          configured: Boolean(input.base_url && (input.token || sources.jira.token_configured)),
          token_configured: Boolean(input.token || sources.jira.token_configured),
          base_url: input.base_url,
          ca_file: input.ca_file,
          poll_jql: input.poll_jql,
          poll_interval_seconds: input.poll_interval_seconds,
          settings_revision: 's2',
          token_revision: input.token ? 'j2' : sources.jira.token_revision,
        },
      };
      return sources.jira;
    },
    removeJiraToken: async () => {
      sources = {
        ...sources,
        jira: {
          ...sources.jira,
          configured: false,
          token_configured: false,
          token_revision: 'j3',
        },
      };
      return sources.jira;
    },
    checkJira: async () => ({ok: true, account: 'Андрей'}),
    pollJiraNow: async () => {
      cards = [
        {
          suggestion_id: 'jira-1',
          title: 'SIG-1692: миграция users',
          summary: 'Критичный приоритет Blocker.',
          why_now: 'Блокер в Jira',
          urgency: 'urgent',
          source_kind: 'jira',
          project_key: 'sig',
          actions: [{kind: 'open_url', label: 'Открыть SIG-1692', url: 'https://jira.example/browse/SIG-1692'}],
        },
      ];
      return {
        poll: {polled: 1, published: 1, skipped_done: 0},
        feed: {presence_state: 'attention', quiet_until: null, total_open: 1, cards},
      };
    },
    actionGate: async (input: ActionGateRequest): Promise<ActionGateResponse> => {
      calls.push({method: 'actionGate', args: [input]});
      if (input.operation === 'preview') {
        const text = input.body ?? `Реакция ${input.emoji}`;
        return {
          status: 'preview',
          policy_mode: 'confirm',
          executed: false,
          draft: {
            preview_token: 'ag_tok_1',
            content_hash: 'a'.repeat(64),
            revision: 1,
            source_kind: input.source_kind,
            action_kind: input.action_kind,
            project_key: input.project_key ?? 'SIG',
            target: input.target,
            target_label: input.source_kind === 'jira' ? `Jira ${input.target}` : 'MR !901',
            action_label: input.action_kind === 'mr_react' ? 'Реакция в MR' : 'Комментарий',
            preview_text: text,
            payload: input.emoji ? {emoji: input.emoji} : {body: text},
            created_at: '2026-11-28T10:00:00Z',
            expires_at: '2026-11-28T10:05:00Z',
            ttl_seconds: 300,
          },
          critic: null,
          escalation_reason: null,
          receipt: null,
        };
      }
      if (input.operation === 'rewrite') {
        return {
          status: 'preview',
          policy_mode: 'confirm',
          executed: false,
          draft: {
            preview_token: 'ag_tok_2',
            content_hash: 'b'.repeat(64),
            revision: 2,
            source_kind: input.source_kind,
            action_kind: input.action_kind,
            project_key: input.project_key ?? 'SIG',
            target: input.target,
            target_label: input.source_kind === 'jira' ? `Jira ${input.target}` : 'MR !901',
            action_label: 'Комментарий',
            preview_text: 'Короткий пересобранный текст',
            payload: {body: 'Короткий пересобранный текст'},
            created_at: '2026-11-28T10:01:00Z',
            expires_at: '2026-11-28T10:06:00Z',
            ttl_seconds: 300,
          },
          critic: null,
          escalation_reason: null,
          receipt: null,
        };
      }
      if (input.operation === 'confirm') {
        return {
          status: 'executed',
          policy_mode: 'confirm',
          executed: true,
          draft: null,
          critic: null,
          escalation_reason: null,
          receipt: {status: 'ok', comment_id: 'c-42'},
        };
      }
      return {
        status: 'cancelled',
        policy_mode: 'confirm',
        executed: false,
        draft: null,
        critic: null,
        escalation_reason: null,
        receipt: null,
      };
    },
    mutateCard: async (suggestionId, action) => {
      calls.push({method: 'mutateCard', args: [suggestionId, action]});
      cards = cards.filter(c => c.suggestion_id !== suggestionId);
    },
    sendFeedback: async (suggestionId, verdict, note) => {
      calls.push({method: 'sendFeedback', args: [suggestionId, verdict, note]});
      if ((verdict === 'noise' || verdict === 'wrong') && note) {
        const ruleId = `cand-${rules.length + 1}`;
        rules.push({
          rule_id: ruleId,
          scope_kind: 'global',
          text: note,
          enabled: false,
        });
        return {rule_id: ruleId};
      }
      return {};
    },
    setQuiet: async (minutes) => {
      quietUntil = minutes > 0 ? new Date(Date.now() + minutes * 60_000).toISOString() : null;
      return {quiet_until: quietUntil};
    },
    listRules: async () => rules,
    toggleRule: async (ruleId, enabled) => {
      rules = rules.map(r => (r.rule_id === ruleId ? {...r, enabled} : r));
      const found = rules.find(r => r.rule_id === ruleId);
      if (!found) {
        throw new Error('rule not found');
      }
      return found;
    },
    upsertRule: async (input) => {
      calls.push({method: 'upsertRule', args: [input]});
      const created: ContextRule = {
        rule_id: `manual-${rules.length + 1}`,
        scope_kind: input.scope_kind,
        project_key: input.project_key ?? null,
        text: input.text,
        source: 'owner',
        enabled: input.enabled ?? true,
      };
      rules = [created, ...rules];
      return created;
    },
    savePrefs: async changes => {
      const prefs = {...baseState.prefs, ...changes, quiet_until: quietUntil};
      baseState.prefs = prefs;
      if (changes.autostart !== undefined) baseState.autostart_enabled = changes.autostart;
      if (changes.hotkey !== undefined) {
        baseState.hotkey = {
          requested: prefs.hotkey,
          active: prefs.hotkey === 'F12' ? null : prefs.hotkey,
          conflict: prefs.hotkey === 'F12' ? 'Сочетание F12 занято' : null,
        };
      }
      return {prefs, hotkey: baseState.hotkey, autostart_enabled: baseState.autostart_enabled};
    },
    listThemes: async (): Promise<ThemeCatalogResponse> => ({
      host_os: 'macos',
      themes_dir: '/tmp/serafima-themes',
      custom_themes: [],
      omarchy: {
        theme_name: null,
        detected: false,
        appearance: 'dark',
        tokens: {},
        preview_swatches: [],
      },
    }),
    importTheme: async (rawJson): Promise<CustomThemePack> => JSON.parse(rawJson) as CustomThemePack,
    deleteTheme: async () => ({
      host_os: 'macos',
      themes_dir: '/tmp/serafima-themes',
      custom_themes: [],
      omarchy: {
        theme_name: null,
        detected: false,
        appearance: 'dark',
        tokens: {},
        preview_swatches: [],
      },
    }),
    openThemesDir: async () => {
      calls.push({method: 'openThemesDir', args: []});
    },
    micDevices: async () => ['Built-in Mic', 'USB Headset'],
    micStart: async () => {
      calls.push({method: 'micStart', args: []});
      return 1;
    },
    micCancel: async () => {
      calls.push({method: 'micCancel', args: []});
    },
    micStopAndTranscribe: async (_session, language = 'ru') => {
      calls.push({method: 'micStopAndTranscribe', args: [language]});
      return {status: 'ok', text: 'Проверь SIG-1692'};
    },
    openSettings: async (tab) => {
      calls.push({method: 'openSettings', args: [tab]});
    },
    closeSettings: async () => {
      calls.push({method: 'closeSettings', args: []});
    },
    getDiagnostics: async () => [],
    openUrl: async (url) => {
      calls.push({method: 'openUrl', args: [url]});
    },
    hide: async () => {
      calls.push({method: 'hide', args: []});
    },
    setPinned: async (pinned) => {
      calls.push({method: 'setPinned', args: [pinned]});
    },
    textSnapshot: async () => ({connected: true, default_conversation_id: 'default'}),
    textSubmit: async (conversationId, text) => {
      calls.push({method: 'textSubmit', args: [conversationId, text]});
      return {local_id: 'loc-1'};
    },
    textCancel: async (conversationId, turnId) => {
      calls.push({method: 'textCancel', args: [conversationId, turnId]});
    },
    textRetry: async () => {},
    textDiscard: async () => {},
    textReadTurn: async (_cid, turnId) => turnById[turnId] ?? null,
    onEvent: async (handler) => {
      eventHandler = handler;
      return () => {
        eventHandler = null;
      };
    },
    ...overrides,
  };

  return {
    transport,
    calls,
    setCards(next: SuggestionCard[]) {
      cards = next;
    },
    setSources(next: SourceFixture) {
      sources = next;
    },
    setTurn(record: TextTurnRecord) {
      turnById[record.turn_id] = record;
    },
    emit(name: string, payload: unknown) {
      eventHandler?.(name, payload);
    },
  };
}
