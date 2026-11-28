import {tokens} from './front/tokens.js';
process.env['SERAFIMA_UI_STACK_SCRIPT'] = 'text';
import {fileURLToPath} from 'node:url';
import {defineConfig} from 'vitest/config';
import vue from '@vitejs/plugin-vue';
import {playwright} from '@vitest/browser-playwright';
import {nativeEvents, nativeRequest} from './tests/ui-shell/native-server.ts';

const here = (path: string) => fileURLToPath(new URL(path, import.meta.url));

export default defineConfig({
  plugins: [vue(), tokens(here('front/src/ds/tokens.json'))],
  resolve: {alias: {'@serafima/ui-sdk': here('../platform/frontend-sdk/src/index.ts')}},
  test: {
    root: here('.'),
    include: [here('tests/ui-shell/native.text.*.test.ts')],
    exclude: ['**/node_modules/**'],
    testTimeout: 60_000,
    globalTeardown: here('tests/ui-shell/native-teardown.ts'),
    browser: {
      enabled: true,
      headless: true,
      provider: playwright({contextOptions: {locale: 'ru-RU', timezoneId: 'Europe/Moscow'}}),
      instances: [{browser: 'webkit'}],
      screenshotFailures: false,
      commands: {
        nativeRequest: (_context, method: string, input: Record<string, unknown>) => nativeRequest(method, input),
        nativeEvents: (_context, stream: string, cursor: number, limit: number) => nativeEvents(stream, cursor, limit),
      },
    },
  },
});
