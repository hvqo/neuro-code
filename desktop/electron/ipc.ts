/**
 * Strict allowlisted IPC handlers between renderer and Electron main process.
 */

import { realpath, stat } from 'node:fs/promises';
import path from 'node:path';
import { type BrowserWindow, dialog, ipcMain, shell } from 'electron';
import type {
  DesktopServerConnection,
  SelectAttachmentsResult,
  SelectWorkspaceResult,
} from './bridge';
import type { WorktreeListResponse } from '../renderer/src/transport/generated';
import type { PythonServerSidecar } from './sidecar';

export const IPC_CHANNELS = {
  GET_SERVER_CONNECTION: 'neuro:get-server-connection',
  SELECT_WORKSPACE_DIRECTORY: 'neuro:select-workspace-directory',
  SELECT_ATTACHMENT_FILES: 'neuro:select-attachment-files',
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
): void {
  ipcMain.handle(IPC_CHANNELS.GET_SERVER_CONNECTION, (): DesktopServerConnection => {
    return sidecar.getConnection();
  });

  ipcMain.handle(
    IPC_CHANNELS.SELECT_WORKSPACE_DIRECTORY,
    async (): Promise<SelectWorkspaceResult> => {
      const win = getWindow();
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
      const connection = await sidecar.restart(selected);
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
    const connection = sidecar.getConnection();
    const win = getWindow();
    if (
      !win ||
      event.senderFrame !== win.webContents.mainFrame ||
      typeof targetPath !== 'string' ||
      !path.isAbsolute(targetPath)
    ) {
      throw new Error('Invalid workspace request');
    }
    // Match an exact server-owned root before resolving anything supplied by the renderer.
    if (targetPath !== connection.workspace) {
      const response = await fetch(connection.baseUrl + '/api/v1/worktrees', {
        headers: { Authorization: 'Bearer ' + connection.token },
        redirect: 'error',
      });
      if (!response.ok) throw new Error('Could not verify worktree');
      const { worktrees } = (await response.json()) as WorktreeListResponse;
      if (!worktrees.some((tree) => tree.state === 'ready' && tree.path === targetPath)) {
        throw new Error('Directory is outside the current workspace');
      }
    }
    const resolved = await realpath(targetPath);
    if (
      path.relative(resolved, targetPath) !== '' ||
      !(await stat(resolved)).isDirectory() ||
      sidecar.getConnection() !== connection
    ) {
      throw new Error('Workspace changed');
    }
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
