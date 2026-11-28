import {afterEach, beforeEach, expect, test, vi} from 'vitest';
import {page} from 'vitest/browser';
import {cabinet, unmountAll} from './cabinet.js';
import {NOW, busy, empty, sections} from './fixtures.js';
import {problems, ready} from './look.js';

beforeEach(() => {
  vi.useFakeTimers({toFake: ['Date'], now: NOW});
});

afterEach(() => {
  vi.useRealTimers();
  unmountAll();
  delete document.documentElement.dataset.theme;
});

const SIZES = [[880, 680], [720, 520]];
const NOTES = [{id: 42, text: 'Не пьёт кофе после шести.', at: '12.10', source: 'из разговора'}, {id: 43, text: 'В пятницу после обеда созвонов не ставить.', at: '20.10', source: 'из письма Ольги', foreign: true}];

async function shown(width, height, theme, overview) {
  await page.viewport(width, height);
  document.documentElement.dataset.theme = theme;
  const c = await cabinet({tauri: {
    mic_settings: () => Promise.resolve({device: 'AirPods', language: 'auto', hold: true}),
    mic_devices: () => Promise.resolve(['MacBook Pro Microphone', 'AirPods']),
  }});
  await c.handle({type: 'hello', hears: true});
  await c.handle(overview);
  await ready();
  return c;
}


async function snap(c, name) {
  vi.useRealTimers();
  await expect.element(c.root).toMatchScreenshot(name);
}

for (const [width, height] of SIZES) {
  for (const theme of ['light', 'dark']) {
    for (const [state, overview] of [['busy', busy], ['empty', empty]]) {
      test(`«Дела» ${state} ${width}x${height} ${theme}`, async () => {
        const c = await shown(width, height, theme, overview);
        expect(problems(c.root)).toEqual([]);
        await snap(c, `cases-${state}-${width}-${theme}`);
      });
    }

    test(`журнал с подменю ${width}x${height} ${theme}`, async () => {
      const c = await shown(width, height, theme, sections);
      await c.open('journal');
      expect(problems(c.root)).toEqual([]);
      await snap(c, `journal-${width}-${theme}`);
    });

    test(`поиск ${width}x${height} ${theme}`, async () => {
      const c = await shown(width, height, theme, sections);
      await c.find('бриф');
      await c.handle({type: 'memory', query: 'бриф', notes: [{id: 7, text: 'Бриф по утрам короче: три пункта, без ссылок', at: '27.10', source: 'из разговора'}]});
      expect(problems(c.root)).toEqual([]);
      await snap(c, `search-${width}-${theme}`);
    });
  }

  test(`все разделы ${width}x${height}: ничего не вылезает и не накладывается`, async () => {
    const c = await shown(width, height, 'light', sections);
    const found = {};
    for (const [id] of c.nav().map(b => [b.dataset.section])) {
      await c.open(id);
      await c.handle({type: 'memory', query: '', notes: NOTES});
      for (const d of c.main().querySelectorAll('details')) d.open = true;
      await c.settle();
      const main = c.main();
      const list = [];
      for (let top = 0; top <= main.scrollHeight; top += 40) {
        main.scrollTop = top;
        list.push(...problems(c.root));
      }
      if (list.length) found[id] = [...new Set(list)];
    }
    expect(found).toEqual({});
  });
}

test('при прокрутке то, что нажимают, у верхнего края нажимается, а не тянет окно', async () => {
  const c = await shown(720, 520, 'light', sections);
  const main = c.main();
  const button = [...main.querySelectorAll('button')].find(b => b.textContent.trim() === 'Пауза');
  main.scrollTop += button.getBoundingClientRect().top - main.getBoundingClientRect().top - 4;
  const r = button.getBoundingClientRect();
  expect(r.top - main.getBoundingClientRect().top).toBeLessThan(32);
  expect(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)).toBe(button);
});

test('над заголовком раздела окно тянется за полосу', async () => {
  const c = await shown(720, 520, 'light', busy);
  const r = c.main().getBoundingClientRect();
  expect(document.elementFromPoint(r.left + 4, r.top + 16).hasAttribute('data-tauri-drag-region')).toBe(true);
  expect(document.elementFromPoint(r.right - 20, r.top + 16).hasAttribute('data-tauri-drag-region')).toBe(true);
});
