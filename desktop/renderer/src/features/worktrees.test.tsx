import { useServer } from '../app/ServerContext';
import { useSwitchWorkspace } from '../app/native';
import {
  GeneralSection,
  AppearanceSection,
  useSettingsMutation,
} from './settings/GeneralAndAppearanceSections';
import { DataSessionsSection } from './settings/CapabilitiesAndDataSections';
import { SearchDialog } from './sidebar/SearchDialog';
import { TitleBar } from '../app/TitleBar';
import { notifyTurn } from '../app/ServerContext';

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, expect, it, vi } from 'vitest';
import { ToastViewport } from '../design-system/ToastViewport';
import { useToastStore } from '../stores/toastStore';
import { queryKeys } from '../stores/queryClient';
import { ServerProvider } from '../app/ServerContext';
import { TooltipProvider } from '../design-system/primitives';
import { useStreamStore } from '../stores/streamStore';
import { useLayoutStore } from '../stores/layoutStore';
import { DesktopApiError, type DesktopHttpClient } from '../transport/http';
import { ConversationPane } from './conversation/ConversationPane';
import { Sidebar } from './sidebar/Sidebar';
import { DiffTab } from './workbench/DiffTab';
import { WorkbenchDrawer } from './workbench/WorkbenchDrawer';
import { RunsTab } from './workbench/RunsTab';
import { TerminalTab } from './workbench/TerminalTab';

const { connect, dispose, focus, close, send, sessionClose } = vi.hoisted(() => ({
  sessionClose: vi.fn(),
  connect: vi.fn(),
  dispose: vi.fn(),
  focus: vi.fn(),
  close: vi.fn(),
  send: vi.fn(() => true),
}));
vi.mock('../transport/ws', () => ({
  TerminalSocketClient: class {
    connect = connect;
    close = close;
  },
  SessionSocketClient: class {
    connect() {}
    close = sessionClose;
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
    focus = focus;
    dispose = dispose;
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

function setup(children: ReactNode, git = true, history = false) {
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const terminals: {
    terminal_id: string;
    title: string;
    session_id: string | null;
    worktree_id: string | null;
    worktree_branch: string | null;
    cwd: string;
    status: string;
  }[] = [];
  let count = 0;
  const api = {
    cache,
    switchActiveProvider: vi.fn(async () => ({ selected_profile: 'test', model: 'test' })),
    applyWorktree: vi.fn(async () => ({ applied: true, files: ['hello.txt'] })),
    uploadAttachment: vi.fn(async () => ({ path: '/state/test.png' })),
    getSessionAttachment: vi.fn(async () => new Blob(['png'], { type: 'image/png' })),
    getSettings: vi.fn(async () => ({
      theme: 'porcelain',
      language: 'en',
      font_scale: 'standard',
    })),
    updateSettings: vi.fn(async (patch: Record<string, string>) => ({
      theme: 'porcelain',
      language: 'en',
      ...patch,
    })),
    getDiagnostics: vi.fn(async () => ({
      workspace: '/repo',
      text: 'Bearer secret-value sk-demo-value',
      api_key: 'dummycredential',
    })),
    getWorkspace: vi.fn(async () => ({ workspace: '/repo' })),
    listWorktrees: vi.fn(async () => ({ git_available: git, worktrees: [] })),
    listProjects: vi.fn(async () => ({ projects: [] })),
    listSessions: vi.fn(async () => ({ sessions: [session] })),
    listProviders: vi.fn(async () => ({
      profiles: [{ name: 'test', model: 'test', available: true, credential_configured: true }],
    })),
    getSessionDetail: vi.fn(async (id: string) => ({
      session: id === 'a' ? session : local,
      messages: history
        ? [
            { role: 'user', content: 'First prompt' },
            { role: 'assistant', content: 'First answer' },
            { role: 'user', content: 'Second prompt' },
          ]
        : [],
    })),
    createSession: vi.fn(async () => ({ session })),
    getSessionDiff: vi.fn(async () => ({
      files: [{ path: 'file.txt', status: 'modified', additions: 12, deletions: 3 }],
      unified_diff: history
        ? 'diff --git a/file.txt b/file.txt\n--- a/file.txt\n+++ b/file.txt\n@@ -1 +1 @@\n-before\n+after'
        : '+worktree edit',
    })),
    getCheckpoints: vi.fn(async () => ({
      checkpoints: history
        ? [1, 0].map((i) => ({
            checkpoint_id: 'cp-' + i,
            turn_id: 'turn-' + i,
            affected_turns: 2 - i,
            available: true,
            is_latest: i === 1,
            user_ordinal: i,
            changed_files: [i ? 'file.txt' : 'start.txt'],
            created_at: '2026-12-01T00:00:00Z',
            prompt_preview: i ? 'Second prompt' : 'First prompt',
          }))
        : [],
    })),
    restoreCheckpoint: vi.fn(
      async (_session: string, _checkpoint: string, { mode }: { mode: string }) => ({
        mode,
        restored_prompt: mode === 'code_only' ? null : 'First prompt',
        undo_state: { available: false },
      }),
    ),
    getSessionUndo: vi.fn(async () => ({ available: true })),
    executeSessionUndo: vi.fn(async () => ({ rolled_back: true })),
    deleteWorktree: vi.fn(async () => {}),
    getTerminals: vi.fn(async () => ({ terminals: [...terminals] })),
    createTerminal: vi.fn(
      async ({ session_id, title }: { session_id: string | null; title: string }) => {
        const tree = session_id === 'a';
        const terminal_id = 'pty' + ++count;
        terminals.push({
          terminal_id,
          title,
          session_id,
          worktree_id: tree ? 'wt-a' : null,
          worktree_branch: tree ? session.worktree_branch : null,
          cwd: tree ? session.cwd : local.cwd,
          status: 'running',
        });
        return { terminal_id };
      },
    ),
    deleteTerminal: vi.fn(async (id: string) => {
      terminals.splice(
        terminals.findIndex((t) => t.terminal_id === id),
        1,
      );
    }),
    getSubagents: vi.fn(async () => ({
      subagents: history
        ? [
            {
              subagent_id: 'child-task',
              child_session_id: 'child',
              alias: 'test',
              role: 'read_only',
              status: 'running',
              updated_at: '2026-12-01T00:00:00Z',
              task_summary: 'inspect files',
              result_preview: 'Looked at two files',
              available_actions: ['cancel'],
            },
          ]
        : [],
    })),
    subagentAction: vi.fn(async () => ({ child_session_id: 'child' })),
    getBackgroundTasks: vi.fn(async () => ({
      tasks: history
        ? [
            {
              task_id: 'watch',
              command: 'npm run dev',
              output_tail: 'watching',
              truncated: true,
              status: 'running',
              started_at: '2026-12-01T00:00:00Z',
            },
            {
              task_id: 'build',
              command: 'npm run build',
              status: 'completed',
              started_at: '2026-12-01T00:00:00Z',
              finished_at: '2026-12-01T00:00:20Z',
              exit_code: 0,
            },
          ]
        : [],
    })),
    cancelBackgroundTask: vi.fn(async () => ({})),
  };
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
  localStorage.clear();
  vi.clearAllMocks();
  useToastStore.getState().clear();
  useStreamStore.setState({ sessions: {} });
  useLayoutStore.setState({ activeSessionId: null, language: 'en', sidebarOpen: true });
});

it('switches the draft to a named worktree and locks the session environment', async () => {
  const user = userEvent.setup();
  const api = setup(<ConversationPane />);
  const worktree = screen.getByRole('button', { name: 'Worktree' });
  await waitFor(() => expect(worktree).toBeEnabled());
  await user.click(worktree);
  expect(screen.getByPlaceholderText('Leave blank for an automatic branch')).toBeVisible();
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
  expect(api.getSessionDiff).toHaveBeenCalledWith('a', 'baseline');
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

it('keeps shells alive across sessions, tabs and the drawer, then closes just the selected PTY', async () => {
  const user = userEvent.setup();
  useLayoutStore.setState({ activeSessionId: 'a', workbenchOpen: true, workbenchTab: 'terminal' });
  const api = setup(<WorkbenchDrawer />);
  expect(await screen.findByText('Worktree (neuro/feature-a) · /managed/a')).toBeVisible();
  await waitFor(() => expect(connect).toHaveBeenCalledOnce());
  expect(api.createTerminal).toHaveBeenCalledWith(expect.objectContaining({ session_id: 'a' }));
  act(() => useLayoutStore.getState().selectSession('b'));
  const add = screen.getByRole('button', { name: 'New shell' });
  await waitFor(() => expect(add).toBeEnabled());
  await user.click(add);
  expect(await screen.findByText('Local · /repo')).toBeVisible();
  expect(api.createTerminal).toHaveBeenLastCalledWith(expect.objectContaining({ session_id: 'b' }));
  await waitFor(() => expect(connect).toHaveBeenCalledTimes(2));
  await user.click(screen.getByText('Terminal 1'));
  expect(screen.getByText('Worktree (neuro/feature-a) · /managed/a')).toBeVisible();
  await user.click(screen.getByRole('tab', { name: 'Diff' }));
  await user.click(screen.getByRole('tab', { name: 'Terminal' }));
  act(() => useLayoutStore.getState().setWorkbenchOpen(false));
  act(() => useLayoutStore.getState().setWorkbenchOpen(true));
  expect(close).not.toHaveBeenCalled();
  expect(dispose).not.toHaveBeenCalled();
  expect(connect).toHaveBeenCalledTimes(2);
  focus.mockClear();
  await user.click(screen.getByRole('button', { name: 'Close Terminal 1' }));
  expect(api.deleteTerminal).toHaveBeenCalledExactlyOnceWith('pty1');
  await waitFor(() => expect(close).toHaveBeenCalledOnce());
  expect(dispose).toHaveBeenCalledOnce();
  expect(screen.getByText('Local · /repo')).toBeVisible();
  await waitFor(() => expect(focus).toHaveBeenCalled());
  act(() => useLayoutStore.getState().selectSession('a'));
  await user.click(screen.getByRole('button', { name: 'Restart' }));
  await waitFor(() => expect(api.deleteTerminal).toHaveBeenLastCalledWith('pty2'));
  expect(api.createTerminal).toHaveBeenLastCalledWith(expect.objectContaining({ session_id: 'b' }));
});

it('reports a server PTY limit without disposing the existing shell', async () => {
  const user = userEvent.setup();
  const api = setup(
    <>
      <TerminalTab />
      <ToastViewport />
    </>,
  );
  await screen.findByText('Terminal 1');
  api.createTerminal.mockRejectedValueOnce(new DesktopApiError(409, 'terminal_limit', 'limit'));
  await user.click(screen.getByRole('button', { name: 'New shell' }));
  expect(await screen.findByText(/Eight terminals/)).toBeVisible();
  expect(close).not.toHaveBeenCalled();
  expect(api.deleteTerminal).not.toHaveBeenCalled();
});

it('shows linked children and owned commands with bounded output and controls', async () => {
  const user = userEvent.setup();
  useLayoutStore.setState({ activeSessionId: 'a' });
  const api = setup(<RunsTab />, true, true);
  await user.click(await screen.findByText('Result preview'));
  expect(screen.getByText('Looked at two files')).toBeVisible();
  await user.click(screen.getAllByText(/Output tail/)[0]!);
  expect(screen.getByText('watching')).toBeVisible();
  expect(screen.getByText(/Exit code 0/)).toBeVisible();
  await user.click(screen.getAllByRole('button', { name: 'Stop' })[0]!);
  expect(api.subagentAction).toHaveBeenCalledWith('a', 'child-task', { action: 'cancel' });
  await user.click(screen.getAllByRole('button', { name: 'Stop' })[1]!);
  expect(api.cancelBackgroundTask).toHaveBeenCalledWith('a', 'watch');
  await user.click(screen.getAllByRole('button', { name: 'View child session' })[0]!);
  expect(useLayoutStore.getState().activeSessionId).toBe('child');
});

it('has empty runs states when the active session has no work', async () => {
  useLayoutStore.setState({ activeSessionId: 'b' });
  setup(<RunsTab />);
  expect(await screen.findByText('No subagents for this session.')).toBeVisible();
  expect(await screen.findByText('No background tasks for this session.')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
});

it('places notifications below the title bar at the horizontal center', () => {
  useToastStore.getState().push({ kind: 'info', title: 'Updated' }, 0);
  render(<ToastViewport />);
  const viewport = screen.getByLabelText('Notifications');
  expect(viewport).toHaveClass('fixed', 'top-14', 'left-1/2', '-translate-x-1/2');
  expect(viewport.className).not.toMatch(/right-|bottom-/);
});

it('refreshes both branch labels from Git and explains a missing checkout', async () => {
  useLayoutStore.setState({ activeSessionId: 'a' });
  const api = setup(
    <>
      <Sidebar />
      <ConversationPane />
    </>,
  );
  await waitFor(() => expect(screen.getAllByText('neuro/feature-a')).toHaveLength(2));
  const tree = { worktree_id: 'wt-a', branch: 'feat/desktop-next', state: 'ready' };
  act(() => {
    api.cache.setQueryData(queryKeys.worktrees, { git_available: true, worktrees: [tree] });
  });
  await waitFor(() => expect(screen.getAllByText('feat/desktop-next')).toHaveLength(2));
  act(() => {
    api.cache.setQueryData(queryKeys.worktrees, {
      git_available: true,
      worktrees: [{ ...tree, state: 'orphaned', unavailable_reason: 'directory_missing' }],
    });
  });
  await waitFor(() =>
    expect(screen.getAllByText('Worktree directory removed externally')).toHaveLength(2),
  );
});

it('turns ref conflicts into a naming suggestion and keeps the draft', async () => {
  const user = userEvent.setup();
  const api = setup(
    <>
      <ConversationPane />
      <ToastViewport />
    </>,
  );
  api.createSession.mockRejectedValueOnce(
    new DesktopApiError(409, 'worktree_branch_conflict', 'fatal: cannot lock ref', {
      conflicting_branch: 'test/old',
    }),
  );
  const button = screen.getByRole('button', { name: 'Worktree' });
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
  await user.type(screen.getByLabelText('Branch name'), 'test');
  await user.type(screen.getByLabelText('Prompt input'), 'my task{Enter}');
  expect(await screen.findByText(/leave it blank.*test\/old/)).toBeVisible();
  expect(screen.getByLabelText('Prompt input')).toHaveValue('my task');
  expect(screen.queryByText(/fatal:/)).toBeNull();
});

it('opens the active checkout and confirms before applying the cumulative patch', async () => {
  useLayoutStore.setState({ activeSessionId: 'a' });
  const user = userEvent.setup();
  const openPath = vi.fn(async () => {});
  vi.stubGlobal('neuroDesktop', { openPath });
  try {
    const api = setup(<DiffTab />);
    await user.click(await screen.findByRole('button', { name: 'Open folder' }));
    expect(openPath).toHaveBeenCalledWith('/managed/a');
    expect(await screen.findByText('+12 -3')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Uncommitted' }));
    expect(api.getSessionDiff).toHaveBeenLastCalledWith('a');
    await user.click(screen.getByRole('button', { name: 'Apply to local' }));
    expect(api.applyWorktree).not.toHaveBeenCalled();
    const dialog = within(screen.getByRole('dialog'));
    await user.click(dialog.getByRole('button', { name: 'Apply to local' }));
    expect(api.applyWorktree).toHaveBeenCalledExactlyOnceWith('wt-a');
    expect(await dialog.findByText('Changes applied to the local workspace')).toBeVisible();
    expect(dialog.getByText('hello.txt')).toBeVisible();
  } finally {
    vi.unstubAllGlobals();
  }
});

it('shows the conflict paths without a force option', async () => {
  useLayoutStore.setState({ activeSessionId: 'a' });
  const user = userEvent.setup();
  const api = setup(<DiffTab />);
  api.applyWorktree.mockRejectedValueOnce(
    new DesktopApiError(409, 'worktree_apply_conflict', 'conflict', {
      conflicting_files: ['hello.txt', 'src/a.ts'],
    }),
  );
  await user.click(await screen.findByRole('button', { name: 'Apply to local' }));
  const dialog = within(screen.getByRole('dialog'));
  await user.click(dialog.getByRole('button', { name: 'Apply to local' }));
  expect(await dialog.findByText(/Conflicts blocked/)).toBeVisible();
  expect(dialog.getByText('hello.txt')).toBeVisible();
  expect(dialog.getByText('src/a.ts')).toBeVisible();
  expect(dialog.queryByRole('button', { name: 'Apply to local' })).toBeNull();
});

it('jumps to a collapsed file and toggles unified and split review', async () => {
  useLayoutStore.setState({ activeSessionId: 'a' });
  const user = userEvent.setup();
  setup(<DiffTab />, true, true);
  expect(await screen.findByText('before')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Collapse all' }));
  expect(screen.queryByText('after')).toBeNull();
  const nav = within(screen.getByRole('navigation', { name: 'Changed files' }));
  await user.click(nav.getByText('file.txt'));
  expect(screen.getByText('after')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Side-by-Side' }));
  expect(screen.getByRole('button', { name: 'Side-by-Side' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  expect(screen.getByText('before').closest('.contents')).toContainElement(
    screen.getByText('after'),
  );
  await user.click(screen.getByRole('button', { name: 'Unified' }));
  expect(screen.getByText('before').closest('.contents')).toBeNull();
  await user.click(screen.getByRole('button', { expanded: true, name: /file.txt/ }));
  await user.click(screen.getByRole('button', { name: 'Expand all' }));
  expect(screen.getByText('before')).toBeVisible();
});

it.each(['code_only', 'code_and_conversation'])(
  'confirms %s and only refills the composer on truncation',
  async (mode) => {
    useLayoutStore.setState({ activeSessionId: 'a' });
    const user = userEvent.setup();
    const api = setup(
      <>
        <ConversationPane />
        <DiffTab />
      </>,
      true,
      true,
    );
    const input = await screen.findByRole('textbox');
    await user.type(input, 'unsent');
    if (mode === 'code_only') {
      await user.click(await screen.findByRole('button', { name: 'Checkpoints (2)' }));
      await user.click(screen.getAllByRole('button', { name: 'Restore here' })[1]!);
    } else {
      await user.click(
        (await screen.findAllByRole('button', { name: 'Restore to before this turn' }))[0]!,
      );
    }
    const dialog = within(await screen.findByRole('dialog'));
    expect(dialog.getByText('2 turns · 2 affected files')).toBeVisible();
    expect(dialog.getByText('start.txt')).toBeVisible();
    expect(dialog.getByText('file.txt')).toBeVisible();
    expect(api.restoreCheckpoint).not.toHaveBeenCalled();
    if (mode !== 'code_only')
      await user.click(dialog.getByRole('radio', { name: 'Restore code and conversation' }));
    await user.click(dialog.getByRole('button', { name: 'Confirm restore' }));
    expect(api.restoreCheckpoint).toHaveBeenCalledExactlyOnceWith('a', 'cp-0', { mode });
    await waitFor(() =>
      expect(input).toHaveValue(mode === 'code_only' ? 'unsent' : 'First prompt'),
    );
    expect(api.getSessionDetail.mock.calls.length).toBeGreaterThan(1);
    expect(api.getCheckpoints.mock.calls.length).toBeGreaterThan(1);
  },
);

it('copies an answer, edits a question and retries only after confirmation', async () => {
  useLayoutStore.setState({ activeSessionId: 'a' });
  const user = userEvent.setup();
  setup(<ConversationPane />, true, true);
  await screen.findByText('First answer');
  await user.click(screen.getAllByRole('button', { name: 'Copy' })[1]!);
  expect(await navigator.clipboard.readText()).toBe('First answer');
  expect(screen.getByRole('button', { name: 'Copied' })).toBeVisible();
  await user.click(screen.getAllByRole('button', { name: 'Edit and resend' })[0]!);
  expect(screen.getByLabelText('Prompt input')).toHaveValue('First prompt');
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
  try {
    const retry = screen.getByRole('button', { name: 'Regenerate' });
    await user.click(retry);
    expect(send).not.toHaveBeenCalled();
    await user.click(retry);
    await waitFor(() => expect(send).toHaveBeenCalledWith('First prompt', []));
  } finally {
    confirm.mockRestore();
  }
});

it('keeps the pending image in the user bubble and only sends its path and name', async () => {
  const user = userEvent.setup();
  useLayoutStore.setState({ activeSessionId: 'b' });
  const api = setup(<ConversationPane />);
  const input = screen.getByLabelText('Prompt input');
  const file = new File(['png'], 'capture.png', { type: 'image/png' });
  fireEvent.paste(input, { clipboardData: { files: [file] } });
  await screen.findByAltText('capture.png');
  await user.type(input, 'Describe it{Enter}');
  await waitFor(() =>
    expect(send).toHaveBeenCalledWith('Describe it', [
      { path: '/state/test.png', filename: 'capture.png' },
    ]),
  );
  expect(api.uploadAttachment).toHaveBeenCalledTimes(1);
  const bubble = await screen.findByText('Describe it');
  const thumbnail = within(bubble).getByRole('img', { name: 'capture.png' });
  expect(thumbnail).toHaveAttribute('src', 'data:image/png;base64,cG5n');
  await user.click(thumbnail);
  expect(within(screen.getByRole('dialog')).getByAltText('capture.png')).toBeVisible();
  await user.keyboard('{Escape}');
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('loads authenticated history images, falls back on expiry and releases blob URLs', async () => {
  const create = vi.fn(() => 'blob:history');
  const revoke = vi.fn();
  const original = URL;
  class BlobURL extends original {
    static createObjectURL = create;
    static revokeObjectURL = revoke;
  }
  vi.stubGlobal('URL', BlobURL);
  try {
    useLayoutStore.setState({ activeSessionId: 'a' });
    const api = setup(<ConversationPane />, true, true);
    await screen.findByText('First answer');
    const image = {
      attachment_id: 'pic',
      kind: 'image',
      filename: 'photo.png',
      mime_type: 'image/png',
      available: true,
      size_bytes: 3,
    };
    api.getSessionAttachment.mockRejectedValueOnce(new Error('404'));
    act(() => {
      api.cache.setQueryData(queryKeys.sessionDetail('a'), {
        session,
        messages: [
          {
            role: 'user',
            content: 'Look',
            attachments: [
              { ...image, attachment_id: 'lost' },
              image,
              { ...image, attachment_id: 'text', kind: 'file', filename: 'note.txt' },
            ],
          },
        ],
      });
    });
    expect(await screen.findByText('Image expired or unavailable')).toBeVisible();
    expect(await screen.findByAltText('photo.png')).toHaveAttribute('src', 'blob:history');
    expect(screen.getByText('note.txt')).toBeVisible();
    expect(api.getSessionAttachment).toHaveBeenCalledWith('a', 'pic', expect.any(AbortSignal));
    act(() => {
      useLayoutStore.getState().selectSession('b');
    });
    await waitFor(() => expect(revoke).toHaveBeenCalledWith('blob:history'));
  } finally {
    vi.unstubAllGlobals();
  }
});
it('navigates actions, providers and history from the global palette', async () => {
  const api = setup(<SearchDialog />);
  const open = async (meta = false) => {
    fireEvent.keyDown(window, { ctrlKey: !meta, metaKey: meta, key: 'k' });
    return screen.findByRole('combobox');
  };
  const input = await open();
  await screen.findByText('test · test');
  expect(screen.getByText('Actions')).toBeVisible();
  fireEvent.change(input, { target: { value: '终端' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  expect(useLayoutStore.getState().workbenchTab).toBe('terminal');
  const model = await open(true);
  fireEvent.change(model, { target: { value: 'test · test' } });
  await screen.findByText('test · test');
  expect(screen.getByRole('option', { selected: true })).toHaveTextContent('test · test');
  fireEvent.keyDown(model, { key: 'Enter' });
  await waitFor(() => expect(api.switchActiveProvider).toHaveBeenCalledWith({ profile: 'test' }));
  const history = await open();
  await screen.findByText('Feature A');
  fireEvent.keyDown(history, { key: 'ArrowUp' });
  fireEvent.keyDown(history, { key: 'Enter' });
  expect(useLayoutStore.getState().activeSessionId).toBe('a');
});

it('shows worktree totals and sources and routes to composer and diff', async () => {
  vi.stubGlobal('neuroDesktop', {
    workspaceInstructions: async () => ['AGENTS.md'],
    openInEditor: vi.fn(async () => ({ ok: true })),
  });
  try {
    useLayoutStore.setState({ activeSessionId: 'a', workbenchOpen: false });
    const api = setup(
      <>
        <TitleBar />
        <textarea data-composer-input aria-label="focus" />
      </>,
      true,
      true,
    );
    const open = () => fireEvent.click(screen.getByLabelText('Changes and sources'));
    await screen.findByTestId('changes-dot');
    act(() => {
      api.cache.setQueryData(queryKeys.sessionDetail('a'), {
        session,
        messages: [
          {
            role: 'user',
            content: '@one.ts @two @three @four @five',
            attachments: [{ filename: 'shot.png' }],
          },
          {
            role: 'assistant',
            content: '',
            tool_calls: [{ tool_name: 'skill', arguments: { name: 'lint' } }],
          },
        ],
      });
    });
    open();
    expect(await screen.findByText('repo · neuro/feature-a')).toBeVisible();
    expect(screen.getByText('+12')).toBeVisible();
    expect(screen.getByText('-3')).toBeVisible();
    fireEvent.click(await screen.findByText('View all'));
    expect(await screen.findByText('AGENTS.md')).toBeVisible();
    expect(screen.getByText('lint')).toBeVisible();
    fireEvent.click(screen.getByLabelText('Add context'));
    await waitFor(() => expect(screen.getByLabelText('focus')).toHaveFocus());
    open();
    fireEvent.click(await screen.findByText('+12'));
    expect(useLayoutStore.getState()).toMatchObject({ workbenchOpen: true, workbenchTab: 'diff' });
  } finally {
    vi.unstubAllGlobals();
  }
});

it('honors notification preferences and routes native clicks to sessions', () => {
  let click!: (id: string) => void;
  const notifyUser = vi.fn(async () => {});
  vi.stubGlobal('neuroDesktop', {
    notifyUser,
    onNotificationClick: (cb: typeof click) => {
      click = cb;
      return () => {};
    },
  });
  try {
    setup(<div />);
    const event = {
      type: 'approval_requested' as const,
      seq: 1,
      timestamp: '',
      session_id: 'a',
      payload: { tool_name: 'bash' },
    };
    useLayoutStore.setState({ notifications: false });
    notifyTurn(event, 'Feature A');
    expect(notifyUser).not.toHaveBeenCalled();
    useLayoutStore.setState({ notifications: true });
    notifyTurn(event, 'Feature A');
    expect(notifyUser).toHaveBeenCalledTimes(1);
    act(() => click('a'));
    expect(useLayoutStore.getState().activeSessionId).toBe('a');
  } finally {
    vi.unstubAllGlobals();
  }
});

it('bounds and deduplicates recent workspaces and saves native settings', () => {
  const state = useLayoutStore.getState();
  try {
    for (let i = 0; i < 12; i++) state.rememberWorkspace('C:/Work/' + i);
    state.rememberWorkspace('c:\\work\\6');
    state.setDefaultEditor('cursor');
    state.setNotifications(false);
    const saved = JSON.parse(localStorage.getItem('neuro-native-v1')!);
    expect(saved).toMatchObject({ defaultEditor: 'cursor', notifications: false });
    expect(saved.recentWorkspaces).toHaveLength(10);
    expect(saved.recentWorkspaces[0]).toBe('c:\\work\\6');
    expect(saved.recentWorkspaces).not.toContain('C:/Work/6');
    state.forgetWorkspace('c:\\work\\6');
    expect(useLayoutStore.getState().recentWorkspaces).toHaveLength(9);
  } finally {
    useLayoutStore.setState(state);
    localStorage.removeItem('neuro-native-v1');
  }
});

function Preferences() {
  const save = useSettingsMutation();
  const props = { settings: null, isSaving: save.isPending, onUpdateSettings: save.mutate };
  return (
    <>
      <GeneralSection {...props} workspace={null} />
      <AppearanceSection {...props} />
    </>
  );
}

it('syncs authoritative theme and language while keeping font scale local', async () => {
  const layout = useLayoutStore.getState();
  layout.setThemeMode('dark');
  layout.setLanguage('zh-CN');
  layout.setFontScale('large');
  const api = setup(<Preferences />);
  await waitFor(() => expect(localStorage.getItem('neuro-desktop-language')).toBe('en'));
  expect(localStorage.getItem('neuro-desktop-theme')).toBe('light');
  expect(useLayoutStore.getState().fontScale).toBe('large');
  fireEvent.click(screen.getByText('Dark'));
  await waitFor(() => expect(localStorage.getItem('neuro-desktop-theme')).toBe('dark'));
  expect(api.updateSettings).toHaveBeenCalledWith({ theme: 'graphite' });
  fireEvent.click(screen.getByText('简体中文'));
  await waitFor(() => expect(localStorage.getItem('neuro-desktop-language')).toBe('zh-CN'));
  expect(api.updateSettings).toHaveBeenCalledWith({ language: 'zh-CN' });
});

function SwitchTest() {
  const change = useSwitchWorkspace();
  const { ensureSessionSocket, connection, isSwitchingWorkspace } = useServer();
  return (
    <>
      <button onClick={() => ensureSessionSocket('a')}>connect</button>
      <button onClick={() => void change('/next')}>switch</button>
      <span>{isSwitchingWorkspace ? 'waiting' : connection?.workspace}</span>
    </>
  );
}

it('drains sockets before one switch and drops old cache, selection and streams', async () => {
  let finish!: () => void;
  const switchWorkspace = vi.fn(
    () =>
      new Promise((resolve) => {
        finish = () =>
          resolve({
            workspace: '/next',
            baseUrl: 'http://next',
            wsBaseUrl: 'ws://next',
            token: 'other',
            platform: 'linux',
          });
      }),
  );
  vi.stubGlobal('neuroDesktop', { switchWorkspace });
  try {
    useLayoutStore.setState({ activeSessionId: 'a' });
    const api = setup(
      <>
        <SwitchTest />
        <TerminalTab />
      </>,
    );
    await waitFor(() => expect(connect).toHaveBeenCalledOnce());
    fireEvent.click(screen.getByText('connect'));
    expect(useStreamStore.getState().sessions.a).toBeDefined();
    api.cache.setQueryData(['old-private'], ['private']);
    fireEvent.click(screen.getByText('switch'));
    fireEvent.click(screen.getByText('switch'));
    expect(switchWorkspace).toHaveBeenCalledOnce();
    expect(sessionClose).toHaveBeenCalledOnce();
    expect(close).toHaveBeenCalledOnce();
    expect(dispose).toHaveBeenCalledOnce();
    expect(screen.getByText('waiting')).toBeVisible();
    await act(async () => finish());
    expect(api.cache.getQueryData(['old-private'])).toBeUndefined();
    expect(useStreamStore.getState().sessions).toEqual({});
    expect(useLayoutStore.getState().activeSessionId).toBeNull();
    expect(useLayoutStore.getState().recentWorkspaces[0]).toBe('/next');
    expect(useToastStore.getState().items.some((i) => i.kind === 'error')).toBe(false);
  } finally {
    vi.unstubAllGlobals();
  }
});

it('keeps the original workspace on failure and releases the switch lock', async () => {
  const switchWorkspace = vi
    .fn()
    .mockRejectedValueOnce(new Error('missing'))
    .mockResolvedValueOnce({ workspace: '/next', baseUrl: 'http://next' });
  vi.stubGlobal('neuroDesktop', { switchWorkspace });
  try {
    const api = setup(<SwitchTest />);
    api.cache.setQueryData(['old'], 1);
    fireEvent.click(screen.getByText('switch'));
    expect(await screen.findByText('/repo')).toBeVisible();
    expect(api.cache.getQueryData(['old'])).toBe(1);
    expect(useToastStore.getState().items.some((i) => i.kind === 'error')).toBe(true);
    fireEvent.click(screen.getByText('switch'));
    expect(await screen.findByText('/next')).toBeVisible();
  } finally {
    vi.unstubAllGlobals();
  }
});

it.each([true, false])(
  'exports only redacted diagnostics with native bridge %s',
  async (native) => {
    const saveDiagnosticsFile = vi.fn(
      async (_file: { content: string; defaultFilename: string }) => ({ saved: true }),
    );
    let blob: Blob | undefined;
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    vi.stubGlobal(
      'neuroDesktop',
      native
        ? {
            saveDiagnosticsFile,
            getSidecarDiagnostics: async () => ({
              logs: ['Bearer secret-value', 'sk-demo-value', 'test'],
            }),
          }
        : undefined,
    );
    const create = vi.fn((file: Blob) => {
      blob = file;
      return 'blob:diagnostics';
    });
    const previous = URL.createObjectURL;
    const revoke = URL.revokeObjectURL;
    URL.createObjectURL = create;
    URL.revokeObjectURL = vi.fn();
    try {
      useLayoutStore.setState({ activeSessionId: 'a' });
      const api = setup(
        <DataSessionsSection settings={null} isSaving={false} onUpdateSettings={vi.fn()} />,
      );
      fireEvent.click(screen.getByText('Export JSON report'));
      await waitFor(() => expect(native ? saveDiagnosticsFile : click).toHaveBeenCalledOnce());
      expect(api.getDiagnostics).toHaveBeenCalledWith('a');
      const file = saveDiagnosticsFile.mock.calls[0]!;
      const content = native
        ? file[0].content
        : await new Promise<string>((resolve) => {
            const reader = new FileReader();
            reader.onload = () => resolve(String(reader.result));
            reader.readAsText(blob!);
          });
      if (native)
        expect(file[0].defaultFilename).toMatch(/^neuro-code-diagnostics-\d{8}-\d{6}\.json$/);
      else expect(JSON.parse(content).sidecar.status).toBe('browser-dev');
      expect(content).not.toMatch(/secret-value|sk-demo-value|dummycredential|"test"/);
      expect(JSON.parse(content).desktop.connectionState).toBe('connected');
    } finally {
      URL.createObjectURL = previous;
      URL.revokeObjectURL = revoke;
      click.mockRestore();
      vi.unstubAllGlobals();
    }
  },
);
