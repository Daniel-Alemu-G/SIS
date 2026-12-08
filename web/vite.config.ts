import react from '@vitejs/plugin-react';
import { defineConfig, loadEnv } from 'vite';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  const api = env.API_UPSTREAM || 'http://127.0.0.1:8000';
  const assets = env.ASSET_UPSTREAM || 'http://127.0.0.1:8081';
  const proxy = {
    '/api/': { target: api, changeOrigin: true },
    '/tiles/': { target: api, changeOrigin: true },
    '^/assets/v[0-9]+/': { target: assets, changeOrigin: true },
  };
  return {
    plugins: [react()],
    server: { host: '127.0.0.1', proxy },
    preview: { host: '127.0.0.1', proxy },
    build: { assetsDir: 'ui-assets' },
  };
});
