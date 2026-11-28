import {tokens} from './front/tokens.js';
import {fileURLToPath} from 'node:url';
import {defineConfig} from 'vite';
import vue from '@vitejs/plugin-vue';

const here = path => fileURLToPath(new URL(path, import.meta.url));

export default defineConfig({
  root: here('front'),
  publicDir: here('ui'),
  plugins: [vue(), tokens(here('front/src/ds/tokens.json'))],
  resolve: {alias: {'@serafima/ui-sdk': here('../platform/frontend-sdk/src/index.ts')}},
  build: {
    outDir: here('dist'),
    emptyOutDir: false,
    rolldownOptions: {
      input: {distribution: here('front/distribution.html')},
      output: {chunkFileNames: 'assets/distribution-[name]-[hash].js', assetFileNames: 'assets/distribution-[name]-[hash].[ext]'},
    },
  },
});
