import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, expect, it, vi } from 'vitest';
import { ServerProvider } from '../app/ServerContext';
import { TooltipProvider } from '../design-system/primitives';
import { useStreamStore } from '../stores/streamStore';
import { useLayoutStore } from '../stores/layoutStore';
import { DesktopApiError, type DesktopHttpClient } from '../transport/http';
import { ConversationPane } from './conversation/ConversationPane';
import { Sidebar } from './sidebar/Sidebar';
import { DiffTab } from './workbench/DiffTab';
import { TerminalTab } from './workbench/TerminalTab';

const { close, send } = vi.hoisted(() => ({ close: vi.fn(), send: vi.fn(() => true) }));
vi.mock('../transport/ws', () => ({
  TerminalSocketClient: class {
    connect() {}
    close = close;
  },
  SessionSocketClient: class {
    connect() {}
    close() {}
    getStatus() {
      return 'connected';
    }
    sendPrompt = send;
  },
}));
vi.mock('@xterm/xterm', () => ({
  Terminal: class {
    options = {};
    loadAddon() {}
    open() {}
    focus() {}
    dispose() {}
    onData() {
      return { dispose() {} };
    }
  },
}));
vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class {
    fit() {}
  },
}));

const session = {
  id: 'a',
  title: 'Feature A',
  cwd: '/managed/a',
  worktree_path: '/managed/a',
  execution_mode: 'worktree',
  worktree_branch: 'neuro/feature-a',
  worktree_id: 'wt-a',
  worktree_state: 'ready',
  updated_at: '2026-12-01T00:00:00Z',
};
const local = { id: 'b', cwd: '/repo', execution_mode: 'local' };

function setup(children: ReactNode, git = true) {
  const api = {
    getSettings: vi.fn(async () => ({ theme: 'light', language: 'en' })),
    getWorkspace: vi.fn(async () => ({ workspace: '/repo' })),
    listWorktrees: vi.fn(async () => ({ git_available: git, worktrees: [] })),
    listProjects: vi.fn(async () => ({ projects: [] })),
    listSessions: vi.fn(async () => ({ sessions: [session] })),
    listProviders: vi.fn(async () => ({
      profiles: [{ name: 'test', model: 'test', available: true, credential_configured: true }],
    })),
    getSessionDetail: vi.fn(async (id: string) => ({
      session: id === 'a' ? session : local,
      messages: [],
    })),
    createSession: vi.fn(async () => ({ session })),
    getSessionDiff: vi.fn(async () => ({ files: [], unified_diff: '+worktree edit' })),
    getSessionUndo: vi.fn(async () => ({ available: true })),
    executeSessionUndo: vi.fn(async () => ({ rolled_back: true })),
    deleteWorktree: vi.fn(async () => {}),
    createTerminal: vi.fn(async () => ({ terminal_id: 'pty' })),
  };
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={cache}>
      <ServerProvider
        initialConnection={{
          baseUrl: 'http://localhost',
          wsBaseUrl: 'ws://localhost',
          token: 'test',
          workspace: '/repo',
          platform: 'linux',
        }}
        httpClientOverride={api as unknown as DesktopHttpClient}
      >
        <TooltipProvider>{children}</TooltipProvider>
      </ServerProvider>
    </QueryClientProvider>,
  );
  return api;
}

beforeEach(() => {
  vi.clearAllMocks();
  useStreamStore.setState({ sessions: {} });
  useLayoutStore.setState({ activeSessionId: null, language: 'en', sidebarOpen: true });
});

it('switches the draft to a named worktree and locks the session environment', async () => {
  const user = userEvent.setup();
  const api = setup(<ConversationPane />);
  const worktree = screen.getByRole('button', { name: 'Worktree' });
  await waitFor(() => expect(worktree).toBeEnabled());
  await user.click(worktree);
  expect(screen.getByPlaceholderText('Automatic branch')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Local' }));
  expect(screen.queryByLabelText('Branch name')).toBeNull();
  await user.click(worktree);
  await user.type(screen.getByLabelText('Branch name'), 'neuro/feature-a');
  await user.type(screen.getByLabelText('Prompt input'), 'write the feature{Enter}');
  await waitFor(() =>
    expect(api.createSession).toHaveBeenCalledWith(
      expect.objectContaining({
        execution_mode: 'worktree',
        branch_name: 'neuro/feature-a',
      }),
    ),
  );
  expect(await screen.findByText('neuro/feature-a')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Local' })).toBeNull();
  expect(send).toHaveBeenCalled();
});

it('disables worktrees outside Git', async () => {
  setup(<ConversationPane />, false);
  expect(await screen.findByTitle(/Open a Git repository/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Worktree' })).toBeDisabled();
});

it('identifies a parallel session in the sidebar and starts a separate worktree', async () => {
  const user = userEvent.setup();
  const api = setup(<Sidebar />);
  expect(await screen.findByText('neuro/feature-a')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'New worktree task' }));
  expect(api.createSession).toHaveBeenCalledWith(
    expect.objectContaining({ execution_mode: 'worktree' }),
  );
});

it('binds diff and undo to the session and only forces after a dirty conflict and confirmation', async () => {
  useLayoutStore.setState({ activeSessionId: 'a' });
  const user = userEvent.setup();
  const api = setup(<DiffTab />);
  api.deleteWorktree.mockRejectedValueOnce(new DesktopApiError(409, 'worktree_dirty', 'dirty'));
  expect(await screen.findByText(/neuro\/feature-a/)).toBeVisible();
  expect(api.getSessionDiff).toHaveBeenCalledWith('a');
  await user.click(screen.getByRole('button', { name: 'Undo' }));
  expect(api.executeSessionUndo).toHaveBeenCalledWith('a');
  await user.click(screen.getByRole('button', { name: 'Remove worktree' }));
  expect(api.deleteWorktree).not.toHaveBeenCalled();
  const dialog = within(screen.getByRole('dialog'));
  await user.click(dialog.getByRole('button', { name: 'Remove worktree' }));
  expect(api.deleteWorktree).toHaveBeenCalledTimes(1);
  expect(api.deleteWorktree).toHaveBeenCalledWith('wt-a', false);
  expect(await dialog.findByText(/uncommitted changes/)).toBeVisible();
  await user.click(dialog.getByRole('button', { name: 'Discard changes and remove' }));
  expect(api.deleteWorktree).toHaveBeenLastCalledWith('wt-a', true);
});

it('never offers force removal for a running turn', async () => {
  useLayoutStore.setState({ activeSessionId: 'a' });
  const user = userEvent.setup();
  const api = setup(<DiffTab />);
  api.deleteWorktree.mockRejectedValueOnce(new DesktopApiError(409, 'turn_in_progress', 'busy'));
  await user.click(await screen.findByRole('button', { name: 'Remove worktree' }));
  const dialog = within(screen.getByRole('dialog'));
  await user.click(dialog.getByRole('button', { name: 'Remove worktree' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(api.deleteWorktree).toHaveBeenCalledExactlyOnceWith('wt-a', false);
  expect(screen.queryByText('Discard changes and remove')).toBeNull();
});

it('closes the old PTY and starts a new session-scoped terminal when switching', async () => {
  useLayoutStore.setState({ activeSessionId: 'a' });
  const api = setup(<TerminalTab />);
  expect(await screen.findByText('Worktree (neuro/feature-a) · /managed/a')).toBeVisible();
  await waitFor(() =>
    expect(api.createTerminal).toHaveBeenCalledWith(expect.objectContaining({ session_id: 'a' })),
  );
  act(() => useLayoutStore.getState().selectSession('b'));
  expect(await screen.findByText('Local · /repo')).toBeVisible();
  expect(close).toHaveBeenCalledOnce();
  await waitFor(() =>
    expect(api.createTerminal).toHaveBeenLastCalledWith(
      expect.objectContaining({ session_id: 'b' }),
    ),
  );
});
