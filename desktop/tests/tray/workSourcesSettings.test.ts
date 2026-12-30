// @vitest-environment happy-dom
import {flushPromises, mount} from '@vue/test-utils';
import {describe, expect, it, vi} from 'vitest';
import MailCalendarSettingsSection from '../../front/src/tray/MailCalendarSettingsSection.vue';
import SentrySettingsSection from '../../front/src/tray/SentrySettingsSection.vue';
import TelegramSettingsSection from '../../front/src/tray/TelegramSettingsSection.vue';
import {TrayController} from '../../front/src/tray/client';
import {
  formatMailCalendarCheckMessage,
  formatSentryCheckMessage,
} from '../../front/src/tray/workSourcesClient';
import type {
  MailCalendarSourceStatus,
  SentrySourceStatus,
  SourcesStatus,
  TelegramFullSourceStatus,
  TrayTransport,
} from '../../front/src/tray/types';

function makeSentrySource(patch: Partial<SentrySourceStatus> = {}): SentrySourceStatus {
  return {
    available: true,
    managed: true,
    configured: true,
    token_configured: true,
    base_url: 'https://sentry.example.org',
    ca_file: null,
    organization: 'acme',
    projects: ['api'],
    poll_interval_seconds: 300,
    write_enabled: false,
    token_revision: 'n2',
    settings_revision: 's2',
    error: null,
    ...patch,
  };
}

function makeMailCalendarSource(
  patch: Partial<MailCalendarSourceStatus> = {},
): MailCalendarSourceStatus {
  return {
    available: true,
    managed: true,
    configured: true,
    caldav_configured: true,
    imap_configured: false,
    token_configured: true,
    caldav_enabled: true,
    caldav_url: 'https://cal.example.org/dav',
    caldav_username: 'alice',
    imap_enabled: false,
    imap_host: null,
    imap_port: 993,
    imap_use_ssl: true,
    imap_username: null,
    imap_folder: 'INBOX',
    important_senders: [],
    meeting_lead_minutes: 30,
    poll_interval_seconds: 300,
    ca_file: null,
    token_revision: 'm2',
    settings_revision: 's2',
    error: null,
    ...patch,
  };
}

function makeTelegramSource(
  patch: Partial<TelegramFullSourceStatus> = {},
): TelegramFullSourceStatus {
  return {
    available: true,
    managed: true,
    read_only: true,
    configured: true,
    token_configured: true,
    api_hash_configured: true,
    session_configured: true,
    api_id: 123456,
    session_backend: 'sqlite',
    session_name: 'serafima_readonly',
    backend_dsn_configured: false,
    poll_interval_seconds: 0,
    mention_handles: ['@alice'],
    allowed_chats: [{chat_id: '-100123456', title: 'Ops', mode: 'urgent'}],
    token_revision: 't2',
    settings_revision: 's2',
    ...patch,
  };
}

describe('Work sources settings UI sections', () => {
  it('SentrySettingsSection saves settings, explains write_enabled separation, and renders honest scopes', async () => {
    const source = makeSentrySource();
    const save = vi.fn(async input => ({...source, ...input, settings_revision: 's3'}));
    const removeToken = vi.fn(async () => ({...source, configured: false, token_configured: false}));
    const check = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        account: 'dev@example.org',
        scopes: ['event:read', 'project:read'],
        scopes_known: true,
        has_event_read: true,
        has_event_write: false,
        write_enabled: false,
        write_ready: false,
      })
      .mockResolvedValueOnce({
        ok: true,
        account: 'dev@example.org',
        scopes: [],
        scopes_known: false,
        has_event_read: null,
        has_event_write: null,
        write_enabled: false,
        write_ready: false,
      });
    const pollNow = vi.fn(async () => ({polled: 3, published: 1}));

    const wrapper = mount(SentrySettingsSection, {
      props: {source, save, removeToken, check, pollNow},
    });

    expect(wrapper.text()).toContain('write_enabled');
    expect(wrapper.text()).toContain('scopes');

    await wrapper.find('input[placeholder="backend, frontend"]').setValue('api, web');
    const writeCheckbox = wrapper.find('input[type="checkbox"]');
    await writeCheckbox.setValue(true);
    await wrapper.find('input[type="password"]').setValue('sntryu_new_tok');

    await wrapper.findAll('button').find(b => b.text() === 'Сохранить')!.trigger('click');
    await flushPromises();

    expect(save).toHaveBeenCalledWith({
      base_url: 'https://sentry.example.org',
      organization: 'acme',
      projects: ['api', 'web'],
      poll_interval_seconds: 300,
      write_enabled: true,
      ca_file: null,
      token: 'sntryu_new_tok',
    });

    await wrapper.findAll('button').find(b => b.text() === 'Проверить')!.trigger('click');
    await flushPromises();
    expect(wrapper.get('[data-testid="sentry-scopes-report"]').text()).toContain('event:read');
    expect(wrapper.get('[data-testid="sentry-scopes-report"]').text()).toContain('отсутствует');

    await wrapper.findAll('button').find(b => b.text() === 'Проверить')!.trigger('click');
    await flushPromises();
    expect(wrapper.get('[data-testid="sentry-scopes-report"]').text()).toContain('scopes_known=false');

    await wrapper.findAll('button').find(b => b.text() === 'Обновить сейчас')!.trigger('click');
    await flushPromises();
    expect(pollNow).toHaveBeenCalledTimes(1);
    expect(wrapper.text()).toContain('Проверено проблем Sentry: 3');

    await wrapper.findAll('button').find(b => b.text() === 'Удалить токен')!.trigger('click');
    await flushPromises();
    expect(removeToken).toHaveBeenCalledTimes(1);
    wrapper.unmount();
  });

  it('MailCalendarSettingsSection defaults IMAP off and reveals read-only IMAP settings when enabled', async () => {
    const source = makeMailCalendarSource();
    const save = vi.fn(async input => ({...source, ...input, settings_revision: 's3'}));
    const removeSecret = vi.fn(async () => ({...source, configured: false, token_configured: false}));
    const check = vi.fn(async () => ({
      ok: true,
      caldav: {enabled: true, ok: true},
      imap: {enabled: false, status: 'disabled'},
    }));
    const pollNow = vi.fn(async () => ({calendar_events: 2, mail_checked: 0}));

    const wrapper = mount(MailCalendarSettingsSection, {
      props: {source, save, removeSecret, check, pollNow},
    });

    expect(wrapper.text()).toContain('Почта и календарь');
    expect(wrapper.find('input[placeholder="imap.example.org"]').exists()).toBe(false);

    const checkboxes = wrapper.findAll('input[type="checkbox"]');
    const imapToggle = checkboxes[1]!;
    await imapToggle.setValue(true);

    expect(wrapper.find('input[placeholder="imap.example.org"]').exists()).toBe(true);
    expect(wrapper.text()).toContain('BODY.PEEK');

    await wrapper.find('input[placeholder="imap.example.org"]').setValue('imap.example.org');
    await wrapper.find('input[placeholder="lead@example.org, @alerts.example.org"]').setValue(
      'Boss@Example.org, @ops.example.org',
    );
    await wrapper.find('input[type="password"]').setValue('secret-pass');

    await wrapper.findAll('button').find(b => b.text() === 'Сохранить')!.trigger('click');
    await flushPromises();

    expect(save).toHaveBeenCalledWith(
      expect.objectContaining({
        caldav_enabled: true,
        caldav_url: 'https://cal.example.org/dav',
        caldav_username: 'alice',
        imap_enabled: true,
        imap_host: 'imap.example.org',
        imap_port: 993,
        imap_use_ssl: true,
        imap_folder: 'INBOX',
        important_senders: ['boss@example.org', '@ops.example.org'],
        meeting_lead_minutes: 30,
        secret: 'secret-pass',
      }),
    );

    await wrapper.findAll('button').find(b => b.text() === 'Проверить')!.trigger('click');
    await flushPromises();
    expect(wrapper.text()).toContain('CalDAV: связь есть; IMAP: выключен');

    await wrapper.findAll('button').find(b => b.text() === 'Обновить сейчас')!.trigger('click');
    await flushPromises();
    expect(pollNow).toHaveBeenCalledTimes(1);

    await wrapper.findAll('button').find(b => b.text() === 'Удалить секрет')!.trigger('click');
    await flushPromises();
    expect(removeSecret).toHaveBeenCalledTimes(1);
    wrapper.unmount();
  });

  it('TelegramSettingsSection shows auth_key warning, backend_dsn for non-sqlite, and allowlist editor', async () => {
    const source = makeTelegramSource();
    const save = vi.fn(async input => ({...source, ...input, settings_revision: 's3'}));
    const removeSession = vi.fn(async () => ({...source, configured: false, token_configured: false}));
    const check = vi.fn(async () => ({
      ok: true,
      read_only: true,
      allowed_chat_count: 2,
      account: {username: '@alice'},
    }));
    const pollNow = vi.fn(async () => ({messages_fetched: 5, urgent_published: 1}));

    const wrapper = mount(TelegramSettingsSection, {
      props: {source, save, removeSession, check, pollNow},
    });

    const warning = wrapper.get('[data-testid="telegram-session-warning"]').text();
    expect(warning).toContain('auth_key');
    expect(warning).toContain('serafima-telegram-login');

    expect(wrapper.find('input[placeholder*="redis://"]').exists()).toBe(false);
    await wrapper.find('select').setValue('redisthon');
    expect(wrapper.find('input[placeholder*="redis://"]').exists()).toBe(true);
    await wrapper.find('input[placeholder*="redis://"]').setValue('redis://127.0.0.1:6379/0');

    // Add a new allowed chat
    await wrapper.find('input[aria-label="ID чата или @username"]').setValue('TeamChannel');
    await wrapper.find('input[aria-label="Название чата"]').setValue('Team Updates');
    await wrapper.find('select[aria-label="Режим нового чата"]').setValue('digest');
    await wrapper.findAll('button').find(b => b.text() === 'Добавить чат')!.trigger('click');

    expect(wrapper.findAll('[data-testid="telegram-allowed-chat-row"]')).toHaveLength(2);

    // Change existing chat mode from urgent to digest
    await wrapper.find('select[aria-label="Режим чата -100123456"]').setValue('digest');

    await wrapper.findAll('button').find(b => b.text() === 'Сохранить')!.trigger('click');
    await flushPromises();

    expect(save).toHaveBeenCalledWith(
      expect.objectContaining({
        api_id: 123456,
        session_backend: 'redisthon',
        session_name: 'serafima_readonly',
        backend_dsn: 'redis://127.0.0.1:6379/0',
        mention_handles: ['@alice'],
        allowed_chats: [
          {chat_id: '-100123456', title: 'Ops', mode: 'digest'},
          {chat_id: '@teamchannel', title: 'Team Updates', mode: 'digest'},
        ],
      }),
    );

    await wrapper.findAll('button').find(b => b.text() === 'Проверить')!.trigger('click');
    await flushPromises();
    expect(wrapper.text()).toContain('Связь с Telegram есть (@alice), чатов в allowlist: 2');

    await wrapper.findAll('button').find(b => b.text() === 'Удалить сессию')!.trigger('click');
    await flushPromises();
    expect(removeSession).toHaveBeenCalledTimes(1);
    wrapper.unmount();
  });

  it('workSourcesClient helpers forward revisions through TrayController.workSourcesActions()', async () => {
    const sentry = makeSentrySource({settings_revision: 's4', token_revision: 'n7'});
    const mailCal = makeMailCalendarSource({settings_revision: 's5', token_revision: 'm3'});
    const telegram = makeTelegramSource({settings_revision: 's6', token_revision: 't4'});
    const sources: SourcesStatus = {
      gitlab: {
        available: true,
        configured: false,
        instance_url: null,
        resource_revision: 'g1',
        watch: {available: false},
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
      sentry,
      mail_calendar: mailCal,
      telegram,
    };

    const saveSentry = vi.fn(async input => ({...sentry, ...input, settings_revision: 's5'}));
    const removeMailCalendarSecret = vi.fn(async () => ({
      ...mailCal,
      token_configured: false,
      token_revision: 'm4',
    }));
    const saveTelegramFull = vi.fn(async input => ({...telegram, ...input, settings_revision: 's7'}));

    const transport: TrayTransport = {
      getState: vi.fn(),
      getFeed: vi.fn(),
      getSources: vi.fn(async () => sources),
      saveGitLab: vi.fn(),
      removeGitLab: vi.fn(),
      checkGitLab: vi.fn(),
      confirmGitLabReview: vi.fn(),
      configureGitLabWatch: vi.fn(),
      saveJira: vi.fn(),
      removeJiraToken: vi.fn(),
      checkJira: vi.fn(),
      pollJiraNow: vi.fn(),
      saveSentry,
      removeMailCalendarSecret,
      saveTelegramFull,
      mutateCard: vi.fn(),
      sendFeedback: vi.fn(),
      setQuiet: vi.fn(),
      listRules: vi.fn(async () => []),
      toggleRule: vi.fn(),
      upsertRule: vi.fn(),
      savePrefs: vi.fn(),
      openUrl: vi.fn(),
      hide: vi.fn(),
      setPinned: vi.fn(),
      textSnapshot: vi.fn(async () => ({connected: true})),
      textSubmit: vi.fn(),
      textCancel: vi.fn(),
      textRetry: vi.fn(),
      textDiscard: vi.fn(),
      textReadTurn: vi.fn(),
      onEvent: vi.fn(async () => () => {}),
    };

    const controller = new TrayController(transport);
    await controller.loadSources();
    const actions = controller.workSourcesActions();

    await actions.saveSentry({
      base_url: 'https://sentry.example.org',
      organization: 'acme',
      projects: ['api'],
      poll_interval_seconds: 0,
      write_enabled: false,
      ca_file: null,
      token: null,
    });
    expect(saveSentry).toHaveBeenCalledWith(
      expect.objectContaining({settings_revision: 's4', token_revision: 'n7'}),
    );
    expect(controller.state.sources?.sentry?.settings_revision).toBe('s5');

    await actions.removeMailCalendarSecret();
    expect(removeMailCalendarSecret).toHaveBeenCalledWith('m3');
    expect(controller.state.sources?.mail_calendar?.token_revision).toBe('m4');

    await actions.saveTelegramFull({
      api_id: 123456,
      session_backend: 'sqlite',
      session_name: 'serafima_readonly',
      poll_interval_seconds: 0,
      mention_handles: ['@alice'],
      allowed_chats: [{chat_id: '-100123456', mode: 'digest'}],
      session_secret: null,
    });
    expect(saveTelegramFull).toHaveBeenCalledWith(
      expect.objectContaining({settings_revision: 's6', token_revision: 't4'}),
    );
    expect(controller.state.sources?.telegram && 'settings_revision' in controller.state.sources.telegram && controller.state.sources.telegram.settings_revision).toBe('s7');

    expect(
      formatSentryCheckMessage({ok: true, scopes_known: false, write_enabled: false}),
    ).toContain('права токена не установлены');
    expect(
      formatMailCalendarCheckMessage({
        ok: true,
        caldav: {enabled: true, ok: true},
        imap: {enabled: false},
      }),
    ).toBe('CalDAV: связь есть; IMAP: выключен');
  });
});
