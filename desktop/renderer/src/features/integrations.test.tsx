import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { ServerProvider } from '../app/ServerContext';
import { TooltipProvider } from '../design-system/primitives';
import { useLayoutStore, type IntegrationTab } from '../stores/layoutStore';
import { useToastStore } from '../stores/toastStore';
import type { DesktopHttpClient } from '../transport/http';
import { IntegrationsSection } from './settings/IntegrationsSection';
import { Sidebar } from './sidebar/Sidebar';

function setup(tab: IntegrationTab, sidebar = false) {
  useLayoutStore.setState({
    language: 'en',
    integrationTab: tab,
    activeSessionId: null,
    sidebarOpen: true,
    activeView: 'workspace',
  });
  useToastStore.getState().clear();
  const profile = {
    name: 'local',
    source: 'managed',
    enabled: true,
    transport: 'stdio',
    command: 'node',
    args: [],
    env_keys: ['TOKEN'],
    header_keys: [],
  };
  const skill = {
    source: 'workspace',
    name: 'demo',
    description: 'Description',
    content: 'Original',
    markdown: '---\nname: demo\n---\nOriginal',
  };
  const entry = {
    id: 'mem-1',
    updated_at: '2026-12-01T00:00:00Z',
    name: 'Reminder',
    content: 'Original',
    description: 'Notes',
    type: 'project',
  };
  const data = { skills: [skill], mcp_servers: [profile], lsp_servers: [] };
  const api = {
    getSettings: vi.fn(async () => ({ language: 'en', theme: 'light' })),
    getExtensions: vi.fn(async () => data),
    reloadExtensions: vi.fn(async () => data),
    createMcp: vi.fn(),
    updateMcp: vi.fn(),
    deleteMcp: vi.fn(),
    createSkill: vi.fn(),
    getSkill: vi.fn(async () => skill),
    updateSkill: vi.fn(),
    deleteSkill: vi.fn(),
    listMemory: vi.fn(async () => ({
      project_id: 'p',
      projects: [{ id: 'p', name: 'Test' }],
      memories: [entry],
      index: 'Index',
    })),
    getMemory: vi.fn(async () => entry),
    createMemory: vi.fn(),
    updateMemory: vi.fn(),
    deleteMemory: vi.fn(),
    clearMemory: vi.fn(),
    listSessions: vi.fn(async () => ({ sessions: [] })),
    listProjects: vi.fn(async () => ({ projects: [] })),
    listWorktrees: vi.fn(async () => ({ worktrees: [], git_available: true })),
  };
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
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
        <TooltipProvider>{sidebar ? <Sidebar /> : <IntegrationsSection />}</TooltipProvider>
      </ServerProvider>
    </QueryClientProvider>,
  );
  const user = userEvent.setup();
  const click = async (name: string) => user.click(await screen.findByRole('button', { name }));
  const fill = async (name: string, text: string) =>
    user.type(await screen.findByLabelText(name), text);
  const remove = async (name: string) => {
    await click(name);
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  };
  return { api, user, click, fill, remove };
}

it('opens settings at the requested tab from both sidebar actions', async () => {
  const { click } = setup('memory', true);
  await click('Skills');
  expect(useLayoutStore.getState()).toMatchObject({
    activeView: 'settings',
    settingsSection: 'integrations',
    integrationTab: 'skills',
  });
  await click('MCP');
  expect(useLayoutStore.getState().integrationTab).toBe('mcp');
});

it('creates, toggles, edits and deletes a managed server without reading stored values', async () => {
  const { api, user, click, fill, remove } = setup('mcp');
  await click('Add MCP server');
  await fill('Name', 'runner');
  await fill('Command', 'node');
  await fill('Arguments · one per line', 'app.js');
  await click('Add key');
  await fill('Key', 'KEY');
  await fill('Value', 'write-only');
  await click('Save');
  expect(api.createMcp).toHaveBeenCalledWith(
    expect.objectContaining({
      name: 'runner',
      command: 'node',
      args: ['app.js'],
      env: { KEY: 'write-only' },
    }),
  );
  await user.click(screen.getByRole('switch', { name: 'local' }));
  expect(api.updateMcp).toHaveBeenCalledWith('local', { enabled: false });
  await click('Edit');
  expect(((await screen.findByLabelText('Value')) as HTMLInputElement).value).toBe('');
  await click('Save');
  expect(api.updateMcp).toHaveBeenCalledWith(
    'local',
    expect.objectContaining({ env: { TOKEN: '' } }),
  );
  await remove('Delete local');
  expect(api.deleteMcp).toHaveBeenCalledWith('local');
});

it('edits scoped skill content, creates, confirms removal and refreshes discovery', async () => {
  const { api, click, fill, remove } = setup('skills');
  await click('Edit');
  await fill('Content', ' edited');
  await click('Save');
  expect(api.updateSkill).toHaveBeenCalledWith('workspace', 'demo', {
    description: 'Description',
    content: 'Original edited',
  });
  await click('New skill');
  await fill('Name', 'new-skill');
  await fill('Description', 'Test');
  await fill('Content', 'Instructions');
  await click('Save');
  expect(api.createSkill).toHaveBeenCalledWith({
    scope: 'workspace',
    name: 'new-skill',
    description: 'Test',
    content: 'Instructions',
  });
  await remove('Delete demo');
  expect(api.deleteSkill).toHaveBeenCalledWith('workspace', 'demo');
  await click('Rescan');
  expect(api.reloadExtensions).toHaveBeenCalledOnce();
});

it('pins memory edits and destructive confirmations to the selected project', async () => {
  const { api, click, fill, remove } = setup('memory');
  await click('Edit');
  expect(await screen.findByDisplayValue('Original')).toBeTruthy();
  await fill('Content', ' edited');
  await click('Save');
  expect(api.updateMemory).toHaveBeenCalledWith(
    'mem-1',
    expect.objectContaining({ content: 'Original edited' }),
    'p',
  );
  await click('New memory');
  await fill('Name', 'Decision');
  await fill('Description', 'Test');
  await fill('Content', 'Details');
  await click('Save');
  expect(api.createMemory).toHaveBeenCalledWith(
    expect.objectContaining({ content: 'Details' }),
    'p',
  );
  await remove('Delete Reminder');
  expect(api.deleteMemory).toHaveBeenCalledWith('mem-1', 'p');
  await click('Clear all memories');
  await click('Cancel');
  expect(api.clearMemory).not.toHaveBeenCalled();
  await remove('Clear all memories');
  expect(api.clearMemory).toHaveBeenCalledWith('p');
});

it('submits remote headers and keeps the editor open after an error', async () => {
  const { api, click, user, fill } = setup('mcp');
  api.createMcp.mockRejectedValueOnce(new Error('Invalid configuration'));
  await click('Add MCP server');
  await fill('Name', 'remote');
  await click('Transport');
  await user.click(await screen.findByRole('menuitem', { name: 'SSE' }));
  await fill('URL', 'https://example.com/events');
  await click('Add key');
  await fill('Key', 'Authorization');
  await fill('Value', 'Bearer test');
  await click('Save');
  expect(api.createMcp).toHaveBeenCalledWith({
    name: 'remote',
    transport: 'sse',
    enabled: true,
    url: 'https://example.com/events',
    headers: { Authorization: 'Bearer test' },
  });
  expect(screen.getByRole('dialog')).toBeTruthy();
  expect(useToastStore.getState().items.at(-1)?.kind).toBe('error');
});
