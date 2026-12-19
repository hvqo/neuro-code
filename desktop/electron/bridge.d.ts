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

export type Editor = 'vscode' | 'cursor' | 'pycharm' | 'system';
export interface EditorOptions {
  path: string;
  line?: number;
  editor: Editor;
}
export type OpenResult =
  { ok: true } | { ok: false; code: 'editor_missing' | 'open_failed' | 'invalid_path' };
export interface NotificationPayload {
  title: string;
  body: string;
  sessionId?: string;
}

export interface SidecarDiagnostics {
  status: 'running' | 'starting' | 'stopped' | 'switching';
  electron: string;
  node: string;
  platform: string;
  osRelease: string;
  logs: { timestamp: string; message: string }[];
}
export interface DiagnosticsFile {
  defaultFilename: string;
  content: string;
}

export interface NeuroDesktopBridge {
  getSidecarDiagnostics: () => Promise<SidecarDiagnostics>;
  saveDiagnosticsFile: (
    payload: DiagnosticsFile,
  ) => Promise<{ saved: boolean; canceled?: boolean; path?: string }>;
  openInEditor: (options: EditorOptions) => Promise<OpenResult>;
  revealInFileManager: (targetPath: string) => Promise<OpenResult>;
  workspaceInstructions: (root: string) => Promise<string[]>;
  switchWorkspace: (root: string) => Promise<DesktopServerConnection>;
  forgetWorkspace: (root: string) => Promise<void>;
  notifyUser: (payload: NotificationPayload) => Promise<void>;
  onNotificationClick: (callback: (sessionId: string) => void) => () => void;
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
