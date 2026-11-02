import { defineConfig } from 'vite';
export default defineConfig({
  build: { outDir: '../writing_feedback/static', emptyOutDir: true },
  server: { port: 5173, proxy: { '/api': 'http://127.0.0.1:8766' } },
});
