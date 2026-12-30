// @vitest-environment happy-dom
import {flushPromises, mount} from '@vue/test-utils';
import {defineComponent} from 'vue';
import {readFileSync} from 'node:fs';
import {dirname, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {describe, expect, it, vi} from 'vitest';
import SettingsWindow from '../../front/src/tray/SettingsWindow.vue';
import TrayRulesSettings from '../../front/src/tray/TrayRulesSettings.vue';
import {TrayController} from '../../front/src/tray/client';
import {makeMockTransport} from './mockTransport';
import TraySettings from '../../front/src/tray/TraySettings.vue';
import {makeSources} from './sourcesFixture';
import {initialTrayState} from '../../front/src/tray/state';
import type {ContextRule} from '../../front/src/tray/types';
import {useActionFeedback} from '../../front/src/tray/useActionFeedback';

function generalProps() {
  const {hotkey, prefs} = initialTrayState();
  const rule: ContextRule = {rule_id: 'r-1', scope_kind: 'global', text: 'Напоминать утром', enabled: true};
  return {
    hotkey, prefs, autostartEnabled: false, quietUntil: null, rules: [rule],
    savePrefs: vi.fn(async () => false), toggleRule: vi.fn(async () => {}), addRule: vi.fn(),
  };
}

describe('настройки', () => {
  it('сохраняет черновик хоткея при переключении разделов и применяет оформление отдельно', async () => {
    const {transport} = makeMockTransport();
    const save = vi.spyOn(transport, 'savePrefs');
    const controller = new TrayController(transport);
    const view = mount(SettingsWindow, {props: {controller}, attachTo: document.body});
    const tab = (key: string) => view.get('#settings-tab-' + key);
    const hotkey = () => view.get<HTMLInputElement>('#voice-hotkey');
    try {
      await flushPromises();
      expect(tab('general').attributes('aria-selected')).toBe('true');
      await controller.handleEvent('tray://settings-tab', {tab: 'voice'});
      await flushPromises();
      expect(tab('voice').attributes('aria-selected')).toBe('true');
      await hotkey().setValue('Alt+K');
      await controller.handleEvent('tray://prefs', {...controller.state.prefs, hotkey: 'Alt+B', theme: 'dark'});
      await tab('rules').trigger('click');
      await tab('general').trigger('click');
      expect(view.get<HTMLInputElement>('input[name=appearance][value=dark]').element.checked).toBe(true);
      expect(save).not.toHaveBeenCalled();
      await view.get('input[name=appearance][value=light]').setValue();
      await flushPromises();
      expect(save).toHaveBeenLastCalledWith({theme: 'light'});
      await tab('voice').trigger('click');
      expect(hotkey().element.value).toBe('Alt+K');
      save.mockRejectedValueOnce(new Error('offline'));
      await view.get('.general-preferences').trigger('submit');
      await flushPromises();
      expect(save).toHaveBeenLastCalledWith({hotkey: 'Alt+K'});
      expect(view.get('button[type=submit]').attributes('disabled')).toBeUndefined();
      await view.get('.general-preferences').trigger('submit');
      await flushPromises();
      expect(view.get('button[type=submit]').attributes('disabled')).toBeDefined();
    } finally { view.unmount(); }
  });

  it('оставляет правило включённым при неподтверждённом изменении и принимает серверный результат', async () => {
    const props = generalProps();
    const view = mount(TrayRulesSettings, {props: {rules: props.rules, toggleRule: props.toggleRule, addRule: props.addRule}, attachTo: document.body});
    expect(view.text()).toContain('Общее правило');
    expect(view.text()).not.toContain('[global]');
    const check = view.get<HTMLInputElement>('.rule-setting input');
    await check.setValue(false);
    await flushPromises();
    expect(props.toggleRule).toHaveBeenCalledWith('r-1', false);
    expect(check.element.checked).toBe(true);
    await view.setProps({rules: props.rules.map(rule => ({...rule, enabled: false}))});
    expect(check.element.checked).toBe(false);
    const add = view.get('button[aria-expanded]');
    await add.trigger('click');
    const editor = view.get('form input');
    expect(document.activeElement).toBe(editor.element);
    await editor.trigger('keydown', {key: 'Escape'});
    expect(view.find('form').exists()).toBe(false);
    expect(document.activeElement).toBe(add.element);
    view.unmount();
  });

  it('отличает необъявленный Telegram от неисправного и показывает причину GitLab', async () => {
    const sources = makeSources();
    sources.gitlab.watch.reason_code = 'account_changed';
    const props = {
      ...generalProps(), tab: 'sources' as const, sources, saveTelegram: vi.fn(),
      saveGitLab: vi.fn(), removeGitLab: vi.fn(), checkGitLab: vi.fn(async () => ({username: 'atlas'})),
      configureGitLabWatch: vi.fn(), saveJira: vi.fn(), removeJiraToken: vi.fn(), checkJira: vi.fn(), pollJiraNow: vi.fn(),
    };
    const view = mount(TraySettings, {props});
    expect(view.text()).not.toContain('Telegram');
    expect(view.text()).toContain('Аккаунт GitLab изменился');
    await view.findAll('button').find(button => button.text() === 'Проверить')!.trigger('click');
    await flushPromises();
    expect(view.text()).toContain('Связь есть (atlas)');
    await view.setProps({sources: {...sources, telegram: {error: {code: 'disconnected', message: 'broken pipe'}}}});
    expect(view.text()).toContain('Telegram');
    expect(view.text()).toContain('Нет связи с сервером');
    expect(view.text()).not.toContain('broken pipe');
    expect(view.find('fieldset.telegram-chats').exists()).toBe(false);
    await view.setProps({sources: null});
    expect(view.find('.tray-source-card').exists()).toBe(false);
    view.unmount();
  });

  it('завершение операции после размонтирования не ставит таймер уведомления', async () => {
    vi.useFakeTimers({toFake: ['setTimeout', 'clearTimeout']});
    try {
      let complete!: (value: string) => void;
      const result = new Promise<string>(resolve => { complete = resolve; });
      const view = mount(defineComponent({
        setup() { return {feedback: useActionFeedback()}; },
        template: '<div />',
      }));
      const feedback = view.vm.feedback;
      const run = feedback.run(() => result);
      view.unmount();
      const timers = vi.getTimerCount();
      complete('Сохранено');
      await run;
      expect(vi.getTimerCount()).toBe(timers);
      expect(feedback.state.message).toBe('');
    } finally {
      vi.useRealTimers();
    }
  });

  it('ограничивает сетку карточек и запрещает горизонтальный скролл ленты', () => {
    const dir = dirname(fileURLToPath(import.meta.url));
    const motionCss = readFileSync(resolve(dir, '../../front/src/tray/trayMotion.css'), 'utf8');
    const trayCss = readFileSync(resolve(dir, '../../front/src/tray/tray.css'), 'utf8');
    expect(motionCss).toMatch(/\.tray-card-slot,\s*\.tray-card-expansion\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)/s);
    expect(motionCss).toMatch(/\.tray-card-fold[\s\S]*?min-width:\s*0/);
    expect(trayCss).toMatch(/\.tray-body\s*\{[^}]*overflow-x:\s*hidden/s);
    expect(trayCss).toMatch(/\.tray-card-footer\s*\{[^}]*flex-direction:\s*column/s);
  });
});
