import {tokens} from './front/tokens.js';
import {fileURLToPath} from 'node:url';
import {defineConfig} from 'vitest/config';
import vue from '@vitejs/plugin-vue';

const here = path => fileURLToPath(new URL(path, import.meta.url));

export default defineConfig({
  plugins: [vue(), tokens(here('front/src/ds/tokens.json'))],
  test: {
    environment: 'node',
    include: [here('tests/tray/**/*.test.ts')],
  },
});
