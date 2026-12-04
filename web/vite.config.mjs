import {defineConfig} from 'vite';
import tailwindcss from '@tailwindcss/vite';
import {fileURLToPath} from 'node:url';

export default defineConfig({
  root: fileURLToPath(new URL('.', import.meta.url)),
  base: '/console-assets/',
  plugins: [tailwindcss()],
  build: {outDir: 'dist', sourcemap: false},
  server: {proxy: {'/api': 'http://127.0.0.1:8005'}},
});
