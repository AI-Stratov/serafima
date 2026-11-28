import {afterEach, beforeEach, expect, test, vi} from 'vitest';
import {page} from 'vitest/browser';
import {hello, panel, unmountAll} from './panel.js';
import {MOMENTS, NOW} from './moments.js';
import {problems, ready} from './look.js';


const still = Object.assign(document.createElement('style'), {textContent: '*,*::before,*::after{animation:none !important;transition:none !important}'});
document.head.appendChild(still);


beforeEach(() => {
  vi.useFakeTimers({toFake: ['Date', 'setInterval', 'clearInterval']});
  vi.setSystemTime(new Date(NOW));
});

afterEach(() => {
  vi.useRealTimers();
  unmountAll();
  delete document.documentElement.dataset.theme;
});

const SIZES = [[420, 640], [320, 400]];
const SHOT = Object.keys(MOMENTS);

async function shown(width, height, theme, name) {
  await page.viewport(width, height);
  document.documentElement.dataset.theme = theme;
  const m = MOMENTS[name];
  const p = await panel();
  await p.handle(hello(), ...m.events);
  if (m.down) await p.down(m.down);
  if (p.state.busy) p.state.busy.since = Date.now() - (m.busyFor ?? 0) * 1000;
  p.state.stepsOpen = !!m.open;
  p.state.goalMode = !!m.goalMode;
  if (m.secretText) p.state.secretText = m.secretText;
  if (m.text) p.state.text = m.text;
  if (m.image) p.state.image = {mime: 'image/png', data: '', url: m.image};
  if (m.divider) p.state.divider = m.divider;
  if (m.name) p.state.name = m.name;
  await p.settle();
  if (m.click) p.$(m.click).click();
  if (m.focus) p.$(m.focus).focus();
  await p.settle();
  await ready();
  p.feed().scrollTop = p.feed().scrollHeight;
  await new Promise(r => requestAnimationFrame(r));
  return p;
}

for (const [width, height] of SIZES) {
  for (const theme of ['light', 'dark']) {
    for (const name of SHOT) {
      test(`${name} ${width}x${height} ${theme}`, async () => {
        const p = await shown(width, height, theme, name);
        expect(problems(p.root)).toEqual([]);
        await expect.element(p.root).toMatchScreenshot(`${name}-${width}-${theme}`);
      });
    }
  }

  test(`${width}x${height}: при любой прокрутке ничего не вылезает, не накладывается и нажимается`, async () => {
    const found = {};
    for (const name of Object.keys(MOMENTS)) {
      const p = await shown(width, height, 'light', name);
      const feed = p.feed();
      const list = [];
      for (let top = 0; top <= feed.scrollHeight; top += 40) {
        feed.scrollTop = top;
        list.push(...problems(p.root));
      }
      if (list.length) found[name] = [...new Set(list)];
      unmountAll();
    }
    expect(found).toEqual({});
  });
}
