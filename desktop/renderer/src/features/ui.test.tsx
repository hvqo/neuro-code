import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useLayoutStore } from '../stores/layoutStore';
import type { ToolActivityItem } from '../stores/streamStore';
import { ApprovalCard } from './conversation/ApprovalCard';
import { Composer } from './conversation/Composer';
import { ToolActivityList } from './conversation/ToolActivityGroup';
import { UserInputCard } from './conversation/UserInputCard';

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
});
