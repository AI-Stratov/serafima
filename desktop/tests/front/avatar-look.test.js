import {afterAll, afterEach, beforeAll, expect, test, vi} from 'vitest';
import {commands, page} from 'vitest/browser';
import {avatar, unmountAll} from './avatar.js';
import {avatarProblems, ready} from './look.js';
import {DRAWING, REACTION} from '../../front/src/avatar/store.js';

const LONG = 'Посмотрела логи за ночь: сборка падает на шаге упаковки, потому что на раннере кончилось место. Почистить кэш и перезапустить сборку или сначала глянешь сам?';

const MOMENTS = {
  wait: [{type: 'face', pose: 'waiting'}],
  think: [{type: 'face', pose: 'thinking'}],
  work: [{type: 'face', pose: 'working'}],
  done: [{type: 'face', pose: 'done'}],
  sleep: [{type: 'face', pose: 'asleep'}],
  sayShort: [{type: 'face', pose: 'talking'}, {type: 'say', text: 'Нашла причину, глянешь?'}],
  sayLong: [{type: 'face', pose: 'talking'}, {type: 'say', text: LONG}],
  badge3: [{type: 'face', pose: 'waiting'}, {type: 'unread', count: 3}],
  badge99: [{type: 'face', pose: 'waiting'}, {type: 'unread', count: 120}],
};


beforeAll(async () => {
  await commands.reducedMotion(true);
});

afterAll(async () => {
  await commands.reducedMotion(false);
});

afterEach(() => {
  vi.useRealTimers();
  unmountAll();
});

async function shown(name, dark) {
  await page.viewport(230, 330);
  vi.useFakeTimers({toFake: ['setTimeout', 'clearTimeout']});
  const a = await avatar({dark});
  await a.handle(...MOMENTS[name]);
  vi.advanceTimersByTime(1500);
  await a.settle();
  await ready();
  return a;
}

for (const theme of ['light', 'dark']) {
  for (const name of Object.keys(MOMENTS)) {
    test(`${name} ${theme}`, async () => {
      const a = await shown(name, theme === 'dark');
      expect(avatarProblems(a.root)).toEqual([]);
      await expect.element(a.host).toMatchScreenshot(`${name}-${theme}`);
    });
  }
}

test('длинная реплика - пять строк и многоточие, короткая - одна строка', async () => {
  const long = await shown('sayLong', false);
  const text = long.$('.s-say .text');
  const line = parseFloat(getComputedStyle(text).lineHeight);
  expect(Math.round(text.clientHeight / line)).toBe(5);
  expect(text.scrollHeight).toBeGreaterThan(text.clientHeight);
  unmountAll();
  const short = await shown('sayShort', false);
  expect(short.$('.s-say .text').getClientRects()).toHaveLength(1);
});

test('реплика и бейдж в цветах и шрифте Симы, не темы', async () => {
  const look = el => {
    const s = getComputedStyle(el);
    return [s.color, s.backgroundColor, s.borderTopColor, s.fontFamily];
  };
  const seen = [];
  for (const dark of [false, true]) {
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
    const a = await shown('sayShort', dark);
    seen.push(look(a.$('.s-say')));
    unmountAll();
    const b = await shown('badge3', dark);
    seen.push(look(b.$('.s-badge')));
    unmountAll();
  }
  delete document.documentElement.dataset.theme;
  const token = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const rgb = hex => `rgb(${hex.match(/\w\w/g).map(h => parseInt(h, 16)).join(', ')})`;
  const [ink, paper, blue] = ['--sima-say-ink', '--sima-paper', '--sima-blue'].map(t => rgb(token(t)));
  expect(seen[0].slice(0, 3)).toEqual([ink, paper, ink]);
  expect(seen[1].slice(0, 3)).toEqual([paper, blue, paper]);
  expect(seen[2]).toEqual(seen[0]);
  expect(seen[3]).toEqual(seen[1]);
  expect(seen[0][3]).toMatch(/^"?Commissioner/);
});

test('при «Уменьшить движение» позы стоят, без него двигаются', async () => {
  const poses = [...new Set([...Object.values(DRAWING), ...Object.values(REACTION).map(([p]) => p)])];
  const moving = draw => {
    const box = document.createElement('div');
    box.className = 'pose';
    box.innerHTML = simaSvg(draw);
    document.body.appendChild(box);
    const names = [...box.querySelectorAll('*')].map(el => getComputedStyle(el).animationName).filter(n => n && n !== 'none');
    box.remove();
    return names.length;
  };
  expect(poses.filter(moving), 'с «Уменьшить движение»').toEqual([]);
  await commands.reducedMotion(false);
  try {
    expect(poses.filter(p => !moving(p)), 'без «Уменьшить движение»').toEqual([]);
  } finally {
    await commands.reducedMotion(true);
  }
});
