/**
 * Minimal Electron main process shell for Neuro Code Desktop.
 *
 * Owns only window creation, security hardening, cross-platform title bar
 * adaptation, allowlisted IPC registration, privileged `app://` protocol
 * serving for production bundles, and Python sidecar lifecycle.
 */

import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { BrowserWindow, app, net, protocol, shell } from 'electron';
import { isSafeExternalUrl, registerIpcHandlers } from './ipc';
import { WorkspaceHistory } from './native';
import { PythonServerSidecar } from './sidecar';

protocol.registerSchemesAsPrivileged([
  {
    scheme: 'app',
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: true,
      corsEnabled: true,
      stream: true,
    },
  },
]);

let mainWindow: BrowserWindow | null = null;
const initialWorkspace = process.env.NEURO_WORKSPACE?.trim() || path.resolve(__dirname, '../..');
const distRoot = path.resolve(__dirname, '../dist');
const devIcon = app.isPackaged ? undefined : path.join(app.getAppPath(), 'assets', 'icon.png');
const sidecar = new PythonServerSidecar({
  workspace: initialWorkspace,
  sandbox: process.env.NEURO_SANDBOX?.trim() || undefined,
  repoRoot: path.resolve(__dirname, '../..'),
});

function registerAppProtocol(): void {
  protocol.handle('app', (request) => {
    const parsed = new URL(request.url);
    const relativePath = decodeURIComponent(parsed.pathname).replace(/^\/+/, '') || 'index.html';
    const resolved = path.resolve(distRoot, relativePath);
    // Strict containment check prevents traversal outside dist/.
    const rel = path.relative(distRoot, resolved);
    if (rel.startsWith('..') || path.isAbsolute(rel)) {
      return new Response('Forbidden', { status: 403 });
    }
    return net.fetch(pathToFileURL(resolved).toString());
  });
}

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
    icon: devIcon,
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
    if (targetUrl.startsWith('app://neuro-code/')) {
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
    void win.loadURL('app://neuro-code/index.html');
  }

  return win;
}

async function bootstrap(): Promise<void> {
  await app.whenReady();
  if (devIcon) {
    app.dock?.setIcon(devIcon);
  }
  registerAppProtocol();
  if (process.platform === 'win32') app.setAppUserModelId('NeuroCode.Desktop');
  const history = new WorkspaceHistory(
    path.join(app.getPath('userData'), 'workspace-history.json'),
  );
  const connection = await sidecar.start();
  await history.init(connection.workspace);
  registerIpcHandlers(() => mainWindow, sidecar, history);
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
