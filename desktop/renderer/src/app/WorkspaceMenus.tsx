import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ChevronDown, FolderOpen, Layers, Plus, X } from 'lucide-react';
import { Button, PopoverRoot, PopoverContent, PopoverTrigger } from '../design-system/primitives';
import { useT } from '../i18n';
import { useLayoutStore } from '../stores/layoutStore';

import { useSessionContext, unavailable, unavailableLabel } from '../features/worktrees';
import { useWorkspaceDiff } from '../features/workbench/useWorkspaceDiff';
import type { SessionMessageSchema, WorkspaceMetadataResponse } from '../transport/generated';
import { localPath, openLocal, useSwitchWorkspace } from './native';
import { useServer } from './ServerContext';

export function WorkspaceMenu({ name }: { name: string }) {
  const t = useT();
  const { connection } = useServer();
  const change = useSwitchWorkspace();
  const [open, setOpen] = useState(false);
  const recent = useLayoutStore((s) => s.recentWorkspaces);
  return (
    <PopoverRoot open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          aria-label={t('native.recent')}
          className="no-drag flex min-w-0 items-center gap-1 rounded-lg px-2 py-1 font-medium hover:bg-[var(--bg-hover)]"
        >
          <span className="truncate">{name}</span>
          <ChevronDown size={13} />
        </button>
      </PopoverTrigger>
      <PopoverContent side="bottom" align="start" className="neuro-solid w-[340px]">
        <h3 className="mb-2 text-xs font-medium text-[var(--text-muted)]">{t('native.recent')}</h3>
        <div className="max-h-72 overflow-y-auto">
          {recent.map((root) => (
            <div key={root} className="flex items-center rounded-lg hover:bg-[var(--bg-hover)]">
              <button
                className="min-w-0 flex-1 truncate px-2 py-2 text-left text-xs disabled:font-semibold"
                title={root}
                disabled={root === connection?.workspace}
                onClick={() => {
                  setOpen(false);
                  void change(root);
                }}
              >
                {root}
              </button>
              {root !== connection?.workspace && (
                <Button
                  variant="icon"
                  size="sm"
                  aria-label={t('native.remove') + ' ' + root}
                  onClick={() => {
                    useLayoutStore.getState().forgetWorkspace(root);
                    void window.neuroDesktop?.forgetWorkspace?.(root).catch(() => undefined);
                  }}
                >
                  <X size={13} />
                </Button>
              )}
            </div>
          ))}
        </div>
        <button
          className="mt-2 flex w-full items-center gap-2 border-t border-[var(--border-hairline)] px-2 pt-3 text-[13px]"
          onClick={() => {
            setOpen(false);
            void change();
          }}
        >
          <FolderOpen size={15} />
          {t('native.choose')}
        </button>
      </PopoverContent>
    </PopoverRoot>
  );
}

type Source = {
  label: string;
  kind: 'file' | 'attachment' | 'instruction' | 'skill';
  path?: string;
};
export function sessionSources(
  messages: SessionMessageSchema[],
  root: string,
  instructions: string[],
) {
  const result = new Map<string, Source>();
  const add = (row: Source) => result.set(row.path ?? row.kind + row.label, row);
  const file = (value: string, kind: 'file' | 'instruction' = 'file') => {
    const raw = value.replaceAll('\\', '/');
    const prefix = root.replaceAll('\\', '/').replace(/\/+$/, '') + '/';
    const label = raw.startsWith(prefix) ? raw.slice(prefix.length) : raw;
    const target = localPath(root, label);
    if (target) add({ label, kind, path: target });
  };
  for (const message of messages) {
    if (message.role === 'user') {
      for (const a of message.attachments ?? []) add({ label: a.filename, kind: 'attachment' });
      for (const m of message.content.matchAll(/(?:^|\s)@([^\s@]+)/g))
        file(m[1]!.replace(/[.,;，。；]+$/, ''));
    }
    for (const call of message.tool_calls ?? []) {
      if (call.is_error) continue;
      const args = call.arguments;
      if (call.tool_name === 'skill' && typeof args?.name === 'string')
        add({ kind: 'skill', label: args.name });
      if (
        ['read_file', 'edit_file', 'write_file'].includes(call.tool_name) &&
        typeof args?.path === 'string'
      )
        file(args.path);
    }
  }
  for (const label of instructions) file(label, 'instruction');
  return Array.from(result.values());
}

export function SummaryMenu({ workspace }: { workspace?: WorkspaceMetadataResponse }) {
  const t = useT();
  const { connection } = useServer();
  const { session, messages } = useSessionContext();
  const id = useLayoutStore((s) => s.activeSessionId);

  const [open, setOpen] = useState(false);
  const [all, setAll] = useState(false);
  const blocked = unavailable(session);
  const root =
    blocked || (!session && id)
      ? ''
      : (session?.worktree_path ??
        session?.cwd ??
        workspace?.workspace ??
        connection?.workspace ??
        '');
  const repo = (workspace?.git?.root ?? workspace?.workspace ?? connection?.workspace ?? '')
    .split(/[\\/]/)
    .filter(Boolean)
    .pop();
  const branch = session?.worktree_id ? session.worktree_branch : workspace?.git?.branch;
  const diff = useWorkspaceDiff(session, Boolean(session?.worktree_id));
  const files = diff.data?.files ?? [];
  const dirty = files.length > 0;
  const instructions = useQuery({
    queryKey: ['instructions', root],
    enabled: !!root && !!window.neuroDesktop?.workspaceInstructions,
    queryFn: () => window.neuroDesktop!.workspaceInstructions(root),
    staleTime: 30000,
  });
  const sources = useMemo(
    () => sessionSources(messages ?? [], root, instructions.data ?? []),
    [messages, root, instructions.data],
  );
  const layout = useLayoutStore.getState();
  const label = t('summary.title');
  return (
    <PopoverRoot
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        setAll(false);
      }}
    >
      <PopoverTrigger asChild>
        <Button variant="icon" size="sm" className="relative" aria-label={label} title={label}>
          <Layers size={16} />
          {dirty && !blocked && (
            <span
              data-testid="changes-dot"
              className="absolute right-1 top-1 size-1.5 rounded-full bg-current"
            />
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent
        side="bottom"
        align="end"
        alignOffset={-180}
        className="neuro-solid w-[320px] text-[13px]"
      >
        <h3 className="font-semibold">{t('summary.changes')}</h3>
        <button
          disabled={blocked}
          className="my-2 flex w-full flex-wrap items-center gap-1.5 rounded-lg p-1.5 hover:bg-[var(--bg-hover)]"
          onClick={() => {
            setOpen(false);
            layout.setWorkbenchTab('diff');
          }}
        >
          <span className="min-w-0 flex-1 truncate text-left">
            {repo}
            {branch ? ' · ' + branch : workspace?.git ? ' · ' + t('summary.detached') : ''}
          </span>
          {blocked ? (
            <span>{unavailableLabel(t, session?.worktree_unavailable_reason)}</span>
          ) : diff.isError ? (
            <span>{t('summary.unavailable')}</span>
          ) : !diff.data ? (
            '…'
          ) : dirty ? (
            <>
              <span className="text-[var(--diff-add-fg)]">
                +{files.reduce((n, f) => n + f.additions, 0)}
              </span>
              <span className="text-[var(--diff-del-fg)]">
                -{files.reduce((n, f) => n + f.deletions, 0)}
              </span>
              <span>
                {files.length} {t('summary.files')}
              </span>
              {diff.data.scan_limited && <span>{t('summary.partial')}</span>}
            </>
          ) : (
            <span className="text-xs text-[var(--text-muted)]">{t('summary.clean')}</span>
          )}
        </button>
        <div className="flex items-center justify-between border-t border-[var(--border-hairline)] pt-2">
          <h3 className="font-semibold">{t('summary.sources')}</h3>
          <Button
            variant="icon"
            size="sm"
            aria-label={t('summary.add')}
            onClick={() => {
              setOpen(false);
              requestAnimationFrame(() =>
                document.querySelector<HTMLTextAreaElement>('[data-composer-input]')?.focus(),
              );
            }}
          >
            <Plus size={15} />
          </Button>
        </div>
        <div className="max-h-[40vh] overflow-y-auto">
          {sources.length === 0 && (
            <p className="py-2 text-xs text-[var(--text-muted)]">{t('summary.empty')}</p>
          )}
          {(all ? sources : sources.slice(0, 5)).map((source) => (
            <button
              type="button"
              key={source.path ?? source.kind + source.label}
              title={source.label}
              disabled={!source.path}
              className="flex w-full items-center gap-2 rounded-lg px-1.5 py-1.5 text-left enabled:hover:bg-[var(--bg-hover)]"
              onClick={() => {
                if (source.path) void openLocal(source.path);
              }}
            >
              <span className="flex-1 truncate">{source.label}</span>
              <span className="text-xs text-[var(--text-muted)]">
                {t(`summary.${source.kind}`)}
              </span>
            </button>
          ))}
        </div>
        {sources.length > 5 && (
          <button className="mt-2 px-1.5 text-xs font-medium" onClick={() => setAll(!all)}>
            {t(all ? 'summary.less' : 'summary.all')}
          </button>
        )}
      </PopoverContent>
    </PopoverRoot>
  );
}
