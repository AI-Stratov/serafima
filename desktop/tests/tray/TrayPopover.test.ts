import {describe, expect, it} from 'vitest';
import {createSSRApp} from 'vue';
import {renderToString} from 'vue/server-renderer';
import SettingsWindow from '../../front/src/tray/SettingsWindow.vue';
import TrayPopover from '../../front/src/tray/TrayPopover.vue';
import {
  createTauriTrayTransport,
  DEFAULT_HOTKEY,
  formatError,
  initialTrayState,
  TrayController,
} from '../../front/src/tray/client';
import {
  clearLocalDiagnostics,
  formatDegradedReason,
  getLocalDiagnostics,
} from '../../front/src/tray/errors';
import {formatSourceLabel} from '../../front/src/tray/presence';
import type {
  ActionGateRequest,
  ActionGateResponse,
  ContextRule,
  GitLabSourceStatus,
  JiraSourceStatus,
  SourcesStatus,
  SuggestionCard,
  TextTurnRecord,
  TrayFeedResponse,
  TrayRuntimeState,
  TrayTransport,
} from '../../front/src/tray/types';

function makeMockTransport(overrides: Partial<TrayTransport> = {}) {
  const calls: Array<{method: string; args: unknown[]}> = [];
  let cards: SuggestionCard[] = [];
  let quietUntil: string | null = null;
  let sources: SourcesStatus = {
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
  let history: TextTurnRecord[] = [];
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
    savePrefs: async (prefs) => ({
      prefs: {
        ...prefs,
        quiet_until: quietUntil,
        widget_enabled: prefs.widget_enabled ?? false,
        mic_device: prefs.mic_device ?? null,
      },
      hotkey: {
        requested: prefs.hotkey,
        active: prefs.hotkey === 'F12' ? null : prefs.hotkey,
        conflict: prefs.hotkey === 'F12' ? 'Сочетание F12 занято' : null,
      },
      autostart_enabled: prefs.autostart,
    }),
    micDevices: async () => ['Built-in Mic', 'USB Headset'],
    micStart: async () => {
      calls.push({method: 'micStart', args: []});
    },
    micCancel: async () => {
      calls.push({method: 'micCancel', args: []});
    },
    micStopAndTranscribe: async (language = 'ru') => {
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
    textReadHistory: async () => history,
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
    setSources(next: SourcesStatus) {
      sources = next;
    },
    setHistory(next: TextTurnRecord[]) {
      history = next;
    },
    setTurn(record: TextTurnRecord) {
      turnById[record.turn_id] = record;
    },
    emit(name: string, payload: unknown) {
      eventHandler?.(name, payload);
    },
  };
}

async function renderPopover(controller: TrayController): Promise<string> {
  const app = createSSRApp(TrayPopover, {controller});
  return await renderToString(app);
}

async function renderSettings(controller: TrayController): Promise<string> {
  const app = createSSRApp(SettingsWindow, {controller});
  return await renderToString(app);
}

describe('TrayController, TrayPopover, and SettingsWindow', () => {
  it('keeps TrayPopover clean without embedded settings and delegates settings to separate Tauri window', async () => {
    expect(DEFAULT_HOTKEY).toBe('Alt+Space');
    const mock = makeMockTransport();
    mock.setSources({
      gitlab: {
        available: true,
        configured: false,
        instance_url: null,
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
    });
    const controller = new TrayController(mock.transport);
    await controller.init();

    const html = await renderPopover(controller);
    expect(html).toContain('Подключи GitLab или Jira');
    expect(html).toContain('Настроить источники');
    expect(html).not.toContain('Jira Server / Data Center');
    expect(html).not.toContain('tray-tabs');
    expect(html).not.toContain('thinking');
    expect(html).not.toContain('reasoning');
    expect(html).not.toContain('Модель');

    await controller.openSettings('sources');
    expect(mock.calls.some(c => c.method === 'openSettings' && c.args[0] === 'sources')).toBe(true);

    // Popover still never embeds settings even after openSettings()
    const afterOpenHtml = await renderPopover(controller);
    expect(afterOpenHtml).not.toContain('Jira Server / Data Center');
    expect(afterOpenHtml).not.toContain('Токен доступа (PAT)');
    controller.dispose();
  });

  it('renders SettingsWindow standalone with sources, general tab, version, and rules', async () => {
    const mock = makeMockTransport();
    const controller = new TrayController(mock.transport);
    await controller.initSettings('sources');

    const sourcesHtml = await renderSettings(controller);
    expect(sourcesHtml).toContain('Настройки Серафимы');
    expect(sourcesHtml).toContain('Источники');
    expect(sourcesHtml).toContain('Jira Server / Data Center');
    expect(sourcesHtml).toContain('Подключён');

    await controller.saveJira({
      base_url: 'https://jira.corp.local',
      poll_jql: 'project = SIG',
      poll_interval_seconds: 300,
      ca_file: null,
      token: 'pat-jira-1',
    });
    expect(controller.state.sources?.jira.configured).toBe(true);

    const pollOut = await controller.pollJiraNow();
    expect(pollOut.published).toBe(1);
    expect(controller.state.cards[0]?.source_kind).toBe('jira');

    await controller.sendFeedback('sug-1', 'noise', 'Игнорируй форматирование в старых миграциях');
    await controller.loadRules();
    const createdRule = controller.state.rules[1]!;
    expect(createdRule.enabled).toBe(false);

    const addedRule = await controller.addRule({
      scope_kind: 'project',
      project_key: 'web',
      text: 'Не шуми по автоген-клиенту OpenAPI',
    });
    expect(addedRule.enabled).toBe(true);
    expect(controller.state.rules[0]?.project_key).toBe('web');

    await controller.handleEvent('tray://settings-tab', {tab: 'general'});
    const generalHtml = await renderSettings(controller);
    expect(generalHtml).toContain('0.3.0-beta.3 (abc1234)');
    expect(generalHtml).toContain('Диагностика связи');

    // Partial saveJira failure must resync sources so settings_revision is never left stale
    const partialMock = makeMockTransport({
      saveJira: async () => {
        throw new Error('token rejected');
      },
      getSources: async () => ({
        ...(await mock.transport.getSources()),
        jira: {
          available: true,
          managed: true,
          configured: false,
          token_configured: false,
          base_url: 'https://jira.corp.local',
          ca_file: null,
          poll_jql: '',
          poll_interval_seconds: 300,
          token_revision: 'j1',
          settings_revision: 's9',
          error: null,
        },
      }),
    });
    const partialCtrl = new TrayController(partialMock.transport);
    await partialCtrl.initSettings('sources');
    await expect(
      partialCtrl.saveJira({
        base_url: 'https://jira.corp.local',
        poll_jql: '',
        poll_interval_seconds: 300,
        ca_file: null,
        token: 'bad',
      }),
    ).rejects.toThrow('token rejected');
    expect(partialCtrl.state.sources?.jira.settings_revision).toBe('s9');
    partialCtrl.dispose();
    controller.dispose();
  });

  it('submits prompt, supports stop while thinking, renders answer, and preserves draft on failure', async () => {
    const mock = makeMockTransport();
    mock.setHistory([
      {
        turn_id: 'turn-1',
        state: 'running',
        prompt: 'Что горит по !901?',
      },
    ]);
    mock.setTurn({
      turn_id: 'turn-1',
      state: 'answered',
      prompt: 'Что горит по !901?',
      reply: {
        reply_id: 'rep-1',
        text: '**Риск:** LOCK TABLE в миграции.',
      },
    });
    const controller = new TrayController(mock.transport);
    await controller.init();

    controller.state.draft = 'Что горит по !901?';
    await controller.submitPrompt();
    expect(controller.state.presence).toBe('thinking');
    expect(controller.state.activeTurnId).toBe('turn-1');

    const thinkingHtml = await renderPopover(controller);
    expect(thinkingHtml).toContain('Остановить');

    await controller.cancelPrompt();
    expect(mock.calls.some(c => c.method === 'textCancel')).toBe(true);

    await controller.pollActiveTurn();
    expect(controller.state.presence).toBe('idle');
    expect(controller.state.reply?.text).toContain('LOCK TABLE');

    const replyHtml = await renderPopover(controller);
    expect(replyHtml).toContain('Риск:');
    expect(replyHtml).toContain('LOCK TABLE');
    expect(replyHtml).toContain('Понятно');

    const failMock = makeMockTransport({
      textSubmit: async () => {
        throw new Error('offline');
      },
    });
    const failCtrl = new TrayController(failMock.transport, initialTrayState());
    failCtrl.state.draft = 'Не потеряй черновик';
    await failCtrl.submitPrompt();
    expect(failCtrl.state.draft).toBe('Не потеряй черновик');
    expect(failCtrl.state.error).toBe('Нет связи с сервером - проверь подключение');

    controller.dispose();
    failCtrl.dispose();
  });

  it('surfaces hotkey conflicts without throwing and links to settings window', async () => {
    const mock = makeMockTransport();
    const controller = new TrayController(mock.transport);
    await controller.init();

    await controller.savePrefs({
      hotkey: 'F12',
      sound_enabled: true,
      autostart: false,
      theme: 'dark',
    });
    expect(controller.state.hotkey.conflict).toContain('F12');
    const html = await renderPopover(controller);
    expect(html).toContain('Сочетание F12 занято');
    expect(html).toContain('Настроить');
    controller.dispose();
  });

  it('runs Action Gate preview, rewrite, confirm, and cancel flows via TrayController', async () => {
    const mock = makeMockTransport();
    const card: SuggestionCard = {
      suggestion_id: 'jira-card-1',
      title: 'SIG-1692: миграция users',
      summary: 'Высокий приоритет',
      why_now: 'Блокер',
      urgency: 'urgent',
      source_kind: 'jira',
      project_key: 'SIG',
      evidence_links: [{label: 'SIG-1692', url: 'https://jira.example/browse/SIG-1692'}],
    };
    const controller = new TrayController(mock.transport);
    await controller.init();

    await controller.previewCardComment(card, 'Посмотрю сегодня вечером');
    expect(controller.state.actionDraft?.response.draft?.preview_token).toBe('ag_tok_1');
    expect(mock.calls.some(c => c.method === 'setPinned' && c.args[0] === true)).toBe(true);

    const draftHtml = await renderPopover(controller);
    expect(draftHtml).toContain('Jira SIG-1692');
    expect(draftHtml).toContain('Посмотрю сегодня вечером');
    expect(draftHtml).toContain('Отправить');
    expect(draftHtml).toContain('Отменить');

    await controller.rewriteActionDraft('короче');
    expect(controller.state.actionDraft?.response.draft?.preview_token).toBe('ag_tok_2');
    expect(controller.state.actionDraft?.response.draft?.content_hash).toBe('b'.repeat(64));

    await controller.confirmActionDraft();
    expect(controller.state.actionDraft).toBeNull();
    expect(controller.state.notice).toContain('Комментарий отправлен');
    const confirmCall = mock.calls.find(
      c => c.method === 'actionGate' && (c.args[0] as ActionGateRequest).operation === 'confirm',
    );
    expect(confirmCall?.args[0]).toMatchObject({
      operation: 'confirm',
      preview_token: 'ag_tok_2',
      content_hash: 'b'.repeat(64),
    });

    await controller.previewCardComment(card, 'Другой текст');
    await controller.cancelActionDraft();
    expect(controller.state.actionDraft).toBeNull();
    expect(
      mock.calls.some(
        c => c.method === 'actionGate' && (c.args[0] as ActionGateRequest).operation === 'cancel',
      ),
    ).toBe(true);
    controller.dispose();
  });

  it('surfaces degraded state, supports card snooze/done actions, local_id match, and voice draft insert', async () => {
    const mock = makeMockTransport({
      getFeed: async () => ({
        presence_state: 'degraded',
        degraded_reason: 'Jira недоступна',
        quiet_until: null,
        total_open: 1,
        cards: [
          {
            suggestion_id: 'sug-d1',
            title: 'SIG-1700: таймаут',
            summary: 'Таймаут интеграции.',
            why_now: 'Высокий приоритет',
            urgency: 'normal',
            source_kind: 'jira',
          },
        ],
      }),
    });
    const controller = new TrayController(mock.transport);
    await controller.init();
    expect(controller.state.presence).toBe('degraded');
    expect(controller.state.degradedReason).toBe('Jira недоступна');
    const html = await renderPopover(controller);
    expect(html).toContain('Проблема с источником: Jira недоступна');
    expect(html).toContain('1ч');
    expect(html).toContain('Готово');

    await controller.actOnCard('sug-d1', 'snooze', 60);
    expect(mock.calls.some(c => c.method === 'mutateCard' && c.args[1] === 'snooze')).toBe(true);

    await controller.startVoiceInput();
    expect(controller.state.micRecording).toBe(true);
    await controller.stopAndTranscribeVoice();
    expect(controller.state.micRecording).toBe(false);
    expect(controller.state.draft).toBe('Проверь SIG-1692');
    expect(mock.calls.some(c => c.method === 'textSubmit')).toBe(false);

    mock.setHistory([
      {
        turn_id: 'turn-old',
        state: 'answered',
        prompt: 'Старый вопрос',
        reply: {reply_id: 'rep-old', text: 'Старый ответ'},
        trigger: {kind: 'user_input', input_id: 'in-old'},
      },
    ]);
    controller.state.draft = 'Новый вопрос';
    await controller.submitPrompt();
    expect(controller.state.reply).toBeNull();
    expect(controller.state.presence).toBe('thinking');

    mock.setTurn({
      turn_id: 'turn-new',
      state: 'answered',
      prompt: 'Новый вопрос',
      reply: {reply_id: 'rep-new', text: 'Свежий ответ'},
    });
    await controller.handleEvent('ui://text-event', {
      kind: 'confirmed',
      local_id: 'loc-1',
      receipt: {turn_id: 'turn-new'},
    });
    expect(controller.state.reply?.text).toBe('Свежий ответ');
    controller.dispose();
  });

  it('maps raw transport, timeout, source, and Action Gate errors to human Russian copy and logs diagnostics', async () => {
    clearLocalDiagnostics();
    expect(
      formatError({
        code: 'hello_rejected',
        message: "hello: server_id '2ce7a1' вместо 'a0c2f9'",
      }),
    ).toBe('Ответил другой сервер Серафимы - проверь настройки подключения');
    expect(formatError(new Error('duplicate rpc_id 42 in session'))).toContain(
      'Сбой обмена с сервером',
    );
    expect(formatError(new Error('request timed out after 15s (ETIMEDOUT)'))).toBe(
      'Сервер не ответил вовремя - попробуй ещё раз',
    );
    expect(formatError(new Error('HTTP 503 Service Unavailable'))).toBe(
      'Сервис временно недоступен - попробуй чуть позже',
    );
    expect(formatError({code: 'jira_auth_failed', message: 'HTTP 401 Bearer secret-tok-123'})).toContain(
      'Jira отклонила токен',
    );
    expect(formatError({code: 'preview_token_expired', message: 'token expired'})).toContain(
      'Черновик устарел',
    );
    expect(formatError({code: 'content_hash_mismatch', message: 'sha256 mismatch'})).toContain(
      'Текст черновика изменился',
    );
    expect(formatDegradedReason('gitlab_timeout')).toBe(
      'GitLab не ответил вовремя - проверь доступность сервера',
    );
    expect(formatDegradedReason('custom_backend_fault')).toBe(
      'Источник временно недоступен - проверь настройки подключения',
    );
    expect(
      formatError({
        code: 'stackchan_tls_config',
        message: 'Для Стакчана требуются TLS-сертификат и ключ (cert_env/key_env)',
      }),
    ).toContain('cert_env/key_env');
    expect(
      formatError({
        code: 'jira_tls_config',
        message: 'Не удалось прочитать /etc/ssl/certs/corp-ca.pem',
      }),
    ).toBe('Не удалось прочитать PEM-сертификат CA для Jira на сервере');
    expect(formatSourceLabel('confluence')).toBe('Confluence');

    const diags = getLocalDiagnostics();
    expect(diags.length).toBeGreaterThanOrEqual(5);
    // Secrets must be redacted in diagnostics
    const authDiag = diags.find(d => d.code === 'jira_auth_failed');
    expect(authDiag?.detail).not.toContain('secret-tok-123');
    expect(authDiag?.detail).toContain('[redacted]');
    // No em-dashes in user-facing error copy
    for (const sample of [
      formatError({code: 'hello_rejected', message: 'hello: server_id x'}),
      formatError({code: 'preview_token_expired', message: 'expired'}),
      formatError(new Error('Connection refused')),
    ]) {
      expect(sample).not.toMatch(/[\u2014\u2013]/);
    }

    const disconnectMock = makeMockTransport({
      getState: async () => ({
        server_id: 'srv',
        presence: 'offline',
        connected: false,
        prefs: {
          hotkey: DEFAULT_HOTKEY,
          sound_enabled: false,
          autostart: false,
          theme: 'auto',
          quiet_until: null,
        },
        hotkey: {requested: DEFAULT_HOTKEY, active: DEFAULT_HOTKEY, conflict: null},
        autostart_enabled: false,
      }),
      textSnapshot: async () => ({connected: false}),
      getFeed: async () => {
        throw {code: 'disconnected', message: 'connect: Connection refused'};
      },
    });
    const offlineCtrl = new TrayController(disconnectMock.transport);
    await offlineCtrl.init();
    expect(offlineCtrl.state.presence).toBe('offline');
    expect(offlineCtrl.state.error).toBeNull();
    offlineCtrl.dispose();

    const invoked: Array<{cmd: string; args?: Record<string, unknown>}> = [];
    (globalThis as unknown as {window?: unknown}).window = {
      __TAURI__: {
        core: {
          invoke: async (cmd: string, args?: Record<string, unknown>) => {
            invoked.push({cmd, args});
            return {};
          },
        },
        event: {listen: async () => () => {}},
      },
    };
    try {
      const tauriTransport = createTauriTrayTransport();
      await tauriTransport.openSettings?.('general');
      await tauriTransport.actionGate?.({
        source_kind: 'jira',
        action_kind: 'issue_comment',
        operation: 'preview',
        target: 'SIG-1',
        body: 'Тест',
      });
      await tauriTransport.saveJira({
        base_url: 'https://jira.local',
        poll_jql: 'project = SIG',
        poll_interval_seconds: 300,
        ca_file: null,
        settings_revision: 's1',
        token: 'sec',
        token_revision: 'j1',
      });
      await tauriTransport.savePrefs({
        hotkey: DEFAULT_HOTKEY,
        sound_enabled: false,
        autostart: false,
        theme: 'dark',
      });
      expect(invoked[0]).toEqual({cmd: 'ui_tray_open_settings', args: {tab: 'general'}});
      expect(invoked[1]).toEqual({
        cmd: 'ui_tray_action_gate',
        args: {
          input: {
            source_kind: 'jira',
            action_kind: 'issue_comment',
            operation: 'preview',
            target: 'SIG-1',
            body: 'Тест',
          },
        },
      });
      expect(invoked[2]?.cmd).toBe('ui_tray_jira_save');
      expect(invoked[3]?.cmd).toBe('ui_tray_save_prefs');
    } finally {
      delete (globalThis as unknown as {window?: unknown}).window;
    }
  });
});
