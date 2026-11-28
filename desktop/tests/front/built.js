import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

const DIST = fileURLToPath(new URL('../../dist', import.meta.url));
const HOST = 'http://built.test';

function fakeTauri(events) {
  window.__TAURI__ = {
    webviewWindow: {getCurrentWebviewWindow: () => ({label: 'main'})},
    window: {getCurrentWindow: () => ({startDragging() {}})},
    event: {listen: () => Promise.resolve(() => {})},
    core: {invoke: cmd => Promise.resolve(cmd === 'attach' ? {seq: 0, events, down: null, setup: false} : null)},
  };
}

export async function openBuilt({page}, file, events, ready) {
  const tab = await page.context().newPage();
  const errors = [];
  tab.on('pageerror', e => errors.push(String(e)));
  tab.on('requestfailed', r => errors.push(`не загрузилось: ${r.url()}`));
  await tab.route(`${HOST}/**`, route => route.fulfill({path: join(DIST, new URL(route.request().url()).pathname)}).catch(() => route.fulfill({status: 404})));
  tab.on('response', r => r.status() >= 400 && errors.push(`нет файла: ${r.url()}`));
  await tab.addInitScript(fakeTauri, events);
  try {
    await tab.goto(`${HOST}/${file}`);
    await tab.waitForSelector(ready, {timeout: 5000}).catch(() => errors.push(`не появилось: ${ready}`));
    const look = await tab.evaluate(() => ({
      background: [document.documentElement, document.body, document.getElementById('app')].map(el => getComputedStyle(el).backgroundColor),
      globals: {simaSvg: typeof simaSvg, connectServer: typeof connectServer},
      pose: document.querySelector('.pose svg')?.getAttribute('class') ?? null,
    }));
    return {...look, errors};
  } finally {
    await tab.close();
  }
}
