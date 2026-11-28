import vue from '@vitejs/plugin-vue';
import {defineConfig} from 'vite';

export default defineConfig({
  plugins: [vue()],
  build: {
    lib: {
      entry: {index: 'src/index.ts', text: 'src/text.ts'},
      formats: ['es'],
      fileName: (_format, entryName) => `${entryName}.js`,
    },
    outDir: 'dist',
    emptyOutDir: true,
    rollupOptions: {
      external: ['vue', '@serafima/ui-sdk'],
    },
  },
});
