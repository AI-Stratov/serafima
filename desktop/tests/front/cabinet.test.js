import {afterEach, expect, test} from 'vitest';
import {cabinet, submit, type, unmountAll} from './cabinet.js';

afterEach(unmountAll);

const schedule = (extra = {}) => ({
  lines: [
    {label: 'Работа', value: 'пн-пт 09:00-18:00', note: ''},
    {label: 'Сон', value: '23:00-08:00', note: 'по умолчанию'},
    {label: 'Тишина', value: 'до 15:00', note: 'разовая, не сон'},
  ],
  work: '09:00-18:00',
  sleep: '',
  ...extra,
});
const day = {urgent: 0, asked: 0, digest: 0, silent: 0, rows: []};

async function attention(overview) {
  const c = await cabinet();
  await c.open('attention');
  await c.handle({type: 'cabinet', problems: [], day, ...overview});
  const form = () => c.main().querySelector('form.s-schedule');
  return {...c, form, fields: () => [...form().querySelectorAll('input')]};
}

test('раздел называется «Внимание» и показывает работу, сон и тишину с их происхождением', async () => {
  const c = await attention({schedule: schedule()});
  expect(c.nav().map(b => b.textContent)).toContain('Внимание');
  expect(c.nav().map(b => b.textContent)).not.toContain('Промолчала');
  for (const piece of ['Работа', 'пн-пт 09:00-18:00', '23:00-08:00', 'по умолчанию', 'до 15:00', 'разовая, не сон']) expect(c.text()).toContain(piece);
});

test('форма отправляет работу и сон тем же файлом, пустой сон - умолчание', async () => {
  const c = await attention({schedule: schedule()});
  const [workFrom, workTo, bed, wake] = c.fields();
  expect([workFrom.value, workTo.value, bed.value]).toEqual(['09:00', '18:00', '']);
  await submit(c.form());
  expect(c.sent.at(-1)).toEqual({type: 'act', act: 'set_schedule', work: '09:00-18:00', sleep: ''});
  await type(bed, '01:00');
  await type(wake, '08:00');
  await submit(c.form());
  expect(c.sent.at(-1)).toEqual({type: 'act', act: 'set_schedule', work: '09:00-18:00', sleep: '01:00-08:00'});
});

test('время в расписании - 24 часа: поле не системное, короткая запись дополняется, неверная объясняется', async () => {
  const c = await attention({schedule: schedule()});
  const [, workTo, bed, wake] = c.fields();
  expect(c.fields().every(f => f.type === 'text')).toBe(true);
  await type(bed, '2330');
  await type(wake, '8');
  await submit(c.form());
  expect(c.sent.at(-1)).toEqual({type: 'act', act: 'set_schedule', work: '09:00-18:00', sleep: '23:30-08:00'});
  await type(workTo, '25:00');
  const before = c.sent.length;
  await submit(c.form());
  await c.settle();
  expect(c.sent.length).toBe(before);
  expect(c.text()).toContain('по 24 часа');
});

test('сон с одним концом не отправляется, а объясняется в полосе', async () => {
  const c = await attention({schedule: schedule({sleep: '23:00-08:00'})});
  const [, , bed, wake] = c.fields();
  expect(bed.value).toBe('23:00');
  await type(wake, '');
  const before = c.sent.length;
  await submit(c.form());
  await c.settle();
  expect(c.sent.slice(before).filter(m => m.type === 'act')).toEqual([]);
  expect(c.root.querySelector('[data-note]').textContent).toMatch(/и когда ложишься, и когда встаёшь/);
});

test('смена расписания с сервера видна в полях', async () => {
  const c = await attention({schedule: schedule()});
  await c.handle({type: 'cabinet', problems: [], day, schedule: schedule({sleep: '01:00-08:00'})});
  expect(c.fields()[2].value).toBe('01:00');
});

test('набранное в поле переживает обзор с теми же данными', async () => {
  const c = await attention({schedule: schedule()});
  await type(c.fields()[2], '02:00');
  await c.handle({type: 'cabinet', problems: [], day, schedule: schedule()});
  expect(c.fields()[2].value).toBe('02:00');
});

test('обрыв связи - постоянная полоса до ответа сервера, а не исчезающая подсказка', async () => {
  const c = await attention({schedule: schedule()});
  await c.down('Сервер недоступен.');
  const lost = c.root.querySelector('[data-down]');
  expect(lost.textContent).toBe('Сервер недоступен.');
  expect(lost.classList.contains('bad')).toBe(true);
  expect(c.root.querySelector('[data-note]')).toBeNull();
  await c.handle({type: 'hello'});
  expect(c.root.querySelector('[data-down]')).toBeNull();
});

test('протоколы с настройкой меняются прямо в карточке: часы сводки, день сводки за неделю, утро робота', async () => {
  const c = await cabinet();
  await c.open('skills');
  await c.handle({type: 'cabinet', problems: [], skills: [], roles: [], connectors: [], protocols: [
    {kind: 'tunable', name: 'Сводка', on: 'в начале', give: 'g', deliver: 'd', knob: 'digest'},
    {kind: 'tunable', name: 'Сводка за неделю', on: 'по пятницам', give: 'g', deliver: 'd', knob: 'weekly', value: 'пт'},
    {kind: 'tunable', name: 'Утро робота', on: 'утром', give: 'g', deliver: 'd', knob: 'morning', value: 'off'},
  ]});
  const main = c.main();
  const digest = main.querySelector('input.s-field');
  const weekly = main.querySelector('select');
  const morning = main.querySelector('[role="switch"]');
  await type(digest, '09:30, 16:00');
  await submit(digest.form);
  expect(c.sent.at(-1)).toEqual({type: 'act', act: 'tune_protocol', knob: 'digest', value: '09:30, 16:00'});
  expect(weekly.value).toBe('пт');
  expect([...weekly.options].map(o => o.value)).toEqual(['', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'вс', 'off']);
  await type(weekly, 'off');
  expect(c.sent.at(-1)).toEqual({type: 'act', act: 'tune_protocol', knob: 'weekly', value: 'off'});
  expect(morning.getAttribute('aria-checked')).toBe('false');
  morning.click();
  await c.settle();
  expect(c.sent.at(-1)).toEqual({type: 'act', act: 'tune_protocol', knob: 'morning', value: ''});
});

test('опасное подтверждается вторым нажатием той же кнопки, без связи кнопка возвращается', async () => {
  const c = await cabinet({ok: false});
  await c.handle({type: 'cabinet', problems: [], cases: [], reminders: [{id: 5, at: 'завтра', note: 'позвонить'}]});
  const button = () => [...c.main().querySelectorAll('button')].find(b => /Снять|Точно\?/.test(b.textContent));
  button().click();
  await c.settle();
  expect(button().textContent.trim()).toBe('Точно?');
  expect(c.sent.some(m => m.act === 'cancel_reminder')).toBe(false);
  button().click();
  await c.settle();
  expect(c.sent.at(-1)).toEqual({type: 'act', act: 'cancel_reminder', id: 5});
  expect(c.root.querySelector('[data-note]').textContent).toBe('Нет связи с сервером, действие не ушло.');
  expect(button().disabled).toBe(false);
  expect(button().textContent.trim()).toBe('Снять');
});
