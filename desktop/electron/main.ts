/**
 * Minimal Electron main process shell for Neuro Code Desktop.
 *
 * Owns only window creation, security hardening, cross-platform title bar
 * adaptation, allowlisted IPC registration, and Python sidecar lifecycle.
 */

import path from 'node:path';
import { BrowserWindow, app, shell } from 'electron';
import { isSafeExternalUrl, registerIpcHandlers } from './ipc';
import { PythonServerSidecar } from './sidecar';

let mainWindow: BrowserWindow | null = null;
const initialWorkspace = process.env.NEURO_WORKSPACE?.trim() || path.resolve(__dirname, '../..');
const sidecar = new PythonServerSidecar({
  workspace: initialWorkspace,
  sandbox: process.env.NEURO_SANDBOX?.trim() || undefined,
  repoRoot: path.resolve(__dirname, '../..'),
});

function createMainWindow(): BrowserWindow {
  const isMac = process.platform === 'darwin';
  const windowOptions: Electron.BrowserWindowConstructorOptions = {
    width: 1360,
    height: 860,
    minWidth: 960,
    minHeight: 620,
    show: false,
    backgroundColor: '#F7F7F8',
    title: 'Neuro Code',
    webPreferences: {
      preload: path.resolve(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
    },
  };

  if (isMac) {
    windowOptions.titleBarStyle = 'hiddenInset';
    windowOptions.trafficLightPosition = { x: 14, y: 14 };
  } else {
    windowOptions.titleBarStyle = 'hidden';
  }

  const win = new BrowserWindow(windowOptions);

  win.once('ready-to-show', () => {
    win.show();
  });

  // Block untrusted in-window navigations; open http(s) links externally.
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (isSafeExternalUrl(url)) {
      void shell.openExternal(url);
    }
    return { action: 'deny' };
  });

  win.webContents.on('will-navigate', (event, targetUrl) => {
    const devUrl = process.env.VITE_DEV_SERVER_URL;
    if (devUrl && targetUrl.startsWith(devUrl)) {
      return;
    }
    if (targetUrl.startsWith('file://')) {
      return;
    }
    event.preventDefault();
    if (isSafeExternalUrl(targetUrl)) {
      void shell.openExternal(targetUrl);
    }
  });

  win.on('closed', () => {
    mainWindow = null;
  });

  const devServerUrl = process.env.VITE_DEV_SERVER_URL;
  if (devServerUrl) {
    void win.loadURL(devServerUrl);
  } else {
    void win.loadFile(path.resolve(__dirname, '../dist/index.html'));
  }

  return win;
}

async function bootstrap(): Promise<void> {
  await app.whenReady();
  registerIpcHandlers(() => mainWindow, sidecar);
  await sidecar.start();
  mainWindow = createMainWindow();

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      mainWindow = createMainWindow();
    }
  });
}

let shuttingDown = false;
async function shutdown(): Promise<void> {
  if (shuttingDown) return;
  shuttingDown = true;
  await sidecar.stop();
}

app.on('before-quit', (event) => {
  if (!shuttingDown) {
    event.preventDefault();
    void shutdown().finally(() => {
      app.quit();
    });
  }
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit();
  }
});

process.on('SIGINT', () => {
  void shutdown().finally(() => process.exit(0));
});
process.on('SIGTERM', () => {
  void shutdown().finally(() => process.exit(0));
});

bootstrap().catch((error) => {
  process.stderr.write(`[neuro-desktop] fatal startup error: ${String(error)}\n`);
  void shutdown().finally(() => app.exit(1));
});
