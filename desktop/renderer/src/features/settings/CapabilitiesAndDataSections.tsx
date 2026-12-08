import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Check,
  ChevronDown,
  ChevronRight,
  Code2,
  Copy,
  Download,
  Minimize2,
  Plug,
  Plus,
  RefreshCw,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { useState } from 'react';
import { useServer } from '../../app/ServerContext';
import { Button } from '../../design-system/primitives';
import { useT } from '../../i18n';
import { useLayoutStore } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import { notifyError, notifySuccess } from '../../stores/toastStore';
import type {
  CreatePermissionRuleRequest,
  SettingsResponse,
  UpdateSettingsRequest,
} from '../../transport/generated';
import {
  MonochromeSelect,
  MonochromeSwitch,
  SettingsGroup,
  SettingsPageHeader,
  SettingsRow,
} from './SettingsControls';

export function ToolsSafetySection({
  settings,
  onUpdateSettings,
  isSaving,
}: {
  settings: SettingsResponse | null;
  onUpdateSettings: (patch: UpdateSettingsRequest) => void;
  isSaving: boolean;
}) {
  const { client } = useServer();
  const queryClient = useQueryClient();
  const t = useT();

  const [effect, setEffect] = useState<CreatePermissionRuleRequest['effect']>('allow');
  const [pattern, setPattern] = useState('');
  const [pathPattern, setPathPattern] = useState('');

  const addRuleMutation = useMutation({
    mutationFn: async () => {
      if (!client) throw new Error('Server unavailable');
      return client.addPermissionRule({
        effect,
        pattern: pattern.trim(),
        path_pattern: pathPattern.trim() || null,
      });
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(queryKeys.settings, updated);
      setPattern('');
      setPathPattern('');
      notifySuccess('Permission rule added');
    },
    onError: (error) => notifyError('Failed to add permission rule', error),
  });

  const deleteRuleMutation = useMutation({
    mutationFn: async (index: number) => {
      if (!client) throw new Error('Server unavailable');
      return client.deletePermissionRule(index);
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(queryKeys.settings, updated);
      notifySuccess('Permission rule removed');
    },
    onError: (error) => notifyError('Failed to delete permission rule', error),
  });

  const rules = settings?.permission_rules ?? [];
  const webSearchMode = settings?.web_search_mode ?? 'auto';
  const webFetchMode = settings?.web_fetch_mode ?? 'auto';

  return (
    <div>
      <SettingsPageHeader
        title={t('settings.tools.title')}
        subtitle={t('settings.tools.subtitle')}
      />

      <SettingsGroup title={t('settings.tools.permissionRules')}>
        <div className="space-y-3 p-4">
          <p style={{ fontSize: 'var(--font-helper)', color: 'var(--text-secondary)' }}>
            {t('settings.tools.permissionRulesDesc')}
          </p>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (pattern.trim()) addRuleMutation.mutate();
            }}
            className="flex flex-wrap items-center gap-2"
          >
            <MonochromeSelect
              ariaLabel="Rule effect"
              value={effect}
              options={[
                { value: 'allow', label: 'ALLOW' },
                { value: 'ask', label: 'ASK' },
                { value: 'deny', label: 'DENY' },
              ]}
              onChange={setEffect}
            />
            <input
              value={pattern}
              onChange={(e) => setPattern(e.target.value)}
              placeholder={t('settings.tools.rulePatternPlaceholder')}
              className="min-w-[200px] flex-1 rounded-xl border px-3 py-1.5 font-mono text-[13px] outline-none"
              style={{
                borderColor: 'var(--border-subtle)',
                backgroundColor: 'var(--bg-surface-subtle)',
              }}
            />
            <input
              value={pathPattern}
              onChange={(e) => setPathPattern(e.target.value)}
              placeholder={t('settings.tools.rulePathPlaceholder')}
              className="w-44 rounded-xl border px-3 py-1.5 font-mono text-[13px] outline-none"
              style={{
                borderColor: 'var(--border-subtle)',
                backgroundColor: 'var(--bg-surface-subtle)',
              }}
            />
            <Button
              variant="primary"
              size="md"
              type="submit"
              disabled={!pattern.trim() || addRuleMutation.isPending}
            >
              <Plus className="h-3.5 w-3.5" />
              {t('action.add')}
            </Button>
          </form>

          {rules.length === 0 ? (
            <div
              className="rounded-xl py-4 text-center text-[13px]"
              style={{
                backgroundColor: 'var(--bg-surface-subtle)',
                color: 'var(--text-muted)',
              }}
            >
              {t('settings.tools.noRules')}
            </div>
          ) : (
            <div className="space-y-1.5 pt-1">
              {rules.map((rule) => (
                <div
                  key={`${rule.index}-${rule.effect}-${rule.pattern}`}
                  className="flex items-center justify-between gap-2 rounded-xl px-3 py-2"
                  style={{ backgroundColor: 'var(--bg-surface-subtle)' }}
                >
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <span
                      className="rounded-full px-2 py-0.5 font-mono text-[11px] font-semibold uppercase"
                      style={{
                        backgroundColor:
                          rule.effect === 'deny'
                            ? 'var(--accent-solid)'
                            : 'var(--bg-surface-soft)',
                        color:
                          rule.effect === 'deny'
                            ? 'var(--accent-solid-fg)'
                            : 'var(--text-primary)',
                      }}
                    >
                      {rule.effect}
                    </span>
                    <span className="truncate font-mono text-[13px]">{rule.pattern}</span>
                    {rule.path_pattern ? (
                      <span
                        className="truncate font-mono text-[12px]"
                        style={{ color: 'var(--text-muted)' }}
                      >
                        [{rule.path_pattern}]
                      </span>
                    ) : null}
                  </div>
                  {rule.editable !== false ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={`Remove rule ${rule.pattern}`}
                      disabled={deleteRuleMutation.isPending}
                      onClick={() => deleteRuleMutation.mutate(rule.index)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  ) : (
                    <span className="text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                      {t('settings.tools.readOnlyRule')}
                    </span>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </SettingsGroup>

      <SettingsGroup>
        <SettingsRow
          label={t('settings.tools.webSearch')}
          description={t('settings.tools.webSearchDesc')}
          control={
            <MonochromeSelect
              ariaLabel={t('settings.tools.webSearch')}
              value={webSearchMode}
              disabled={isSaving}
              options={[
                { value: 'disabled', label: 'Off (disabled)' },
                { value: 'auto', label: 'Auto' },
                { value: 'inline', label: 'Inline' },
                { value: 'sidecar', label: 'Sidecar' },
              ]}
              onChange={(next) => onUpdateSettings({ web_search_mode: next })}
            />
          }
        />

        <SettingsRow
          label={t('settings.tools.webFetch')}
          description={t('settings.tools.webFetchDesc')}
          control={
            <MonochromeSelect
              ariaLabel={t('settings.tools.webFetch')}
              value={webFetchMode}
              disabled={isSaving}
              options={[
                { value: 'disabled', label: 'Off (disabled)' },
                { value: 'auto', label: 'Auto' },
                { value: 'local', label: 'Local' },
                { value: 'inline', label: 'Inline' },
              ]}
              onChange={(next) => onUpdateSettings({ web_fetch_mode: next })}
            />
          }
        />
      </SettingsGroup>
    </div>
  );
}

export function IntegrationsSection() {
  const { client } = useServer();
  const t = useT();
  const [expandedSkill, setExpandedSkill] = useState<string | null>(null);

  const extensionsQuery = useQuery({
    queryKey: queryKeys.extensions,
    queryFn: async () => {
      if (!client) return null;
      return client.getExtensions();
    },
    enabled: Boolean(client),
  });

  const mcp = extensionsQuery.data?.mcp_servers ?? [];
  const skills = extensionsQuery.data?.skills ?? [];
  const lsp = extensionsQuery.data?.lsp_servers ?? [];

  return (
    <div>
      <div className="mb-7 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 flex-1">
          <h1
            className="font-semibold tracking-[-0.02em]"
            style={{ fontSize: 'var(--font-settings-title)', lineHeight: 1.25 }}
          >
            {t('settings.integrations.title')}
          </h1>
          <p
            className="mt-1.5"
            style={{
              fontSize: 'var(--font-helper)',
              color: 'var(--text-secondary)',
              lineHeight: 1.55,
            }}
          >
            {t('settings.integrations.subtitle')}
          </p>
        </div>
        <Button
          variant="secondary"
          size="md"
          onClick={() => void extensionsQuery.refetch()}
          disabled={extensionsQuery.isFetching}
        >
          <RefreshCw
            className={`h-3.5 w-3.5 ${extensionsQuery.isFetching ? 'animate-spin' : ''}`}
          />
          {t('action.refresh')}
        </Button>
      </div>

      {/* MCP Servers */}
      <SettingsGroup title={t('settings.integrations.mcpTitle')}>
        {mcp.length === 0 ? (
          <div className="p-4 text-[13.5px]" style={{ color: 'var(--text-muted)' }}>
            {t('settings.integrations.mcpEmpty')}
          </div>
        ) : (
          mcp.map((server) => (
            <div key={server.name} className="flex items-center justify-between gap-3 px-4 py-3">
              <div className="flex min-w-0 items-center gap-2.5">
                <Plug className="h-4 w-4 shrink-0" style={{ color: 'var(--text-secondary)' }} />
                <div className="min-w-0">
                  <div className="truncate text-[14px] font-medium">{server.name}</div>
                  <div className="font-mono text-[12px]" style={{ color: 'var(--text-muted)' }}>
                    {server.transport}
                  </div>
                </div>
              </div>
              <span
                className="rounded-full px-2.5 py-0.5 text-xs"
                style={{
                  backgroundColor: 'var(--bg-surface-soft)',
                  color: server.enabled ? 'var(--text-primary)' : 'var(--text-muted)',
                }}
              >
                {server.status}
              </span>
            </div>
          ))
        )}
      </SettingsGroup>

      {/* Skills */}
      <SettingsGroup title={t('settings.integrations.skillsTitle')}>
        {skills.length === 0 ? (
          <div className="p-4 text-[13.5px]" style={{ color: 'var(--text-muted)' }}>
            {t('settings.integrations.skillsEmpty')}
          </div>
        ) : (
          skills.map((skill) => {
            const key = `${skill.source}:${skill.name}`;
            const open = expandedSkill === key;
            return (
              <div key={key} className="px-4 py-3">
                <button
                  type="button"
                  onClick={() => setExpandedSkill(open ? null : key)}
                  className="flex w-full cursor-pointer items-center justify-between gap-3 text-left"
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    <Sparkles
                      className="h-4 w-4 shrink-0"
                      style={{ color: 'var(--text-secondary)' }}
                    />
                    <span className="truncate text-[14px] font-medium">{skill.name}</span>
                    <span
                      className="rounded-full px-2 py-0.5 text-[11px]"
                      style={{
                        backgroundColor: 'var(--bg-surface-soft)',
                        color: 'var(--text-muted)',
                      }}
                    >
                      {skill.source}
                    </span>
                  </div>
                  {open ? (
                    <ChevronDown className="h-4 w-4 shrink-0" style={{ color: 'var(--text-muted)' }} />
                  ) : (
                    <ChevronRight className="h-4 w-4 shrink-0" style={{ color: 'var(--text-muted)' }} />
                  )}
                </button>
                {open ? (
                  <div className="mt-2.5 pl-6.5 space-y-1.5">
                    <p
                      className="leading-relaxed"
                      style={{ fontSize: 'var(--font-helper)', color: 'var(--text-secondary)' }}
                    >
                      {skill.description}
                    </p>
                    <p className="font-mono text-[12px]" style={{ color: 'var(--text-muted)' }}>
                      {skill.location}
                    </p>
                  </div>
                ) : null}
              </div>
            );
          })
        )}
      </SettingsGroup>

      {/* LSP Servers */}
      <SettingsGroup title={t('settings.integrations.lspTitle')}>
        {lsp.length === 0 ? (
          <div className="p-4 text-[13.5px]" style={{ color: 'var(--text-muted)' }}>
            {t('settings.integrations.lspEmpty')}
          </div>
        ) : (
          lsp.map((server) => (
            <div key={server.name} className="flex items-center justify-between gap-3 px-4 py-3">
              <div className="flex min-w-0 items-center gap-2.5">
                <Code2 className="h-4 w-4 shrink-0" style={{ color: 'var(--text-secondary)' }} />
                <div className="min-w-0">
                  <div className="truncate text-[14px] font-medium">{server.name}</div>
                  <div className="font-mono text-[12px]" style={{ color: 'var(--text-muted)' }}>
                    {server.languages.join(', ')}
                  </div>
                </div>
              </div>
              <span
                className="rounded-full px-2.5 py-0.5 text-xs"
                style={{
                  backgroundColor: 'var(--bg-surface-soft)',
                  color: server.enabled ? 'var(--text-primary)' : 'var(--text-muted)',
                }}
              >
                {server.status}
              </span>
            </div>
          ))
        )}
      </SettingsGroup>
    </div>
  );
}

export function DataSessionsSection({
  settings,
  onUpdateSettings,
  isSaving,
}: {
  settings: SettingsResponse | null;
  onUpdateSettings: (patch: UpdateSettingsRequest) => void;
  isSaving: boolean;
}) {
  const { client } = useServer();
  const queryClient = useQueryClient();
  const activeSessionId = useLayoutStore((s) => s.activeSessionId);
  const t = useT();
  const [copiedPath, setCopiedPath] = useState(false);

  const compactMutation = useMutation({
    mutationFn: async () => {
      if (!client || !activeSessionId) throw new Error('No active conversation selected');
      return client.compactSession(activeSessionId);
    },
    onSuccess: (res) => {
      if (activeSessionId) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.sessionDetail(activeSessionId) });
      }
      notifySuccess(res.compacted ? 'Session compacted' : 'Compaction skipped', res.reason ?? undefined);
    },
    onError: (error) => notifyError('Failed to compact session', error),
  });

  const handleExportSession = async () => {
    if (!client || !activeSessionId) return;
    try {
      const detail = await client.getSessionDetail(activeSessionId);
      const blob = new Blob([JSON.stringify(detail, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `neuro-session-${activeSessionId.slice(0, 8)}.json`;
      anchor.click();
      URL.revokeObjectURL(url);
      notifySuccess('Session exported', anchor.download);
    } catch (error) {
      notifyError('Failed to export session', error);
    }
  };

  const stateDir = settings?.state_dir || '~/.neuro-code';
  const memoryEnabled = settings?.project_memory_enabled ?? true;

  return (
    <div>
      <SettingsPageHeader
        title={t('settings.data.title')}
        subtitle={t('settings.data.subtitle')}
      />

      <SettingsGroup>
        <SettingsRow
          label={t('settings.data.stateDir')}
          description={stateDir}
          control={
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                void navigator.clipboard?.writeText(stateDir);
                setCopiedPath(true);
                setTimeout(() => setCopiedPath(false), 1500);
              }}
            >
              {copiedPath ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
              {copiedPath ? t('action.copied') : t('action.copy')}
            </Button>
          }
        />

        <SettingsRow
          label={t('settings.data.projectMemory')}
          description={t('settings.data.projectMemoryDesc')}
          control={
            <MonochromeSwitch
              ariaLabel={t('settings.data.projectMemory')}
              checked={memoryEnabled}
              disabled={isSaving}
              onChange={(enabled) => onUpdateSettings({ project_memory_enabled: enabled })}
            />
          }
        />

        <SettingsRow
          label={t('settings.data.currentSession')}
          description={
            activeSessionId
              ? t('settings.data.currentSessionDesc')
              : t('settings.data.noActiveSession')
          }
          control={
            <div className="flex items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                disabled={!activeSessionId || compactMutation.isPending}
                onClick={() => compactMutation.mutate()}
              >
                <Minimize2 className="h-3.5 w-3.5" />
                {compactMutation.isPending ? t('composer.compacting') : t('composer.compactNow')}
              </Button>
              <Button
                variant="secondary"
                size="sm"
                disabled={!activeSessionId}
                onClick={() => void handleExportSession()}
              >
                <Download className="h-3.5 w-3.5" />
                {t('settings.data.exportJson')}
              </Button>
            </div>
          }
        />
      </SettingsGroup>
    </div>
  );
}

export function ShortcutsSection() {
  const { connection } = useServer();
  const t = useT();
  const mod = connection?.platform === 'darwin' ? '⌘' : 'Ctrl';

  const shortcuts: Array<{ label: string; keys: string[] }> = [
    { label: t('shortcut.search'), keys: [mod, 'K'] },
    { label: t('shortcut.settings'), keys: [mod, ','] },
    { label: t('shortcut.toggleSidebar'), keys: [mod, 'B'] },
    { label: t('shortcut.toggleWorkbench'), keys: [mod, 'J'] },
    { label: t('shortcut.newConversation'), keys: [mod, 'N'] },
    { label: t('shortcut.send'), keys: ['Enter'] },
    { label: t('shortcut.newline'), keys: ['Shift', 'Enter'] },
    { label: t('shortcut.escape'), keys: ['Esc'] },
  ];

  return (
    <div>
      <SettingsPageHeader
        title={t('settings.shortcuts.title')}
        subtitle={t('settings.shortcuts.subtitle')}
      />

      <SettingsGroup>
        {shortcuts.map((row) => (
          <div key={row.label} className="flex items-center justify-between gap-4 px-4 py-3">
            <span className="text-[14px]">{row.label}</span>
            <div className="flex items-center gap-1">
              {row.keys.map((key) => (
                <kbd
                  key={key}
                  className="rounded-lg border px-2 py-0.5 font-mono text-xs font-medium"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    backgroundColor: 'var(--bg-surface-subtle)',
                    color: 'var(--text-primary)',
                  }}
                >
                  {key}
                </kbd>
              ))}
            </div>
          </div>
        ))}
      </SettingsGroup>
    </div>
  );
}
