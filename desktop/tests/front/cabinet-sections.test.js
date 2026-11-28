import {afterEach, expect, test} from 'vitest';
import {cabinet, submit, type, unmountAll} from './cabinet.js';

afterEach(unmountAll);

const attempt = {
  id: 9, goal: 'разведка', done_when: '', check_at: '', plan: '', facts: [], steps: [], foreign: false,
  kind: 'попытка', status: 'review', state: 'на приёмке', holder: 'executor', assignee: 'GLM',
  key: 'm-slug-9', lease: 'm-lease', verdict: 'm-verdict', undecided: true, acceptable: true, children: [],
};

const full = {
  type: 'cabinet', problems: [],
  profile: 'm-profile', rules: ['m-rule'], critical: ['m-critical'],
  trust: [{key: 'm-trust-key', title: 'm-trust-title', level: 'ask'}],
  connectors: [{id: 'm-conn-id', kind: 'm-conn-kind', name: 'm-conn-name', write: false, prod: false, watch: false, secret: true}],
  skills: [{id: 's', name: 'm-skill', description: 'd', text: 't'}],
  protocols: [
    {kind: 'skill', name: 'm-protocol', on: 'm-protocol-on', only: ['m-protocol-only'], give: 'm-protocol-give', deliver: 'm-protocol-deliver', catch_up: 'm-protocol-catch', last: '2026-10-22T09:00:00+03:00', next: '2026-10-23T09:00:00+03:00'},
    {kind: 'tunable', name: 'm-tunable', on: 'm-tunable-on', give: 'm-tunable-give', deliver: 'm-tunable-deliver', knob: 'weekly', value: 'пт'},
    {kind: 'tunable', name: 'm-morning', on: 'm-morning-on', give: 'm-morning-give', deliver: 'm-morning-deliver', knob: 'morning', value: 'off'},
    {kind: 'tunable', name: 'm-digest', on: 'm-digest-on', give: 'm-digest-give', deliver: 'm-digest-deliver', knob: 'digest'},
    {kind: 'builtin', name: 'm-builtin', on: 'm-builtin-on', give: 'm-builtin-give', deliver: 'm-builtin-deliver'},
  ],
  roles: [{id: 'r', name: 'm-role', description: 'd', triggers: ['m-trigger'], status: 'active', word: 'активна', place: '', counts: 'm-counts', text: 'm-role-text'}],
  cases: [
    {id: 1, goal: 'm-case-open', done_when: '', check_at: '', plan: '', facts: [], steps: [], foreign: false, status: 'working', holder: 'sima', children: [attempt]},
    {id: 2, goal: 'm-case-await', done_when: '', check_at: '', plan: '', facts: [], steps: [], foreign: false, status: 'done', holder: 'sima', awaiting: true, children: []},
    {id: 3, goal: 'm-case-closed', done_when: '', check_at: '', plan: '', facts: [], steps: [], foreign: false, status: 'accepted', holder: 'sima', closed: true, children: []},
  ],
  reminders: [{id: 1, at: 'завтра', note: 'm-reminder'}],
  journal: [{at: 't', origin: 'разговор', key: 'k', what: 'm-journal', effect: '', args: '', ok: true, result: '', role: '', kind: 'action', word: ''}],
  day: {urgent: 1, asked: 2, digest: 3, silent: 1, rows: [{at: 't', source: 's', what: 'm-silent', reason: 'r', text: ''}]},
  acceptance: {week: {closed: 0, accepted: 0}, month: {closed: 0, accepted: 0}, rows: [
    {slug: 'm-slug-9', title: 'разведка', checks: 1, unconfirmed: false, impossible: false, text: 'm-report-text', accepted: null, reason: '', verdict: 'accept'},
    {slug: 'old', title: 'm-report-decided', checks: 1, unconfirmed: false, impossible: false, text: '', accepted: true, reason: '', verdict: 'accept'},
  ]},
  pause: {since: '10:00', by: 'владелец', reason: 'm-pause'},
  refused: [{id: 77, at: 't', title: 'm-refused', details: 'm-refused-details'}],
  platform: {limit: 4, busy: 1, queued: 0, refusals: 5, waits: 6, asks: 7, asks_per_day: 8, until: 'm-until'},
  limits: [
    {key: 'interruptions', title: 'm-limit-norm', value: 8, ceiling: 12, owner: false, last: 'm-limit-last'},
    {key: 'parallel', title: 'm-limit-parallel', value: 6, ceiling: 5, owner: true},
    {key: 'merge_requests', title: 'm-limit-mr', value: 3, ceiling: 6, owner: false},
  ],
  metrics: {days: 7, sections: [{title: 'm-metric', lines: [], notes: []}]},
  prompts: {version: 'm-version', packages: []},
  backup: {place: 'm-backup-place', running: false, parts: [], left_out: []},
  runners: [{host: 'm-runner', online: true, seen: '', works: 0, executors: []}],
  body: {link: 'm-body-link', voice: 'v', rules: [], source: 's', cues: []},
  schedule: {lines: [{label: 'Работа', value: 'm-work', note: ''}], work: '09:00-18:00', sleep: ''},
};

async function opened() {
  const c = await cabinet();
  await c.handle(full);
  return {
    ...c,
    async in(id) {
      await c.open(id);
      await c.handle(full);
      return c.main();
    },
  };
}

const leaves = (root, text) => [...root.querySelectorAll('*')].filter(n => [...n.childNodes].some(t => t.nodeType === Node.TEXT_NODE && t.textContent.includes(text)));
const titles = root => [...root.querySelectorAll('.s-group-title')].filter(t => !t.closest('details details, section details')).map(t => t.textContent);

test('слева восемь разделов в четырёх подписанных группах', async () => {
  const c = await opened();
  const order = [...c.root.querySelectorAll('.s-nav > .label, .s-nav > button')].map(b => b.textContent);
  expect(order).toEqual(['Работа', 'Дела', 'Журнал', 'Как Сима себя ведёт', 'Внимание', 'Доверие', 'Навыки', 'Память', 'Знания', 'Сима и робот', 'Робот', 'Сима']);
});

test('выбранный раздел отмечен и назван заголовком', async () => {
  const c = await opened();
  const main = await c.in('trust');
  expect(c.nav().filter(b => b.getAttribute('aria-current') === 'page').map(b => b.textContent)).toEqual(['Доверие']);
  expect(main.querySelector('h2').textContent).toBe('Доверие');
});

test('ничего из прежних разделов не потерялось', async () => {
  const c = await opened();
  let seen = '';
  for (const id of c.nav().map(b => b.dataset.section)) seen += (await c.in(id)).textContent;
  const markers = [...new Set(JSON.stringify(full).match(/m-[a-z0-9-]+/g))];
  expect(markers.filter(m => !seen.includes(m))).toEqual([]);
});

test('«Ждут тебя» наверху «Дел»: попытка с кнопками и текстом отчёта, в дереве и в «Приёмке» без повтора', async () => {
  const c = await opened();
  const main = await c.in('cases');
  expect(titles(main)).toEqual(['Ждут тебя', 'Открытые', 'Напоминания', 'Пауза', 'Приёмка', 'Закрытые недавно', 'Раннеры']);
  const top = main.querySelector('section').textContent;
  for (const piece of ['m-case-await', 'm-slug-9', 'm-report-text', 'Принять', 'Отклонить']) expect(top).toContain(piece);
  expect([...main.querySelectorAll('button')].filter(b => b.textContent.trim() === 'Отклонить')).toHaveLength(1);
  expect(main.textContent.split('m-report-text')).toHaveLength(2);
  expect(main.textContent).toContain('m-report-decided');
  expect(main.textContent).toMatch(/выше, в «Ждут тебя»/);
});

test('без дел - пустое состояние вместо «Ждут тебя» и «Открытых», остальные группы на месте', async () => {
  const c = await cabinet();
  await c.handle({...full, cases: []});
  const main = c.main();
  expect(main.querySelector('.s-empty').textContent).toContain('Дел пока нет');
  expect(titles(main)).toEqual(['Напоминания', 'Пауза', 'Приёмка', 'Раннеры']);
});

test('механизмы - под «Подробнее»', async () => {
  const c = await opened();
  const hidden = async (id, text) => {
    const found = leaves(await c.in(id), text);
    return found.length > 0 && found.every(n => n.closest('details'));
  };
  expect(await hidden('cases', 'm-slug-9')).toBe(true);
  expect(await hidden('cases', 'm-lease')).toBe(true);
  expect(await hidden('trust', 'm-trust-key')).toBe(true);
  expect(await hidden('trust', 'запрос #77')).toBe(true);
  expect(await hidden('skills', 'm-conn-id')).toBe(true);
  expect(await hidden('skills', 'm-trigger')).toBe(true);
  expect(await hidden('sima', 'm-version')).toBe(true);
});

test('протоколы первыми в «Навыках»: свои открыто с последним запуском, вшитые свёрнуты', async () => {
  const c = await opened();
  const main = await c.in('skills');
  expect(titles(main)).toEqual(['Протоколы', 'Навыки', 'Роли', 'Подключения']);
  const own = leaves(main, 'm-protocol-on');
  expect(own.length && own.every(n => !n.closest('details'))).toBeTruthy();
  expect(leaves(main, 'последний раз')).not.toHaveLength(0);
  expect(leaves(main, 'следующий')).not.toHaveLength(0);
  const builtin = leaves(main, 'm-builtin-on');
  expect(builtin.length && builtin.every(n => n.closest('details') && !n.closest('details').open)).toBeTruthy();
});

test('раскрытая свёрнутая группа остаётся раскрытой после обзора и смены раздела', async () => {
  const c = await opened();
  let main = await c.in('skills');
  const fold = main.querySelector('details > summary.s-group-title').parentNode;
  fold.querySelector('summary').click();
  await c.settle();
  await c.handle(full);
  expect(main.querySelector('details > summary.s-group-title').parentNode.open).toBe(true);
  await c.in('cases');
  main = await c.in('skills');
  expect(main.querySelector('details > summary.s-group-title').parentNode.open).toBe(true);
});

test('обращения к владельцу считаются один раз - во «Внимании»', async () => {
  const c = await opened();
  expect((await c.in('attention')).textContent).toMatch(/7 из 8/);
  expect((await c.in('sima')).textContent).not.toMatch(/7 из 8/);
});

test('норма обращений - во «Внимании», работы разом - в «Платформе», свои MR - в «GitLab»; поле ставит значение', async () => {
  const c = await opened();
  const attention = await c.in('attention');
  expect(attention.textContent).toMatch(/m-limit-norm/);
  expect(attention.textContent).toMatch(/Сима меняет сама до 12/);
  expect(attention.textContent).not.toMatch(/m-limit-parallel/);
  const sima = (await c.in('sima')).textContent;
  expect(sima).toMatch(/m-limit-parallel/);
  expect(sima).toMatch(/выше 5 - твоим решением/);
  expect(sima).toMatch(/m-limit-mr: 3 Сима сама только опускает, до 6 - твоим решением/);
  const form = [...(await c.in('attention')).querySelectorAll('form')].find(f => f.textContent.includes('Поставить'));
  await type(form.querySelector('input'), '10');
  await submit(form);
  expect(c.sent.at(-1)).toEqual({type: 'act', act: 'set_limit', key: 'interruptions', value: 10});
});

test('поиск по памяти отправляет запрос, а набранное переживает смену раздела', async () => {
  const c = await opened();
  let main = await c.in('knowledge');
  const field = main.querySelector('input[type="search"]');
  await type(field, 'кофе');
  await c.in('trust');
  main = await c.in('knowledge');
  expect(main.querySelector('input[type="search"]').value).toBe('кофе');
  await submit(main.querySelector('form'));
  expect(c.sent.at(-1)).toEqual({type: 'memory', query: 'кофе'});
  await c.handle({type: 'memory', query: 'кофе', notes: [{id: 42, text: 'не пьёт кофе после шести', at: '12.10', source: 'из разговора', until: '2026-11-15'}]});
  expect(c.main().textContent).toContain('не пьёт кофе после шести');
  expect(c.main().textContent).toContain('до 2026-11-15');
});

test('отменённая заметка помечена вместо срока, отменяется кнопкой с подтверждением', async () => {
  const c = await opened();
  await c.in('knowledge');
  await c.handle({type: 'memory', query: '', notes: [
    {id: 42, at: '12.10', text: 'не пьёт кофе после шести', source: 'из разговора', retracted: 'отменил владелец: правило больше не нужно'},
    {id: 43, at: '11.10', text: 'стенд signal - dev2', source: 'из разговора', until: '2026-11-15'},
  ]});
  const rows = [...c.main().querySelectorAll('.s-settings .item')];
  const cancelled = rows.find(r => r.textContent.includes('не пьёт кофе'));
  expect(cancelled.textContent).toContain('отменена');
  expect(cancelled.textContent).not.toContain('до 2026-11-15');
  expect([...cancelled.querySelectorAll('button')].map(b => b.textContent.trim())).toEqual(['Забыть']);
  const live = rows.find(r => r.textContent.includes('стенд signal'));
  expect(live.textContent).toContain('до 2026-11-15');
  expect(live.textContent).not.toContain('отменена');
  const acts = () => c.sent.filter(s => s.type === 'act');
  const cancel = [...live.querySelectorAll('button')].find(b => b.textContent.trim() === 'Отменить');
  cancel.click();
  await c.settle();
  expect(acts()).toEqual([]);
  cancel.click();
  await c.settle();
  expect(acts().at(-1)).toEqual({type: 'act', act: 'retract_note', id: 43});
});

test('отказ сервера возвращает ступень доверия к сохранённой', async () => {
  const c = await opened();
  const main = await c.in('trust');
  const level = () => c.main().querySelector('.s-segment [aria-checked="true"]').textContent;
  [...main.querySelectorAll('.s-segment button')].find(b => b.textContent === 'делать молча').click();
  await c.settle();
  expect(c.sent.at(-1)).toEqual({type: 'act', act: 'set_trust', key: 'm-trust-key', level: 'allow'});
  expect(level()).toBe('делать молча');
  await c.handle({type: 'acted', ok: false, message: 'Не вышло.'});
  expect(level()).toBe('спрашивать');
  expect(c.root.querySelector('[data-note]').classList.contains('bad')).toBe(true);
});

test('раскрытая запись журнала остаётся той же, когда сверху приходит новая', async () => {
  const c = await opened();
  await c.in('journal');
  const record = (at, what) => ({at, origin: 'разговор', key: 'k', what, effect: '', args: '', ok: true, result: `итог ${what}`, role: '', kind: 'action', word: ''});
  await c.handle({...full, journal: [record('1', 'первая'), record('2', 'вторая')]});
  const main = c.main();
  const details = () => [...main.querySelectorAll('.s-settings .item')].filter(r => r.textContent.includes('Итог'));
  details().find(r => r.textContent.includes('первая')).querySelector('details').open = true;
  await c.handle({...full, journal: [record('1', 'первая'), record('2', 'вторая'), record('3', 'третья')]});
  expect(details().filter(r => r.querySelector('details').open).map(r => r.textContent)).toEqual([expect.stringContaining('первая')]);
});

test('набранное в пределе переживает обзор, пока значение на сервере то же', async () => {
  const c = await opened();
  const field = () => [...c.main().querySelectorAll('form')].find(f => f.textContent.includes('Поставить')).querySelector('input');
  await c.in('attention');
  await type(field(), '11');
  await c.handle({...full, limits: full.limits.map(l => ({...l}))});
  expect(field().value).toBe('11');
  await c.handle({...full, limits: [{...full.limits[0], value: 9}, full.limits[1]]});
  expect(field().value).toBe('9');
});

test('без связи кнопка снова доступна, а набранное и раскрытое остаются', async () => {
  const c = await cabinet({ok: false});
  await c.handle(full);
  await c.open('attention');
  await c.handle({...full, day: {...full.day, rows: [{...full.day.rows[0], text: 'm-silent-why'}]}});
  const form = [...c.main().querySelectorAll('form')].find(f => f.textContent.includes('Поставить'));
  await type(form.querySelector('input'), '10');
  const more = c.main().querySelector('details');
  more.open = true;
  await submit(form);
  await c.settle();
  expect(c.root.querySelector('[data-note]').textContent).toBe('Нет связи с сервером, значение не изменено.');
  expect(form.isConnected).toBe(true);
  expect(form.querySelector('input').value).toBe('10');
  expect(more.isConnected && more.open).toBe(true);
});
