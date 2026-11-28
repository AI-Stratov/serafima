import {afterEach, expect, test} from 'vitest';
import {cabinet, unmountAll} from './cabinet.js';

afterEach(unmountAll);

async function shown(section, overview) {
  const c = await cabinet();
  await c.open(section);
  await c.handle({type: 'cabinet', problems: [], day: {urgent: 0, asked: 0, digest: 0, silent: 0, rows: []}, ...overview});
  return c;
}

const kase = extra => ({
  id: 4, goal: 'релиз', done_when: 'выкачен', check_at: 'завтра', plan: '', facts: [], steps: [],
  foreign: false, kind: 'слово вида', state: 'любое слово', assignee: 'любое имя', ...extra,
});

test('подсказка об остановленной работе идёт по состоянию и хозяину, а не по словам', async () => {
  const hint = /ждёт твоего слова/;
  expect((await shown('cases', {cases: [kase({status: 'with_owner', holder: 'sima'})]})).text()).toMatch(hint);
  expect((await shown('cases', {cases: [kase({status: 'with_owner', holder: 'owner'})]})).text()).not.toMatch(hint);
  expect((await shown('cases', {cases: [kase({status: 'working', holder: 'sima', state: 'у владельца'})]})).text()).not.toMatch(hint);
});

test('заметка из чужого текста помечена по признаку, а не по источнику', async () => {
  const c = await shown('knowledge', {profile: '', journal: []});
  await c.handle({type: 'memory', query: '', notes: [
    {id: 1, at: 't', text: 'a', source: 'любой источник', foreign: true},
    {id: 2, at: 't', text: 'b', source: 'чужой текст', foreign: false},
  ]});
  const captions = [...c.main().querySelectorAll('.s-settings .item small')].filter(s => /(^|· )t( ·|$)/.test(s.textContent));
  expect(captions.map(s => s.classList.contains('foreign'))).toEqual([true, false]);
  expect(captions.map(s => s.textContent.startsWith('чужое · '))).toEqual([true, false]);
});

test('запись журнала: вид по перечислению, подпись - словом сервера', async () => {
  const entry = extra => ({at: 't', origin: 'разговор', key: 'k', what: 'сделала', effect: '', args: '', ok: false, result: '', role: '', ...extra});
  const c = await shown('journal', {profile: '', journal: [entry({kind: 'action', word: 'xx'}), entry({kind: 'refused', word: 'новое слово'})]});
  const rows = [...c.main().querySelectorAll('.s-settings .item .grow')].map(r => r.textContent);
  expect(rows.some(s => s.includes('новое слово: сделала'))).toBe(true);
  expect(rows.some(s => s.includes('сделала - ошибка') && !s.includes('xx'))).toBe(true);
  const lines = [...c.main().querySelectorAll('.s-settings .item .grow > span')];
  expect(lines.map(l => [l.textContent.includes('ошибка'), l.classList.contains('warn')])).toEqual([[false, false], [true, true]]);
});

test('«ведёт» пишется у чужих дел по хозяину, а не по имени', async () => {
  const caption = async extra => (await shown('cases', {cases: [kase(extra)]})).main().querySelector('.s-card .head small').textContent;
  expect(await caption({holder: 'sima', assignee: 'Сима'})).not.toMatch(/ведёт/);
  expect(await caption({holder: 'sima', assignee: 'Ольга'})).not.toMatch(/ведёт/);
  expect(await caption({holder: 'executor', assignee: 'Сима'})).toMatch(/ведёт Сима/);
});

test('на решение: пара предлагает оставить свою, одинокая чужая - «Своя» и «Забыть»; пусто - группы нет', async () => {
  const mine = {id: 1, at: '2026-10-30 10:00', text: 'своя заметка', source: 'разбор разговора', foreign: false};
  const foreign = {id: 2, at: '2026-10-29 09:00', text: 'чужая заметка', source: 'чужой текст', foreign: true};
  const c = await shown('knowledge', {
    profile: '', journal: [],
    mixed_pairs: [[mine, foreign]],
    foreign_notes: [{id: 3, at: '2026-10-28 08:00', text: 'одинокая', source: 'чужой текст', foreign: true}],
  });
  const rows = [...c.main().querySelectorAll('.s-settings .item')];
  expect(rows.map(r => r.textContent)).toEqual([expect.stringContaining('своя заметка'), expect.stringContaining('одинокая')]);
  const buttons = rows.flatMap(r => [...r.querySelectorAll('button')].map(b => b.textContent.trim()));
  expect(buttons).toEqual(['Оставить новую', 'Своя', 'Забыть']);
  expect(await shown('knowledge', {profile: '', journal: []}).then(c => c.main().textContent)).not.toContain('На решение');
});
