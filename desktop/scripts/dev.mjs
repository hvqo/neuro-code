#!/usr/bin/env node
/**
 * Start a local dev Python backend, Vite HMR dev server (with `/api/v1` proxy &
 * dev connection endpoint so Chrome at http://127.0.0.1:5173 works seamlessly),
 * and the Electron desktop shell.
 */

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const desktopDir = path.resolve(__dirname, '..');
const repoRoot = path.resolve(desktopDir, '..');
const devPort = Number.parseInt(process.env.NEURO_DEV_PORT || '5173', 10) || 5173;
const DEV_URL = `http://127.0.0.1:${devPort}`;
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

function killProcessTree(child) {
  if (!child || child.exitCode !== null || !child.pid) return;
  if (process.platform === 'win32') {
    spawn('taskkill', ['/pid', String(child.pid), '/t', '/f'], {
      stdio: 'ignore',
      windowsHide: true,
    });
  } else {
    try {
      child.kill('SIGTERM');
    } catch {
      // Ignore already exited processes.
    }
  }
}

async function startDevBackend(workspaceDir) {
  const venvPython =
    process.platform === 'win32'
      ? path.join(repoRoot, '.venv', 'Scripts', 'python.exe')
      : path.join(repoRoot, '.venv', 'bin', 'python');
  const commonServerFlags = [
    'server',
    '--host',
    '127.0.0.1',
    '--port',
    '0',
    '--workspace',
    workspaceDir,
    '--dev-generate-token',
  ];
  const useVenvPython = fs.existsSync(venvPython);
  const command = useVenvPython ? venvPython : 'uv';
  const serverArgs = useVenvPython
    ? ['-m', 'neuro_code', ...commonServerFlags]
    : ['run', 'neuro-code', ...commonServerFlags];
  const child = spawn(command, serverArgs, {
    cwd: repoRoot,
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
    env: {
      ...process.env,
      PYTHONUTF8: '1',
    },
  });

  child.stderr?.on('data', (chunk) => {
    const text = chunk.toString('utf-8');
    for (const line of text.split(/\r?\n/)) {
      if (line.trim()) {
        process.stderr.write(`[neuro-dev-server] ${line}\n`);
      }
    }
  });

  const ready = await new Promise((resolve, reject) => {
    const rl = readline.createInterface({ input: child.stdout });
    let settled = false;
    const finish = (fn) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      rl.close();
      fn();
    };
    const timer = setTimeout(() => {
      finish(() => {
        killProcessTree(child);
        reject(new Error('Timed out waiting for dev neuro-code server ready handshake'));
      });
    }, 30_000);

    child.once('error', (err) => finish(() => reject(err)));
    child.once('exit', (code) =>
      finish(() => reject(new Error(`Dev neuro-code server exited before ready (code=${code})`))),
    );

    rl.on('line', (line) => {
      const trimmed = line.trim();
      if (!trimmed) return;
      try {
        const parsed = JSON.parse(trimmed);
        if (parsed.event === 'ready' && parsed.host && parsed.port && parsed.token) {
          finish(() => resolve(parsed));
        }
      } catch {
        // Ignore non-JSON lines.
      }
    });
  });

  const formattedHost =
    ready.host.includes(':') && !ready.host.startsWith('[') ? `[${ready.host}]` : ready.host;

  return {
    child,
    baseUrl: `http://${formattedHost}:${ready.port}`,
    wsBaseUrl: `ws://${formattedHost}:${ready.port}`,
    token: ready.token,
    workspace: workspaceDir,
  };
}

async function main() {
  const skipElectron = process.argv.includes('--browser-only');
  const workspaceDir = process.env.NEURO_WORKSPACE?.trim()
    ? path.resolve(process.env.NEURO_WORKSPACE.trim())
    : repoRoot;

  if (!skipElectron) {
    await runNodeScript(path.join(__dirname, 'ensure-electron.mjs'));
  }
  await runNodeScript(path.join(__dirname, 'build-electron.mjs'));

  const devBackend = await startDevBackend(workspaceDir);
  console.log(
    `[neuro-dev] Browser dev backend ready at ${devBackend.baseUrl} (workspace: ${workspaceDir})`,
  );

  const vite = spawn(process.execPath, [VITE_CLI], {
    cwd: desktopDir,
    stdio: 'inherit',
    env: {
      ...process.env,
      NEURO_DEV_PORT: String(devPort),
      NEURO_DEV_SERVER_URL: devBackend.baseUrl,
      NEURO_DEV_SERVER_WS_URL: devBackend.wsBaseUrl,
      NEURO_DEV_SERVER_TOKEN: devBackend.token,
      NEURO_DEV_WORKSPACE: devBackend.workspace,
    },
  });

  const viteEarlyExit = new Promise((_, reject) => {
    vite.once('exit', (code) => {
      reject(new Error(`Vite dev server exited unexpectedly (code=${code})`));
    });
  });

  let cleaned = false;
  const cleanup = () => {
    if (cleaned) return;
    cleaned = true;
    killProcessTree(vite);
    killProcessTree(devBackend.child);
  };
  process.on('SIGINT', () => {
    cleanup();
    process.exit(0);
  });
  process.on('SIGTERM', () => {
    cleanup();
    process.exit(0);
  });
  process.on('exit', cleanup);

  try {
    await Promise.race([waitForServer(DEV_URL), viteEarlyExit]);
    viteEarlyExit.catch(() => {
      // Handled after server startup.
    });
    console.log(`[neuro-dev] Open ${DEV_URL} in Chrome or use the Electron window.`);

    if (skipElectron) {
      await new Promise(() => {
        // Keep Vite + dev backend alive until SIGINT/SIGTERM.
      });
    }

    const electron = spawn(process.execPath, [ELECTRON_CLI, '.'], {
      cwd: desktopDir,
      stdio: 'inherit',
      env: {
        ...process.env,
        VITE_DEV_SERVER_URL: DEV_URL,
        NEURO_WORKSPACE: workspaceDir,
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
