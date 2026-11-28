import {afterEach, expect, test, vi} from 'vitest';
import {page} from 'vitest/browser';
import {hello, panel, unmountAll} from './panel.js';

afterEach(() => {
  vi.useRealTimers();
  unmountAll();
  delete document.hasFocus;
});

const at = i => new Date(Date.UTC(2026, 9, 21, 10, 0, i)).toISOString();
const line = (i, extra = {}) => ({at: at(i), who: 'Сима', from: 'sima', text: `строка ${i}`, kind: 'reply', ...extra});
const lines = n => Array.from({length: n}, (_, i) => line(i));
const history = (ls, deeds = []) => ({type: 'history', lines: ls, deeds});
const shown = name => ({type: 'picture', name, image: {mime: 'image/png', data: 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='}});
const frame = () => new Promise(r => requestAnimationFrame(() => r()));
const focus = on => { document.hasFocus = () => on; };

async function scroll(p, top) {
  p.feed().scrollTop = top;
  await frame();
  await p.settle();
}

test('картинка, которой нет в новой истории, запрашивается заново', async () => {
  const p = await panel();
  const asked = () => p.sent.filter(m => m.type === 'picture').length;
  await p.handle(history([line(0, {image: 'a.png'})]), shown('a.png'));
  expect(p.$('img.picture').getAttribute('src')).toMatch(/^data:image\/png/);
  await p.handle(history([line(0, {image: 'a.png'})]));
  expect(asked()).toBe(1);
  await p.handle(history([line(1)]), history([line(0, {image: 'a.png'})]));
  expect(asked()).toBe(2);
});

test('картинка, чья строка ушла из обрезанной ленты, запрашивается заново', async () => {
  const p = await panel();
  await p.handle(history([line(0, {image: 'b.png'})]), shown('b.png'));
  await p.handle(...Array.from({length: 600}, (_, i) => ({type: 'said', ...line(i + 1)})));
  expect(p.all('[data-line]')).toHaveLength(600);
  await p.handle(history([line(0, {image: 'b.png'})]));
  expect(p.sent.filter(m => m.type === 'picture')).toHaveLength(2);
});

test('удалённая с сервера картинка - пометка вместо неё', async () => {
  const p = await panel();
  await p.handle(history([line(0, {image: 'c.png'})]), {type: 'picture', name: 'c.png', image: null});
  expect(p.$('.gone').textContent).toBe('картинка уже удалена с сервера');
  expect(p.$('img.picture')).toBeNull();
});

test('увиденным считается то, что на экране, пока панель в фокусе', async () => {
  await page.viewport(420, 640);
  const p = await panel();
  const seen = () => p.sent.filter(m => m.type === 'seen').map(m => m.at);
  focus(false);
  await p.handle(history(lines(40)));
  await scroll(p, 0);
  await p.handle({type: 'unread', count: 39, first: at(1)});
  expect(seen()).toEqual([]);
  focus(true);
  window.dispatchEvent(new Event('focus'));
  await p.settle();
  const top = seen();
  expect(top).toHaveLength(1);
  expect(top[0] > at(1) && top[0] < at(39)).toBe(true);
  await scroll(p, p.feed().scrollHeight);
  expect(seen().at(-1)).toBe(at(39));
  const sent = seen().length;
  await p.handle({type: 'unread', count: 0}, {type: 'said', ...line(40)});
  expect(seen()).toHaveLength(sent);
});

test('первое непрочитанное ниже видимого не гасится', async () => {
  await page.viewport(420, 640);
  const p = await panel();
  focus(true);
  await p.handle(history(lines(40)));
  await scroll(p, 0);
  await p.handle({type: 'unread', count: 1, first: at(39)});
  expect(p.sent.filter(m => m.type === 'seen')).toEqual([]);
});

test('отметка, не дошедшая до сервера, уходит снова', async () => {
  let up = false;
  const p = await panel({send: () => Promise.resolve(up)});
  const seen = () => p.sent.filter(m => m.type === 'seen').map(m => m.at);
  focus(true);
  await p.handle(history(lines(2)), {type: 'unread', count: 1, first: at(1)});
  expect(seen()).toEqual([at(1)]);
  up = true;
  await scroll(p, 0);
  p.feed().dispatchEvent(new Event('scroll'));
  await p.settle();
  expect(seen()).toEqual([at(1), at(1)]);
  p.feed().dispatchEvent(new Event('scroll'));
  await p.settle();
  expect(seen()).toHaveLength(2);
});

test('панель открывается на первом непрочитанном, над ним черта', async () => {
  await page.viewport(420, 640);
  const p = await panel();
  focus(true);
  await p.handle(history(lines(40)));
  await p.handle({type: 'unread', count: 37, first: at(3)});
  window.dispatchEvent(new Event('focus'));
  await p.settle();
  const bar = p.$('.s-unread');
  expect(bar.textContent).toBe('Непрочитанные сообщения');
  expect(bar.nextElementSibling.dataset.line).toBe(at(3));
  const top = bar.getBoundingClientRect().top - p.feed().getBoundingClientRect().top;
  expect(top).toBeGreaterThanOrEqual(0);
  expect(top).toBeLessThan(40);
  window.dispatchEvent(new Event('blur'));
  await p.settle();
  expect(p.$('.s-unread')).toBeNull();
});

test('непрочитанное старше видимой истории не гасится молча', async () => {
  const p = await panel();
  focus(true);
  await p.handle(history([line(5), line(6)]), {type: 'unread', count: 3, first: at(1)});
  window.dispatchEvent(new Event('focus'));
  await p.settle();
  expect(p.sent.filter(m => m.type === 'seen')).toEqual([]);
});

const deed = (i, fields) => ({at: at(i), origin: 'Утренний бриф по расписанию', talk: false, key: 'k', effect: 'чтение', read: true, ok: true, ...fields});

test('шаги одного хода копируются строкой с разделителями, подробности - по клику', async () => {
  const p = await panel();
  await p.handle(history([], [
    deed(0, {occasion: 'Утренний бриф по расписанию', doing: 'смотрю календарь', outcome: '1 встреча'}),
    deed(1, {occasion: 'Утренний бриф по расписанию', doing: 'ищу твои задачи в Jira', outcome: 'нашла 10', detail: 'запрос: assignee = currentUser()'}),
  ]));
  const row = p.$('.s-deeds');
  expect(row.textContent).toMatch(/^\d\d:\d\d · Утренний бриф по расписанию: смотрю календарь - 1 встреча · ищу твои задачи в Jira - нашла 10$/);
  const jira = row.querySelectorAll('.item')[1];
  jira.click();
  await p.settle();
  expect(row.querySelector('.detail').textContent).toBe('запрос: assignee = currentUser()');
  jira.click();
  await p.settle();
  expect(row.textContent).not.toContain('assignee');
});

test('реплика владельца узнаётся по признаку, а не по имени; секрет из неё убирается правым кликом', async () => {
  const p = await panel();
  await p.handle(history([
    {at: at(0), who: 'кто угодно', from: 'owner', text: 'a', kind: 'owner'},
    {at: at(1), who: 'владелец', from: 'sima', text: 'b', kind: 'reply'},
    {at: at(2), who: 'кто угодно', from: 'owner', text: 'любой текст', hidden: true, kind: 'owner'},
  ]));
  const rows = p.all('.s-line');
  expect(rows.map(r => [...r.classList].filter(c => c !== 's-line').join(' '))).toEqual(['owner', 'sima', 'owner']);
  const menus = [];
  for (const r of rows) {
    r.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: 50, clientY: 50}));
    await p.settle();
    menus.push(!!p.$('.s-menu'));
    p.state.menu = null;
  }
  expect(menus).toEqual([true, false, false]);
  rows[0].dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: 50, clientY: 50}));
  await p.settle();
  p.$('.s-menu button').click();
  expect(p.sent.at(-1)).toEqual({type: 'forget_secret', at: at(0)});
});

test('похожее на секрет убирается вторым нажатием', async () => {
  const p = await panel();
  await p.handle(history([{at: at(0), who: 'владелец', from: 'owner', text: 'пароль hunter2', kind: 'owner', suspect: true}]));
  const forget = p.$('.s-forget');
  forget.click();
  await p.settle();
  expect(forget.textContent).toContain('точно убрать?');
  expect(p.sent.filter(m => m.type === 'forget_secret')).toEqual([]);
  forget.click();
  expect(p.sent.at(-1)).toEqual({type: 'forget_secret', at: at(0)});
});

test('шаг хода: чтение и разговор по признакам, а не по словам', async () => {
  const p = await panel();
  const d = (i, extra) => ({at: at(i), origin: 'любой повод', key: 'k', what: 'шаг', effect: 'любое', ok: true, ...extra});
  await p.handle(history([], [d(0, {talk: true, read: true}), {...d(0, {origin: 'разговор', effect: 'чтение', talk: false, read: false}), at: '2026-10-21T12:00:00Z'}]));
  expect(p.all('.s-deeds .item').map(i => i.className)).toEqual(['item', 'item change']);
  const heads = p.all('.s-deeds .head').map(h => h.textContent);
  expect(heads).toHaveLength(2);
  expect(heads[0]).not.toContain('любой повод');
  expect(heads[1]).toContain('разговор:');
});

test('строка сбоя по центру, «Повторить» уходит один раз', async () => {
  const p = await panel();
  await p.handle(history([line(0, {kind: 'failure', text: 'Платформа не ответила.', retry: true})]));
  const row = p.$('.s-line.broken');
  expect(row.textContent).toContain('Платформа не ответила.');
  row.querySelector('button').click();
  await p.settle();
  expect(p.sent.at(-1)).toEqual({type: 'retry', at: at(0)});
  expect(row.querySelector('button')).toBeNull();
});

test('текущий шаг - одна строка без треугольника, таймер после 30 секунд и не для диктора', async () => {
  vi.useFakeTimers({toFake: ['Date', 'setInterval', 'clearInterval']});
  const p = await panel();
  await p.handle(history([]), {type: 'state', mood: 'working', since: 0, note: 'смотрю календарь'});
  const step = p.$('.s-steps li.now');
  expect(step.querySelector('.text').textContent).toBe('Смотрю календарь');
  expect(step.querySelector('.text').getAttribute('role')).toBe('status');
  expect(step.querySelector('.secs')).toBeNull();
  expect(step.querySelector('button')).toBeNull();
  p.state.busy.since = Date.now() - 42000;
  await p.settle();
  expect(step.querySelector('.secs').textContent).toBe('42 с');
  expect(step.querySelector('.secs').getAttribute('aria-hidden')).toBe('true');
  p.state.busy.since = Date.now() - 65000;
  await p.settle();
  expect(step.querySelector('.secs').textContent).toBe('1 мин 5 с');
  await p.handle({type: 'draft', text: 'Нашла'});
  expect(p.$('.s-steps')).toBeNull();
  expect(p.$('.s-line.draft .s-caret')).not.toBeNull();
  await p.handle({type: 'said', ...line(1, {text: 'Нашла встречу'})}, {type: 'state', mood: 'waiting', since: 0});
  expect(p.$('.s-line.draft')).toBeNull();
  expect(p.all('.s-line').at(-1).textContent).toContain('Нашла встречу');
});

test('реплики во время хода встают над строкой действия', async () => {
  const p = await panel();
  await p.handle(history([]), {type: 'state', mood: 'thinking', since: 0}, {type: 'said', ...line(0)}, {type: 'did', ...deed(1, {doing: 'смотрю почту'})});
  const feed = [...p.feed().children].map(c => c.className.split(' ')[0]);
  expect(feed).toEqual(['s-line', 's-deeds', 's-steps']);
});

test('над строкой ввода один вопрос, остальные - «ещё N»', async () => {
  const p = await panel();
  await p.handle(history([]), {type: 'asks', items: [
    {id: 1, kind: 'owner', text: 'Открыть MR?\nОткроется от твоего имени.'},
    {id: 2, kind: 'owner', text: 'Навык: что изменится\nБыло: 09:00\nСтало: 09:30', whole: 'when: 09:30\nвесь текст'},
    {id: 3, kind: 'owner', text: 'Удалить письма?'},
  ]});
  expect(p.all('.s-ask')).toHaveLength(1);
  expect(p.$('.s-composer .s-ask')).not.toBeNull();
  expect(p.$('.s-ask .text b').textContent).toBe('Открыть MR?');
  const more = [...p.$('.s-ask .head').querySelectorAll('button')].find(b => b.textContent === 'ещё 2');
  more.click();
  await p.settle();
  expect(p.$('.s-ask .text').textContent).toContain('Было: 09:00\nСтало: 09:30');
  const whole = [...p.all('.s-ask button')].find(b => b.textContent === 'Весь текст');
  whole.click();
  await p.settle();
  expect(p.$('.s-ask pre').textContent).toBe('when: 09:30\nвесь текст');
  const yes = p.all('.s-ask .s-buttons button').map(b => b.textContent);
  expect(yes).toEqual(['Нет', 'Да']);
  p.all('.s-ask .s-buttons button')[1].click();
  await p.settle();
  expect(p.sent.at(-1)).toEqual({type: 'choose', id: 2, choice: 'approve'});
  expect(p.all('.s-ask .s-buttons button').every(b => b.disabled)).toBe(true);
  await p.handle({type: 'asks', items: [{id: 1, kind: 'owner', text: 'Открыть MR?'}, {id: 3, kind: 'owner', text: 'Удалить письма?'}]});
  expect(p.$('.s-ask .text b').textContent).toBe('Открыть MR?');
  await p.handle({type: 'asks', items: []});
  expect(p.$('.s-ask')).toBeNull();
});

test('«нет связи» в шапке только при обрыве', async () => {
  const p = await panel();
  await p.handle(hello());
  expect(p.$('.s-titlebar .status')).toBeNull();
  await p.down('Нет связи с сервером. Переподключаюсь…');
  expect(p.$('.s-titlebar .status').textContent).toBe('нет связи');
  expect(p.$('[data-down]').textContent).toContain('Переподключаюсь');
  await p.handle(hello());
  expect(p.$('.s-titlebar .status')).toBeNull();
});

test('цели в протоколе нет - плашки нет', async () => {
  const p = await panel();
  await p.handle(hello(), history([line(0)]), {type: 'state', mood: 'working', since: 0});
  expect(p.$('.s-goal')).toBeNull();
});

test('Enter отправляет, Shift+Enter переносит строку', async () => {
  const p = await panel();
  const input = p.$('textarea');
  p.state.text = 'Привет';
  await p.settle();
  input.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', shiftKey: true, bubbles: true, cancelable: true}));
  expect(p.sent.filter(m => m.type === 'chat')).toEqual([]);
  input.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  await p.settle();
  expect(p.sent.at(-1)).toEqual({type: 'chat', text: 'Привет'});
  expect(input.value).toBe('');
});

test('быстрые ответы уходят репликой и прячутся, пока печатаешь', async () => {
  const p = await panel();
  await p.handle({type: 'quick', items: ['Да, удаляй', 'Покажи список']});
  p.all('.s-quick button')[1].click();
  expect(p.sent.at(-1)).toEqual({type: 'chat', text: 'Покажи список'});
  p.state.text = 'пишу';
  await p.settle();
  expect(p.$('.s-quick')).toBeNull();
});

test('секрет: набранное переносится в поле секрета, строка ввода уступает место, Esc отменяет', async () => {
  const p = await panel();
  p.state.text = 'ghp_123';
  await p.settle();
  p.$('.s-composer .vault').click();
  expect(p.sent.at(-1)).toEqual({type: 'keys'});
  await p.handle({type: 'keys', items: [{id: 'gitlab', name: 'GitLab', stored: false}]});
  expect(p.$('.s-vault.keys').textContent).toContain('нет секрета');
  p.$('.s-vault.keys .list button').click();
  await p.settle();
  expect(p.sent.at(-1)).toEqual({type: 'expect_secret', connector: 'gitlab'});
  await p.handle({type: 'secret', waiting: 'GitLab'});
  expect(p.$('.s-vault.keys')).toBeNull();
  expect(p.$('.s-composer')).toBeNull();
  expect(p.$('.s-vault.secret input').value).toBe('ghp_123');
  expect(p.state.text).toBe('');
  p.$('.s-vault.secret button[type=submit]').click();
  await p.settle();
  expect(p.sent.at(-1)).toEqual({type: 'secret', text: 'ghp_123'});
  document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}));
  expect(p.sent.at(-1)).toEqual({type: 'cancel_secret'});
  await p.handle({type: 'secret', waiting: null});
  expect(p.$('.s-composer')).not.toBeNull();
});

test('первое подключение: ключ связи уходит в приложение, ошибка - строкой', async () => {
  const p = await panel({tauri: {
    connection: () => Promise.resolve({url: '', fingerprint: '', token: false}),
    pair: () => Promise.reject('Ключ не подошёл.'),
  }});
  await p.setup(true);
  const key = p.$('.s-setup input');
  key.value = 'serafima:abc';
  key.dispatchEvent(new Event('input'));
  p.$('.s-setup button[type=submit]').click();
  await p.settle();
  expect(p.called).toContain('pair');
  expect(p.$('.s-setup .err').textContent).toBe('Ключ не подошёл.');
  await p.setup(false);
  expect(p.$('.s-setup')).toBeNull();
});

test('звук варианта просится по нажатию, приходит и играет, прежний смолкает', async () => {
  const played = [];
  const real = window.Audio;
  window.Audio = class {
    constructor(src) {
      this.src = src;
      played.push(this);
    }
    play() { return Promise.resolve(); }
    pause() { this.paused = true; }
  };
  try {
    const p = await panel();
    await p.handle({type: 'said', at: at(0), who: 'Сима', text: 'Варианты:\n1. Я тут.\n2. Проснулась.', kind: 'result', clips: [{n: 1, sound: 'a'}, {n: 2, sound: 'b'}]});
    const buttons = () => p.all('.clips button');
    expect(buttons().map(b => b.textContent.trim())).toEqual(['▶ 1', '▶ 2']);
    buttons()[0].click();
    expect(p.sent.filter(m => m.type === 'sound')).toEqual([{type: 'sound', name: 'a'}]);
    await p.handle({type: 'sound', name: 'a', sound: {mime: 'audio/wav', data: 'UklG'}});
    expect(played.map(a => a.src)).toEqual(['data:audio/wav;base64,UklG']);
    buttons()[0].click();
    expect(p.sent.filter(m => m.type === 'sound')).toHaveLength(1);
    expect(played[0].paused && played.length === 2).toBe(true);
    await p.handle({type: 'sound', name: 'b', sound: null});
    expect(played).toHaveLength(2);
  } finally {
    window.Audio = real;
  }
});

test('ссылка из ответа открывается в браузере, а не в панели', async () => {
  const p = await panel();
  await p.handle({type: 'said', ...line(0, {text: 'См. [MR](https://git.example/mr/1)'})});
  p.$('.s-line a').click();
  expect(p.called).toContain('plugin:opener|open_url');
});

test('картинка прикрепляется, видна над строкой ввода и уходит с подписью', async () => {
  const p = await panel();
  const png = Uint8Array.from(atob(shown('x').image.data), c => c.charCodeAt(0));
  const pick = p.$('.s-composer input[type=file]');
  const files = new DataTransfer();
  files.items.add(new File([png], 'x.png', {type: 'image/png'}));
  pick.files = files.files;
  pick.dispatchEvent(new Event('change'));
  await new Promise(r => setTimeout(r, 50));
  await p.settle();
  expect(p.$('.s-attached img').src).toMatch(/^blob:/);
  p.state.text = 'вот';
  await p.settle();
  p.$('.s-composer').requestSubmit();
  await p.settle();
  expect(p.sent.at(-1)).toMatchObject({type: 'image', mime: 'image/png', caption: 'вот'});
  expect(p.$('.s-attached')).toBeNull();
});

test('вопрос с «Да/Нет» виден и при открытом поле секрета', async () => {
  const p = await panel();
  await p.handle({type: 'asks', items: [{id: 7, kind: 'owner', text: 'Открыть MR?'}]}, {type: 'secret', waiting: 'GitLab'});
  expect(p.$('.s-vault.secret')).not.toBeNull();
  expect(p.$('.s-ask .text').textContent).toContain('Открыть MR?');
  p.all('.s-ask .s-buttons button')[1].click();
  await p.settle();
  expect(p.sent.at(-1)).toEqual({type: 'choose', id: 7, choice: 'approve'});
});

test('многострочный текст уходит на всю ширину над кнопками, поле растёт до 176', async () => {
  await page.viewport(320, 400);
  const p = await panel();
  const input = p.$('textarea');
  const row = p.$('.s-composer .row');
  p.state.text = 'коротко';
  await p.settle();
  expect(row.classList.contains('tall')).toBe(false);
  p.state.text = 'длинная строка, которая не поместится в одну строку поля на узкой панели и уйдёт наверх';
  await p.settle();
  expect(row.classList.contains('tall')).toBe(true);
  const inner = row.getBoundingClientRect();
  expect(input.getBoundingClientRect().width).toBeGreaterThan(inner.width - 20);
  expect(input.getBoundingClientRect().bottom).toBeLessThanOrEqual(p.$('.s-composer .attach').getBoundingClientRect().top);
  p.state.text = 'строка\n'.repeat(30);
  await p.settle();
  expect(input.getBoundingClientRect().height).toBe(176);
  p.state.text = '';
  await p.settle();
  expect(row.classList.contains('tall')).toBe(false);
});

test('новое меню закрывает прежнее и каждый раз прижимается к краю окна', async () => {
  await page.viewport(320, 400);
  const p = await panel();
  await p.handle(history([{at: at(0), who: 'владелец', from: 'owner', text: 'a', kind: 'owner'}]));
  const row = p.$('.s-line.owner');
  const right = () => p.$('.s-menu').getBoundingClientRect().right;
  row.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: 10, clientY: 10}));
  await p.settle();
  row.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: 315, clientY: 395}));
  await p.settle();
  expect(p.all('.s-menu')).toHaveLength(1);
  expect(right()).toBeLessThanOrEqual(innerWidth - 8);
  expect(p.$('.s-menu').getBoundingClientRect().bottom).toBeLessThanOrEqual(innerHeight - 8);
});

test('в режиме щелчка пустая лента не зовёт зажать микрофон', async () => {
  const p = await panel({tauri: {mic_settings: () => Promise.resolve({device: null, language: 'auto', hold: false})}});
  await p.handle(hello(), history([]));
  expect(p.$('.s-empty').textContent).not.toContain('зажми');
  const q = await panel();
  await q.handle(hello(), history([]));
  expect(q.$('.s-empty').textContent).toContain('зажми микрофон');
});

test('новая история после переподключения не пересоздаёт показанные строки', async () => {
  const p = await panel();
  await p.handle(history(lines(3)));
  const first = p.$(`[data-line="${at(0)}"]`);
  await p.handle(hello(), history(lines(4)));
  expect(p.$(`[data-line="${at(0)}"]`)).toBe(first);
  expect(p.all('[data-line]')).toHaveLength(4);
});

test('закрытая панель отписывается от событий окна и приложения', async () => {
  const p = await panel();
  await p.handle({type: 'secret', waiting: 'GitLab'});
  p.unmount();
  await new Promise(r => setTimeout(r, 0));
  expect(p.unlistened.sort()).toEqual(['mic-ended', 'mic-level', 'mic-settings']);
  document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}));
  expect(p.sent.filter(m => m.type === 'cancel_secret')).toEqual([]);
});

const goal = (id, extra = {}) => ({id, text: `цель ${id}`, steps: [{text: `шаг ${id}`, state: 'now'}], ...extra});
const goals = (...items) => ({type: 'goals', items});
const chats = p => p.sent.filter(m => m.type === 'chat');
async function enter(p, text) {
  p.state.text = text;
  await p.settle();
  p.$('textarea').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  await p.settle();
}
const placeholder = p => p.$('textarea').placeholder;
const menuItem = (p, text) => p.all('.s-menu button').find(b => b.textContent.trim() === text);

test('плашка берёт цель с shown, пауза и продолжение уходят по её номеру', async () => {
  const p = await panel();
  await p.handle(history([]), goals(goal(1), goal(2, {shown: true})));
  expect(p.$('.s-goal .text').textContent).toBe('цель 2');
  expect(p.$('.s-goal .state')).toBeNull();
  p.$('.s-goal [aria-label="Поставить на паузу"]').click();
  await p.settle();
  expect(p.sent.at(-1)).toEqual({type: 'pause_goal', id: 2});
  await p.handle(goals(goal(1), goal(2, {shown: true, state: 'paused'})));
  expect(p.$('.s-goal .state').textContent).toBe('на паузе');
  p.$('.s-goal [aria-label="Продолжить"]').click();
  await p.settle();
  expect(p.sent.at(-1)).toEqual({type: 'resume_goal', id: 2});
  await p.handle(goals(goal(2, {shown: true, state: 'stuck', why: 'нет доступа к OPS'})));
  expect(p.$('.s-goal .state').textContent).toBe('застряла: нет доступа к OPS');
  await p.handle(goals());
  expect(p.$('.s-goal')).toBeNull();
});

test('несколько целей листаются значком, засечки без числа; пролистанная держится, пока сервер не поставит другую', async () => {
  const p = await panel();
  await p.handle(history([]), goals(goal(1, {shown: true})));
  expect(p.$('.s-goal .next')).toBeNull();
  expect(p.$('.s-goal .ticks')).toBeNull();
  await p.handle(goals(goal(1, {shown: true}), goal(2), goal(3)));
  expect(p.all('.s-goal .ticks i')).toHaveLength(3);
  expect(p.$('.s-goal').textContent.replace(p.$('.s-goal .text').textContent, '')).not.toMatch(/\d/);
  p.$('.s-goal .next').click();
  await p.settle();
  expect(p.$('.s-goal .text').textContent).toBe('цель 2');
  expect(p.all('.s-goal .ticks i').map(i => i.classList.contains('on'))).toEqual([false, true, false]);
  expect(p.$('.s-steps').textContent).toContain('шаг 2');
  await p.handle(goals(goal(1, {shown: true}), goal(2, {steps: [{text: 'шаг 2 дальше', state: 'now'}]}), goal(3)));
  expect(p.$('.s-goal .text').textContent).toBe('цель 2');
  expect(p.$('.s-steps').textContent).toContain('шаг 2 дальше');
  await p.handle(goals(goal(1), goal(2), goal(3, {shown: true, state: 'limit'})));
  expect(p.$('.s-goal .text').textContent).toBe('цель 3');
  p.$('.s-goal .next').click();
  await p.settle();
  expect(p.$('.s-goal .text').textContent).toBe('цель 1');
});

test('шаги цели вместо строки хода; на паузе свёрнутые показывают последний пройденный', async () => {
  const p = await panel();
  const steps = [{text: 'найти коммит', state: 'done'}, {text: 'починить', state: 'now'}, {text: 'проверить', state: 'wait'}];
  await p.handle(history([]), {type: 'state', mood: 'working', since: 0, note: 'ищу'}, goals(goal(1, {shown: true, steps})));
  expect(p.all('.s-steps li')).toHaveLength(3);
  expect(p.$('.s-steps li.head').textContent).toContain('починить');
  await p.handle(goals(goal(1, {shown: true, steps, state: 'paused'})));
  expect(p.$('.s-steps li.head').textContent).toContain('найти коммит');
  await p.handle(goals(goal(1, {shown: true, steps: [{text: 'спросить', state: 'you'}]})));
  expect(p.$('.s-steps li.head').textContent).toContain('спросить');
  await p.handle(goals(goal(1, {shown: true, steps: [{text: 'ещё не начат', state: 'wait'}]})));
  expect(p.$('.s-steps li.head').textContent).toContain('ещё не начат');
});

test('пока над вводом вопрос цели, плашка ждёт под ним, а шаги не повторяют вопрос', async () => {
  const p = await panel();
  const steps = [{text: 'найти коммит', state: 'done'}, {text: 'спросить, что считать готовым', state: 'you'}];
  await p.handle(history([]), goals(goal(1, {shown: true, steps})), {type: 'asks', items: [{id: 4, kind: 'owner', text: 'Когда готово?', options: ['а', 'б'], boundary: false, goal: 1}]});
  expect(p.$('.s-goal')).toBeNull();
  expect(p.$('.s-steps li.head').textContent).toContain('найти коммит');
  await p.handle({type: 'asks', items: []});
  expect(p.$('.s-goal .text').textContent).toBe('цель 1');
});

test('«＋» - картинка или цель; в режиме цели метка и подсказка, Esc и «✕» выходят', async () => {
  const p = await panel();
  await p.handle(history([]));
  expect(placeholder(p)).toBe('Напиши Симе…');
  p.$('.attach').click();
  await p.settle();
  expect(p.all('.s-menu button').map(b => b.textContent.trim())).toEqual(['Картинка', 'Цель']);
  expect(p.$('.s-menu').getBoundingClientRect().bottom).toBeLessThanOrEqual(p.$('.attach').getBoundingClientRect().top);
  menuItem(p, 'Цель').click();
  await p.settle();
  expect(p.$('.s-menu')).toBeNull();
  expect(p.$('.s-mode').textContent).toContain('Цель');
  expect(placeholder(p)).toBe('Опиши, что должно получиться');
  expect(document.activeElement).toBe(p.$('textarea'));
  expect(p.$('.attach')).toBeNull();
  document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}));
  await p.settle();
  expect(p.$('.s-mode')).toBeNull();
  expect(placeholder(p)).toBe('Напиши Симе…');
  p.state.goalMode = true;
  await p.settle();
  p.$('.s-mode button').click();
  await p.settle();
  expect(p.$('.s-mode')).toBeNull();
});

test('цель уходит командой слово в слово и не отвечает на вопрос над вводом', async () => {
  const p = await panel();
  await p.handle(history([]), {type: 'asks', items: [{id: 4, kind: 'owner', text: 'Когда готово?', options: ['а', 'б'], boundary: false}]});
  p.state.goalMode = true;
  p.state.text = '  Закрой устаревшие задачи в Jira до пятницы ';
  await p.settle();
  p.$('textarea').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  await p.settle();
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'Закрой устаревшие задачи в Jira до пятницы', goal: true});
  expect(p.$('.s-mode')).toBeNull();
  expect(p.$('textarea').value).toBe('');
  p.state.goalMode = true;
  await p.settle();
  p.$('textarea').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  await p.settle();
  expect(chats(p)).toHaveLength(1);
});

test('«/цель текст» уходит целью, «/цель» без текста включает режим цели', async () => {
  const p = await panel();
  await p.handle(history([]), {type: 'asks', items: [{id: 4, kind: 'owner', text: 'Когда готово?', boundary: false}]});
  await enter(p, '/цель Ночные сборки\nзелёные три ночи');
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'Ночные сборки\nзелёные три ночи', goal: true});
  await enter(p, '/цель ');
  expect(chats(p)).toHaveLength(1);
  expect(p.$('.s-mode')).not.toBeNull();
  expect(p.$('textarea').value).toBe('');
  await enter(p, 'Закрой задачи');
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'Закрой задачи', goal: true});
  expect(p.$('.s-mode')).toBeNull();
  await enter(p, '/целься');
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: '/целься'});
});

test('сама к вопросу на экране привязывается только голая буква, «да» или «нет»; после «Ответить» - любой текст', async () => {
  const p = await panel();
  await p.handle(history([line(0, {text: 'Когда готово?', ask: 4})]), {type: 'asks', items: [
    {id: 4, kind: 'owner', text: 'Когда готово?', options: ['а', 'б'], boundary: false},
    {id: 6, kind: 'owner', text: 'Открыть MR?'},
  ]});
  await enter(p, 'Посмотри ещё почту');
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'Посмотри ещё почту'});
  await enter(p, ' б. ');
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'б.', reply_to: 4});
  await enter(p, 'В');
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'В'});
  await enter(p, 'да');
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'да'});
  p.state.askAt = 1;
  await p.settle();
  await enter(p, 'Да!');
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'Да!', reply_to: 6});
  await enter(p, 'да, но позже');
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'да, но позже'});
  p.$(`[data-line="${at(0)}"]`).dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: 20, clientY: 20}));
  await p.settle();
  menuItem(p, 'Ответить').click();
  await p.settle();
  await enter(p, 'Б, но сначала спроси Ольгу');
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'Б, но сначала спроси Ольгу', reply_to: 4});
  await enter(p, 'и ещё одно');
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'и ещё одно'});
});

test('вопрос сменился, пока владелец печатал, - ответ не уходит соседнему', async () => {
  const p = await panel();
  await p.handle(history([]), {type: 'asks', items: [{id: 1, kind: 'owner', text: 'Открыть MR?'}, {id: 2, kind: 'owner', text: 'Удалить письма?'}]});
  p.state.text = 'да';
  await p.settle();
  await p.handle({type: 'asks', items: [{id: 2, kind: 'owner', text: 'Удалить письма?'}]});
  expect(p.$('.s-ask .text').textContent).toContain('Удалить письма?');
  p.$('textarea').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  await p.settle();
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'да'});
  await enter(p, 'нет');
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'нет', reply_to: 2});
});

test('цель не ушла - режим и текст остаются', async () => {
  const p = await panel({send: () => Promise.resolve(false)});
  p.state.goalMode = true;
  p.state.text = 'Закрой задачи';
  await p.settle();
  p.$('textarea').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  await p.settle();
  expect(p.$('.s-mode')).not.toBeNull();
  expect(p.$('textarea').value).toBe('Закрой задачи');
  expect(p.$('[data-note]').textContent).toContain('цель не ушла');
});

test('вопрос с вариантами: буквы, подсказка, без границы без кнопок, ответ с reply_to', async () => {
  const p = await panel();
  await p.handle(history([]), {type: 'asks', items: [
    {id: 4, kind: 'owner', text: 'Когда считать готовым?', options: ['сборки зелёные', 'причина найдена'], boundary: false, goal: 1},
    {id: 5, kind: 'owner', text: 'Продолжать после предела?', boundary: false},
    {id: 6, kind: 'owner', text: 'Открыть MR?'},
  ]});
  expect(p.all('.s-choices .label').map(l => l.textContent)).toEqual(['сборки зелёные', 'причина найдена']);
  expect(p.$('.s-ask .s-buttons')).toBeNull();
  expect(placeholder(p)).toBe('Вариант кнопкой или словами');
  p.state.text = 'Б';
  await p.settle();
  p.$('textarea').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  await p.settle();
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'Б', reply_to: 4});
  p.state.askAt = 1;
  await p.settle();
  expect(placeholder(p)).toBe('Да, нет или словами');
  expect(p.$('.s-ask .s-buttons')).toBeNull();
  p.state.askAt = 2;
  await p.settle();
  expect(placeholder(p)).toBe('Да, нет или словами');
  expect(p.all('.s-ask .s-buttons button').map(b => b.textContent)).toEqual(['Нет', 'Да']);
  p.all('.s-ask .s-buttons button')[1].click();
  await p.settle();
  p.state.text = 'и ещё вот что';
  await p.settle();
  p.$('textarea').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  await p.settle();
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'и ещё вот что'});
  await p.handle({type: 'asks', items: []}, goals(goal(1, {shown: true, state: 'limit'})));
  expect(placeholder(p)).toBe('Да, нет или словами');
});

test('варианты, дописанные в текст вопроса для старых клиентов, не показываются дважды', async () => {
  const p = await panel();
  const options = ['сборки зелёные', 'причина найдена'];
  await p.handle(history([]), {type: 'asks', items: [{id: 4, kind: 'owner', text: 'Итог: упали три сборки.\nКогда считать готовым?\nА - сборки зелёные\nБ - причина найдена', options, boundary: false}]});
  expect(p.$('.s-ask .text').textContent).toBe('Итог: упали три сборки. \nКогда считать готовым?');
  expect(p.all('.s-choices button')).toHaveLength(2);
  await p.handle({type: 'asks', items: [{id: 5, kind: 'owner', text: 'Что выбрать?\nБ - причина найдена\nА - сборки зелёные', options, boundary: false}]});
  expect(p.$('.s-ask .text').textContent).toContain('Б - причина найдена\nА - сборки зелёные');
  await p.handle({type: 'asks', items: [{id: 6, kind: 'owner', text: 'А - сборки зелёные\nБ - причина найдена', options: ['сборки зелёные'], boundary: false}]});
  expect(p.$('.s-ask .text').textContent).toContain('Б - причина найдена');
});

test('ответ на вопрос - пузырь с цитатой; на открытый вопрос можно ответить из ленты', async () => {
  const p = await panel();
  const sima = line(0, {text: 'Когда считать готовым? А или Б', ask: 4});
  const old = line(1, {text: 'Открыть MR?', ask: 3});
  const answer = {at: at(2), who: 'владелец', from: 'owner', text: 'Б', kind: 'owner', quote: 'Когда считать готовым?'};
  await p.handle(hello(), history([sima, old, answer]), {type: 'asks', items: [
    {id: 5, kind: 'owner', text: 'Другой вопрос'},
    {id: 4, kind: 'owner', text: 'Когда считать готовым?', options: ['а', 'б'], boundary: false},
  ]});
  const quote = p.$('.s-line.owner .s-quote');
  expect(quote.querySelector('b').textContent).toBe('Серафима');
  expect(quote.lastElementChild.textContent).toBe('Когда считать готовым?');
  expect(p.$('.s-line.owner .body').textContent).toBe('СерафимаКогда считать готовым?Б');
  const right = row => row.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: 20, clientY: 20}));
  right(p.$(`[data-line="${at(1)}"]`));
  await p.settle();
  expect(p.$('.s-menu')).toBeNull();
  right(p.$(`[data-line="${at(0)}"]`));
  await p.settle();
  menuItem(p, 'Ответить').click();
  await p.settle();
  expect(p.$('.s-menu')).toBeNull();
  expect(p.$('.s-ask .text').textContent).toContain('Когда считать готовым?');
  expect(document.activeElement).toBe(p.$('textarea'));
  p.state.text = 'А';
  await p.settle();
  p.$('textarea').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  await p.settle();
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'А', reply_to: 4});
});

test('вариант нажимается кликом и с клавиатуры: уходит его подпись ответом на вопрос', async () => {
  const p = await panel();
  const options = ['сборки зелёные', 'причина найдена', 'Ольга сказала'];
  await p.handle(history([]), {type: 'asks', items: [{id: 4, kind: 'owner', text: 'Когда считать готовым?', options, boundary: false}]});
  const list = p.$('.s-ask [role="listbox"]');
  expect(list.getAttribute('aria-label')).toBe('Варианты ответа');
  const rows = p.all('.s-ask [role="option"]');
  expect(rows.map(r => r.tabIndex)).toEqual([0, -1, -1]);
  rows[1].click();
  await p.settle();
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'причина найдена', reply_to: 4, option: 1});
  expect(rows[0].getAttribute('aria-disabled')).toBe('true');
  rows[0].click();
  await p.settle();
  expect(chats(p)).toHaveLength(1);

  await p.handle({type: 'asks', items: [{id: 5, kind: 'owner', text: 'Что дальше?', options, boundary: false}]});
  const next = p.all('.s-ask [role="option"]');
  next[0].focus();
  next[0].dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowUp', bubbles: true, cancelable: true}));
  await p.settle();
  expect(document.activeElement).toBe(next[2]);
  expect(next[2].getAttribute('aria-selected')).toBe('true');
  next[2].dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowDown', bubbles: true, cancelable: true}));
  await p.settle();
  expect(document.activeElement).toBe(next[0]);
  next[0].dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowDown', bubbles: true, cancelable: true}));
  next[1].dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  await p.settle();
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'причина найдена', reply_to: 5, option: 1});

  await p.handle({type: 'asks', items: [{id: 6, kind: 'owner', text: 'Открыть MR?', options: ['в main', 'в release']}]});
  expect(p.all('.s-ask .s-buttons button').map(b => b.textContent)).toEqual(['Нет', 'Да']);
  expect(p.all('.s-ask [role="option"]')).toHaveLength(2);
});

test('вопрос по цели называет цель строкой сверху, по клику целиком', async () => {
  const p = await panel();
  const text = 'Разберись, почему ночью падают сборки sample-web, и почини, если там просто';
  await p.handle(history([]), goals(goal(1, {text, shown: true})), {type: 'asks', items: [{id: 4, kind: 'owner', text: 'Когда считать готовым?', boundary: false, goal: 1}]});
  expect(p.$('.s-goal')).toBeNull();
  const row = p.$('.s-ask .goal');
  expect(row.textContent).toBe(`Цель: ${text}`);
  expect(row.getAttribute('aria-expanded')).toBe('false');
  row.click();
  await p.settle();
  expect(row.getAttribute('aria-expanded')).toBe('true');
  await p.handle({type: 'asks', items: [{id: 5, kind: 'owner', text: 'Открыть MR?'}]});
  expect(p.$('.s-ask .goal')).toBeNull();
});

test('пометка о чужом тексте - строкой сразу после действия, вопрос не свёрнут', async () => {
  const p = await panel();
  const mark = 'Перед этим читала карточку MR !37 - проверь, что это нужно тебе.';
  await p.handle(history([]), {type: 'asks', items: [{
    id: 4, kind: 'owner', text: `Взять это целью?\n${mark}\nГотово, когда: MR смержен\nА - да, целью\nБ - нет, делом`, options: ['да, целью', 'нет, делом'], boundary: false, note: mark, warned: true,
  }]});
  const text = p.$('.s-ask .text');
  expect(text.textContent).toBe(`Взять это целью?\n ${mark} \nГотово, когда: MR смержен`);
  expect(text.querySelector('b').nextElementSibling).toBe(text.querySelector('.foreign'));
  expect(text.classList.contains('open')).toBe(true);
  expect(p.all('.s-ask [role="option"]')).toHaveLength(2);
  await p.handle({type: 'asks', items: [{id: 5, kind: 'owner', text: 'Открыть MR?\nВ main'}]});
  expect(p.$('.s-ask .foreign')).toBeNull();
  expect(p.$('.s-ask .text').textContent).toBe('Открыть MR? \nВ main');
});

const busy = {type: 'state', mood: 'working', since: 0, note: 'смотрю сборки'};
const idle = {type: 'state', mood: 'waiting', since: 0};
const key = (p, extra = {}) => p.$('textarea').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true, ...extra}));
const queued = p => p.all('.s-queue li .text').map(t => t.textContent);

test('посреди хода реплика уходит сразу, а «В очереди» показывает то, что сервер держит до конца хода', async () => {
  const owner = (i, text) => ({at: at(i), who: 'владелец', from: 'owner', text, kind: 'owner'});
  const p = await panel();
  await p.handle(history([owner(0, 'Разберись со сборками')]), busy);
  expect(placeholder(p)).not.toContain('очередь');
  await enter(p, 'И глянь почту');
  expect(chats(p)).toEqual([{type: 'chat', text: 'И глянь почту'}]);
  expect(p.$('.s-queue')).toBeNull();
  await enter(p, 'стоп');
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'стоп'});
  await p.handle({type: 'said', ...owner(1, 'И глянь почту')}, {type: 'queued', lines: [at(1)]});
  expect(queued(p)).toEqual(['И глянь почту']);
  expect(p.$('.s-queue button')).toBeNull();
  await p.handle({type: 'queued', lines: [at(1), at(9)]});
  expect(queued(p)).toEqual(['И глянь почту']);
  await p.handle({type: 'queued', lines: []});
  expect(p.$('.s-queue')).toBeNull();
  await p.handle({type: 'queued', lines: [at(1)]}, hello());
  expect(p.$('.s-queue')).toBeNull();
});

test('подряд идущие шаги одного места свёрнуты строкой, неудачный виден и в свёрнутой', async () => {
  const p = await panel();
  const g = (i, doing, extra = {}) => deed(i, {doing, place: 'в GitLab', ...extra});
  await p.handle(history([], [
    deed(0, {doing: 'смотрю календарь', place: 'в календаре'}),
    g(1, 'открываю MR !415'),
    g(2, 'смотрю сборки MR !415', {ok: false, outcome: 'нет доступа'}),
    g(3, 'читаю журнал сборки'),
    deed(4, {doing: 'вспоминаю, что решили', place: 'в памяти', read: false}),
    deed(5, {doing: 'записываю итог', place: 'в памяти', read: false}),
  ]));
  const row = p.$('.s-deeds');
  const folds = p.all('.s-deeds .s-fold');
  expect(folds.map(f => f.textContent)).toEqual(['посмотрела 3 места в GitLab', '2 шага в памяти']);
  expect(row.querySelector('.items').textContent).toBe('смотрю календарь · посмотрела 3 места в GitLab · смотрю сборки MR !415 - нет доступа · 2 шага в памяти');
  expect(row.querySelector('.item.fail').textContent).toBe('смотрю сборки MR !415 - нет доступа');
  folds[0].click();
  await p.settle();
  expect(folds[0].getAttribute('aria-expanded')).toBe('true');
  expect(p.all('.s-deeds .unfolded li').map(li => li.textContent)).toEqual(['открываю MR !415', 'смотрю сборки MR !415 - нет доступа', 'читаю журнал сборки']);
  expect(row.querySelector('.items').textContent).toBe('смотрю календарь · посмотрела 3 места в GitLab · 2 шага в памяти');
  folds[0].click();
  await p.settle();
  expect(p.$('.s-deeds .unfolded')).toBeNull();
});

test('выбор варианта: итог приглушённо, короткие кнопки с полным текстом, первая по ⌘↩, крестик - ответить самому', async () => {
  const p = await panel();
  const summary = 'Схему сочинений перенесла, веб не трогала.';
  const full = 'Делай метрики веба сами по схеме сочинений. Сначала предложи список метрик.';
  const item = {
    id: 4, kind: 'owner', boundary: false, summary, text: `${summary}\nКак делаем метрики веба?\nА - Сами, как в сочинениях\nБ - Ждём Дениса`,
    options: ['Сами, как в сочинениях', 'Ждём Дениса'], texts: [full, ''],
  };
  await p.handle(history([]), {type: 'asks', items: [item]});
  expect(p.$('.s-ask .summary').textContent).toBe(summary);
  expect(p.$('.s-ask .text').textContent).toBe('Как делаем метрики веба?');
  const chips = p.all('.s-choices button');
  expect(chips.map(c => c.className.includes('primary'))).toEqual([true, false]);
  expect(chips[0].querySelector('kbd').textContent).toBe('⌘↩');
  expect(chips.map(c => c.title)).toEqual([full, 'Ждём Дениса']);
  p.state.text = '';
  await p.settle();
  key(p, {metaKey: true});
  await p.settle();
  expect(chats(p)).toEqual([{type: 'chat', text: 'Сами, как в сочинениях', reply_to: 4, option: 0}]);

  await p.handle({type: 'asks', items: [{...item, id: 5}]}, goals(goal(1, {shown: true})));
  p.$('.s-ask .close').click();
  await p.settle();
  expect(p.$('.s-ask')).toBeNull();
  expect(p.$('.s-goal')).not.toBeNull();
  expect(document.activeElement).toBe(p.$('textarea'));
  await p.handle({type: 'asks', items: [{...item, id: 5}]});
  expect(p.$('.s-ask')).toBeNull();
  await enter(p, 'Подождём до среды, потом решу');
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'Подождём до среды, потом решу', reply_to: 5});
  await enter(p, 'и ещё');
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'и ещё'});
});

test('предложение - карточкой: «Начать» - это «Да», «Не сейчас» и крестик - «Нет», «Настроить» - ответ словами', async () => {
  const p = await panel();
  const offer = (id, boundary) => ({
    id, kind: 'owner', text: 'Поставить задание по делу «утечка памяти»?\nРазрешить?', ...(boundary === false && {boundary}),
    offer: {title: 'Разведка: утечка памяти в nimbus-web', why: 'По делу «что держит память», в web.'},
  });
  await p.handle(history([]), {type: 'asks', items: [offer(1), offer(2, false), offer(3)]});
  expect(p.$('.s-offer .title').textContent).toBe('Разведка: утечка памяти в nimbus-web');
  expect(p.$('.s-offer .why').textContent).toBe('По делу «что держит память», в web.');
  expect(p.$('.s-offer .text')).toBeNull();
  const button = text => p.all('.s-offer .s-buttons button').find(b => b.textContent.trim() === text);
  expect(p.all('.s-offer .s-buttons button').map(b => b.textContent.trim())).toEqual(['Настроить', 'Не сейчас', 'Начать']);
  expect(button('Начать').className).toContain('primary');
  expect(p.$('.s-offer pre')).toBeNull();
  [...p.all('.s-offer .s-btn.link')].find(b => b.textContent === 'Весь текст').click();
  await p.settle();
  expect(p.$('.s-offer pre').textContent).toBe('Поставить задание по делу «утечка памяти»?\nРазрешить?');
  button('Начать').click();
  await p.settle();
  expect(p.sent.at(-1)).toEqual({type: 'choose', id: 1, choice: 'approve'});
  p.state.askAt = 1;
  await p.settle();
  button('Не сейчас').click();
  await p.settle();
  expect(p.sent.at(-1)).toEqual({type: 'choose', id: 2, choice: 'deny'});
  p.state.askAt = 2;
  await p.settle();
  p.$('.s-offer .close').click();
  await p.settle();
  expect(p.sent.at(-1)).toEqual({type: 'choose', id: 3, choice: 'deny'});
  await p.handle({type: 'asks', items: [offer(4, false)]});
  button('Настроить').click();
  await p.settle();
  expect(document.activeElement).toBe(p.$('textarea'));
  expect(placeholder(p)).toBe('Что поправить, например: да, но предел 2 часа');
  await enter(p, 'да, но предел 2 часа');
  expect(chats(p).at(-1)).toEqual({type: 'chat', text: 'да, но предел 2 часа', reply_to: 4});
  expect(placeholder(p)).not.toContain('поправить');
});

test('вопрос с предупреждением ворот не сворачивается', async () => {
  await page.viewport(420, 640);
  const p = await panel();
  const long = ['Сегодня на это уже было твоё «Нет».', 'Хочу: комментарий в Jira', 'задача: SIG-412', 'текст: закрываю как устаревшую', 'зачем: без движения с марта', 'Разрешить?'].join('\n');
  await p.handle(history([]), {type: 'asks', items: [{id: 1, kind: 'owner', text: long, warned: true}]});
  const text = p.$('.s-ask .text');
  expect(text.className).toContain('open');
  expect(text.scrollHeight).toBeLessThanOrEqual(text.clientHeight + 2);
  expect(p.all('.s-ask .s-btn.link').map(b => b.textContent)).not.toContain('Показать целиком');
  await p.handle({type: 'asks', items: [{id: 2, kind: 'owner', text: long}]});
  expect(p.$('.s-ask .text').className).not.toContain('open');
});
