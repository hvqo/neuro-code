import path from 'node:path';
import { fileURLToPath } from 'node:url';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import type { Plugin } from 'vite';
import { defineConfig } from 'vitest/config';

const rootDir = path.dirname(fileURLToPath(import.meta.url));

const devPort = Number.parseInt(process.env.NEURO_DEV_PORT || '5173', 10) || 5173;

function neuroDevConnectionPlugin(): Plugin {
  return {
    name: 'neuro-dev-connection',
    apply: 'serve',
    configureServer(server) {
      server.middlewares.use('/__neuro_dev_connection.json', (_req, res) => {
        const targetUrl = process.env.NEURO_DEV_SERVER_URL?.trim();
        const token = process.env.NEURO_DEV_SERVER_TOKEN?.trim();
        const workspace = process.env.NEURO_DEV_WORKSPACE?.trim() || path.resolve(rootDir, '..');
        res.setHeader('Content-Type', 'application/json; charset=utf-8');
        res.setHeader('Cache-Control', 'no-store');
        if (!targetUrl || !token) {
          res.statusCode = 404;
          res.end(JSON.stringify({ error: 'dev backend not attached' }));
          return;
        }
        res.statusCode = 200;
        res.end(
          JSON.stringify({
            // Use same-origin Vite proxy `/api/v1` for browser mode so HTTP and WS
            // work seamlessly without CORS or port drift.
            baseUrl: '',
            wsBaseUrl: `ws://127.0.0.1:${devPort}`,
            token,
            workspace,
            platform: process.platform,
          }),
        );
      });
    },
  };
}

const devTarget = process.env.NEURO_DEV_SERVER_URL?.trim();

export default defineConfig({
  root: path.resolve(rootDir, 'renderer'),
  base: './',
  plugins: [react(), tailwindcss(), neuroDevConnectionPlugin()],
  server: {
    host: '127.0.0.1',
    port: devPort,
    strictPort: true,
    ...(devTarget
      ? {
          proxy: {
            '/api/v1': {
              target: devTarget,
              ws: true,
              changeOrigin: false,
            },
          },
        }
      : {}),
  },
  build: {
    outDir: path.resolve(rootDir, 'dist'),
    emptyOutDir: true,
    sourcemap: false,
  },
  test: {
    root: rootDir,
    environment: 'jsdom',
    globals: true,
    setupFiles: [path.resolve(rootDir, 'renderer/src/test/setup.ts')],
    include: ['renderer/src/**/*.test.{ts,tsx}'],
  },
});
