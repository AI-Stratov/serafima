import {afterEach, beforeEach, expect, test, vi} from 'vitest';
import {page} from 'vitest/browser';
import {cabinet, type, unmountAll} from './cabinet.js';
import {NOW, sections} from './fixtures.js';
import {PARTS} from '../../front/src/cabinet/store.js';
import {ready} from './look.js';

beforeEach(() => {
  vi.useFakeTimers({toFake: ['Date'], now: NOW});
});

afterEach(() => {
  vi.useRealTimers();
  unmountAll();
});

async function shown(overview = sections) {
  await page.viewport(720, 520);
  const c = await cabinet({tauri: {mic_settings: () => Promise.resolve({device: null, language: 'auto', hold: true}), mic_devices: () => Promise.resolve([])}});
  await c.handle({type: 'hello', hears: true});
  await c.handle(overview);
  await ready();
  return c;
}

const subs = c => [...c.root.querySelectorAll('.s-nav .sub button')];
const here = c => subs(c).filter(b => b.classList.contains('here')).map(b => b.textContent);
const still = async main => {
  let last = -1;
  for (let i = 0; i < 100 && last !== main.scrollTop; i++) {
    last = main.scrollTop;
    await new Promise(r => setTimeout(r, 50));
  }
};

test('подменю раскрыто только под выбранным разделом и называет его части', async () => {
  const c = await shown();
  expect(subs(c).map(b => b.textContent)).toEqual(['Ждут тебя', 'Открытые', 'Напоминания', 'Пауза', 'Приёмка', 'Закрытые недавно', 'Раннеры']);
  expect(c.root.querySelectorAll('.s-nav .sub')).toHaveLength(1);
  await c.open('trust');
  expect(subs(c).map(b => b.textContent)).toEqual(['Ступени', 'Правила', 'Критичное', 'Отклонённые']);
  expect(here(c)).toEqual(['Ступени']);
});

test('клик по части плавно прокручивает к ней, подсветка следует за прокруткой', async () => {
  const c = await shown();
  const main = c.main();
  subs(c).find(b => b.textContent === 'Приёмка').click();
  await c.settle();
  expect(here(c)).toEqual(['Приёмка']);
  await vi.waitFor(() => expect(main.scrollTop).toBeGreaterThan(0), {timeout: 2000, interval: 10});
  expect(here(c)).toEqual(['Приёмка']);
  await still(main);
  const title = [...main.querySelectorAll('.s-group-title')].find(t => t.textContent === 'Приёмка');
  expect(Math.abs(title.getBoundingClientRect().top - main.getBoundingClientRect().top - 8)).toBeLessThan(2);
  expect(here(c)).toEqual(['Приёмка']);

  main.scrollTop = 0;
  main.dispatchEvent(new Event('scroll'));
  await c.settle();
  expect(here(c)).toEqual(['Ждут тебя']);
  const open = [...main.querySelectorAll('.s-group-title')].find(t => t.textContent === 'Открытые');
  main.scrollTop = open.getBoundingClientRect().top - main.getBoundingClientRect().top;
  main.dispatchEvent(new Event('scroll'));
  await c.settle();
  expect(here(c)).toEqual(['Открытые']);
  main.scrollTop = main.scrollHeight;
  main.dispatchEvent(new Event('scroll'));
  await c.settle();
  expect(here(c)).toEqual(['Раннеры']);
});

const hits = c => [...c.root.querySelectorAll('.s-found .hit')];
const paths = c => hits(c).map(h => h.querySelector('.path')?.textContent);

test('поиск выпадает под полем: настройки, навыки, протоколы, части, заметки и записи журнала с путём', async () => {
  const c = await shown();
  await c.find('бриф');
  await vi.waitFor(() => expect(c.sent).toContainEqual({type: 'memory', query: 'бриф'}));
  await c.handle({type: 'memory', query: 'бриф', notes: [{id: 7, text: 'Бриф по утрам короче', at: '27.10', source: 'из разговора'}]});
  expect(c.main().querySelector('h2').textContent).toBe('Дела');
  expect(hits(c).map(h => [h.querySelector('mark').textContent, h.querySelector('.path').textContent])).toEqual([
    ['Бриф', 'Навык · Навыки › Навыки'],
    ['Бриф', 'Заметка · Знания › Заметки'],
    ['бриф', 'Запись · Журнал › Сегодня, 10:42'],
  ]);
  await c.find('сводк');
  expect(paths(c)).toContain('Протокол · Навыки › Протоколы');
  await c.find('обращений');
  expect(paths(c)).toEqual(['Норма обращений', 'Настройка · Внимание › Норма обращений']);
  expect(hits(c)[0].querySelector('.title').textContent).toBe('Внимание');
  await c.find('релиза 2.15');
  expect(paths(c)).toEqual(['Запись · Журнал › Сегодня, 10:13']);
  await c.find('нет такого слова');
  expect(c.root.querySelector('.s-found').textContent).toContain('Ничего не нашла');
});

test('найденное ведёт к месту и на две секунды подсвечивает его, Esc очищает поиск', async () => {
  const c = await shown();
  await c.find('m-нет');
  const field = c.root.querySelector('.s-nav input[type="search"]');
  field.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}));
  await c.settle();
  expect(field.value).toBe('');
  expect(c.root.querySelector('.s-found')).toBeNull();

  await c.find('Работ разом');
  hits(c)[0].click();
  await c.settle();
  expect(c.main().querySelector('h2').textContent).toBe('Сима');
  expect(field.value).toBe('');
  expect(c.root.querySelector('.s-found')).toBeNull();
  const lit = c.main().querySelector('.s-lit');
  expect(lit.textContent).toContain('Работ разом');
  const glowing = getComputedStyle(lit).backgroundColor;
  const box = c.main().getBoundingClientRect();
  const r = lit.getBoundingClientRect();
  expect(r.top >= box.top && r.bottom <= box.bottom).toBe(true);
  expect(here(c)).toEqual(['Платформа']);
  await vi.waitFor(() => expect(c.main().querySelector('.s-lit')).toBeNull(), {timeout: 3000});
  await vi.waitFor(() => expect(getComputedStyle(lit).backgroundColor).not.toBe(glowing), {timeout: 2000});
});

test('найденная часть раздела открывает раздел у этой части и подсвечивает её заголовок', async () => {
  const c = await shown();
  await c.find('промолч');
  expect(hits(c).map(h => [h.querySelector('.title').textContent, h.querySelector('.path mark').textContent])).toEqual([['Внимание', 'Промолч']]);
  hits(c)[0].click();
  await c.settle();
  expect(c.main().querySelector('h2').textContent).toBe('Внимание');
  expect(c.main().querySelector('.s-lit').textContent).toBe('Промолчала');
  expect(here(c)).toEqual(['Промолчала']);
});

test('Enter открывает первое найденное', async () => {
  const c = await shown();
  await c.find('Ступени');
  c.root.querySelector('.s-nav input[type="search"]').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter'}));
  await c.settle();
  expect(c.main().querySelector('h2').textContent).toBe('Доверие');
});

test('найденная заметка открывает память по тем же словам и подсвечивается, когда придёт', async () => {
  const c = await shown();
  await c.find('кофе');
  const note = {id: 42, text: 'не пьёт кофе после шести', at: '12.10', source: 'из разговора'};
  await c.handle({type: 'memory', query: 'кофе', notes: [note]});
  const before = c.sent.length;
  hits(c)[0].click();
  await c.settle();
  expect(c.sent.slice(before)).toContainEqual({type: 'memory', query: 'кофе'});
  await c.handle({type: 'memory', query: 'кофе', notes: [note]});
  expect(c.main().querySelector('.s-lit').textContent).toContain('не пьёт кофе');
  expect(c.main().querySelector('input[type="search"]').value).toBe('кофе');
});

test('части для поиска совпадают с тем, что разделы рисуют', async () => {
  const c = await shown();
  for (const id of Object.keys(PARTS)) {
    await c.open(id);
    expect(subs(c).map(b => b.textContent).filter(p => !PARTS[id].includes(p))).toEqual([]);
  }
});

const record = (i, at) => ({at, origin: 'разговор', key: 'k', what: `запись ${i}`, effect: '', args: `raw: ${i}`, ok: true, result: '', role: '', kind: 'action', word: 'действие', doing: `делаю ${i}`, outcome: `сделала ${i}`, detail: '', occasion: 'по твоей просьбе'});

test('журнал по дням: человеческая строка и повод, сырые аргументы только под «Подробнее»', async () => {
  const c = await shown();
  await c.open('journal');
  const main = c.main();
  expect(subs(c).map(b => b.textContent)).toEqual(['Сегодня', 'Вчера', 'Раньше']);
  const rows = day => [...[...main.querySelectorAll('section')].find(s => s.querySelector('.s-group-title').textContent === day).querySelectorAll('.item')];
  expect(rows('Сегодня').map(r => r.querySelector('.grow > span').textContent)).toEqual([
    'правлю навык «Утренний бриф»: черновик к 9:00 - готово',
    'ищу задачи релиза 2.15 в Jira - нашла 14',
    'открываю SIG-405 - не получилось',
  ]);
  expect(rows('Сегодня')[0].querySelector('.grow > small').textContent).toBe('по твоей кнопке');
  expect(rows('Сегодня')[2].querySelector('.grow > span').classList.contains('warn')).toBe(true);
  expect(rows('Вчера').map(r => r.querySelector('.value').textContent)).toEqual(['17:20']);
  expect(rows('Раньше').map(r => r.querySelector('.value').textContent)).toEqual(['25.10, 21:30']);
  for (const raw of ['timezone:', '--- name:', 'id: 4411']) {
    const found = [...main.querySelectorAll('*')].filter(n => [...n.childNodes].some(t => t.nodeType === Node.TEXT_NODE && t.textContent.includes(raw)));
    expect(found.length && found.every(n => n.closest('details') && !n.closest('details').open)).toBeTruthy();
  }
  await type(main.querySelector('input[type="search"]'), 'встречу');
  expect([...main.querySelectorAll('.item .grow > span')].map(s => s.textContent)).toEqual(['переношу встречу с командой на среду, 11:00 - перенесла']);
  expect([...main.querySelectorAll('.s-hint')].map(s => s.textContent)).toEqual(['За этот день ничего не нашла.', 'За этот день ничего не нашла.']);
});

test('журнал и память показывают последние 20, «Показать ещё» - следующие', async () => {
  const journal = Array.from({length: 45}, (_, i) => record(i, new Date(NOW.getTime() - (45 - i) * 60000).toISOString()));
  const c = await shown({...sections, journal});
  await c.open('journal');
  const shownRows = () => c.main().querySelectorAll('.s-settings .item').length;
  expect(shownRows()).toBe(20);
  expect(c.main().querySelector('.s-settings .item .grow > span').textContent).toBe('делаю 44 - сделала 44');
  const more = () => [...c.main().querySelectorAll('button')].find(b => b.textContent.trim() === 'Показать ещё');
  more().click();
  await c.settle();
  expect(shownRows()).toBe(40);
  more().click();
  await c.settle();
  expect(shownRows()).toBe(45);
  expect(more()).toBeUndefined();

  await c.open('knowledge');
  await c.handle({type: 'memory', query: '', notes: Array.from({length: 30}, (_, i) => ({id: i, text: `заметка ${i}`, at: '27.10', source: 'из разговора'}))});
  expect(c.main().querySelectorAll('.s-settings .item')).toHaveLength(20);
  more().click();
  await c.settle();
  expect(c.main().querySelectorAll('.s-settings .item')).toHaveLength(30);
  expect(more()).toBeUndefined();
});

test('поиск - комбобокс: список сразу после поля, стрелки выбирают, Enter открывает выбранное', async () => {
  const c = await shown();
  const field = c.root.querySelector('.s-nav input[type="search"]');
  expect(field.getAttribute('role')).toBe('combobox');
  expect(field.getAttribute('aria-expanded')).toBe('false');
  await c.find('сводк');
  const list = c.root.querySelector('.s-found');
  expect(field.getAttribute('aria-expanded')).toBe('true');
  expect(field.getAttribute('aria-controls')).toBe(list.id);
  expect(field.closest('label').nextElementSibling).toBe(list);
  const options = [...list.querySelectorAll('[role="option"]')];
  expect(field.getAttribute('aria-activedescendant')).toBe(options[0].id);
  field.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowDown'}));
  await c.settle();
  expect(field.getAttribute('aria-activedescendant')).toBe(options[1].id);
  expect(options.map(o => o.getAttribute('aria-selected'))).toEqual(options.map((_, i) => String(i === 1)));
  const chosen = options[1].querySelector('.title').textContent;
  field.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter'}));
  await c.settle();
  expect(c.main().querySelector('h2').textContent).toBe('Навыки');
  expect(document.activeElement.classList.contains('s-lit')).toBe(true);
  expect(document.activeElement.textContent).toContain(chosen.split(' · ')[0]);
});

test('после перехода к части фокус на её заголовке, подменю - группа со своим названием', async () => {
  const c = await shown();
  const sub = c.root.querySelector('.s-nav .sub');
  expect(sub.getAttribute('role')).toBe('group');
  expect(sub.getAttribute('aria-label')).toBe('Части раздела «Дела»');
  await c.find('промолч');
  hits(c)[0].click();
  await c.settle();
  expect(document.activeElement).toBe(c.main().querySelector('.s-group-title.s-lit'));
});

test('подсветка гаснет сама через две секунды настоящего времени', async () => {
  vi.useRealTimers();
  const c = await shown();
  await c.find('Ступени');
  hits(c)[0].click();
  await c.settle();
  const started = Date.now();
  expect(c.main().querySelector('.s-lit')).not.toBeNull();
  await vi.waitFor(() => expect(c.main().querySelector('.s-lit')).toBeNull(), {timeout: 4000, interval: 50});
  expect(Date.now() - started).toBeGreaterThan(1500);
});

test('ступень показывает выбранное, а после нового обзора - то, что на сервере', async () => {
  const c = await shown();
  await c.open('trust');
  const level = () => c.main().querySelector('.s-segment [aria-checked="true"]').textContent;
  [...c.main().querySelectorAll('.s-segment button')].find(b => b.textContent === 'делать молча').click();
  await c.settle();
  expect(level()).toBe('делать молча');
  await c.handle({...sections, trust: sections.trust.map(t => ({...t, level: 'allow'}))});
  expect(level()).toBe('делать молча');
  await c.handle({...sections, trust: sections.trust.map(t => ({...t, level: 'ask'}))});
  expect(level()).toBe('спрашивать');
});

test('сегмент как радиокнопки: в Tab только выбранный вариант, стрелки выбирают соседний', async () => {
  const c = await shown();
  await c.open('trust');
  const group = c.main().querySelector('.s-segment');
  const buttons = [...group.querySelectorAll('button')];
  expect(buttons.map(b => b.tabIndex)).toEqual([-1, 0, -1]);
  buttons[1].focus();
  buttons[1].dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight', bubbles: true}));
  await c.settle();
  expect(c.sent.at(-1)).toEqual({type: 'act', act: 'set_trust', key: 'jira_transition@work', level: 'allow'});
  expect(document.activeElement).toBe(buttons[2]);
  expect(buttons.map(b => b.tabIndex)).toEqual([-1, -1, 0]);
});

test('поиск по памяти не съедает пробел в конце набранного, на сервер уходит без него', async () => {
  const c = await shown();
  await c.open('knowledge');
  const field = c.main().querySelector('input[type="search"]');
  await type(field, 'кофе ');
  await new Promise(r => setTimeout(r, 400));
  await c.settle();
  expect(c.sent.at(-1)).toEqual({type: 'memory', query: 'кофе'});
  expect(c.main().querySelector('input[type="search"]').value).toBe('кофе ');
  await c.handle({type: 'memory', query: 'кофе', notes: [{id: 42, text: 'не пьёт кофе после шести', at: '12.10', source: 'из разговора'}]});
  expect(c.main().textContent).toContain('не пьёт кофе после шести');
});
