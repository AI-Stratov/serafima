import {afterEach, expect, test} from 'vitest';
import {cabinet, unmountAll} from './cabinet.js';

afterEach(unmountAll);

const plain = x => JSON.parse(JSON.stringify(x));
const hello = {type: 'hello', version: 2, persona: {id: 'serafima', name: 'Сима'}, hears: true};

async function robot(mic, greeting = hello) {
  const saved = [];
  const c = await cabinet({tauri: {
    mic_settings: () => Promise.resolve(mic),
    mic_devices: () => Promise.resolve(['MacBook Pro Microphone', 'AirPods']),
    set_mic: args => {
      saved.push(plain(args.mic));
      return Promise.resolve(null);
    },
  }});
  await c.handle(greeting);
  await c.handle({type: 'cabinet', problems: [], body: {link: 'на связи', voice: 'голос kseniya', rules: [], source: 'набор', cues: []}});
  await c.open('body');
  await c.settle();
  const language = () => c.main().querySelector('.s-segment[aria-label="Язык"]');
  return {...c, saved, language, selects: () => [...c.main().querySelectorAll('select')], toggle: () => c.main().querySelector('[role="switch"]')};
}

test('строка голоса - в «Роботе», правка уходит в те же настройки, что у значка', async () => {
  const c = await robot({device: 'AirPods', language: 'auto', hold: true});
  expect(c.selects()).toHaveLength(1);
  expect(c.main().textContent).toContain('Голос с мака');
  [...c.language().querySelectorAll('button')].find(b => b.textContent === 'Русский').click();
  expect(c.toggle().getAttribute('aria-checked')).toBe('true');
  c.toggle().click();
  await c.settle();
  expect(c.saved).toEqual([
    {device: 'AirPods', language: 'ru', hold: true},
    {device: 'AirPods', language: 'auto', hold: false},
  ]);
});

test('правка в меню значка видна в кабинете', async () => {
  const c = await robot({device: null, language: 'auto', hold: true});
  c.listened['mic-settings']({payload: {device: null, language: 'ru', hold: false}});
  await c.settle();
  expect(c.toggle().getAttribute('aria-checked')).toBe('false');
  expect(c.language().querySelector('[aria-checked="true"]').textContent).toBe('Русский');
});

test('микрофон, которого нет среди подключённых, остаётся в списке с пометкой', async () => {
  const c = await robot({device: 'USB Mic', language: 'auto', hold: true});
  expect([...c.selects()[0].options].map(o => o.textContent)).toEqual(['Как в системе', 'MacBook Pro Microphone', 'AirPods', 'USB Mic - не подключён']);
  expect(c.selects()[0].value).toBe('USB Mic');
});

test('без распознавания на сервере строки нет', async () => {
  const c = await robot({device: null, language: 'auto', hold: true}, {...hello, hears: false});
  expect(c.main().textContent).not.toContain('Голос с мака');
});
