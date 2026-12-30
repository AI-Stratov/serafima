// @vitest-environment happy-dom
import {flushPromises, mount} from '@vue/test-utils';
import {afterEach, expect, it, vi} from 'vitest';
import {nextTick} from 'vue';
import WidgetView from '../../front/src/tray/WidgetView.vue';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it('keeps a newer native voice and visibility event when a late startup snapshot arrives', async () => {
  const startClock = vi.spyOn(window, 'setInterval');
  const stopClock = vi.spyOn(window, 'clearInterval');
  const listeners = new Map<string, (event: {payload: unknown}) => void>();
  let resolveSnapshot!: (snap: unknown) => void;
  const snapshot = new Promise(resolve => { resolveSnapshot = resolve; });
  const runtime = {connected: true, presence: 'idle', prefs: {theme: 'light'}};
  const feed = {presence_state: 'idle', cards: []};
  const api = {
    core: {invoke: async (cmd: string) => cmd === 'ui_tray_surface' ? snapshot : cmd === 'ui_tray_state' ? runtime : feed},
    event: {listen: async (name: string, cb: (ev: {payload: unknown}) => void) => {
      listeners.set(name, cb);
      return () => listeners.delete(name);
    }},
  };
  vi.stubGlobal('__TAURI__', api);
  const widget = mount(WidgetView);
  const sample = {revision: 2, visible: true, voice: 'recording', level: .8};
  try {
    await flushPromises();
    listeners.get('tray://surface')!({payload: sample});
    resolveSnapshot({...sample, revision: 1, visible: false, voice: 'idle'});
    await flushPromises();
    const visibleClock = startClock.mock.calls.findIndex(([, delay]) => delay === 60_000);
    expect(visibleClock).toBeGreaterThanOrEqual(0);
    expect(widget.get('.floating-title').text()).toBe('Слушаю…');
    expect(widget.get('[role="status"]').text()).toBe('Слушаю');
    listeners.get('tray://surface')!({payload: {...sample, revision: 3, visible: false, voice: 'transcribing'}});
    await nextTick();
    expect(stopClock).toHaveBeenCalledWith(startClock.mock.results[visibleClock]!.value);
    expect(widget.get('[role="status"]').text()).toBe('Распознаю речь');
  } finally {
    widget.unmount();
  }
  expect(listeners.size).toBe(0);
});

it('uses the card presentation in the widget and releases partial subscriptions after a native failure', async () => {
  const listeners = new Map<string, (event: {payload: unknown}) => void>();
  const released: string[] = [];
  vi.stubGlobal('__TAURI__', {
    core: {invoke: async () => { throw new Error('native failure'); }},
    event: {listen: async (name: string, cb: (ev: {payload: unknown}) => void) => {
      if (name === 'tray://connection') throw new Error('listen failed');
      listeners.set(name, cb);
      return async () => {
        listeners.delete(name);
        released.push(name);
        throw new Error('target already removed');
      };
    }},
  });
  const widget = mount(WidgetView);
  try {
    await flushPromises();
    expect(widget.text()).toContain('Не удалось загрузить состояние виджета');
    const show = (card: Record<string, unknown>) => listeners.get('tray://feed')!({payload: {cards: [card]}});
    show({source_kind: 'caldav', title: 'Планирование', summary: 'Встреча', why_now: '2110-01-02T12:00:00Z'});
    await nextTick();
    expect(widget.get('time').attributes('datetime')).toContain('2110-01-02');
    expect(widget.text()).not.toContain('T12:00:00Z');
    show({source_kind: 'telegram', title: 'Telegram [Atlas]: Анна', summary: 'Доставка', why_now: 'Запрос договора'});
    await nextTick();
    expect(widget.get('.floating-source').text()).toBe('Telegram');
    expect(widget.get('.floating-title').text()).toBe('Запрос договора');
    expect(widget.text()).toContain('Atlas · Анна');
    expect(widget.text().match(/Telegram/g)).toHaveLength(1);
    await widget.get('[aria-label="Скрыть виджет"]').trigger('click');
    expect(widget.text()).toContain('Не удалось скрыть виджет');
    await widget.get('.tray-widget-body').trigger('click');
    expect(widget.text()).toContain('Не удалось открыть панель');
  } finally {
    widget.unmount();
    await flushPromises();
  }
  expect(listeners.size).toBe(0);
  expect(released.sort()).toEqual(['tray://feed', 'tray://prefs', 'tray://surface', 'tray://themes']);
});
