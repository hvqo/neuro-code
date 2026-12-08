import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ServerProvider } from '../app/ServerContext';
import { NeuroLogo } from '../design-system/NeuroLogo';
import { ToastViewport } from '../design-system/ToastViewport';
import { TooltipProvider } from '../design-system/primitives';
import { useLayoutStore } from '../stores/layoutStore';
import { notifyError, useToastStore } from '../stores/toastStore';
import { DesktopHttpClient } from '../transport/http';
import { SettingsView } from './settings/SettingsView';

function createMockBackendFetch() {
  let currentSettings = {
    interaction_mode: 'normal',
    reasoning_effort: 'high',
    language: 'en',
    theme: 'porcelain',
    syntax_theme: 'auto',
    sandbox_profile: 'off',
    font_scale: 'comfortable',
    web_search_mode: 'auto',
    web_fetch_mode: 'auto',
    interactive_terminal_enabled: true,
    shell: 'pwsh.exe',
    state_dir: 'C:/Users/demo/.neuro-code',
    project_memory_enabled: true,
    permission_rules: [] as Array<{
      index: number;
      effect: 'allow' | 'ask' | 'deny';
      pattern: string;
      editable: boolean;
    }>,
  };

  const profiles = [
    {
      name: 'deepseek',
      protocol: 'openai-chat',
      dialect: 'deepseek-v4',
      service_id: 'deepseek',
      model: 'deepseek-chat',
      base_url: 'https://api.deepseek.com/v1',
      available: true,
      credential_configured: true,
      default: true,
      selected: true,
      proxy_mode: 'environment',
      managed: true,
    },
  ];

  const fetchMock: typeof fetch = async (input, init) => {
    const url = String(input);
    const method = (init?.method ?? 'GET').toUpperCase();
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined;

    if (url.endsWith('/api/v1/health')) {
      return new Response(JSON.stringify({ status: 'ok', api_version: 'v1' }), { status: 200 });
    }
    if (url.endsWith('/api/v1/workspace')) {
      return new Response(
        JSON.stringify({
          workspace: 'D:/PyCharmProject/neuro-code',
          sandbox_profile: currentSettings.sandbox_profile,
          interaction_mode: currentSettings.interaction_mode,
          reasoning_effort: currentSettings.reasoning_effort,
          selected_provider: 'deepseek',
          selected_model: 'deepseek-chat',
        }),
        { status: 200 },
      );
    }
    if (url.endsWith('/api/v1/settings') && method === 'GET') {
      return new Response(JSON.stringify(currentSettings), { status: 200 });
    }
    if (url.endsWith('/api/v1/settings') && method === 'PATCH') {
      currentSettings = { ...currentSettings, ...body };
      return new Response(JSON.stringify(currentSettings), { status: 200 });
    }
    if (url.endsWith('/api/v1/settings/permission-rules') && method === 'POST') {
      currentSettings = {
        ...currentSettings,
        permission_rules: [
          ...currentSettings.permission_rules,
          {
            index: currentSettings.permission_rules.length,
            effect: body.effect,
            pattern: body.pattern,
            editable: true,
          },
        ],
      };
      return new Response(JSON.stringify(currentSettings), { status: 201 });
    }
    if (url.endsWith('/api/v1/providers/catalog')) {
      return new Response(
        JSON.stringify({
          protocols: ['openai-chat', 'openai-responses', 'anthropic-messages'],
          services: [
            {
              service_id: 'deepseek',
              display_name: 'DeepSeek',
              default_protocol: 'openai-chat',
              supported_protocols: ['openai-chat', 'openai-responses'],
              default_base_url: 'https://api.deepseek.com/v1',
              default_dialect: 'deepseek-v4',
              dialect_by_protocol: { 'openai-chat': 'deepseek-v4', 'openai-responses': 'standard' },
              static_models: ['deepseek-chat', 'deepseek-reasoner'],
              endpoint_variants: [],
              credential_style: 'api-key',
              catalog_strategy: 'openai-compatible-models',
            },
          ],
        }),
        { status: 200 },
      );
    }
    if (url.endsWith('/api/v1/providers') && method === 'GET') {
      return new Response(
        JSON.stringify({
          selected_profile: 'deepseek',
          default_profile: 'deepseek',
          profiles,
        }),
        { status: 200 },
      );
    }
    if (url.endsWith('/api/v1/providers/deepseek/test') && method === 'POST') {
      return new Response(
        JSON.stringify({
          profile: 'deepseek',
          ok: true,
          latency_ms: 85,
          models: ['deepseek-chat', 'deepseek-reasoner'],
          truncated: false,
          message: 'Connected (2 models discovered)',
        }),
        { status: 200 },
      );
    }
    if (url.endsWith('/api/v1/extensions')) {
      return new Response(
        JSON.stringify({ skills: [], mcp_servers: [], lsp_servers: [] }),
        { status: 200 },
      );
    }

    return new Response(JSON.stringify({ code: 'not_found', message: url }), { status: 404 });
  };

  return { fetchMock };
}

describe('Pure text NeuroLogo', () => {
  it('renders plain English Neuro Code wordmark with no SVG icon', () => {
    const { container } = render(<NeuroLogo size="lg" />);
    expect(screen.getByText('Neuro Code')).toBeInTheDocument();
    expect(container.querySelector('svg')).toBeNull();
  });
});

describe('ToastViewport', () => {
  beforeEach(() => {
    useToastStore.getState().clear();
  });

  it('displays error toast with actionable button', async () => {
    const user = userEvent.setup();
    const onAction = vi.fn();
    render(<ToastViewport />);

    act(() => {
      notifyError('Provider missing', 'Please configure an API key', {
        label: 'Open Settings',
        onClick: onAction,
      });
    });

    expect(await screen.findByText('Provider missing')).toBeInTheDocument();
    expect(screen.getByText('Please configure an API key')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Open Settings' }));
    expect(onAction).toHaveBeenCalledTimes(1);
  });
});

describe('Full-screen SettingsView', () => {
  beforeEach(() => {
    window.localStorage.clear();
    useToastStore.getState().clear();
    useLayoutStore.setState({
      activeView: 'settings',
      settingsSection: 'general',
      language: 'en',
      themeMode: 'light',
      theme: 'light',
      fontScale: 'comfortable',
    });
  });

  it('switches language live, changes appearance font scale & theme, tests provider, and adds permission rule', async () => {
    const user = userEvent.setup();
    const { fetchMock } = createMockBackendFetch();
    const client = new DesktopHttpClient({
      baseUrl: 'http://127.0.0.1:43210',
      token: 'tok',
      fetchImpl: fetchMock,
    });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={qc}>
        <TooltipProvider>
          <ServerProvider
            initialConnection={{
              baseUrl: 'http://127.0.0.1:43210',
              wsBaseUrl: 'ws://127.0.0.1:43210',
              token: 'tok',
              workspace: 'D:/PyCharmProject/neuro-code',
              platform: 'win32',
            }}
            httpClientOverride={client}
          >
            <SettingsView />
            <ToastViewport />
          </ServerProvider>
        </TooltipProvider>
      </QueryClientProvider>,
    );

    // General page renders initially
    expect(await screen.findByRole('heading', { name: 'General' })).toBeInTheDocument();

    // Switch to Simplified Chinese -> UI copy translates immediately
    await user.click(screen.getByRole('radio', { name: '简体中文' }));
    expect(await screen.findByRole('heading', { name: '常规' })).toBeInTheDocument();

    // Switch back to English
    await user.click(screen.getByRole('radio', { name: 'English' }));
    expect(await screen.findByRole('heading', { name: 'General' })).toBeInTheDocument();

    // Navigate to Appearance -> toggle Dark + Large font scale
    await user.click(screen.getByRole('button', { name: 'Appearance' }));
    expect(await screen.findByRole('heading', { name: 'Appearance' })).toBeInTheDocument();

    await user.click(screen.getByRole('radio', { name: 'Dark' }));
    expect(document.documentElement.dataset.theme).toBe('dark');

    await user.click(screen.getByRole('radio', { name: 'Large' }));
    expect(document.documentElement.dataset.fontScale).toBe('large');

    // Navigate to Providers & Models -> click Test button and see discovered models
    await user.click(screen.getByRole('button', { name: 'Providers & Models' }));
    expect(await screen.findByText('deepseek')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Test' }));
    await waitFor(() => {
      expect(screen.getAllByText(/Connected \(2 models discovered\)/i).length).toBeGreaterThanOrEqual(
        1,
      );
    });

    // Navigate to Tools & Safety -> add a permission rule
    await user.click(screen.getByRole('button', { name: 'Tools & Safety' }));
    const patternInput = await screen.findByPlaceholderText(
      /Pattern \(e\.g\. bash:git status\*/i,
    );
    await user.type(patternInput, 'bash:pytest*');
    await user.click(screen.getByRole('button', { name: 'Add' }));
    expect(await screen.findByText('bash:pytest*')).toBeInTheDocument();
  });
});
