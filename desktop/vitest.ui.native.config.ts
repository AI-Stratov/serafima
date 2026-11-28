import {tokens} from './front/tokens.js';
import {defineConfig} from 'vitest/config';
import vue from '@vitejs/plugin-vue';
import {playwright} from '@vitest/browser-playwright';
import {fileURLToPath} from 'node:url';
import {nativeEvents, nativeRequest} from './tests/ui-shell/native-server.ts';

const here = (path: string) => fileURLToPath(new URL(path, import.meta.url));

export default defineConfig({
  plugins: [vue(), tokens(here('front/src/ds/tokens.json'))],
  resolve: {alias: {'@serafima/ui-sdk': here('../platform/frontend-sdk/src/index.ts')}},
  test: {
    root: here('.'),
    include: [here('tests/ui-shell/native.*.test.ts')],
    exclude: ['**/node_modules/**', here('tests/ui-shell/native.text.*.test.ts')],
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
