// @vitest-environment node
import { PassThrough } from 'node:stream';
import { PythonServerSidecar, SidecarLog } from '../../../electron/sidecar';
import { EventEmitter } from 'node:events';
import { readFile, mkdtemp, realpath, mkdir, writeFile, symlink, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { it, expect, vi } from 'vitest';
import type { BrowserWindow } from 'electron';
import { IPC_CHANNELS, registerIpcHandlers } from '../../../electron/ipc';
import { editorCommand, WorkspaceHistory } from '../../../electron/native';

const mocks = vi.hoisted(() => ({
  save: vi.fn(),
  handle: vi.fn(),
  spawn: vi.fn(),
  open: vi.fn(async () => ''),
  reveal: vi.fn(),
  show: vi.fn(),
  once: vi.fn(),
}));
vi.mock('electron', () => ({
  dialog: { showSaveDialog: mocks.save },
  ipcMain: { handle: mocks.handle },
  shell: { openPath: mocks.open, showItemInFolder: mocks.reveal },
  Notification: class {
    static isSupported() {
      return true;
    }
    show = mocks.show;
    once = mocks.once;
  },
}));
vi.mock('node:child_process', () => ({ spawn: mocks.spawn }));
function setup(workspace: string, history?: WorkspaceHistory) {
  const win = {
    webContents: { mainFrame: {}, send: vi.fn() },
    isFocused: vi.fn(() => true),
    isVisible: vi.fn(() => true),
    isMinimized: vi.fn(() => false),
    isDestroyed: () => false,
    restore: vi.fn(),
    show: vi.fn(),
    focus: vi.fn(),
  };
  const connection = { workspace, token: 'test', baseUrl: 'http://localhost' };
  const sidecar = { getConnection: () => connection, restart: vi.fn(async () => connection) };
  mocks.handle.mockClear();
  registerIpcHandlers(
    () => win as unknown as BrowserWindow,
    sidecar as unknown as PythonServerSidecar,
    history,
  );
  const invoke = (
    key: keyof typeof IPC_CHANNELS,
    payload: unknown,
    frame = win.webContents.mainFrame,
  ) =>
    mocks.handle.mock.calls.find(([id]) => id === IPC_CHANNELS[key])![1](
      { senderFrame: frame },
      payload,
    );
  return { win, invoke, sidecar };
}

it('allows only real workspace or ready checkout files and passes one literal editor argument', async () => {
  const temp = await realpath(await mkdtemp(path.join(tmpdir(), 'neuro-native-')));
  const root = path.join(temp, 'root'),
    tree = path.join(temp, 'checkout'),
    outside = path.join(temp, 'root-other');
  const vendor = path.join(temp, 'vendor');
  const file = path.join(root, 'hello & echo $HOME;test.ts');
  const linked = path.join(tree, 'other.ts');
  const original = process.env.PATH;
  try {
    for (const dir of [root, tree, outside, vendor]) await mkdir(dir);
    await writeFile(file, 'test');
    await writeFile(linked, 'test');
    await writeFile(path.join(outside, 'secret'), 'private');
    await symlink(outside, path.join(root, 'escape'), 'junction');
    const { invoke } = setup(root);
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        Response.json({
          worktrees: [
            { path: tree, state: 'ready' },
            { path: outside, state: 'removed' },
          ],
        }),
      ),
    );
    for (const target of [
      '../x',
      path.join(root, 'escape', 'secret'),
      path.join(outside, 'secret'),
      root + path.sep + '..' + path.sep + 'root-other/secret',
    ]) {
      expect(await invoke('EDIT', { path: target, editor: 'system' })).toMatchObject({ ok: false });
      expect(await invoke('REVEAL', target)).toMatchObject({ ok: false });
    }
    await expect(invoke('EDIT', { path: file, editor: 'system' }, {})).rejects.toThrow();
    expect(mocks.open).not.toHaveBeenCalled();
    expect(mocks.reveal).not.toHaveBeenCalled();
    expect(await invoke('REVEAL', linked)).toEqual({ ok: true });
    expect(mocks.reveal).toHaveBeenCalledWith(linked);
    expect(await invoke('EDIT', { path: file, editor: 'system' })).toEqual({ ok: true });
    expect(mocks.open).toHaveBeenCalledWith(file);
    expect(await invoke('EDIT', { path: file, editor: 'code;echo' })).toMatchObject({ ok: false });
    expect(await invoke('EDIT', { path: file, editor: 'cursor', line: -1 })).toMatchObject({
      ok: false,
    });
    expect(editorCommand({ path: file, editor: 'pycharm', line: 7 }).args).toEqual([
      '--line',
      '7',
      file,
    ]);
    expect(editorCommand({ path: file, editor: 'cursor', line: 8 }).args).toEqual([
      '-g',
      file + ':8',
    ]);
    await writeFile(path.join(vendor, 'code.exe'), '');
    process.env.PATH = vendor;
    mocks.spawn.mockImplementation(() => {
      const child = Object.assign(new EventEmitter(), { unref: vi.fn() });
      queueMicrotask(() => child.emit('spawn'));
      return child;
    });
    const shortcut = path.join(root, 'outside.lnk');
    await writeFile(shortcut, '');
    expect(await invoke('EDIT', { path: shortcut, editor: 'system' })).toEqual({
      ok: false,
      code: 'open_failed',
    });
    expect(mocks.open).not.toHaveBeenCalledWith(shortcut);
    expect(await invoke('EDIT', { path: file, editor: 'vscode', line: 12 })).toEqual({ ok: true });
    expect(mocks.spawn).toHaveBeenCalledWith(
      expect.stringMatching(/code(\.exe)?$/),
      ['-g', file + ':12'],
      expect.objectContaining({ shell: false }),
    );
    mocks.spawn.mockImplementation(() => {
      const child = new EventEmitter();
      queueMicrotask(() => child.emit('error', { code: 'ENOENT' }));
      return child;
    });
    expect(await invoke('EDIT', { path: file, editor: 'cursor' })).toEqual({
      ok: false,
      code: 'editor_missing',
    });
  } finally {
    process.env.PATH = original;
    vi.unstubAllGlobals();
    await rm(temp, { recursive: true, force: true });
  }
});

it('rejects arbitrary recent paths and removed entries before restarting', async () => {
  const root = await realpath(await mkdtemp(path.join(tmpdir(), 'neuro-recent-')));
  try {
    const history = new WorkspaceHistory(path.join(root, 'recent.json'));
    await history.init(root);
    const { invoke, sidecar } = setup(root, history);
    await expect(invoke('SWITCH', process.cwd())).rejects.toThrow();
    expect(sidecar.restart).not.toHaveBeenCalled();
    await invoke('SWITCH', root);
    expect(sidecar.restart).toHaveBeenCalledWith(root);
    await invoke('FORGET', root);
    await expect(invoke('SWITCH', root)).rejects.toThrow();
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

it('only notifies in background and restores, focuses and routes the clicked session', () => {
  const { win, invoke } = setup(process.cwd());
  const payload = { title: 'Done', body: 'Task', sessionId: 'task' };
  invoke('NOTIFY', payload);
  expect(mocks.show).not.toHaveBeenCalled();
  win.isFocused.mockReturnValue(false);
  invoke('NOTIFY', payload);
  win.isFocused.mockReturnValue(true);
  win.isVisible.mockReturnValue(false);
  invoke('NOTIFY', payload);
  win.isVisible.mockReturnValue(true);
  win.isMinimized.mockReturnValue(true);
  invoke('NOTIFY', payload);
  expect(mocks.show).toHaveBeenCalledTimes(3);
  mocks.once.mock.calls[0]![1]();
  expect(win.restore).toHaveBeenCalled();
  expect(win.show).toHaveBeenCalled();
  expect(win.focus).toHaveBeenCalled();
  expect(win.webContents.send).toHaveBeenCalledWith(IPC_CHANNELS.CLICK, 'task');
});

it('bounds sidecar history and masks split credential lines before storage', async () => {
  const logs = new SidecarLog();
  for (let i = 0; i < 510; i++) logs.record('event ' + i);
  const stream = new PassThrough();
  logs.capture(stream, 'one-use-value');
  stream.write('Authorization: Bear');
  stream.end(
    'er abcdefgh\napi_key="private phrase" sk-demo-value one-use-value http://user:pass@example.test\n',
  );
  await new Promise((resolve) => stream.once('end', resolve));
  const snapshot = logs.snapshot();
  expect(snapshot).toHaveLength(500);
  expect(snapshot[0]?.message).toBe('event 12');
  expect(JSON.stringify(snapshot)).not.toMatch(
    /abcdefgh|private phrase|sk-demo-value|one-use-value|user:pass/,
  );
  expect(snapshot.at(-1)?.timestamp).toMatch(/Z$/);
});

it('saves sanitized JSON only to a confirmed system dialog destination', async () => {
  const root = await mkdtemp(path.join(tmpdir(), 'neuro-export-'));
  try {
    const { invoke } = setup(root);
    const filePath = path.join(root, 'confirmed.json');
    const payload = {
      defaultFilename: 'neuro-code-diagnostics-20261201-104530.json',
      content: JSON.stringify({ message: 'Bearer arbitrary sk-private', token: 'test' }),
    };
    await expect(invoke('SAVE_DIAGNOSTICS', payload, {})).rejects.toThrow();
    await expect(
      invoke('SAVE_DIAGNOSTICS', { ...payload, defaultFilename: '../x.json' }),
    ).rejects.toThrow();
    expect(mocks.save).not.toHaveBeenCalled();
    mocks.save
      .mockResolvedValueOnce({ canceled: true })
      .mockResolvedValueOnce({ canceled: false, filePath });
    expect(await invoke('SAVE_DIAGNOSTICS', payload)).toEqual({ saved: false, canceled: true });
    expect(await invoke('SAVE_DIAGNOSTICS', payload)).toEqual({ saved: true, path: filePath });
    const saved = await readFile(filePath, 'utf8');
    expect(JSON.parse(saved).token).toBe('[REDACTED]');
    expect(saved).not.toMatch(/arbitrary|sk-private|test/);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

it('keeps the ready process after a replacement handshake times out', async () => {
  const root = await realpath(await mkdtemp(path.join(tmpdir(), 'neuro-switch-')));
  const old = new PassThrough();
  function processStub(stdout: PassThrough) {
    const child = Object.assign(new EventEmitter(), {
      stdout,
      stdin: new PassThrough(),
      stderr: new PassThrough(),
      exitCode: null,
      signalCode: null,
      kill: vi.fn(() => {
        queueMicrotask(() => child.emit('exit', null, 'SIGTERM'));
        return true;
      }),
    });
    return child;
  }
  const original = processStub(old);
  const candidate = processStub(new PassThrough());
  mocks.spawn.mockReturnValueOnce(original).mockReturnValueOnce(candidate);
  const sidecar = new PythonServerSidecar({ workspace: root, startupTimeoutMs: 100 });
  try {
    const ready = sidecar.start();
    old.write(
      JSON.stringify({
        event: 'ready',
        host: '127.0.0.1',
        pid: 123,
        port: 3456,
        api_version: 'v1',
      }) + '\n',
    );
    const connection = await ready;
    const next = path.join(root, 'next');
    await mkdir(next);
    await expect(sidecar.restart(next)).rejects.toThrow('Timed out');
    expect(sidecar.getConnection()).toBe(connection);
    expect(original.kill).not.toHaveBeenCalled();
    expect(candidate.kill).toHaveBeenCalledOnce();
    const snapshot = sidecar.getSidecarDiagnostics();
    expect(snapshot.status).toBe('running');
    expect(JSON.stringify(snapshot)).not.toContain(connection.token);
  } finally {
    await sidecar.stop();
    await rm(root, { recursive: true, force: true });
  }
});
