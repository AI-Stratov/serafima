// @vitest-environment happy-dom
import {flushPromises, mount} from '@vue/test-utils';
import {afterEach, expect, it, vi} from 'vitest';
import {nextTick} from 'vue';
import PresenceOrb from '../../front/src/tray/PresenceOrb.vue';
import WidgetView from '../../front/src/tray/WidgetView.vue';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it('caps drawing at 30 FPS and cancels each hidden, motion-reduced or unmounted surface', async () => {
  const pending = new Map<number, FrameRequestCallback>();
  let id = 0;
  let now = 0;
  vi.spyOn(performance, 'now').mockImplementation(() => now);
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => {
    pending.set(++id, cb);
    return id;
  });
  vi.stubGlobal('cancelAnimationFrame', (id: number) => pending.delete(id));
  const props = {state: 'idle' as const, level: 0, visible: true, reducedMotion: false, size: 28};
  const popover = mount(PresenceOrb, {props});
  const widget = mount(PresenceOrb, {props: {...props, size: 20, visible: false}});
  const core = popover.findAll('circle')[1]!.element;
  const draw = vi.spyOn(core, 'setAttribute');
  async function tick(timestamp: number) {
    now = timestamp;
    const callbacks = [...pending.values()];
    pending.clear();
    for (const cb of callbacks) cb(now);
    await nextTick();
  }
  try {
    for (let i = 1; i <= 120; i++) await tick(i * 1000 / 120);
    expect(draw.mock.calls.filter(([name]) => name === 'r')).toHaveLength(30);
    await widget.setProps({visible: true});
    expect(pending.size).toBe(2);
    await popover.setProps({visible: false});
    expect(pending.size).toBe(1);
    await widget.setProps({reducedMotion: true});
    expect(pending.size).toBe(0);
    await popover.setProps({visible: true});
    await popover.setProps({state: 'listening', level: 1});
    await tick(now + 60);
    const ring = popover.get('[stroke-dasharray="82 18"]');
    expect(Number(ring.attributes('r'))).toBeCloseTo(10 + 4 * (1 - Math.exp(-1)));
    await tick(now + 1000);
    await popover.setProps({level: 0});
    await tick(now + 180);
    expect(Number(ring.attributes('r'))).toBeCloseTo(10 + 4 * Math.exp(-1));
    await popover.setProps({visible: false, level: 1});
    await popover.setProps({visible: true});
    expect(ring.attributes('r')).toBe('14');
    await popover.setProps({reducedMotion: true});
    expect(ring.attributes('r')).toBe('12');
    expect(pending.size).toBe(0);
    await widget.setProps({state: 'working', reducedMotion: false});
    expect(pending.size).toBe(1);
  } finally {
    widget.unmount();
    popover.unmount();
  }
  expect(pending.size).toBe(0);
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
