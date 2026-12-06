import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: Object.fromEntries(['/auth', '/sessions', '/health', '/ws', '/telephony', '/configuration'].map(path => [path, { target: 'http://127.0.0.1:8000', ws: path === '/ws', changeOrigin: false }])),
  },
  build: { sourcemap: true },
});
