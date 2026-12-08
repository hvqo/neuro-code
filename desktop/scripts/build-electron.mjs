#!/usr/bin/env node
/**
 * Bundle Electron main and preload scripts into dist-electron/ using esbuild
 * (transitively provided by Vite, requiring zero extra bundler dependencies).
 */

import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const desktopDir = path.resolve(__dirname, '..');
const outDir = path.resolve(desktopDir, 'dist-electron');

async function main() {
  const common = {
    bundle: true,
    platform: 'node',
    target: 'node20',
    format: 'cjs',
    external: ['electron'],
    sourcemap: false,
    logLevel: 'info',
  };

  await Promise.all([
    build({
      ...common,
      entryPoints: [path.resolve(desktopDir, 'electron/main.ts')],
      outfile: path.resolve(outDir, 'main.cjs'),
    }),
    build({
      ...common,
      entryPoints: [path.resolve(desktopDir, 'electron/preload.ts')],
      outfile: path.resolve(outDir, 'preload.cjs'),
    }),
  ]);
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
