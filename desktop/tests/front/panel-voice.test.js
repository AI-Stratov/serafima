import {afterAll, afterEach, expect, test} from 'vitest';
import {hello, panel, unmountAll} from './panel.js';

const realCapture = HTMLElement.prototype.setPointerCapture;

HTMLElement.prototype.setPointerCapture = function () {};
afterEach(() => unmountAll());
afterAll(() => { HTMLElement.prototype.setPointerCapture = realCapture; });

const tick = () => new Promise(r => setTimeout(r, 0));
const mic = p => p.$('.s-composer .mic');
const press = (p, type) => mic(p).dispatchEvent(new PointerEvent(type, {button: 0, pointerId: 1, bubbles: true, cancelable: true}));

async function voice(commands = {}) {
  const p = await panel({tauri: commands});
  await p.handle(hello(true));
  return p;
}

async function submit(p) {
  p.$('.s-composer').requestSubmit();
  await p.settle();
}

test('значок есть, только когда сервер слышит', async () => {
  const p = await voice();
  expect(mic(p)).not.toBeNull();
  await p.handle(hello(false));
  expect(mic(p)).toBeNull();
});

test('распознанное ложится в поле и без правки уходит с пометкой «голосом»', async () => {
  const p = await voice();
  await p.handle({type: 'transcript', text: 'Что с релизом?'});
  expect(p.$('textarea').value).toBe('Что с релизом?');
  expect(p.sent.filter(m => m.type === 'chat')).toEqual([]);
  await submit(p);
  expect(p.sent.at(-1)).toEqual({type: 'chat', text: 'Что с релизом?', voice: true});
  await p.handle({type: 'transcript', text: 'Что с релизом?'});
  p.state.text = 'Что с релизом nimbus?';
  await submit(p);
  expect(p.sent.at(-1)).toEqual({type: 'chat', text: 'Что с релизом nimbus?'});
  p.state.text = 'Глянь';
  await p.handle({type: 'transcript', text: 'что с релизом'});
  expect(p.$('textarea').value).toBe('Глянь что с релизом');
  await submit(p);
  expect(p.sent.at(-1)).toEqual({type: 'chat', text: 'Глянь что с релизом'});
});

test('не расслышала - спокойная подсказка, поле не тронуто', async () => {
  const p = await voice();
  p.state.text = 'черновик';
  await p.handle({type: 'transcript', unheard: 'Не расслышала.'});
  const note = p.$('[data-note]');
  expect(note.textContent).toBe('Не расслышала.');
  expect(note.classList.contains('bad')).toBe(false);
  expect(p.$('textarea').value).toBe('черновик');
});

test('держать значок: нажала - запись, отпустила - остановка после включения', async () => {
  let started;
  const on = new Promise(r => { started = r; });
  const p = await voice({mic_start: () => on, mic_stop: () => Promise.resolve(true)});
  await tick();
  press(p, 'pointerdown');
  await p.settle();
  expect(mic(p).classList.contains('on')).toBe(true);
  press(p, 'pointerup');
  await p.settle();
  expect(p.called).not.toContain('mic_stop');
  started(true);
  await p.settle();
  expect(p.called.filter(c => c === 'mic_stop')).toHaveLength(1);
  expect(mic(p).classList.contains('wait')).toBe(true);
  mic(p).click();
  expect(p.called.filter(c => c === 'mic_start')).toHaveLength(1);
});

test('без удержания щелчок начинает и щелчок заканчивает', async () => {
  const p = await voice({mic_settings: () => Promise.resolve({device: null, language: 'ru', hold: false})});
  await p.settle();
  expect(mic(p).title).toMatch(/ещё раз/);
  mic(p).click();
  await p.settle();
  mic(p).click();
  await p.settle();
  expect(p.called.filter(c => c.startsWith('mic_') && c !== 'mic_settings')).toEqual(['mic_start', 'mic_stop']);
});

test('режим, сменённый в кабинете, сразу действует у значка', async () => {
  const p = await voice();
  await p.settle();
  expect(mic(p).title).toMatch(/держи/);
  p.listened['mic-settings']({payload: {device: null, language: 'auto', hold: false}});
  await p.settle();
  expect(mic(p).title).toMatch(/ещё раз/);
  mic(p).click();
  expect(p.called).toContain('mic_start');
});

test('правый клик по значку - микрофон, язык и запись, выбор сохраняется', async () => {
  const saved = [];
  const p = await voice({
    mic_devices: () => Promise.resolve(['MacBook Pro Microphone', 'AirPods']),
    set_mic: args => {
      saved.push(args.mic);
      return Promise.resolve();
    },
  });
  mic(p).dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: 300, clientY: 600}));
  await p.settle();
  const menu = p.$('.s-menu');
  expect([...menu.querySelectorAll('.label')].map(l => l.textContent)).toEqual(['Микрофон', 'Язык', 'Запись']);
  [...menu.querySelectorAll('button')].find(b => b.textContent.includes('AirPods')).click();
  await p.settle();
  expect(saved).toEqual([{device: 'AirPods', language: 'auto', hold: true}]);
  expect(p.$('.s-menu')).toBeNull();
});

test('запись отменяется, когда панель теряет фокус', async () => {
  const p = await voice({mic_start: () => Promise.resolve(false)});
  await tick();
  press(p, 'pointerdown');
  await p.settle();
  window.dispatchEvent(new Event('blur'));
  await p.settle();
  expect(p.called).toContain('mic_cancel');
  expect(mic(p).classList.contains('on')).toBe(false);
  press(p, 'pointerup');
  await p.settle();
  expect(p.called).not.toContain('mic_stop');
});

test('пока macOS спрашивает разрешение на микрофон, потеря фокуса запись не отменяет', async () => {
  let started;
  const on = new Promise(r => { started = r; });
  const p = await voice({mic_start: () => on, mic_stop: () => Promise.resolve(true)});
  await tick();
  press(p, 'pointerdown');
  window.dispatchEvent(new Event('blur'));
  started(true);
  await p.settle();
  window.dispatchEvent(new Event('blur'));
  await p.settle();
  expect(p.called).not.toContain('mic_cancel');
  press(p, 'pointerup');
  await p.settle();
  expect(p.called).toContain('mic_stop');
});

test('запись, вставшая сама на двух минутах, не уходит и значок гаснет', async () => {
  const p = await voice();
  await tick();
  press(p, 'pointerdown');
  p.listened['mic-ended']({});
  await p.settle();
  expect(mic(p).classList.contains('on')).toBe(false);
  expect(p.$('[data-note]').textContent).toMatch(/двух минут/);
  press(p, 'pointerup');
  await p.settle();
  expect(p.called).not.toContain('mic_stop');
});

test('у реплики, сказанной голосом, пометка источника рядом со временем', async () => {
  const p = await voice();
  await p.handle({type: 'history', lines: [{at: '2026-10-22T10:00:00Z', who: 'владелец', from: 'owner', text: 'закрой задачу', kind: 'owner', heard: 'body'}], deeds: []});
  expect(p.$('.s-line time').textContent).toMatch(/^голосом с робота · /);
});
