import {defineConfig} from 'vite';
import tailwindcss from '@tailwindcss/vite';
import {fileURLToPath} from 'node:url';

export default defineConfig({
  root: fileURLToPath(new URL('.', import.meta.url)),
  base: '/console-assets/',
  plugins: [tailwindcss()],
  build: {outDir: 'dist', sourcemap: false},
  server: {proxy: {'/workspace-assets':'http://127.0.0.1:8005','/login':'http://127.0.0.1:8005','/api': 'http://127.0.0.1:8005'}},
});
