import {tokens} from '../../../front/tokens.js';
import {fileURLToPath} from 'node:url';
import {defineConfig} from 'vite';
import vue from '@vitejs/plugin-vue';

const here = path => fileURLToPath(new URL(path, import.meta.url));

export default defineConfig({
  root: here('.'),
  publicDir: false,
  plugins: [vue(), tokens(here('../../../front/src/ds/tokens.json'))],
  server: {
    fs: {
      allow: [here('../../..')],
    },
  },
});
