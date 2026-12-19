/**
 * Strict allowlisted IPC handlers between renderer and Electron main process.
 */

import { diagnosticsJson } from './redaction';
import { realpath, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { type BrowserWindow, dialog, ipcMain, shell } from 'electron';
import type {
  DiagnosticsFile,
  DesktopServerConnection,
  SelectAttachmentsResult,
  SelectWorkspaceResult,
} from './bridge';
import type { EditorOptions, OpenResult, NotificationPayload } from './bridge';
import { trustedPath, launch, showNotification, type WorkspaceHistory } from './native';
import type { PythonServerSidecar } from './sidecar';

export const IPC_CHANNELS = {
  DIAGNOSTICS: 'neuro:diagnostics',
  SAVE_DIAGNOSTICS: 'neuro:save-diagnostics',
  GET_SERVER_CONNECTION: 'neuro:get-server-connection',
  SELECT_WORKSPACE_DIRECTORY: 'neuro:select-workspace-directory',
  SELECT_ATTACHMENT_FILES: 'neuro:select-attachment-files',
  EDIT: 'neuro:edit',
  REVEAL: 'neuro:reveal',
  INSTRUCTIONS: 'neuro:instructions',
  SWITCH: 'neuro:switch-workspace',
  FORGET: 'neuro:forget-workspace',
  NOTIFY: 'neuro:notify',
  CLICK: 'neuro:notification-click',
  OPEN_PATH: 'neuro:open-path',
  OPEN_EXTERNAL: 'neuro:open-external',
  WINDOW_MINIMIZE: 'neuro:window-minimize',
  WINDOW_TOGGLE_MAXIMIZE: 'neuro:window-toggle-maximize',
  WINDOW_CLOSE: 'neuro:window-close',
  WINDOW_IS_MAXIMIZED: 'neuro:window-is-maximized',
} as const;

export function isSafeExternalUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

export function registerIpcHandlers(
  getWindow: () => BrowserWindow | null,
  sidecar: PythonServerSidecar,
  history?: WorkspaceHistory,
): void {
  function sender(event: Electron.IpcMainInvokeEvent) {
    const win = getWindow();
    if (!win || event.senderFrame !== win.webContents.mainFrame) throw new Error('Invalid sender');
    return win;
  }
  async function verify(raw: unknown, rootOnly = false) {
    const conn = sidecar.getConnection();
    const target = await trustedPath(conn, raw, rootOnly);
    if (sidecar.getConnection() !== conn) throw new Error('Workspace changed');
    return target;
  }
  ipcMain.handle(IPC_CHANNELS.DIAGNOSTICS, (event) => {
    sender(event);
    return sidecar.getSidecarDiagnostics();
  });
  ipcMain.handle(IPC_CHANNELS.SAVE_DIAGNOSTICS, async (event, payload: DiagnosticsFile) => {
    const win = sender(event);
    if (
      typeof payload?.defaultFilename !== 'string' ||
      !/^neuro-code-diagnostics-\d{8}-\d{6}\.json$/.test(payload.defaultFilename) ||
      typeof payload.content !== 'string' ||
      Buffer.byteLength(payload.content) > 8 * 1024 * 1024
    )
      throw new Error('Invalid diagnostics payload');
    const data: unknown = JSON.parse(payload.content);
    if (!data || typeof data !== 'object' || Array.isArray(data))
      throw new Error('Invalid diagnostics JSON');
    const content = diagnosticsJson(data, sidecar.getConnection().token);
    const result = await dialog.showSaveDialog(win, {
      defaultPath: payload.defaultFilename,
      filters: [{ name: 'JSON', extensions: ['json'] }],
    });
    if (result.canceled || !result.filePath) return { saved: false, canceled: true };
    if (path.extname(result.filePath).toLowerCase() !== '.json')
      throw new Error('Expected JSON file');
    await writeFile(result.filePath, content, { encoding: 'utf8', mode: 0o600 });
    return { saved: true, path: result.filePath };
  });
  let switching = false;
  async function change(root: string) {
    if (switching) throw new Error('Workspace switch in progress');
    switching = true;
    try {
      const connection = await sidecar.restart(root);
      await history?.remember(connection.workspace);
      return connection;
    } finally {
      switching = false;
    }
  }
  ipcMain.handle(IPC_CHANNELS.SWITCH, async (event, raw: unknown) => {
    sender(event);
    if (!history) throw new Error('Unknown workspace');
    return change(await history.check(raw));
  });
  ipcMain.handle(IPC_CHANNELS.FORGET, (event, root: string) => {
    sender(event);
    return history?.forget(root);
  });
  ipcMain.handle(IPC_CHANNELS.EDIT, async (event, options: EditorOptions): Promise<OpenResult> => {
    sender(event);
    try {
      const target = await verify(options?.path);
      return await launch(
        { editor: options.editor, path: target.resolved, line: options.line },
        target.directory,
      );
    } catch {
      return { ok: false, code: 'invalid_path' };
    }
  });
  ipcMain.handle(IPC_CHANNELS.REVEAL, async (event, raw: unknown): Promise<OpenResult> => {
    sender(event);
    try {
      shell.showItemInFolder((await verify(raw)).resolved);
      return { ok: true };
    } catch {
      return { ok: false, code: 'invalid_path' };
    }
  });
  ipcMain.handle(IPC_CHANNELS.INSTRUCTIONS, async (event, root: unknown) => {
    sender(event);
    try {
      const { resolved } = await verify(root, true);
      const file = path.join(resolved, 'AGENTS.md');
      const info = await trustedPath({ ...sidecar.getConnection(), workspace: resolved }, file);
      return info.directory ? [] : ['AGENTS.md'];
    } catch {
      return [];
    }
  });
  ipcMain.handle(IPC_CHANNELS.NOTIFY, (event, payload: NotificationPayload) => {
    const win = sender(event);
    const current = sidecar.getConnection();
    showNotification(win, payload, (id) => {
      if (current === sidecar.getConnection()) win.webContents.send(IPC_CHANNELS.CLICK, id);
    });
  });

  ipcMain.handle(IPC_CHANNELS.GET_SERVER_CONNECTION, (): DesktopServerConnection => {
    return sidecar.getConnection();
  });

  ipcMain.handle(
    IPC_CHANNELS.SELECT_WORKSPACE_DIRECTORY,
    async (event): Promise<SelectWorkspaceResult> => {
      const win = sender(event);
      const options: Electron.OpenDialogOptions = {
        properties: ['openDirectory'],
        title: 'Select Workspace Directory',
      };
      const result = win
        ? await dialog.showOpenDialog(win, options)
        : await dialog.showOpenDialog(options);
      if (result.canceled || result.filePaths.length === 0) {
        return { cancelled: true };
      }
      const selected = result.filePaths[0];
      if (!selected) {
        return { cancelled: true };
      }
      const connection = await change(await realpath(selected));
      return {
        cancelled: false,
        workspace: selected,
        connection,
      };
    },
  );

  ipcMain.handle(
    IPC_CHANNELS.SELECT_ATTACHMENT_FILES,
    async (): Promise<SelectAttachmentsResult> => {
      const win = getWindow();
      const connection = sidecar.getConnection();
      const options: Electron.OpenDialogOptions = {
        defaultPath: connection.workspace,
        properties: ['openFile', 'multiSelections'],
        title: 'Attach Files',
      };
      const result = win
        ? await dialog.showOpenDialog(win, options)
        : await dialog.showOpenDialog(options);
      if (result.canceled || result.filePaths.length === 0) {
        return { cancelled: true, paths: [] };
      }
      const workspaceRoot = path.resolve(connection.workspace);
      const formatted = result.filePaths.map((filePath) => {
        const relative = path.relative(workspaceRoot, path.resolve(filePath));
        if (relative && !relative.startsWith('..') && !path.isAbsolute(relative)) {
          return relative.replace(/\\/g, '/');
        }
        return filePath;
      });
      return { cancelled: false, paths: formatted };
    },
  );

  ipcMain.handle(IPC_CHANNELS.OPEN_PATH, async (event, targetPath: unknown): Promise<void> => {
    sender(event);
    const { resolved } = await verify(targetPath, true);
    const error = await shell.openPath(resolved);
    if (error) throw new Error(error);
  });

  ipcMain.handle(IPC_CHANNELS.OPEN_EXTERNAL, async (_event, rawUrl: unknown): Promise<void> => {
    if (typeof rawUrl !== 'string' || !isSafeExternalUrl(rawUrl)) {
      throw new Error('Only http:// and https:// URLs may be opened externally');
    }
    await shell.openExternal(rawUrl);
  });

  ipcMain.handle(IPC_CHANNELS.WINDOW_MINIMIZE, (): void => {
    getWindow()?.minimize();
  });

  ipcMain.handle(IPC_CHANNELS.WINDOW_TOGGLE_MAXIMIZE, (): boolean => {
    const win = getWindow();
    if (!win) return false;
    if (win.isMaximized()) {
      win.unmaximize();
      return false;
    }
    win.maximize();
    return true;
  });

  ipcMain.handle(IPC_CHANNELS.WINDOW_CLOSE, (): void => {
    getWindow()?.close();
  });

  ipcMain.handle(IPC_CHANNELS.WINDOW_IS_MAXIMIZED, (): boolean => {
    return getWindow()?.isMaximized() ?? false;
  });
}
