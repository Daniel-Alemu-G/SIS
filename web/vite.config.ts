import { copyFileSync, existsSync, mkdirSync } from 'node:fs';
import type { IncomingMessage, ServerResponse } from 'node:http';
import { resolve } from 'node:path';
import react from '@vitejs/plugin-react';
import { defineConfig, loadEnv } from 'vite';
import type { Plugin } from 'vite';

const appRoutes = ['/explorer', '/viability'];

function rewriteAppRoutes() {
  return (req: IncomingMessage, _res: ServerResponse, next: (err?: unknown) => void) => {
    const [path, query] = (req.url ?? '/').split('?');
    if (appRoutes.some((route) => path === route || path.startsWith(`${route}/`))) {
      req.url = `/app.html${query ? `?${query}` : ''}`;
    }
    next();
  };
}

function appRouteShells(): Plugin {
  let root = process.cwd();
  let outDir = 'dist';
  return {
    name: 'app-route-shells',
    configResolved(config) {
      root = config.root;
      outDir = config.build.outDir;
    },
    configureServer(server) {
      server.middlewares.use(rewriteAppRoutes());
    },
    configurePreviewServer(server) {
      server.middlewares.use(rewriteAppRoutes());
    },
    closeBundle() {
      const dist = resolve(root, outDir);
      const appHtml = resolve(dist, 'app.html');
      if (!existsSync(appHtml)) return;
      for (const route of ['explorer', 'viability']) {
        copyFileSync(appHtml, resolve(dist, `${route}.html`));
        const dir = resolve(dist, route);
        mkdirSync(dir, { recursive: true });
        copyFileSync(appHtml, resolve(dir, 'index.html'));
      }
    },
  };
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  const api = env.API_UPSTREAM || 'http://127.0.0.1:8000';
  const assets = env.ASSET_UPSTREAM || 'http://127.0.0.1:8081';
  const proxy = {
    '/api/': { target: api, changeOrigin: true },
    '^/assets/v[0-9]+/': { target: assets, changeOrigin: true },
  };
  return {
    plugins: [react(), appRouteShells()],
    server: { host: '127.0.0.1', proxy },
    preview: { host: '127.0.0.1', proxy },
    build: {
      assetsDir: 'ui-assets',
      rollupOptions: {
        input: {
          landing: resolve(__dirname, 'index.html'),
          app: resolve(__dirname, 'app.html'),
        },
      },
    },
  };
});
