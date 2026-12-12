import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, RefreshCw, Trash2 } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { useServer } from '../../app/ServerContext';
import { Button, Dialog } from '../../design-system/primitives';
import { useT } from '../../i18n';
import { useLayoutStore, type IntegrationTab } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import { notifyError, notifySuccess } from '../../stores/toastStore';
import type { McpExtensionSchema, SessionDetailResponse } from '../../transport/generated';
import { DesktopApiError } from '../../transport/http';
import { DocumentEditor, McpEditor, type DocumentTarget } from './IntegrationEditors';
import {
  SettingsGroup,
  SettingsPageHeader,
  SegmentedControl,
  MonochromeSelect,
  MonochromeSwitch,
  SettingsRow,
} from './SettingsControls';

function Message({ children }: { children: ReactNode }) {
  return <p className="px-4 py-6 text-center text-[13px] text-[var(--text-muted)]">{children}</p>;
}

interface Confirmation {
  name: string;
  clear?: boolean;
  remove: () => Promise<void>;
}

export function IntegrationsSection() {
  const t = useT();
  const { client } = useServer();
  const cache = useQueryClient();
  const tab = useLayoutStore((s) => s.integrationTab);
  const open = useLayoutStore((s) => s.openIntegration);
  const active = useLayoutStore((s) => s.activeSessionId);
  const [selection, setSelection] = useState<string>();
  const [mcp, setMcp] = useState<{ item?: McpExtensionSchema }>();
  const [doc, setDoc] = useState<DocumentTarget>();
  const [confirm, setConfirm] = useState<Confirmation>();
  const [busy, setBusy] = useState(false);
  const ext = useQuery({
    queryKey: queryKeys.extensions,
    queryFn: () => client!.getExtensions(),
    enabled: !!client && tab !== 'memory',
  });
  const choices = useQuery({
    queryKey: queryKeys.memory(),
    queryFn: () => client!.listMemory(),
    enabled: !!client && tab === 'memory',
  });
  const projects = choices.data?.projects ?? [];
  const activeProject = active
    ? cache.getQueryData<SessionDetailResponse>(queryKeys.sessionDetail(active))?.session.project_id
    : null;
  const projectId =
    projects.find((p) => p.id === (selection ?? activeProject))?.id ??
    choices.data?.project_id ??
    undefined;
  const useOther = !!projectId && projectId !== choices.data?.project_id;
  const selected = useQuery({
    queryKey: queryKeys.memory(projectId),
    queryFn: () => client!.listMemory(projectId),
    enabled: !!client && tab === 'memory' && useOther,
  });
  const memory = useOther ? selected : choices;
  const query = tab === 'memory' ? memory : ext;
  if (!client) return <Message>{t('settings.integrations.readError')}</Message>;
  const http = client;

  async function run(action: () => Promise<unknown>, message?: string) {
    setBusy(true);
    try {
      await action();
      if (message) {
        setMcp(undefined);
        setDoc(undefined);
        setConfirm(undefined);
        notifySuccess(message);
        if (tab === 'memory') {
          await Promise.all([
            cache.invalidateQueries({ queryKey: ['memory'] }),
            cache.invalidateQueries({ queryKey: queryKeys.projects }),
          ]);
        } else await cache.invalidateQueries({ queryKey: queryKeys.extensions });
      }
    } catch (error) {
      const conflict = error instanceof DesktopApiError && error.status === 409;
      notifyError(
        t('settings.integrations.failed'),
        conflict ? t('settings.integrations.conflict') : error,
      );
    } finally {
      setBusy(false);
    }
  }
  const saved = t('settings.integrations.saved');
  function controls(name: string, edit: () => void, remove: () => Promise<void>) {
    return (
      <div className="flex items-center gap-1">
        <Button size="sm" disabled={busy} onClick={edit}>
          {t('action.edit')}
        </Button>
        <Button
          size="sm"
          variant="icon"
          disabled={busy}
          aria-label={t('action.delete') + ' ' + name}
          onClick={() => setConfirm({ name, remove })}
        >
          <Trash2 size={14} />
        </Button>
      </div>
    );
  }
  const add = (label: string, onClick: () => void) => (
    <Button variant="primary" disabled={busy} onClick={onClick}>
      <Plus size={14} />
      {label}
    </Button>
  );
  const status = (enabled: boolean) =>
    t(enabled ? 'settings.integrations.enabled' : 'settings.integrations.disabled');
  const project = projects.find((p) => p.id === projectId);
  return (
    <>
      <SettingsPageHeader
        title={t('settings.integrations.title')}
        subtitle={t('settings.integrations.subtitle')}
      />
      <div className="mb-5 flex flex-wrap items-center justify-between gap-2">
        <SegmentedControl<IntegrationTab>
          ariaLabel={t('settings.integrations.title')}
          value={tab}
          onChange={open}
          options={[
            { value: 'mcp', label: 'MCP' },
            { value: 'skills', label: t('settings.integrations.skillsTitle') },
            { value: 'memory', label: t('settings.integrations.memory') },
            { value: 'lsp', label: 'LSP' },
          ]}
        />
        <Button
          size="sm"
          disabled={busy || query.isFetching}
          onClick={() =>
            void run(
              async () => {
                if (tab === 'memory') {
                  await cache.invalidateQueries({ queryKey: ['memory'] });
                  return;
                }
                cache.setQueryData(queryKeys.extensions, await http.reloadExtensions());
              },
              tab === 'memory' ? undefined : t('settings.integrations.reloaded'),
            )
          }
        >
          <RefreshCw size={14} />
          {t(
            tab === 'skills'
              ? 'settings.integrations.scan'
              : tab === 'memory'
                ? 'action.refresh'
                : 'settings.integrations.reload',
          )}
        </Button>
      </div>
      {query.isError ? (
        <Message>{t('settings.integrations.readError')}</Message>
      ) : query.isPending ? (
        <Message>{t('settings.integrations.loading')}</Message>
      ) : (
        <>
          {tab === 'mcp' && (
            <>
              <div className="mb-3 flex justify-end">
                {add(t('settings.integrations.addMcp'), () => setMcp({}))}
              </div>
              <SettingsGroup title={t('settings.integrations.mcpTitle')}>
                {!ext.data?.mcp_servers.length && (
                  <Message>{t('settings.integrations.mcpEmpty')}</Message>
                )}
                {ext.data?.mcp_servers.map((item) => (
                  <SettingsRow
                    key={item.name}
                    label={item.name}
                    description={[
                      item.transport,
                      status(item.enabled),
                      item.source === 'external' && t('settings.integrations.external'),
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                    control={
                      <div className="flex items-center gap-3">
                        <MonochromeSwitch
                          checked={item.enabled}
                          disabled={busy || item.source === 'external'}
                          ariaLabel={item.name}
                          onChange={(enabled) =>
                            void run(() => http.updateMcp(item.name, { enabled }), saved)
                          }
                        />
                        {item.source === 'managed' &&
                          controls(
                            item.name,
                            () => setMcp({ item }),
                            () => http.deleteMcp(item.name),
                          )}
                      </div>
                    }
                  />
                ))}
              </SettingsGroup>
            </>
          )}
          {tab === 'skills' && (
            <>
              <div className="mb-3 flex justify-end">
                {add(t('settings.integrations.addSkill'), () =>
                  setDoc({ kind: 'skill', scope: 'workspace' }),
                )}
              </div>
              {(['workspace', 'user'] as const).map((scope) => {
                const items = ext.data?.skills.filter((s) => s.source === scope) ?? [];
                return (
                  <SettingsGroup key={scope} title={t(`settings.integrations.${scope}`)}>
                    {!items.length && <Message>{t('settings.integrations.skillsEmpty')}</Message>}
                    {items.map((item) => (
                      <SettingsRow
                        key={item.name}
                        label={item.name}
                        description={item.description}
                        control={controls(
                          item.name,
                          () =>
                            void run(async () => {
                              const detail = await cache.fetchQuery({
                                queryKey: queryKeys.skillDetail(scope, item.name),
                                queryFn: () => http.getSkill(scope, item.name),
                                staleTime: 0,
                              });
                              setDoc({ kind: 'skill', scope, item: detail });
                            }),
                          () => http.deleteSkill(scope, item.name),
                        )}
                      />
                    ))}
                  </SettingsGroup>
                );
              })}
            </>
          )}
          {tab === 'memory' && (
            <>
              <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
                {project && (
                  <MonochromeSelect
                    ariaLabel={t('settings.integrations.project')}
                    value={project.id}
                    options={projects.map((p) => ({ label: p.name, value: p.id }))}
                    onChange={setSelection}
                    disabled={busy || projects.length < 2}
                  />
                )}
                {add(t('settings.integrations.addMemory'), () =>
                  setDoc({ kind: 'memory', projectId }),
                )}
              </div>
              <SettingsGroup title={t('settings.integrations.memory')}>
                {!memory.data?.memories.length && (
                  <Message>{t('settings.integrations.emptyMemory')}</Message>
                )}
                {memory.data?.memories.map((item) => (
                  <SettingsRow
                    key={item.id}
                    label={item.name}
                    description={[
                      t(`settings.integrations.${item.type}`),
                      new Date(item.updated_at).toLocaleDateString(),
                      item.description,
                    ].join(' · ')}
                    control={controls(
                      item.name,
                      () =>
                        void run(async () => {
                          const detail = await cache.fetchQuery({
                            queryKey: queryKeys.memoryDetail(projectId, item.id),
                            queryFn: () => http.getMemory(item.id, projectId),
                            staleTime: 0,
                          });
                          setDoc({ kind: 'memory', projectId, item: detail });
                        }),
                      () => http.deleteMemory(item.id, projectId),
                    )}
                  />
                ))}
              </SettingsGroup>
              {project && !!memory.data?.memories.length && (
                <div className="space-y-4">
                  <details className="text-xs text-[var(--text-secondary)]">
                    <summary className="cursor-pointer">{t('settings.integrations.index')}</summary>
                    <pre className="mt-3 whitespace-pre-wrap break-words">{memory.data.index}</pre>
                  </details>
                  <Button
                    disabled={busy}
                    onClick={() =>
                      setConfirm({
                        name: project.name,
                        clear: true,
                        remove: () => http.clearMemory(project.id),
                      })
                    }
                  >
                    <Trash2 size={14} />
                    {t('settings.integrations.clear')}
                  </Button>
                </div>
              )}
            </>
          )}
          {tab === 'lsp' && (
            <SettingsGroup title={t('settings.integrations.lspTitle')}>
              {!ext.data?.lsp_servers.length && (
                <Message>{t('settings.integrations.lspEmpty')}</Message>
              )}
              {ext.data?.lsp_servers.map((item) => (
                <SettingsRow
                  key={item.name}
                  label={item.name}
                  description={item.languages.join(', ')}
                  control={<span className="text-xs">{status(item.enabled)}</span>}
                />
              ))}
            </SettingsGroup>
          )}
        </>
      )}
      {mcp && (
        <McpEditor
          busy={busy}
          close={() => setMcp(undefined)}
          item={mcp.item}
          save={(name, body) =>
            void run(
              () => (mcp.item ? http.updateMcp(name, body) : http.createMcp({ name, ...body })),
              saved,
            )
          }
        />
      )}
      {doc && (
        <DocumentEditor
          target={doc}
          busy={busy}
          close={() => setDoc(undefined)}
          saveSkill={({ scope, name, ...body }) =>
            void run(
              () =>
                doc.item
                  ? http.updateSkill(scope, name, body)
                  : http.createSkill({ scope, name, ...body }),
              saved,
            )
          }
          saveMemory={(body) => {
            if (doc.kind === 'memory')
              void run(
                () =>
                  doc.item
                    ? http.updateMemory(doc.item.id, body, doc.projectId)
                    : http.createMemory(body, doc.projectId),
                saved,
              );
          }}
        />
      )}
      {confirm && (
        <Dialog
          open
          title={t(
            confirm.clear
              ? 'settings.integrations.clearConfirm'
              : 'settings.integrations.removeConfirm',
          )}
          description={confirm.name}
          onOpenChange={(value) => {
            if (!value && !busy) setConfirm(undefined);
          }}
        >
          <div className="flex justify-end gap-2">
            <Button disabled={busy} onClick={() => setConfirm(undefined)}>
              {t('action.cancel')}
            </Button>
            <Button
              disabled={busy}
              variant="primary"
              onClick={() => void run(confirm.remove, t('settings.integrations.deleted'))}
            >
              {t('action.delete')}
            </Button>
          </div>
        </Dialog>
      )}
    </>
  );
}
