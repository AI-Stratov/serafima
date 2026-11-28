import type {Page, Route} from 'playwright';
import {tokens} from './front/tokens.js';
import {fileURLToPath} from 'node:url';
import {resolve} from 'node:path';
import {searchForWorkspaceRoot} from 'vite';
import {defineConfig} from 'vitest/config';
import vue from '@vitejs/plugin-vue';
import {playwright} from '@vitest/browser-playwright';

const here = (path: string) => fileURLToPath(new URL(path, import.meta.url));
const evidenceDirectory = process.env['UI_BROWSER_EVIDENCE_DIR'] ? resolve(here('.'), process.env['UI_BROWSER_EVIDENCE_DIR']) : null;

const networkChecks = new WeakMap<Page, {urls: string[]; handler: (route: Route) => Promise<void>}>();

async function assistantExternalRequests({page}: {page: Page}, operation: 'start' | 'finish') {
  if (operation === 'start') {
    if (networkChecks.has(page)) throw new Error('Network check already started');
    const urls: string[] = [];
    const handler = async (route: Route) => {
      const url = new URL(route.request().url());
      if (['http:', 'https:'].includes(url.protocol) && !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)) {
        urls.push(url.href);
        await route.abort();
      } else {
        await route.continue();
      }
    };
    networkChecks.set(page, {urls, handler});
    await page.route('**/*', handler);
    return [];
  }
  const check = networkChecks.get(page);
  if (!check) throw new Error('Network check was not started');
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => resolve())));
  await page.unroute('**/*', check.handler);
  networkChecks.delete(page);
  return check.urls;
}

export default defineConfig({
  optimizeDeps: {include: ['vue', 'marked', 'dompurify']},
  server: evidenceDirectory ? {fs: {allow: [searchForWorkspaceRoot(here('.')), evidenceDirectory]}} : undefined,
  plugins: [vue(), tokens(here('front/src/ds/tokens.json'))],
  resolve: {alias: {'@serafima/ui-sdk': here('../platform/frontend-sdk/src/index.ts')}},
  test: {
    root: here('.'),
    include: [here('tests/ui-shell/**/*.browser.test.ts')],
    exclude: ['**/node_modules/**'],
    browser: {
      enabled: true,
      headless: true,
      provider: playwright({contextOptions: {locale: 'ru-RU', timezoneId: 'Europe/Moscow'}}),
      instances: [{browser: 'webkit'}],
      screenshotFailures: true,
      screenshotDirectory: evidenceDirectory ? `${evidenceDirectory}/screenshots` : here('test-results/ui-browser/screenshots'),
      trace: {mode: 'retain-on-failure', tracesDir: evidenceDirectory ? `${evidenceDirectory}/traces` : here('test-results/ui-browser/traces'), screenshots: true, snapshots: true},
      commands: {assistantExternalRequests},
    },
  },
});
