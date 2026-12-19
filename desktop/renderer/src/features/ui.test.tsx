import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ServerProvider } from '../app/ServerContext';
import { PanelResizeHandle } from '../design-system/primitives';
import {
  MAX_SIDEBAR_WIDTH,
  MIN_CENTER_WIDTH,
  MIN_SIDEBAR_WIDTH,
  MIN_WORKBENCH_WIDTH,
  clampSidebarWidth,
  clampWorkbenchWidth,
  reconcilePanelWidths,
  useLayoutStore,
} from '../stores/layoutStore';
import type { ToolActivityItem } from '../stores/streamStore';
import { notifyError, useToastStore } from '../stores/toastStore';
import type { DesktopHttpClient } from '../transport/http';
import { ApprovalCard, ApprovalSummary } from './conversation/ApprovalCard';
import { Composer } from './conversation/Composer';
import { ToolActivityList } from './conversation/ToolActivityGroup';
import { TurnProcessDisclosure } from './conversation/TurnProcessDisclosure';
import { UserInputCard } from './conversation/UserInputCard';
import { TraceTab } from './workbench/TraceTab';

describe('Desktop monochrome theme store', () => {
  beforeEach(() => {
    window.localStorage.clear();
    useLayoutStore.getState().setTheme('light');
  });

  it('toggles between light and dark themes and syncs document dataset + localStorage', () => {
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(document.documentElement.style.colorScheme).toBe('light');

    useLayoutStore.getState().toggleTheme();
    expect(useLayoutStore.getState().theme).toBe('dark');
    expect(document.documentElement.dataset.theme).toBe('dark');
    expect(document.documentElement.style.colorScheme).toBe('dark');
    expect(window.localStorage.getItem('neuro-desktop-theme')).toBe('dark');

    useLayoutStore.getState().toggleTheme();
    expect(useLayoutStore.getState().theme).toBe('light');
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(window.localStorage.getItem('neuro-desktop-theme')).toBe('light');
  });
});

describe('ApprovalCard', () => {
  it('returns the selected scope ID and displays the decision confirmed by the server', () => {
    const onDecision = vi.fn();
    const scope = { id: 'opaque-2', kind: 'command_family', pattern: 'test', label: 'tests' };
    const request = {
      approval_id: 'one',
      call_id: 'call',
      tool_name: 'shell',
      reason: 'requested',
      summary: 'pytest',
      scope_candidates: [scope],
    };
    const view = render(<ApprovalCard approval={request} onDecision={onDecision} />);
    fireEvent.click(
      screen.getByRole('button', { name: /Always allow this session.*Test commands/ }),
    );
    expect(onDecision).toHaveBeenCalledWith('one', 'allow_session', undefined, scope.id);
    view.rerender(
      <ApprovalSummary result={{ ...request, allowed: true, decision: 'allow_session', scope }} />,
    );
    expect(screen.getByRole('status')).toHaveTextContent(/Granted for this session.*Test commands/);
    view.rerender(
      <ApprovalSummary
        result={{
          ...request,
          allowed: true,
          decision: 'allow_once',
          reason: 'Invalid or unavailable scope; approved once only',
        }}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent('Allowed once only');
  });

  it('renders tool details and invokes allow_once, allow_session, and deny with reason', async () => {
    const user = userEvent.setup();
    const onDecision = vi.fn();

    render(
      <ApprovalCard
        approval={{
          approval_id: 'apr-42',
          call_id: 'call-1',
          tool_name: 'bash',
          intent: 'Run pytest',
          summary: 'uv run pytest tests/test_server.py',
          reason: 'Shell commands require confirmation',
        }}
        onDecision={onDecision}
      />,
    );

    expect(screen.getByText('Run pytest')).toBeInTheDocument();
    expect(screen.getByText('bash')).toBeInTheDocument();
    expect(screen.getByText('uv run pytest tests/test_server.py')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Allow once' }));
    expect(onDecision).toHaveBeenCalledWith('apr-42', 'allow_once');

    await user.click(screen.getByRole('button', { name: 'Allow session' }));
    expect(onDecision).toHaveBeenCalledWith('apr-42', 'allow_session');

    // First click opens optional deny reason input
    await user.click(screen.getByRole('button', { name: 'Deny' }));
    const reasonInput = screen.getByPlaceholderText('Optional reason for denial…');
    await user.type(reasonInput, 'Use dry-run first');
    await user.click(screen.getByRole('button', { name: 'Confirm Deny' }));
    expect(onDecision).toHaveBeenCalledWith('apr-42', 'deny', 'Use dry-run first');
  });
});

describe('UserInputCard', () => {
  it('dispatches option selection and free-text answers', async () => {
    const user = userEvent.setup();
    const onRespond = vi.fn();

    render(
      <UserInputCard
        request={{
          request_id: 'req-9',
          question: 'Choose target format',
          allow_free_text: true,
          options: [
            { id: 'json', label: 'JSON' },
            { id: 'yaml', label: 'YAML' },
          ],
        }}
        onRespond={onRespond}
      />,
    );

    await user.click(screen.getByRole('button', { name: 'JSON' }));
    expect(onRespond).toHaveBeenCalledWith('req-9', { selectedOption: 'json' });

    const input = screen.getByPlaceholderText('Type your response…');
    await user.type(input, 'TOML instead');
    await user.click(screen.getByRole('button', { name: 'Reply' }));
    expect(onRespond).toHaveBeenCalledWith('req-9', { answer: 'TOML instead' });
  });
});

describe('ToolActivityList', () => {
  it('folds consecutive read-only calls and expands details on click', async () => {
    const user = userEvent.setup();
    const items: ToolActivityItem[] = [
      {
        callId: 'c1',
        toolName: 'read_file',
        status: 'completed',
        intent: null,
        arguments: { path: 'src/a.py' },
        output: 'ok',
        isError: false,
        error: null,
        startedAt: 1000,
        completedAt: 1120,
        progressMessages: [],
        isReadOnly: true,
        isSubagent: false,
      },
      {
        callId: 'c2',
        toolName: 'grep',
        status: 'completed',
        intent: null,
        arguments: { query: 'ServerEventEnvelope' },
        output: 'ok',
        isError: false,
        error: null,
        startedAt: 1120,
        completedAt: 1200,
        progressMessages: [],
        isReadOnly: true,
        isSubagent: false,
      },
      {
        callId: 'c3',
        toolName: 'subagent',
        status: 'running',
        intent: 'Audit contracts',
        arguments: { role: 'Schema Auditor' },
        output: '',
        isError: false,
        error: null,
        startedAt: 1200,
        completedAt: null,
        progressMessages: ['Checking 88 schema defs'],
        isReadOnly: false,
        isSubagent: true,
      },
    ];

    render(<ToolActivityList items={items} />);

    const summaryBtn = screen.getByRole('button', { name: /Read 1 file · Grep 1 query/i });
    expect(summaryBtn).toBeInTheDocument();
    expect(screen.queryByText('src/a.py')).not.toBeInTheDocument();

    await user.click(summaryBtn);
    expect(screen.getByText('src/a.py')).toBeInTheDocument();
    expect(screen.getByText('ServerEventEnvelope')).toBeInTheDocument();

    // Subagent renders as a dedicated card with live progress
    expect(screen.getByText('Schema Auditor')).toBeInTheDocument();
    expect(screen.getByText('Checking 88 schema defs')).toBeInTheDocument();
  });
});

describe('Composer', () => {
  beforeEach(() => {
    localStorage.clear();
    useLayoutStore.setState({ language: 'en' });
  });
  it('selects files at the caret, expands templates and routes actions without sending', async () => {
    const user = userEvent.setup();
    const onSend = vi.fn();
    const searchFiles = vi.fn(async () => ({ files: ['a.ts', 'src/b.ts'] }));
    const client = {
      searchFiles,
      getExtensions: vi.fn(async () => ({ skills: [] })),
      getCommands: vi.fn(async () => ({
        commands: [
          {
            name: 'review',
            source: 'workspace',
            description: 'Review files',
            template: 'Review $ARGUMENTS',
          },
        ],
      })),
    } as unknown as DesktopHttpClient;
    render(<Composer {...baseProps} client={client} sessionId="target" onSend={onSend} />);
    const input = screen.getByLabelText('Prompt input');
    await user.type(input, 'See @ts{Enter}');
    expect(screen.getByRole('listbox')).toHaveClass('neuro-suggestions');
    expect(await screen.findByText('src/b.ts')).toBeVisible();
    expect(searchFiles).toHaveBeenLastCalledWith('ts', 'target');
    await user.keyboard('{ArrowDown}{Enter}');
    expect(input).toHaveValue('See @src/b.ts ');
    await user.clear(input);
    await user.type(input, '/review src');
    await screen.findByText(/· Review files/);
    await user.keyboard('{ArrowDown}{Tab}');
    expect(input).toHaveValue('Review src');
    await user.clear(input);
    await user.type(input, '/{ArrowUp}{Escape}');
    expect(screen.queryByRole('listbox')).toBeNull();
    await user.clear(input);
    await user.type(input, '/terminal{Enter}');
    expect(useLayoutStore.getState()).toMatchObject({
      workbenchOpen: true,
      workbenchTab: 'terminal',
    });
    expect(onSend).not.toHaveBeenCalled();
  });

  it('groups bilingual workflow and skill suggestions, filters and opens the right tools', async () => {
    const user = userEvent.setup();
    const onSend = vi.fn();
    const onStart = vi.fn();
    const client = {
      getCommands: async () => ({ commands: [] }),
      getExtensions: async () => ({
        skills: [{ name: 'lint-docs', description: 'Check documentation' }],
      }),
    } as unknown as DesktopHttpClient;
    render(
      <Composer {...baseProps} client={client} sessionId="b" onSend={onSend} onStart={onStart} />,
    );
    const input = screen.getByLabelText('Prompt input');
    await user.type(input, '/');
    const panel = screen.getByRole('listbox');
    expect(panel).toHaveClass('neuro-suggestions', 'max-h-72', 'overflow-y-auto');
    expect(screen.getByText('Coding workflows')).toBeVisible();
    expect(screen.getByText('Session and workbench')).toBeVisible();
    expect(await screen.findByText('Skills and custom commands')).toBeVisible();
    expect(screen.getByText(/Check documentation/)).toBeVisible();
    expect(screen.getAllByRole('option')).toHaveLength(21);
    await user.keyboard('rev');
    expect(screen.getByText('/review')).toBeVisible();
    expect(screen.queryByText('/memory')).toBeNull();
    await user.keyboard('{Enter}');
    expect((input as HTMLTextAreaElement).value).toContain('Git changes');
    await user.clear(input);
    await user.type(input, '/修复');
    expect(screen.getByText('/fix')).toBeVisible();
    await user.clear(input);
    await user.type(input, '/fix broken tests{Tab}');
    expect((input as HTMLTextAreaElement).value).toContain('broken tests');
    await user.clear(input);
    await user.type(input, '/lint-docs README');
    await screen.findByText('/lint-docs');
    await user.keyboard('{Enter}');
    expect((input as HTMLTextAreaElement).value).toContain('skill tool');
    expect((input as HTMLTextAreaElement).value).toContain('README');
    await user.clear(input);
    await user.type(input, '/checkpoints{Enter}');
    expect(useLayoutStore.getState()).toMatchObject({
      workbenchTab: 'diff',
      showCheckpoints: true,
    });
    await user.type(input, '/diff{Enter}');
    expect(useLayoutStore.getState().showCheckpoints).toBe(false);
    await user.type(input, '/fork{Enter}/worktree{Enter}/new{Enter}');
    expect(onStart.mock.calls).toEqual([['fork'], ['worktree'], ['local']]);
    await user.type(input, '/mem');
    expect(screen.getByText('/memory')).toBeVisible();
    await user.keyboard('{Enter}');
    expect(useLayoutStore.getState()).toMatchObject({
      activeView: 'settings',
      integrationTab: 'memory',
    });
    expect(onSend).not.toHaveBeenCalled();
  });

  it('previews a disk selection without uploading the native file', async () => {
    const client = { uploadAttachment: vi.fn() } as unknown as DesktopHttpClient;
    const send = vi.fn();
    vi.stubGlobal('neuroDesktop', { getPathForFile: () => '/repo/photo.png' });
    try {
      render(<Composer {...baseProps} client={client} onSend={send} />);
      const file = new File(['png'], 'photo.png', { type: 'image/png' });
      fireEvent.change(screen.getByLabelText('Choose files…'), { target: { files: [file] } });
      expect(await screen.findByAltText('photo.png')).toHaveAttribute(
        'src',
        'data:image/png;base64,cG5n',
      );
      const input = screen.getByLabelText('Prompt input');
      fireEvent.change(input, { target: { value: 'inspect' } });
      fireEvent.keyDown(input, { key: 'Enter' });
      expect(send).toHaveBeenCalledWith('inspect', [
        { name: file.name, path: '/repo/photo.png', preview: 'data:image/png;base64,cG5n' },
      ]);
      expect(client.uploadAttachment).not.toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('uploads clipboard images and accepts native drops, with removable previews', async () => {
    const uploadAttachment = vi.fn(async () => ({ path: '/state/one.png' }));
    const client = { uploadAttachment } as unknown as DesktopHttpClient;
    const onSend = vi.fn();
    render(<Composer {...baseProps} client={client} onSend={onSend} />);
    const input = screen.getByLabelText('Prompt input');
    expect(fireEvent.paste(input, { clipboardData: { items: [{ type: 'text/plain' }] } })).toBe(
      true,
    );
    const file = new File(['png'], 'capture.png', { type: 'image/png' });
    expect(
      fireEvent.paste(input, {
        clipboardData: { items: [{ type: file.type, getAsFile: () => file }] },
      }),
    ).toBe(false);
    expect(await screen.findByAltText(file.name)).toHaveAttribute(
      'src',
      'data:image/png;base64,cG5n',
    );
    expect(uploadAttachment).toHaveBeenCalledWith({
      data: 'cG5n',
      filename: file.name,
      mime_type: file.type,
    });
    fireEvent.click(screen.getByRole('button', { name: 'Remove capture.png' }));
    expect(screen.queryByAltText(file.name)).toBeNull();
    vi.stubGlobal('neuroDesktop', { getPathForFile: () => '/repo/test.txt' });
    try {
      fireEvent.dragOver(input, { dataTransfer: { types: ['Files'] } });
      fireEvent.drop(input, { dataTransfer: { files: [new File(['ok'], 'test.txt')] } });
      expect(await screen.findByText('test.txt')).toBeVisible();
      fireEvent.change(input, { target: { value: 'read' } });
      fireEvent.keyDown(input, { key: 'Enter' });
      expect(onSend).toHaveBeenCalledWith('read', [{ path: '/repo/test.txt', name: 'test.txt' }]);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('restores separate drafts after a remount and clears only successful sends', async () => {
    const send = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const draw = (id: string) => <Composer {...baseProps} sessionId={id} onSend={send} />;
    const { rerender, unmount } = render(draw('a'));
    const input = () => screen.getByLabelText('Prompt input');
    fireEvent.change(input(), { target: { value: 'one' } });
    rerender(draw('b'));
    expect(input()).toHaveValue('');
    fireEvent.change(input(), { target: { value: 'two' } });
    unmount();
    const view = render(draw('a'));
    expect(input()).toHaveValue('one');
    const user = userEvent.setup();
    await user.type(input(), '{Enter}');
    expect(input()).toHaveValue('one');
    await user.type(input(), '{Enter}');
    expect(input()).toHaveValue('');
    view.rerender(draw('b'));
    expect(input()).toHaveValue('two');
    view.rerender(draw('a'));
    expect(input()).toHaveValue('');
  });

  const baseProps = {
    workspace: {
      workspace: 'D:/PyCharmProject/neuro-code',
      sandbox_profile: 'workspace' as const,
      interaction_mode: 'normal' as const,
      reasoning_effort: 'high' as const,
      selected_provider: 'openai',
      selected_model: 'gpt-5',
      git: {
        repository_id: 'repo-1',
        root: 'D:/PyCharmProject/neuro-code',
        branch: 'feat/phase3',
        head_sha: 'abcdef123456',
        detached: false,
        dirty: true,
      },
    },
    settings: {
      interaction_mode: 'normal' as const,
      language: 'en' as const,
      reasoning_effort: 'high' as const,
      sandbox_profile: 'workspace' as const,
      syntax_theme: 'github-light',
      theme: 'light',
    },
    providers: [
      {
        name: 'openai',
        protocol: 'openai',
        model: 'gpt-5',
        available: true,
        credential_configured: true,
        selected: true,
      },
    ],
    contextUsage: {
      estimated_tokens: 34000,
      context_window_tokens: 100000,
      utilization_ratio: 0.34,
    },
    isStreaming: false,
    isCompacting: false,
    onSend: vi.fn(),
    onCancel: vi.fn(),
    onSelectWorkspace: vi.fn(),
    onSwitchProvider: vi.fn(),
    onUpdateSettings: vi.fn(),
    onCompact: vi.fn(),
  };

  it('displays workspace/branch strip, context percentage, and submits prompt on Enter', async () => {
    const user = userEvent.setup();
    const onSend = vi.fn();
    render(<Composer {...baseProps} onSend={onSend} />);

    expect(screen.getByText('Local')).toBeInTheDocument();
    expect(screen.getByText('neuro-code')).toBeInTheDocument();
    expect(screen.getByText('feat/phase3')).toBeInTheDocument();
    expect(screen.getByText('34%')).toBeInTheDocument();

    const textarea = screen.getByPlaceholderText('Ask anything, @ to mention, / for actions');
    await user.type(textarea, 'Summarize workspace diff{Enter}');

    expect(onSend).toHaveBeenCalledWith('Summarize workspace diff', []);
    expect(textarea).toHaveValue('');
  });

  it('shows Stop button and invokes onCancel while streaming', async () => {
    const user = userEvent.setup();
    const onCancel = vi.fn();
    render(<Composer {...baseProps} isStreaming={true} onCancel={onCancel} />);

    const stopButton = screen.getByRole('button', { name: 'Stop generation' });
    await user.click(stopButton);
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it('shows compact token count instead of 0% when context window is unknown', () => {
    render(
      <Composer
        {...baseProps}
        contextUsage={{
          estimated_tokens: 56873,
          context_window_tokens: null,
          utilization_ratio: null,
        }}
      />,
    );

    expect(screen.getByText('56.9k')).toBeInTheDocument();
    expect(screen.queryByText('0%')).not.toBeInTheDocument();
  });

  it('offers only Default / Auto Review / Unrestricted permission tiers without Plan mode', async () => {
    const user = userEvent.setup();
    useLayoutStore.getState().setLanguage('zh-CN');
    const onUpdateSettings = vi.fn();
    render(<Composer {...baseProps} onUpdateSettings={onUpdateSettings} />);

    await user.click(screen.getByRole('button', { name: '权限模式' }));
    expect(screen.getByRole('menuitem', { name: /默认/ })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /自动审查/ })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /无限制执行/ })).toBeInTheDocument();
    expect(screen.queryByText('计划模式')).not.toBeInTheDocument();

    await user.click(screen.getByRole('menuitem', { name: /无限制执行/ }));
    expect(onUpdateSettings).toHaveBeenCalledWith({ interaction_mode: 'auto' });
  });
});

describe('TraceTab localization and toast deduplication', () => {
  beforeEach(() => {
    useToastStore.getState().clear();
    useLayoutStore.getState().setLanguage('en');
    useLayoutStore.getState().selectSession('sess-trace');
  });

  it('renders localized Simplified Chinese trace labels when language switches to zh-CN', async () => {
    useLayoutStore.getState().setLanguage('zh-CN');
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const fakeClient = {
      getSettings: vi.fn().mockResolvedValue({
        interaction_mode: 'normal',
        language: 'zh-CN',
        reasoning_effort: 'high',
        sandbox_profile: 'off',
        syntax_theme: 'github-light',
        theme: 'light',
        font_scale: 'comfortable',
      }),
      getSessionTrace: vi.fn().mockResolvedValue({
        session_id: 'sess-trace',
        turns: [],
        latest: {
          turn_id: 'turn-1',
          source: 'user',
          status: 'succeeded',
          duration_ms: 55320,
          records: [
            {
              span_id: 'sp-1',
              parent_span_id: null,
              kind: 'tool',
              name: 'list_dir',
              status: 'succeeded',
              start_offset_ms: 100,
              duration_ms: 138,
              attributes: {},
            },
          ],
          summary: {
            duration_ms: 55320,
            user_visible_ttft_ms: 635,
            average_ttft_ms: 635,
            weighted_cache_reuse: 0.92,
            tool_calls: 32,
            parallel_tool_ratio: 1,
            provider_time_main_ms: 47870,
            tool_time_ms: 2670,
            permission_wait_ms: 999,
            context_time_ms: 1010,
            phases: [],
            top_slow_tools: [],
            top_slow_steps: [],
          },
        },
      }),
    } as unknown as DesktopHttpClient;

    render(
      <QueryClientProvider client={queryClient}>
        <ServerProvider
          initialConnection={{
            baseUrl: 'http://127.0.0.1:43210',
            wsBaseUrl: 'ws://127.0.0.1:43210',
            token: 'tok',
            workspace: '/tmp',
            platform: 'win32',
          }}
          httpClientOverride={fakeClient}
        >
          <TraceTab />
        </ServerProvider>
      </QueryClientProvider>,
    );

    expect(await screen.findByText('总耗时')).toBeInTheDocument();
    expect(screen.getByText('首字延迟 (TTFT)')).toBeInTheDocument();
    expect(screen.getByText('缓存复用率')).toBeInTheDocument();
    expect(screen.getByText('工具调用 (并行)')).toBeInTheDocument();
    expect(screen.getByText('耗时分布')).toBeInTheDocument();
    expect(screen.getByText('模型主推理')).toBeInTheDocument();
    expect(screen.getByText(/调用瀑布图 \(1 个 Span\)/)).toBeInTheDocument();
  });

  it('deduplicates identical active error toasts', () => {
    notifyError('Failed to start terminal', 'blocked by sandbox');
    notifyError('Failed to start terminal', 'blocked by sandbox');
    expect(useToastStore.getState().items).toHaveLength(1);
  });
});

describe('Panel resizing & safe width bounds', () => {
  it('clamps sidebar and workbench widths within safe bounds and preserves center min width', () => {
    // Extreme small and extreme large drags are clamped safely.
    expect(clampSidebarWidth(50, 1440, false, 440)).toBe(MIN_SIDEBAR_WIDTH);
    expect(clampSidebarWidth(900, 1440, false, 440)).toBe(MAX_SIDEBAR_WIDTH);
    expect(clampWorkbenchWidth(100, 1440, true, 268)).toBe(MIN_WORKBENCH_WIDTH);
    // Workbench cannot exceed 48% of viewport on 1200px screen (576px) or starve center (<420px).
    const maxRightOn1200 = clampWorkbenchWidth(950, 1200, true, 268);
    expect(maxRightOn1200).toBeLessThanOrEqual(1200 - 268 - MIN_CENTER_WIDTH);

    // Shrinking the viewport reconciles both side panels so center keeps >= MIN_CENTER_WIDTH.
    const reconciled = reconcilePanelWidths(360, 560, true, true, 1040);
    expect(reconciled.sidebarWidth).toBeGreaterThanOrEqual(MIN_SIDEBAR_WIDTH);
    expect(reconciled.workbenchWidth).toBeGreaterThanOrEqual(MIN_WORKBENCH_WIDTH);
    expect(1040 - reconciled.sidebarWidth - reconciled.workbenchWidth).toBeGreaterThanOrEqual(
      MIN_CENTER_WIDTH,
    );
  });

  it('supports pointer drag, keyboard arrows, and double-click reset on PanelResizeHandle', () => {
    const onResize = vi.fn();
    const onReset = vi.fn();
    render(
      <PanelResizeHandle
        side="right"
        ariaLabel="Resize workbench"
        value={440}
        min={300}
        max={600}
        onResize={onResize}
        onReset={onReset}
      />,
    );

    const handle = screen.getByRole('separator', { name: 'Resize workbench' });
    fireEvent.mouseDown(handle, { clientX: 800, button: 0 });
    fireEvent.mouseMove(window, { clientX: 740 });
    fireEvent.mouseUp(window);
    // Moving left by 60px widens a right-side panel by 60px -> 500.
    expect(onResize).toHaveBeenCalledWith(500);

    fireEvent.keyDown(handle, { key: 'ArrowLeft' });
    expect(onResize).toHaveBeenCalledWith(456);

    fireEvent.doubleClick(handle);
    expect(onReset).toHaveBeenCalledTimes(1);
  });
});

describe('TurnProcessDisclosure folding lifecycle', () => {
  const sampleSteps = [
    { kind: 'reasoning' as const, key: 'r1', text: 'Inspect repository structure first.' },
    {
      kind: 'tools' as const,
      key: 'c1',
      items: [
        {
          callId: 't1',
          toolName: 'bash',
          status: 'completed' as const,
          intent: '查看源码目录结构',
          arguments: { command: 'ls' },
          output: 'src/',
          isError: false,
          error: null,
          startedAt: 0,
          completedAt: 120,
          progressMessages: [],
          isReadOnly: false,
          isSubagent: false,
        },
      ],
    },
  ];

  it('expands while working, auto-collapses when answer starts, and expands on user click', async () => {
    const user = userEvent.setup();
    useLayoutStore.getState().setLanguage('zh-CN');

    const { rerender } = render(
      <TurnProcessDisclosure steps={sampleSteps} working={true} startedAt={Date.now() - 5000} />,
    );

    // While working, process steps are expanded and visible.
    expect(screen.getByText('查看源码目录结构')).toBeInTheDocument();

    // Once answer begins (working flips to false), the work process folds automatically into one summary row.
    rerender(<TurnProcessDisclosure steps={sampleSteps} working={false} durationMs={90_000} />);
    expect(screen.getByRole('button', { name: /用时 1分钟 30秒/ })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(screen.queryByText('查看源码目录结构')).not.toBeInTheDocument();

    // Clicking the summary row lets the user inspect the hidden process on demand.
    await user.click(screen.getByRole('button', { name: /用时 1分钟 30秒/ }));
    expect(screen.getByText('查看源码目录结构')).toBeInTheDocument();
  });
});
