/**
 * Sandboxed preload script exposing only the minimal allowlisted desktop API.
 */

import { contextBridge, ipcRenderer, webUtils } from 'electron';
import type {
  DesktopServerConnection,
  NeuroDesktopBridge,
  SelectAttachmentsResult,
  SelectWorkspaceResult,
} from './bridge';

const IPC = {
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

const bridge: NeuroDesktopBridge = {
  platform: process.platform,
  getPathForFile: (file: File) => {
    try {
      return webUtils.getPathForFile(file);
    } catch {
      return '';
    }
  },
  getServerConnection: (): Promise<DesktopServerConnection> =>
    ipcRenderer.invoke(IPC.GET_SERVER_CONNECTION),
  selectWorkspaceDirectory: (): Promise<SelectWorkspaceResult> =>
    ipcRenderer.invoke(IPC.SELECT_WORKSPACE_DIRECTORY),
  selectAttachmentFiles: (): Promise<SelectAttachmentsResult> =>
    ipcRenderer.invoke(IPC.SELECT_ATTACHMENT_FILES),
  openPath: (targetPath: string): Promise<void> => ipcRenderer.invoke(IPC.OPEN_PATH, targetPath),
  openExternal: (url: string): Promise<void> => ipcRenderer.invoke(IPC.OPEN_EXTERNAL, url),
  windowControls: {
    minimize: (): Promise<void> => ipcRenderer.invoke(IPC.WINDOW_MINIMIZE),
    toggleMaximize: (): Promise<boolean> => ipcRenderer.invoke(IPC.WINDOW_TOGGLE_MAXIMIZE),
    close: (): Promise<void> => ipcRenderer.invoke(IPC.WINDOW_CLOSE),
    isMaximized: (): Promise<boolean> => ipcRenderer.invoke(IPC.WINDOW_IS_MAXIMIZED),
  },
};

contextBridge.exposeInMainWorld('neuroDesktop', bridge);
