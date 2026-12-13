export interface DesktopServerConnection {
  baseUrl: string;
  wsBaseUrl: string;
  token: string;
  workspace: string;
  platform: NodeJS.Platform;
}

export interface SelectWorkspaceResult {
  cancelled: boolean;
  workspace?: string;
  connection?: DesktopServerConnection;
}

export interface SelectAttachmentsResult {
  cancelled: boolean;
  paths: string[];
}

export interface DesktopWindowControls {
  minimize: () => Promise<void>;
  toggleMaximize: () => Promise<boolean>;
  close: () => Promise<void>;
  isMaximized: () => Promise<boolean>;
}

export interface NeuroDesktopBridge {
  getPathForFile: (file: File) => string;
  platform: NodeJS.Platform;
  getServerConnection: () => Promise<DesktopServerConnection>;
  selectWorkspaceDirectory: () => Promise<SelectWorkspaceResult>;
  selectAttachmentFiles: () => Promise<SelectAttachmentsResult>;
  openPath: (targetPath: string) => Promise<void>;
  openExternal: (url: string) => Promise<void>;
  windowControls: DesktopWindowControls;
}

declare global {
  interface Window {
    neuroDesktop?: NeuroDesktopBridge;
  }
}
