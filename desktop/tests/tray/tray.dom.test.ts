// @vitest-environment happy-dom
import {flushPromises, mount} from '@vue/test-utils';
import DOMPurify from 'dompurify';
import {makeSources} from './sourcesFixture';
import {describe, expect, it, vi} from 'vitest';
import {nextTick} from 'vue';
import ActionDraftCard from '../../front/src/tray/ActionDraftCard.vue';
import ReplyCard from '../../front/src/tray/ReplyCard.vue';
import SettingsWindow from '../../front/src/tray/SettingsWindow.vue';
import SuggestionCard from '../../front/src/tray/SuggestionCard.vue';
import TrayPopover from '../../front/src/tray/TrayPopover.vue';
import TraySettings from '../../front/src/tray/TraySettings.vue';
import WidgetView from '../../front/src/tray/WidgetView.vue';
import {DEFAULT_HOTKEY, TrayController} from '../../front/src/tray/client';
import type {
  ActionGateResponse,
  SuggestionCard as SuggestionCardModel,
  TrayTransport,
} from '../../front/src/tray/types';

describe('tray DOM components', () => {
  it('keeps the comment for retry until preview succeeds and sends GitLab reactions separately', async () => {
    const jiraCard: SuggestionCardModel = {
      suggestion_id: 's-jira-1',
      title: 'SIG-1692: миграция базы',
      summary: 'Высокий приоритет',
      why_now: 'Блокер',
      urgency: 'urgent',
      source_kind: 'jira',
      project_key: 'SIG',
      evidence_links: [{label: 'SIG-1692', url: 'https://jira.example/browse/SIG-1692'}],
      actions: [{kind: 'open_url', label: 'Открыть', url: 'https://jira.example/browse/SIG-1692'}],
    };

    const result = {executed: true, status: 'executed'} as const;
    const previewComment = vi.fn().mockResolvedValueOnce(null).mockResolvedValueOnce(result);
    const wrapper = mount(SuggestionCard, {props: {card: jiraCard, previewComment}});
    await wrapper.find('button[title="Отложить на 1 час"]').trigger('click');
    await wrapper.find('button[title="Отметить выполненным"]').trigger('click');
    expect(wrapper.emitted('act')).toEqual([
      ['s-jira-1', 'snooze'],
      ['s-jira-1', 'mark_acted'],
    ]);

    const replyBtn = wrapper.findAll('button').find(b => b.text() === 'Ответить');
    expect(replyBtn).toBeDefined();
    await replyBtn!.trigger('click');

    await wrapper.find('textarea').setValue('Проверю утром');
    await wrapper.find('form').trigger('submit');
    await flushPromises();
    expect(wrapper.get('textarea').element.value).toBe('Проверю утром');
    await wrapper.get('form').trigger('submit');
    await flushPromises();
    expect(previewComment).toHaveBeenCalledWith(jiraCard, 'Проверю утром');
    expect(wrapper.find('textarea').exists()).toBe(false);

    const mrCard: SuggestionCardModel = {
      suggestion_id: 's-gl-1',
      title: 'MR !755',
      summary: 'Готово к проверке',
      why_now: 'Новый пуш',
      urgency: 'normal',
      source_kind: 'gitlab',
      evidence_links: [
        {label: 'MR !755', url: 'https://git.example/team/app/-/merge_requests/755'},
      ],
    };
    const previewReact = vi.fn().mockResolvedValue(result);
    const glWrapper = mount(SuggestionCard, {props: {card: mrCard, previewReact}});
    await glWrapper.findAll('button').find(b => b.text() === 'Ответить')!.trigger('click');
    await glWrapper.findAll('button').find(b => b.text().includes('+1'))!.trigger('click');
    expect(previewReact).toHaveBeenCalledWith(mrCard, 'thumbsup');
  });

  it('ActionDraftCard renders 2-second preview, escalation note, 1-line rewrite, and explicit Send/Cancel', async () => {
    const response: ActionGateResponse = {
      status: 'escalated',
      policy_mode: 'auto',
      executed: false,
      draft: {
        preview_token: 'ag_prev_99',
        content_hash: 'c'.repeat(64),
        revision: 2,
        source_kind: 'gitlab',
        action_kind: 'mr_comment',
        project_key: 'sample-web',
        target: 'https://git.example/team/app/-/merge_requests/758',
        target_label: 'MR !758 (sample-web)',
        action_label: 'Комментарий в MR',
        preview_text: 'Нужно добавить индекс CONCURRENTLY, чтобы не блокировать таблицу.',
        payload: {body: 'Нужно добавить индекс CONCURRENTLY, чтобы не блокировать таблицу.'},
        created_at: '2026-11-28T10:00:00Z',
        expires_at: '2026-11-28T10:05:00Z',
        ttl_seconds: 300,
      },
      critic: {
        rounds: 2,
        max_rounds: 2,
        verdict: 'escalate',
        issues: ['Уточни тон замечания'],
        applied_rule_ids: ['rule-1'],
      },
      escalation_reason: 'Критик просит проверить тон перед публикацией',
      receipt: null,
    };

    const wrapper = mount(ActionDraftCard, {props: {response, pending: null, error: null}});
    expect(wrapper.text()).toContain('GitLab');
    expect(wrapper.text()).toContain('MR !758 (sample-web)');
    expect(wrapper.text()).toContain('Комментарий в MR');
    expect(wrapper.text()).toContain('CONCURRENTLY');
    expect(wrapper.text()).toContain('Критик просит проверить тон перед публикацией');

    const rewriteInput = wrapper.find('input[aria-label="Правка черновика"]');
    await rewriteInput.setValue('мягче тон и короче');
    await wrapper.find('form.tray-draft-rewrite').trigger('submit');
    expect(wrapper.emitted('rewrite')).toEqual([['мягче тон и короче']]);
    expect((rewriteInput.element as HTMLInputElement).value).toBe('мягче тон и короче');

    await wrapper.setProps({pending: 'rewrite'});
    expect(wrapper.classes()).toContain('tray-draft-card--rewriting');
    expect(wrapper.text()).not.toContain('Отправляю…');
    await wrapper.setProps({pending: null, error: 'Нет связи'});
    expect((rewriteInput.element as HTMLInputElement).value).toBe('мягче тон и короче');
    await wrapper.setProps({pending: 'confirm'});
    expect(wrapper.classes()).not.toContain('tray-draft-card--rewriting');
    expect(wrapper.text()).toContain('Отправляю…');
    await wrapper.setProps({pending: null, error: null});

    const sendBtn = wrapper.findAll('button').find(b => b.text() === 'Отправить');
    const cancelBtn = wrapper.findAll('button').find(b => b.text() === 'Отмена');
    expect(sendBtn).toBeDefined();
    expect(cancelBtn).toBeDefined();

    await sendBtn!.trigger('click');
    expect(wrapper.emitted('confirm')).toEqual([
      [{preview_token: 'ag_prev_99', content_hash: 'c'.repeat(64)}],
    ]);

    await cancelBtn!.trigger('click');
    expect(wrapper.emitted('cancel')).toEqual([[]]);
    await wrapper.setProps({response: {...response, draft: {...response.draft!, action_kind: 'mr_react'}}});
    expect(wrapper.find('form').exists()).toBe(false);
  });

  it('TrayPopover applies live tray://feed push, has no embedded settings, and guards rapid mic tap cancel', async () => {
    const callbacks: Array<(name: string, payload: unknown) => void> = [];
    let resolveMicStart!: (session: number) => void;
    const micCancel = vi.fn(async () => {});

    const transport: TrayTransport = {
      getState: async () => ({
        server_id: 'srv-1',
        app_version: '0.3.0-beta.3',
        presence: 'idle',
        connected: true,
        prefs: {
          hotkey: DEFAULT_HOTKEY,
          sound_enabled: false,
          autostart: false,
          theme: 'light',
          quiet_until: null,
          widget_enabled: false,
          mic_device: null,
        },
        hotkey: {requested: DEFAULT_HOTKEY, active: DEFAULT_HOTKEY, conflict: null},
        autostart_enabled: false,
      }),
      getFeed: async () => ({
        presence_state: 'idle',
        quiet_until: null,
        total_open: 0,
        active_tasks: [],
        cards: [],
      }),
      getSources: async () => makeSources(),
      saveGitLab: vi.fn(),
      removeGitLab: vi.fn(),
      checkGitLab: vi.fn(),
      confirmGitLabReview: vi.fn(),
      configureGitLabWatch: vi.fn(),
      saveJira: vi.fn(),
      removeJiraToken: vi.fn(),
      checkJira: vi.fn(),
      pollJiraNow: vi.fn(),
      mutateCard: vi.fn(),
      sendFeedback: vi.fn(),
      setQuiet: vi.fn(),
      listRules: async () => [],
      toggleRule: vi.fn(),
      upsertRule: vi.fn(),
      savePrefs: vi.fn(),
      micDevices: async () => ['MacBook Mic'],
      micStart: vi.fn(() => new Promise<number>(resolve => { resolveMicStart = resolve; })),
      micCancel,
      micStopAndTranscribe: async () => ({status: 'ok', text: ''}),
      openSettings: vi.fn(async () => {}),
      openUrl: vi.fn(),
      hide: vi.fn(),
      setPinned: vi.fn(),
      textSnapshot: async () => ({connected: true, default_conversation_id: 'default'}),
      textSubmit: vi.fn(),
      textCancel: vi.fn(),
      textRetry: vi.fn(),
      textDiscard: vi.fn(),
      textReadTurn: async () => null,
      onEvent: async cb => {
        callbacks.push(cb);
        return () => {
          callbacks.length = 0;
        };
      },
    };

    const controller = new TrayController(transport);
    const wrapper = mount(TrayPopover, {props: {controller}});
    await flushPromises();

    // No embedded Settings toggle in header
    expect(wrapper.find('header').text()).not.toContain('Настройки');

    for (const cb of callbacks) {
      cb('tray://feed', {
        presence_state: 'degraded',
        degraded_reason: 'jira_unavailable',
        quiet_until: null,
        total_open: 1,
        active_tasks: [],
        cards: [
          {
            suggestion_id: 'push-1',
            title: 'MR !901 по push',
            summary: 'Доставлено мгновенно',
            why_now: 'Новый коммит',
            urgency: 'urgent',
            source_kind: 'gitlab',
          },
        ],
      });
    }
    await nextTick();
    expect(wrapper.text()).toContain('Проблема с источником: Jira временно недоступна');
    expect(wrapper.text()).toContain('MR !901 по push');

    // Simulate rapid tap: pointerdown starts async micStart, pointerup arrives before it resolves
    const micBtn = wrapper.find('.tray-mic-btn');
    const pressMic = () => micBtn.element.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true, pointerId: 1, button: 0}));
    pressMic();
    pressMic();
    expect(controller.state.micBusy).toBe(true);
    expect(transport.micStart).toHaveBeenCalledTimes(1);
    window.dispatchEvent(new PointerEvent('pointerup', {pointerId: 1}));
    resolveMicStart(1);
    await flushPromises();
    expect(micCancel).toHaveBeenCalledExactlyOnceWith(1);

    pressMic();
    const escape = new KeyboardEvent('keydown', {key: 'Escape', cancelable: true});
    window.dispatchEvent(escape);
    expect(escape.defaultPrevented).toBe(true);
    expect(transport.hide).not.toHaveBeenCalled();
    resolveMicStart(2);
    await flushPromises();
    expect(micCancel).toHaveBeenLastCalledWith(2);
    expect(controller.state.micRecording).toBe(false);

    pressMic();
    resolveMicStart(3);
    await flushPromises();
    expect(controller.state.micRecording).toBe(true);
    await controller.handleEvent('tray://mic-ended', 2);
    expect(controller.state.micRecording).toBe(true);
    window.dispatchEvent(new PointerEvent('pointercancel', {pointerId: 1}));
    await flushPromises();
    expect(micCancel).toHaveBeenLastCalledWith(3);
    expect(controller.state.micRecording).toBe(false);
    wrapper.unmount();
  });

  it('SettingsWindow renders standalone settings with diagnostics and closes via Готово', async () => {
    const closeSettings = vi.fn(async () => {});
    const clearDiagnostics = vi.fn(async () => {});
    const transport: TrayTransport = {
      getState: async () => ({
        server_id: 'pi-personal',
        app_version: '0.3.0-beta.3',
        presence: 'idle',
        connected: true,
        prefs: {
          hotkey: DEFAULT_HOTKEY,
          sound_enabled: false,
          autostart: false,
          theme: 'light',
          quiet_until: null,
          widget_enabled: false,
          mic_device: null,
        },
        hotkey: {requested: DEFAULT_HOTKEY, active: DEFAULT_HOTKEY, conflict: null},
        autostart_enabled: false,
      }),
      getFeed: async () => ({
        presence_state: 'idle',
        quiet_until: null,
        total_open: 0,
        cards: [],
      }),
      getSources: async () => makeSources(),
      saveGitLab: vi.fn(),
      removeGitLab: vi.fn(),
      checkGitLab: vi.fn(),
      confirmGitLabReview: vi.fn(),
      configureGitLabWatch: vi.fn(),
      saveJira: vi.fn(),
      removeJiraToken: vi.fn(),
      checkJira: vi.fn(),
      pollJiraNow: vi.fn(),
      mutateCard: vi.fn(),
      sendFeedback: vi.fn(),
      setQuiet: vi.fn(),
      listRules: async () => [],
      toggleRule: vi.fn(),
      upsertRule: vi.fn(),
      savePrefs: vi.fn(),
      micDevices: async () => ['Built-in Mic'],
      closeSettings,
      getDiagnostics: async () => [
        {ts_ms: 1700000000000, source: 'feed', code: 'hello_rejected', detail: 'server_id mismatch'},
      ],
      clearDiagnostics,
      openUrl: vi.fn(),
      hide: vi.fn(),
      setPinned: vi.fn(),
      textSnapshot: async () => ({connected: true, default_conversation_id: 'default'}),
      textSubmit: vi.fn(),
      textCancel: vi.fn(),
      textRetry: vi.fn(),
      textDiscard: vi.fn(),
      textReadTurn: async () => null,
      onEvent: async () => () => {},
    };

    const controller = new TrayController(transport);
    const wrapper = mount(SettingsWindow, {props: {controller, initialTab: 'general'}});
    await flushPromises();

    expect(wrapper.get('header .tray-title').text()).toBe('Настройки');
    expect(wrapper.get('main').attributes('aria-label')).toBe('Настройки Серафимы');
    const diagBtn = wrapper.findAll('button').find(b => b.text().includes('Диагностика связи'));
    expect(diagBtn).toBeDefined();
    await diagBtn!.trigger('click');
    expect(wrapper.text()).toContain('pi-personal');
    expect(wrapper.text()).toContain('hello_rejected');

    const clearBtn = wrapper.findAll('button').find(b => b.text() === 'Очистить журнал');
    await clearBtn!.trigger('click');
    await flushPromises();
    expect(clearDiagnostics).toHaveBeenCalledTimes(1);

    const doneBtn = wrapper.find('header button');
    await doneBtn.trigger('click');
    expect(closeSettings).toHaveBeenCalledTimes(1);
    wrapper.unmount();
  });

  it('WidgetView opens popover on click and reflects feed events', async () => {
    const invoked: Array<{cmd: string; args?: Record<string, unknown>}> = [];
    const listeners = new Map<string, (ev: {payload: unknown}) => void>();
    (window as unknown as {__TAURI__?: unknown}).__TAURI__ = {
      core: {
        invoke: async (cmd: string, args?: Record<string, unknown>) => {
          invoked.push({cmd, args});
          if (cmd === 'ui_tray_state') {
            return {connected: true, presence: 'idle', prefs: {theme: 'light'}};
          }
          if (cmd === 'ui_tray_feed') {
            return {
              presence_state: 'attention',
              cards: [{suggestion_id: 'c1', source_kind: 'jira', title: 'SIG-1', why_now: 'Блокер'}],
            };
          }
          return null;
        },
      },
      event: {
        listen: async (name: string, cb: (ev: {payload: unknown}) => void) => {
          listeners.set(name, cb);
          return () => listeners.delete(name);
        },
      },
    };
    const wrapper = mount(WidgetView);
    await flushPromises();
    expect(wrapper.get('.floating-source').text()).toBe('Jira');
    expect(wrapper.get('.floating-title').text()).toBe('SIG-1');
    const hit = wrapper.get('.tray-widget-body');
    await hit.trigger('pointerdown', {button: 0, pointerId: 7, clientX: 10, clientY: 10});
    await hit.trigger('pointermove', {pointerId: 7, clientX: 24, clientY: 10});
    await hit.trigger('pointerup', {pointerId: 7});
    await hit.trigger('click', {detail: 1});
    expect(invoked.some(item => item.cmd === 'plugin:window|start_dragging')).toBe(true);
    expect(invoked.some(item => item.cmd === 'ui_tray_show_popover')).toBe(false);
    await hit.trigger('pointerdown', {button: 0, pointerId: 8, clientX: 10, clientY: 10});
    await hit.trigger('pointerup', {pointerId: 8});
    await hit.trigger('click', {detail: 1});
    expect(invoked).toContainEqual({cmd: 'ui_tray_show_popover', args: {suggestionId: 'c1'}});
    for (const size of ['strip', 'square', 'overview']) {
      listeners.get('tray://prefs')!({payload: {widget_size: size}});
      await nextTick();
      expect(wrapper.attributes('data-size')).toBe(size);
    }
    await wrapper.get('.floating-row').trigger('click');
    expect(invoked.filter(item => item.cmd === 'ui_tray_show_popover')).toHaveLength(2);
    const cards = [
      {suggestion_id: 'c1', source_kind: 'jira', title: 'SIG-1: Первая задача', why_now: 'без движения'},
      {suggestion_id: 'c2', source_kind: 'jira', title: 'SIG-2: Вторая задача', why_now: 'без движения'},
    ];
    listeners.get('tray://feed')!({payload: {presence_state: 'idle', cards, total_open: 2}});
    await nextTick();
    expect(wrapper.get('.floating-agenda-head .floating-age').text()).toBe('Всё спокойно');
    expect(wrapper.get('.floating-row-copy strong').text()).toBe('Без движения');
    listeners.get('tray://prefs')!({payload: {widget_size: 'square'}});
    await nextTick();
    expect(wrapper.get('.floating-title').text()).toBe('Всё спокойно');
    expect(wrapper.get('.floating-summary').text()).toBe('Карточки доступны в панели.');
    listeners.get('tray://feed')!({payload: {presence_state: 'attention', cards, total_open: 2}});
    await nextTick();
    expect(wrapper.get('.floating-title').text()).toBe('Первая задача');
    listeners.get('tray://connection')!({payload: {connected: false}});
    await nextTick();
    expect(wrapper.find('.floating-row').exists()).toBe(false);
    expect(wrapper.get('.floating-title').text()).toBe('Нет связи');
    wrapper.unmount();
    delete (window as unknown as {__TAURI__?: unknown}).__TAURI__;
  });

  it('TraySettings protects dirty Confluence and Voice inputs from refresh', async () => {
    const sources = makeSources();
    const wrapper = mount(TraySettings, {
      props: {
        tab: 'sources',
        prefs: {
          hotkey: DEFAULT_HOTKEY,
          sound_enabled: false,
          autostart: false,
          theme: 'auto',
          quiet_until: null,
          widget_enabled: false,
          mic_device: null,
        },
        hotkey: {requested: DEFAULT_HOTKEY, active: DEFAULT_HOTKEY, conflict: null},
        autostartEnabled: false,
        quietUntil: null,
        rules: [],
        sources,
        savePrefs: vi.fn(),
        toggleRule: vi.fn(),
        saveGitLab: vi.fn(),
        removeGitLab: vi.fn(),
        checkGitLab: vi.fn(),
        confirmGitLabReview: vi.fn(),
      configureGitLabWatch: vi.fn(),
        saveJira: vi.fn(),
        removeJiraToken: vi.fn(),
        checkJira: vi.fn(),
        pollJiraNow: vi.fn(),
        saveConfluence: vi.fn(),
        removeConfluenceToken: vi.fn(),
        checkConfluence: vi.fn(),
        saveVoice: vi.fn(),
        removeVoiceToken: vi.fn(),
        checkVoice: vi.fn(),
        addRule: vi.fn(),
      },
    });
    expect(wrapper.text()).toContain('Confluence');
    expect(wrapper.text()).toContain('Голос и Стакчан');

    const confInput = wrapper.find('input[placeholder="https://confluence.company.ru"]');
    await confInput.setValue('https://dirty-conf.local');
    await wrapper.setProps({
      sources: {
        ...sources,
        confluence: {...sources.confluence!, base_url: 'https://server-conf.local'},
      },
    });
    expect((confInput.element as HTMLInputElement).value).toBe('https://dirty-conf.local');
  });

  it('ReplyCard strips script tags and javascript links', () => {
    const wrapper = mount(ReplyCard, {
      props: {
        prompt: 'Тест',
        text: 'Опасный <script>alert(1)</script> [плохая](javascript:alert(1)) и [нормальная](https://example.com)',
      },
    });
    const html = wrapper.find('.tray-reply-body').html();
    expect(html).not.toContain('<script');
    expect(html.toLowerCase()).not.toContain('javascript:');
    expect(html).toContain('https://example.com');
  });

  it('ReplyCard non-DOMPurify fallback strips all HTML tags and escapes angle brackets', () => {
    const origSupported = DOMPurify.isSupported;
    (DOMPurify as {isSupported: boolean}).isSupported = false;
    try {
      const wrapper = mount(ReplyCard, {
        props: {
          prompt: 'Тест',
          text: '**Жирный** и <img src=x onerror=alert(1)> и [ссылка](https://example.com)',
        },
      });
      const body = wrapper.find('.tray-reply-body');
      const html = body.html();
      expect(body.find('strong').exists()).toBe(false);
      expect(body.find('a').exists()).toBe(false);
      expect(body.find('img').exists()).toBe(false);
      expect(html).not.toContain('<strong');
      expect(html).not.toContain('<a ');
      expect(html).not.toContain('<img');
      expect(html).toContain('&lt;img');
      expect(html).toContain('Жирный');
      expect(html).toContain('ссылка');
    } finally {
      (DOMPurify as {isSupported: boolean}).isSupported = origSupported;
    }
  });

  it('TraySettings defaults Stackchan WS port to 8788 on enable and blocks saving port 0', async () => {
    const sources = makeSources();
    const saveVoice = vi.fn(async () => sources.voice);
    const wrapper = mount(TraySettings, {
      props: {
        tab: 'sources',
        prefs: {
          hotkey: DEFAULT_HOTKEY,
          sound_enabled: false,
          autostart: false,
          theme: 'auto',
          quiet_until: null,
          widget_enabled: false,
          mic_device: null,
        },
        hotkey: {requested: DEFAULT_HOTKEY, active: DEFAULT_HOTKEY, conflict: null},
        autostartEnabled: false,
        quietUntil: null,
        rules: [],
        sources,
        savePrefs: vi.fn(),
        toggleRule: vi.fn(),
        saveGitLab: vi.fn(),
        removeGitLab: vi.fn(),
        checkGitLab: vi.fn(),
        confirmGitLabReview: vi.fn(),
      configureGitLabWatch: vi.fn(),
        saveJira: vi.fn(),
        removeJiraToken: vi.fn(),
        checkJira: vi.fn(),
        pollJiraNow: vi.fn(),
        saveConfluence: vi.fn(),
        removeConfluenceToken: vi.fn(),
        checkConfluence: vi.fn(),
        saveVoice,
        removeVoiceToken: vi.fn(),
        checkVoice: vi.fn(),
        addRule: vi.fn(),
      },
    });

    const wsLabel = wrapper.findAll('label').find(l => l.text().includes('WebSocket Стакчана'));
    expect(wsLabel).toBeDefined();
    const wsCheckbox = wsLabel!.find('input[type="checkbox"]');
    await wsCheckbox.setValue(true);

    const portLabel = wrapper.findAll('label').find(l => l.text().includes('Порт WebSocket'));
    expect(portLabel).toBeDefined();
    const portInput = portLabel!.find('input[type="number"]');
    expect((portInput.element as HTMLInputElement).value).toBe('8788');

    await portInput.setValue('0');
    const voiceCard = wrapper.findAll('.tray-source-card').find(c => c.text().includes('Голос и Стакчан'));
    const saveBtn = voiceCard!.findAll('button').find(b => b.text() === 'Сохранить');
    await saveBtn!.trigger('click');
    await flushPromises();

    expect(saveVoice).not.toHaveBeenCalled();
    expect(voiceCard!.text()).toContain('8788');
  });
});
