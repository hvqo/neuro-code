// @vitest-environment node
import { realpath } from 'node:fs/promises';
import path from 'node:path';
import type { BrowserWindow } from 'electron';
import { expect, it, vi } from 'vitest';
import { IPC_CHANNELS, registerIpcHandlers } from '../../../electron/ipc';
import type { PythonServerSidecar } from '../../../electron/sidecar';

const { handle, openPath } = vi.hoisted(() => ({
  handle: vi.fn(),
  openPath: vi.fn(async () => ''),
}));
vi.mock('electron', () => ({ ipcMain: { handle }, shell: { openPath } }));

it('opens only the current root and verified ready checkout from the main frame', async () => {
  const workspace = await realpath(process.cwd());
  const checkout = path.join(workspace, 'renderer');
  const removed = path.join(workspace, 'electron');
  const connection = { workspace, token: 'test', baseUrl: 'http://127.0.0.1:1234' };
  const sidecar = { getConnection: () => connection } as PythonServerSidecar;
  const mainFrame = {};
  const win = { webContents: { mainFrame } } as BrowserWindow;
  registerIpcHandlers(() => win, sidecar);
  const open = handle.mock.calls.find(([channel]) => channel === IPC_CHANNELS.OPEN_PATH)![1];
  const event = { senderFrame: mainFrame };
  const fetch = vi.fn(async () =>
    Response.json({
      worktrees: [
        { path: checkout, state: 'ready' },
        { path: removed, state: 'removed' },
      ],
    }),
  );
  vi.stubGlobal('fetch', fetch);
  try {
    await expect(open({ senderFrame: {} }, workspace)).rejects.toThrow();
    await expect(open(event, '../')).rejects.toThrow();
    await open(event, workspace);
    expect(fetch).not.toHaveBeenCalled();
    await open(event, checkout);
    expect(fetch).toHaveBeenCalledWith(connection.baseUrl + '/api/v1/worktrees', {
      headers: { Authorization: 'Bearer test' },
      redirect: 'error',
    });
    await expect(open(event, removed)).rejects.toThrow();
    await expect(open(event, path.dirname(workspace))).rejects.toThrow();
    await expect(open(event, path.join(checkout, 'src'))).rejects.toThrow();
    expect(openPath.mock.calls).toEqual([[workspace], [checkout]]);
  } finally {
    vi.unstubAllGlobals();
  }
});
