import {tokens} from './front/tokens.js';
import {fileURLToPath} from 'node:url';
import {defineConfig} from 'vitest/config';
import vue from '@vitejs/plugin-vue';

const here = path => fileURLToPath(new URL(path, import.meta.url));

export default defineConfig({
  plugins: [vue(), tokens(here('front/src/ds/tokens.json'))],
  resolve: {alias: {'@serafima/ui-sdk': here('../platform/frontend-sdk/src/index.ts')}},
  test: {
    environment: 'node',
    include: [here('tests/ui-shell/**/*.test.ts')],
    exclude: [here('tests/ui-shell/**/*.browser.test.ts'), here('tests/ui-shell/native.*.test.ts')],
  },
});
