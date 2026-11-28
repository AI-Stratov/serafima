import {afterEach, beforeEach, expect, test, vi} from 'vitest';
import {page} from 'vitest/browser';
import {avatar, unmountAll} from './avatar.js';
import {createStroke} from '../../front/src/avatar/touch.js';

beforeEach(async () => {
  await page.viewport(230, 330);
});

afterEach(() => {
  vi.useRealTimers();
  unmountAll();
});

const timers = () => vi.useFakeTimers({toFake: ['setTimeout', 'clearTimeout']});

test('поза - та, что прислал сервер, а не время ожидания в клиенте', async () => {
  const a = await avatar();
  await a.handle({type: 'state', mood: 'waiting', since: 0}, {type: 'face', pose: 'urgent', light: 'full'});
  expect(a.drawn()).toBe('reach');
  await a.handle({type: 'face', pose: 'impatient', light: 'soft'});
  expect(a.drawn()).toBe('hunger3');
  await a.handle({type: 'state', mood: 'thinking', since: 0});
  expect(a.drawn(), 'состояние позу не меняет').toBe('hunger3');
});

test('та же поза рисунок не перерисовывает: анимация не начинается заново', async () => {
  const a = await avatar();
  await a.handle({type: 'face', pose: 'working'});
  const svg = a.$('.pose svg');
  await a.handle({type: 'say', text: 'Нашла причину, глянешь?'}, {type: 'face', pose: 'working'});
  expect(a.$('.s-say'), 'окно перерисовалось').not.toBeNull();
  expect(a.$('.pose svg')).toBe(svg);
});

test('реакция сервера держится поверх позы и уходит сама, фраза - в реплике', async () => {
  timers();
  const a = await avatar();
  await a.handle({type: 'face', pose: 'asking', light: 'full'}, {type: 'react', reaction: 'startled', text: 'Ай!'});
  expect(a.drawn()).toBe('poke');
  expect(a.$('.s-say').textContent).toBe('Ай!');
  vi.advanceTimersByTime(1500);
  await a.settle();
  expect(a.drawn()).toBe('ask');
  await a.handle({type: 'react', reaction: 'pleased'});
  expect(a.drawn()).toBe('pleased');
  vi.advanceTimersByTime(2999);
  await a.settle();
  expect(a.drawn(), 'погладили - довольна около трёх секунд').toBe('pleased');
  vi.advanceTimersByTime(1);
  await a.settle();
  expect(a.drawn()).toBe('ask');
  expect(a.$('.s-say')).toBeNull();
});

test('спящая и говорящая Сима владельца не слушает, остальное показывает', async () => {
  const a = await avatar();
  await a.handle({type: 'face', pose: 'asleep', light: 'dim'}, {type: 'react', reaction: 'listening'});
  expect(a.drawn()).toBe('sleep');
  await a.handle({type: 'react', reaction: 'startled', text: 'Ай!'});
  expect(a.drawn(), 'тычок будит и спящую').toBe('poke');
  await a.handle({type: 'face', pose: 'talking', light: 'full'}, {type: 'react', reaction: 'listening'});
  expect(a.drawn()).toBe('poke');
  await a.handle({type: 'face', pose: 'thinking', light: 'full'}, {type: 'react', reaction: 'listening'});
  expect(a.drawn()).toBe('listen');
});

test('пока идёт ночной цикл, Сима видит сны и владельца не слушает', async () => {
  const a = await avatar();
  await a.handle({type: 'face', pose: 'dreaming', light: 'off'});
  expect(a.drawn()).toBe('dream');
  await a.handle({type: 'react', reaction: 'listening'});
  expect(a.drawn()).toBe('dream');
});

test('робота трясут, роняют и ставят - лицо на маке то же', async () => {
  const a = await avatar();
  await a.handle({type: 'face', pose: 'waiting', light: 'full'});
  for (const [reaction, face] of [['dizzy', 'dizzy'], ['upturned', 'upturned'], ['fell_forward', 'fellforward'], ['fell_back', 'fellback'],
    ['fell_left', 'fellleft'], ['fell_right', 'fellright'], ['calmed', 'calm']]) {
    await a.handle({type: 'react', reaction});
    expect(a.drawn(), reaction).toBe(face);
  }
});

test('руку поднесли к роботу - Сима просыпается и на маке', async () => {
  const a = await avatar();
  await a.handle({type: 'face', pose: 'asleep', light: 'off'}, {type: 'react', reaction: 'noticed'});
  expect(a.drawn()).toBe('hunger1');
});

const mouse = (target, type, init = {}) => target.dispatchEvent(new MouseEvent(type, {bubbles: true, button: 0, screenX: 10, screenY: 10, ...init}));

function click(a, selector) {
  mouse(a.$(selector), 'mousedown');
  mouse(window, 'mouseup');
}

test('щелчок открывает разговор, второй подряд уходит на сервер тычком или косой, сама Сима не ойкает', async () => {
  const a = await avatar();
  await a.handle({type: 'face', pose: 'waiting', light: 'full'});
  click(a, '.pose .fig');
  expect(a.touches(), 'один щелчок открывает разговор').toEqual([]);
  expect(a.called('open_panel')).toHaveLength(1);
  click(a, '.pose .fig');
  click(a, '.pose .braid');
  click(a, '.pose .braid');
  expect(a.touches()).toEqual(['poke', 'braid']);
  await a.settle();
  expect(a.drawn(), 'реакцию рисует ответ сервера').toBe('hunger1');
});

test('потянуть Симу - окно переносится, разговор не открывается', async () => {
  const a = await avatar();
  mouse(a.$('.pose .fig'), 'mousedown');
  mouse(window, 'mousemove', {screenX: 13, screenY: 12});
  expect(a.called('drag'), 'дрожь руки - не перенос').toHaveLength(0);
  mouse(window, 'mousemove', {screenX: 20, screenY: 10});
  mouse(window, 'mousemove', {screenX: 40, screenY: 10});
  mouse(window, 'mouseup');
  expect(a.called('drag')).toHaveLength(1);
  expect(a.called('open_panel')).toHaveLength(0);
});

function glide(points) {
  const pets = [];
  const stroke = createStroke(() => pets.push('pet'));
  for (const [x, t] of points) stroke.move(x, t);
  return {pets, stroke};
}

test('погладить - несколько широких мазков подряд, гладить дальше - то же поглаживание', () => {
  const {pets, stroke} = glide([[100, 0], [130, 100], [100, 200], [130, 300], [100, 400], [130, 500]]);
  expect(pets).toEqual(['pet']);
  for (const [x, t] of [[100, 600], [130, 700], [100, 800], [130, 900], [100, 1000], [130, 1100]]) stroke.move(x, t);
  expect(pets).toEqual(['pet']);
});

for (const [why, points] of [
  ['дрожь мыши', [[100, 0], [104, 50], [100, 100], [104, 150], [100, 200], [104, 250], [100, 300], [104, 350]]],
  ['провели мимо', [[100, 0], [200, 100], [300, 200]]],
  ['три мазка с первым движением', [[100, 0], [130, 100], [100, 200], [130, 300]]],
  ['редкие движения', [[100, 0], [130, 1000], [100, 2000], [130, 3000], [100, 4000], [130, 5000]]],
]) {
  test(`${why} - не поглаживание`, () => {
    expect(glide(points).pets).toEqual([]);
  });
}

test('мышь ушла с Симы - мазки сначала', () => {
  const {pets, stroke} = glide([[100, 0], [130, 100], [100, 200], [130, 300]]);
  stroke.off();
  for (const [x, t] of [[100, 400], [130, 500]]) stroke.move(x, t);
  expect(pets).toEqual([]);
});

test('поглаживание над Симой уходит на сервер, с нажатой кнопкой - нет', async () => {
  const a = await avatar();
  const pose = a.$('.pose');
  for (const x of [100, 130, 100, 130, 100, 130]) mouse(pose, 'mousemove', {screenX: x, buttons: 1});
  expect(a.touches()).toEqual([]);
  for (const x of [100, 130, 100, 130, 100, 130]) mouse(pose, 'mousemove', {screenX: x, buttons: 0});
  expect(a.touches()).toEqual(['pet']);
});

test('непрочитанное - бейдж на аватаре через полторы секунды, со склонением для диктора, щелчок открывает панель', async () => {
  timers();
  const a = await avatar();
  await a.handle({type: 'face', pose: 'note', light: 'soft'});
  expect(a.drawn()).toBe('note');
  await a.handle({type: 'unread', count: 1, first: 'a'}, {type: 'unread', count: 0});
  vi.advanceTimersByTime(5000);
  await a.settle();
  expect(a.$('.s-badge'), 'прочитанное в открытой панели бейдж не мигает').toBeNull();
  await a.handle({type: 'unread', count: 2, first: 'a'});
  vi.advanceTimersByTime(1499);
  await a.settle();
  expect(a.$('.s-badge')).toBeNull();
  vi.advanceTimersByTime(1);
  await a.settle();
  expect(a.$('.s-badge').textContent).toBe('2');
  expect(a.$('.s-badge').ariaLabel, 'диктор называет число словами').toBe('2 непрочитанных сообщения');
  await a.handle({type: 'unread', count: 120, first: 'a'});
  expect(a.$('.s-badge').textContent, 'рост виден сразу').toBe('99+');
  expect(a.$('.s-badge').ariaLabel).toBe('120 непрочитанных сообщений');
  await a.handle({type: 'unread', count: 21, first: 'a'});
  expect(a.$('.s-badge').ariaLabel).toBe('21 непрочитанное сообщение');
  a.$('.s-badge').click();
  expect(a.called('open_panel')).toHaveLength(1);
  await a.handle({type: 'unread', count: 0});
  expect(a.$('.s-badge'), 'увидел - бейдж пропал сразу').toBeNull();
});

test('пока висит реплика, бейджа нет; реплика ушла - бейдж вернулся', async () => {
  timers();
  const a = await avatar();
  await a.handle({type: 'unread', count: 3});
  vi.advanceTimersByTime(1500);
  await a.handle({type: 'say', text: 'Нашла причину, глянешь?'});
  expect(a.$('.s-say')).not.toBeNull();
  expect(a.$('.s-badge')).toBeNull();
  vi.advanceTimersByTime(30000);
  await a.settle();
  expect(a.$('.s-say')).toBeNull();
  expect(a.$('.s-badge').textContent).toBe('3');
});

test('реплика держится по длине фразы, от четырёх до тридцати секунд', async () => {
  timers();
  const a = await avatar();
  await a.handle({type: 'say', text: 'Ок'});
  vi.advanceTimersByTime(4000);
  await a.settle();
  expect(a.$('.s-say')).not.toBeNull();
  vi.advanceTimersByTime(200);
  await a.settle();
  expect(a.$('.s-say')).toBeNull();
  await a.handle({type: 'say', text: 'а'.repeat(2000)});
  vi.advanceTimersByTime(29999);
  await a.settle();
  expect(a.$('.s-say')).not.toBeNull();
  vi.advanceTimersByTime(1);
  await a.settle();
  expect(a.$('.s-say')).toBeNull();
});

test('сбой красной репликой, нет связи - Сима спит с причиной, связь вернулась - причина ушла', async () => {
  timers();
  const a = await avatar();
  await a.handle({type: 'face', pose: 'working'}, {type: 'state', mood: 'trouble', note: 'Платформа не отвечает'});
  expect(a.$('.s-say.trouble').textContent).toBe('Платформа не отвечает');
  vi.advanceTimersByTime(15000);
  await a.settle();
  expect(a.$('.s-say')).toBeNull();
  await a.down('Сервер не отвечает');
  expect(a.drawn()).toBe('sleep');
  expect(a.$('.s-say.trouble').textContent).toBe('Сервер не отвечает');
  await a.handle({type: 'say', text: 'Ок'});
  vi.advanceTimersByTime(5000);
  await a.settle();
  expect(a.$('.s-say.trouble').textContent, 'после фразы видна причина обрыва').toBe('Сервер не отвечает');
  await a.handle({type: 'hello'});
  expect(a.$('.s-say')).toBeNull();
});

const frames = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
const zone = el => (r => [r.left - 6, r.top - 6, r.width + 12, r.height + 12].map(Math.round))(el.getBoundingClientRect());


test('окно пропускает клики мимо Симы: зоны - фигура, видимые реплика и бейдж', async () => {
  timers();
  const a = await avatar();
  const zones = async () => {
    await a.settle();
    await frames();
    const [fig, ...rest] = a.called('hit_areas').at(-1).rects;
    expect(fig).toHaveLength(4);
    return rest;
  };
  expect(await zones()).toEqual([]);
  await a.handle({type: 'unread', count: 3}, {type: 'say', text: 'Нашла причину, глянешь?'});
  vi.advanceTimersByTime(1500);
  expect(await zones(), 'бейдж спрятан репликой - его зоны нет').toEqual([zone(a.$('.s-say'))]);
  vi.advanceTimersByTime(30000);
  expect(await zones()).toEqual([zone(a.$('.s-badge'))]);
  await a.handle({type: 'unread', count: 0});
  expect(await zones()).toEqual([]);
});
