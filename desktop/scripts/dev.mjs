#!/usr/bin/env node
/**
 * Start Vite HMR dev server + compiled Electron shell with Python sidecar.
 */

import { spawn } from 'node:child_process';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const desktopDir = path.resolve(__dirname, '..');
const DEV_URL = 'http://127.0.0.1:5173';
const VITE_CLI = path.join(desktopDir, 'node_modules', 'vite', 'bin', 'vite.js');
const ELECTRON_CLI = path.join(desktopDir, 'node_modules', 'electron', 'cli.js');

function waitForServer(url, timeoutMs = 30_000) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    const attempt = () => {
      const req = http.get(url, (res) => {
        res.resume();
        resolve();
      });
      req.on('error', () => {
        if (Date.now() >= deadline) {
          reject(new Error(`Timed out waiting for Vite dev server at ${url}`));
        } else {
          setTimeout(attempt, 200);
        }
      });
    };
    attempt();
  });
}

function runNodeScript(scriptPath, args = []) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [scriptPath, ...args], {
      cwd: desktopDir,
      stdio: 'inherit',
    });
    child.on('error', reject);
    child.on('exit', (code) => {
      if (code === 0) resolve();
      else reject(new Error(`${path.basename(scriptPath)} exited with code ${code}`));
    });
  });
}

async function main() {
  await runNodeScript(path.join(__dirname, 'ensure-electron.mjs'));
  await runNodeScript(path.join(__dirname, 'build-electron.mjs'));

  const vite = spawn(process.execPath, [VITE_CLI], {
    cwd: desktopDir,
    stdio: 'inherit',
  });

  const cleanup = () => {
    if (!vite.killed) {
      vite.kill();
    }
  };
  process.on('SIGINT', cleanup);
  process.on('SIGTERM', cleanup);

  try {
    await waitForServer(DEV_URL);
    const electron = spawn(process.execPath, [ELECTRON_CLI, '.'], {
      cwd: desktopDir,
      stdio: 'inherit',
      env: {
        ...process.env,
        VITE_DEV_SERVER_URL: DEV_URL,
      },
    });
    electron.on('error', (error) => {
      cleanup();
      console.error(error);
      process.exit(1);
    });
    electron.on('exit', (code) => {
      cleanup();
      process.exit(code ?? 0);
    });
  } catch (error) {
    cleanup();
    console.error(error);
    process.exit(1);
  }
}

main();
