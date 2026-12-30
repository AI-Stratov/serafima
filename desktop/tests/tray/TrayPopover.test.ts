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
import type {ActionGateRequest, SuggestionCard} from '../../front/src/tray/types';
import {makeMockTransport} from './mockTransport';

async function renderPopover(controller: TrayController): Promise<string> {
  const app = createSSRApp(TrayPopover, {controller});
  return await renderToString(app);
}

async function renderSettings(controller: TrayController): Promise<string> {
  const app = createSSRApp(SettingsWindow, {controller});
  return await renderToString(app);
}

describe('TrayController, TrayPopover, and SettingsWindow', () => {
  it('shows the first three suggestions in feed order across sources and refreshes an existing incident', async () => {
    const mock = makeMockTransport();
    const cards = ['sentry', 'caldav', 'telegram', 'jira'].map((source, i): SuggestionCard => ({
      suggestion_id: String(i), source_kind: source, title: `Card ${i}`,
      summary: 'Первый сигнал', why_now: 'Обновление', urgency: 'normal',
    }));
    mock.setCards(cards);
    const controller = new TrayController(mock.transport);
    await controller.init();
    const html = await renderPopover(controller);
    expect(html).toContain('Sentry');
    expect(html).toContain('Календарь');
    expect(html).toContain('Telegram');
    expect(html).not.toContain('Card 3');
    await controller.handleEvent('tray://feed', {
      cards: [{...cards[0], summary: '18 событий'}, ...cards.slice(1)], presence_state: 'attention',
    });
    const updated = await renderPopover(controller);
    expect(updated).toContain('18 событий');
    expect(updated.match(/class="tray-card-title"/g)).toHaveLength(3);
    controller.dispose();
  });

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
    expect(html).toContain('Здесь появятся записи из подключённых сервисов');
    expect(html).toContain('Открыть подключения');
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
    expect(sourcesHtml).toContain('Подключения');
    expect(sourcesHtml).toContain('Jira Server / Data Center');
    expect(sourcesHtml).toContain('Подключён');

    await controller.saveJira({
      base_url: 'https://jira.corp.local',
      poll_jql: 'project = SIG',
      poll_interval_seconds: 300,
      ca_file: null,
      token: 'pat-jira-1',
    });
    expect(controller.state.sources?.jira?.configured).toBe(true);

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
    expect(partialCtrl.state.sources?.jira?.settings_revision).toBe('s9');
    partialCtrl.dispose();
    controller.dispose();
  });

  it('submits prompt, supports stop while thinking, renders answer, and preserves draft on failure', async () => {
    const mock = makeMockTransport({
      textSnapshot: async () => ({
        connected: true,
        commands: [{local_id: 'loc-1', state: 'confirmed', receipt: {turn_id: 'turn-1'}}],
      }),
    });
    mock.setTurn({turn_id: 'turn-1', state: 'queued'});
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

    mock.setTurn({
      turn_id: 'turn-1',
      state: 'answered',
      prompt: 'Что горит по !901?',
      reply: {
        reply_id: 'rep-1',
        text: '**Риск:** LOCK TABLE в миграции.',
      },
    });
    await controller.pollActiveTurn();
    expect(controller.state.presence).toBe('idle');
    expect(controller.state.reply?.text).toContain('LOCK TABLE');

    const replyHtml = await renderPopover(controller);
    expect(replyHtml).toContain('Риск:');
    expect(replyHtml).toContain('LOCK TABLE');
    expect(replyHtml).toContain('aria-label="Скрыть ответ"');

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
    expect(draftHtml).toContain('Отмена');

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
        degraded_reason: 'jira_unavailable',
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
    expect(controller.state.degradedReason).toBe('jira_unavailable');
    const html = await renderPopover(controller);
    expect(html).toContain('Проблема с источником: Jira временно недоступна');
    expect(html).toContain('На час');
    expect(html).toContain('Готово');

    await controller.actOnCard('sug-d1', 'snooze', 60);
    expect(mock.calls.some(c => c.method === 'mutateCard' && c.args[1] === 'snooze')).toBe(true);

    await controller.startVoiceInput();
    expect(controller.state.micRecording).toBe(true);
    await controller.stopAndTranscribeVoice();
    expect(controller.state.micRecording).toBe(false);
    expect(controller.state.draft).toBe('Проверь SIG-1692');
    expect(mock.calls.some(c => c.method === 'textSubmit')).toBe(false);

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
    ).toBe('Проверь сертификат и ключ сервера Стакчана');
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
      await tauriTransport.savePrefs({theme: 'dark'});
      await tauriTransport.savePrefs({mic_device: null});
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
      expect(invoked[3]).toEqual({cmd: 'ui_tray_save_prefs', args: {input: {theme: 'dark'}}});
      expect(invoked[4]).toEqual({cmd: 'ui_tray_save_prefs', args: {input: {mic_device: null}}});
    } finally {
      delete (globalThis as unknown as {window?: unknown}).window;
    }
  });

  it('renders retry and discard controls for blockedPrompt and retry banner for textPollError', async () => {
    const mock = makeMockTransport();
    const controller = new TrayController(mock.transport);
    await controller.init();

    controller.state.blockedPrompt = {message: 'Не удалось отправить', action: null};
    const blockedHtml = await renderPopover(controller);
    expect(blockedHtml).toContain('Не удалось отправить');
    expect(blockedHtml).toContain('Повторить');
    expect(blockedHtml).toContain('Сбросить');
    expect(blockedHtml).not.toContain('disabled');

    controller.state.blockedPrompt = {message: 'Повторяем отправку', action: 'retry'};
    const busyHtml = await renderPopover(controller);
    expect(busyHtml).toContain('disabled');

    controller.state.blockedPrompt = null;
    controller.state.textPollError = 'Сервер временно недоступен';
    const pollErrHtml = await renderPopover(controller);
    expect(pollErrHtml).toContain('Не удалось обновить статус ответа.');
    expect(pollErrHtml).toContain('Сервер временно недоступен');
    expect(pollErrHtml).toContain('Повторить');

    controller.dispose();
  });
});
