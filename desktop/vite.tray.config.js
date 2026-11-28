import {tokens} from './front/tokens.js';
import {fileURLToPath} from 'node:url';
import {defineConfig} from 'vite';
import vue from '@vitejs/plugin-vue';

const here = path => fileURLToPath(new URL(path, import.meta.url));

export default defineConfig({
  root: here('front'),
  publicDir: false,
  plugins: [vue(), tokens(here('front/src/ds/tokens.json'))],
  build: {
    outDir: here('dist'),
    emptyOutDir: true,
    rolldownOptions: {
      input: {
        tray: here('front/tray.html'),
        widget: here('front/widget.html'),
        settings: here('front/settings.html'),
      },
      output: {
        chunkFileNames: 'assets/tray-[name]-[hash].js',
        assetFileNames: 'assets/tray-[name]-[hash].[ext]',
      },
    },
  },
});
