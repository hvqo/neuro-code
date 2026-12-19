import { spawn } from 'node:child_process';
import { realpath, stat, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { Notification, shell, type BrowserWindow } from 'electron';
import type {
  DesktopServerConnection,
  EditorOptions,
  OpenResult,
  NotificationPayload,
} from './bridge';
import type { WorktreeListResponse } from '../renderer/src/transport/generated';

export async function trustedPath(
  connection: DesktopServerConnection,
  raw: unknown,
  rootOnly = false,
) {
  if (
    typeof raw !== 'string' ||
    !path.isAbsolute(raw) ||
    /[\x00-\x1f]/.test(raw) ||
    raw.split(/[\\/]/).includes('..') ||
    (process.platform === 'win32' && (!/^[A-Za-z]:[\\/]/.test(raw) || raw.slice(2).includes(':')))
  )
    throw new Error('Invalid path');
  const target = path.resolve(raw);
  const contains = (root: string) => {
    const relative = path.relative(root, target);
    return (
      relative === '' ||
      (!rootOnly &&
        !path.isAbsolute(relative) &&
        relative !== '..' &&
        !relative.startsWith('..' + path.sep))
    );
  };
  if (!contains(connection.workspace)) {
    const response = await fetch(connection.baseUrl + '/api/v1/worktrees', {
      headers: { Authorization: 'Bearer ' + connection.token },
      redirect: 'error',
    });
    if (!response.ok) throw new Error('Could not verify worktree');
    const { worktrees } = (await response.json()) as WorktreeListResponse;
    if (!worktrees.some((tree) => tree.state === 'ready' && contains(tree.path)))
      throw new Error('Outside workspace');
  }
  const resolved = await realpath(target);
  const info = await stat(resolved);
  if (
    path.relative(resolved, target) !== '' ||
    (!info.isDirectory() && (rootOnly || !info.isFile() || info.nlink > 1))
  )
    throw new Error('Invalid target');
  return { resolved, directory: info.isDirectory() };
}

export function editorCommand({ editor, path: target, line }: EditorOptions, directory = false) {
  if (line !== undefined && (!Number.isSafeInteger(line) || line < 1))
    throw new Error('Invalid line');
  if (editor === 'pycharm')
    return {
      command: 'pycharm',
      args: line && !directory ? ['--line', String(line), target] : [target],
    };
  if (editor === 'vscode' || editor === 'cursor')
    return {
      command: editor === 'vscode' ? 'code' : 'cursor',
      args: directory ? [target] : ['-g', target + (line ? ':' + line : '')],
    };
  throw new Error('Unknown editor');
}

async function executable(command: string) {
  if (process.platform !== 'win32') return command;
  // VS Code and Cursor often install only a .cmd shim in bin. Launch their
  // sibling executable directly, never pass untrusted filenames to cmd.exe.
  for (const bin of (process.env.PATH ?? '').split(path.delimiter)) {
    if (!path.isAbsolute(bin)) continue;
    const names = command === 'pycharm' ? ['pycharm64.exe', 'pycharm.exe'] : [command + '.exe'];
    if (path.basename(bin).toLowerCase() === 'bin' && command !== 'pycharm')
      names.push(command === 'code' ? '../Code.exe' : '../Cursor.exe');
    for (const name of names) {
      const file = path.resolve(bin, name);
      if (
        await stat(file).then(
          (s) => s.isFile(),
          () => false,
        )
      )
        return file;
    }
  }
  return null;
}

export async function launch(options: EditorOptions, directory: boolean): Promise<OpenResult> {
  if (options.editor === 'system') {
    // OS handlers can execute programs or follow shortcuts outside the workspace.
    if (
      /\.(exe|msi|scr|com|bat|cmd|ps1|lnk|url|hta|vbs|vbe|wsh|wsf|jse?|reg|msc|gadget|application|appref-ms|desktop|app|command|webloc|scf|pif|cpl|jar)[. ]*$/i.test(
        options.path,
      )
    )
      return { ok: false, code: 'open_failed' };
    const error = await shell.openPath(options.path);
    return error ? { ok: false, code: 'open_failed' } : { ok: true };
  }
  const { command, args } = editorCommand(options, directory);
  const file = await executable(command);
  if (!file) return { ok: false, code: 'editor_missing' };
  return new Promise((resolve) => {
    const child = spawn(file, args, {
      stdio: 'ignore',
      shell: false,
      windowsHide: true,
      detached: true,
    });
    child.once('error', (err: NodeJS.ErrnoException) =>
      resolve({ ok: false, code: err.code === 'ENOENT' ? 'editor_missing' : 'open_failed' }),
    );
    child.once('spawn', () => {
      child.unref();
      resolve({ ok: true });
    });
  });
}

export function showNotification(
  win: BrowserWindow,
  payload: NotificationPayload,
  clicked: (id: string) => void,
) {
  if (win.isFocused() && !win.isMinimized() && win.isVisible()) return;
  if (
    !Notification.isSupported() ||
    !payload ||
    typeof payload.title !== 'string' ||
    typeof payload.body !== 'string'
  )
    return;
  const notification = new Notification({
    title: payload.title.slice(0, 100),
    body: payload.body.slice(0, 200),
  });
  notification.once('click', () => {
    if (win.isDestroyed()) return;
    if (win.isMinimized()) win.restore();
    win.show();
    win.focus();
    if (typeof payload.sessionId === 'string') clicked(payload.sessionId);
  });
  notification.show();
}

// The renderer stores display preferences only. A previous native selection
// (or the startup workspace) is required to authorize a direct restart.
export class WorkspaceHistory {
  private roots: string[] = [];
  constructor(private file: string) {}
  async init(workspace: string) {
    try {
      const rows: unknown = JSON.parse(await readFile(this.file, 'utf8'));
      if (Array.isArray(rows))
        this.roots = rows
          .filter((row): row is string => typeof row === 'string' && path.isAbsolute(row))
          .slice(0, 10);
    } catch {
      /* First launch or malformed preferences. */
    }
    await this.remember(workspace);
  }
  async remember(workspace: string) {
    this.roots = [
      workspace,
      ...this.roots.filter((root) => path.relative(root, workspace) !== ''),
    ].slice(0, 10);
    await this.save();
  }
  async forget(workspace: string) {
    this.roots = this.roots.filter((root) => root !== workspace);
    await this.save();
  }
  private async save() {
    await writeFile(this.file, JSON.stringify(this.roots), { mode: 0o600 }).catch(() => undefined);
  }
  async check(workspace: unknown) {
    if (typeof workspace !== 'string' || !this.roots.includes(workspace))
      throw new Error('Unknown workspace');
    if (
      path.relative(await realpath(workspace), workspace) !== '' ||
      !(await stat(workspace)).isDirectory()
    )
      throw new Error('Invalid workspace');
    return workspace;
  }
}
