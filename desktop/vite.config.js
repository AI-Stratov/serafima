import {fileURLToPath} from 'node:url';
import {defineConfig} from 'vite';
import vue from '@vitejs/plugin-vue';
import {playwright} from '@vitest/browser-playwright';
import {tokens} from './front/tokens.js';
import {openBuilt} from './tests/front/built.js';

const here = path => fileURLToPath(new URL(path, import.meta.url));

export default defineConfig({
  root: here('front'),
  publicDir: here('ui'),
  plugins: [vue(), tokens(here('front/src/ds/tokens.json'), here('ui/tokens.css'))],
  build: {
    outDir: here('dist'),
    emptyOutDir: true,
    rolldownOptions: {input: {avatar: here('front/avatar.html'), cabinet: here('front/cabinet.html'), panel: here('front/panel.html')}},
  },
  server: {port: 5173, strictPort: true},
  test: {
    root: here('.'),
    include: ['tests/front/**/*.test.js'],
    setupFiles: ['tests/front/setup.js'],
    browser: {
      enabled: true,
      headless: true,
      provider: playwright({contextOptions: {locale: 'ru-RU', timezoneId: 'Europe/Moscow'}}),
      instances: [{browser: 'webkit'}],
      screenshotFailures: false,
      commands: {openBuilt, reducedMotion: ({page}, on) => page.emulateMedia({reducedMotion: on ? 'reduce' : 'no-preference'})},
    },
  },
});
