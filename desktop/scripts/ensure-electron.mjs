#!/usr/bin/env node
/**
 * Ensure the Electron runtime binary is present under node_modules/electron/dist.
 *
 * Needed when:
 * - npm 11+ skips dependency postinstall scripts by default (`allow-scripts`), or
 * - extract-zip fails silently under newer Node.js runtimes (e.g. Node 26).
 */

import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const desktopDir = path.resolve(__dirname, '..');
const electronDir = path.join(desktopDir, 'node_modules', 'electron');
const distDir = path.join(electronDir, 'dist');
const require = createRequire(import.meta.url);

function getPlatformPath(platform) {
  switch (platform) {
    case 'mas':
    case 'darwin':
      return 'Electron.app/Contents/MacOS/Electron';
    case 'freebsd':
    case 'openbsd':
    case 'linux':
      return 'electron';
    case 'win32':
      return 'electron.exe';
    default:
      throw new Error(`Unsupported Electron platform: ${platform}`);
  }
}

function isElectronInstalled(version, platformPath) {
  try {
    const installedVersion = fs
      .readFileSync(path.join(distDir, 'version'), 'utf-8')
      .trim()
      .replace(/^v/, '');
    if (installedVersion !== version) return false;
    const recordedPath = fs.readFileSync(path.join(electronDir, 'path.txt'), 'utf-8').trim();
    if (recordedPath !== platformPath) return false;
  } catch {
    return false;
  }
  return fs.existsSync(path.join(distDir, platformPath));
}

function extractArchive(zipPath, targetDir) {
  fs.rmSync(targetDir, { recursive: true, force: true });
  fs.mkdirSync(targetDir, { recursive: true });

  // macOS Electron zips contain symlinks inside Electron.app; prefer `unzip` or `ditto` on Darwin.
  if (process.platform === 'darwin') {
    const ditto = spawnSync('ditto', ['-xk', zipPath, targetDir], { stdio: 'inherit' });
    if (ditto.status === 0) return;
  }

  // Windows 10/11 ships bsdtar (`tar.exe`) which extracts .zip natively and reliably.
  // Linux/macOS also support `unzip -qo` or `tar -xf`.
  if (process.platform !== 'win32') {
    const unzip = spawnSync('unzip', ['-qo', zipPath, '-d', targetDir], { stdio: 'inherit' });
    if (unzip.status === 0) return;
  }

  const tar = spawnSync('tar', ['-xf', zipPath, '-C', targetDir], { stdio: 'inherit' });
  if (tar.status === 0) return;

  if (process.platform === 'win32') {
    const ps = spawnSync(
      'powershell.exe',
      [
        '-NoProfile',
        '-NonInteractive',
        '-Command',
        `Expand-Archive -LiteralPath '${zipPath.replace(/'/g, "''")}' -DestinationPath '${targetDir.replace(/'/g, "''")}' -Force`,
      ],
      { stdio: 'inherit' },
    );
    if (ps.status === 0) return;
  }

  throw new Error(`Failed to extract Electron archive ${zipPath} into ${targetDir}`);
}

async function main() {
  if (!fs.existsSync(path.join(electronDir, 'package.json'))) {
    throw new Error('node_modules/electron is not installed. Run `npm install` in desktop/ first.');
  }

  const electronPkg = JSON.parse(fs.readFileSync(path.join(electronDir, 'package.json'), 'utf-8'));
  const version = electronPkg.version;
  const platform = process.env.npm_config_platform || os.platform();
  const arch = process.env.npm_config_arch || process.arch;
  const platformPath = getPlatformPath(platform);

  if (isElectronInstalled(version, platformPath)) {
    return;
  }

  console.log(`Installing Electron v${version} (${platform}-${arch}) binary...`);

  const { downloadArtifact } = require(path.join(desktopDir, 'node_modules', '@electron', 'get'));
  const checksumsPath = path.join(electronDir, 'checksums.json');
  const checksums = fs.existsSync(checksumsPath)
    ? JSON.parse(fs.readFileSync(checksumsPath, 'utf-8'))
    : undefined;

  const zipPath = await downloadArtifact({
    version,
    artifactName: 'electron',
    checksums,
    platform,
    arch,
  });

  extractArchive(zipPath, distDir);

  const extractedTypeDefs = path.join(distDir, 'electron.d.ts');
  if (fs.existsSync(extractedTypeDefs)) {
    fs.renameSync(extractedTypeDefs, path.join(electronDir, 'electron.d.ts'));
  }

  fs.writeFileSync(path.join(electronDir, 'path.txt'), platformPath, 'utf-8');

  if (!isElectronInstalled(version, platformPath)) {
    throw new Error(
      `Electron binary verification failed: expected ${path.join(distDir, platformPath)}`,
    );
  }
  console.log(`Electron v${version} ready at ${path.join(distDir, platformPath)}`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
