import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { RefreshCw, RotateCcw } from 'lucide-react';
import { useState } from 'react';
import {
  CleanupDialog,
  type CleanupTarget,
  unavailable,
  unavailableLabel,
  useActiveSession,
} from '../worktrees';
import { useServer } from '../../app/ServerContext';
import { Button, Dialog } from '../../design-system/primitives';
import { useT } from '../../i18n';
import { useLayoutStore } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import { EMPTY_SESSION_STREAM, useStreamStore } from '../../stores/streamStore';
import { DesktopApiError } from '../../transport/http';
import { notifyError, notifySuccess } from '../../stores/toastStore';

function UnifiedDiffView({ diffText, emptyText }: { diffText: string; emptyText: string }) {
  if (!diffText.trim()) {
    return (
      <p className="py-10 text-center text-[13px]" style={{ color: 'var(--text-muted)' }}>
        {emptyText}
      </p>
    );
  }
  const lines = diffText.split('\n');
  return (
    <pre
      className="m-0 overflow-x-auto font-mono leading-[1.6]"
      style={{ fontSize: 'var(--font-code)' }}
    >
      {lines.map((line, idx) => {
        let bg = 'transparent';
        let fg = 'var(--text-primary)';
        if (line.startsWith('+') && !line.startsWith('+++')) {
          bg = 'var(--diff-add-bg)';
          fg = 'var(--diff-add-fg)';
        } else if (line.startsWith('-') && !line.startsWith('---')) {
          bg = 'var(--diff-del-bg)';
          fg = 'var(--diff-del-fg)';
        } else if (line.startsWith('@@') || line.startsWith('diff --git')) {
          fg = 'var(--text-muted)';
        }
        return (
          <div key={idx} className="whitespace-pre px-3" style={{ backgroundColor: bg, color: fg }}>
            {line || ' '}
          </div>
        );
      })}
    </pre>
  );
}

function ApplyDialog({ target, close }: { target: CleanupTarget; close: () => void }) {
  const t = useT();
  const { client } = useServer();
  const cache = useQueryClient();
  const apply = useMutation({
    mutationFn: () => client!.applyWorktree(target.id),
    onSuccess: (result) => {
      if (result.applied) {
        for (const key of [queryKeys.git, queryKeys.workspace, ['session-diff']]) {
          void cache.invalidateQueries({ queryKey: key });
        }
      }
    },
  });
  const error = apply.error;
  const conflict = error instanceof DesktopApiError && error.code === 'worktree_apply_conflict';
  const paths = conflict ? error.detail?.conflicting_files : apply.data?.files;
  const message = conflict
    ? t('worktree.conflict')
    : error instanceof DesktopApiError && error.code === 'turn_in_progress'
      ? t('worktree.busy')
      : error
        ? t('worktree.applyFailed')
        : apply.data
          ? apply.data.applied
            ? t('worktree.applied')
            : t('worktree.noChanges')
          : t('worktree.applyConfirm');
  return (
    <Dialog
      open
      title={t('worktree.apply')}
      description={message}
      onOpenChange={(open) => {
        if (!open && !apply.isPending) close();
      }}
    >
      <p className="break-all font-mono text-xs">{target.branch}</p>
      {Array.isArray(paths) && (
        <ul className="mt-2 max-h-48 overflow-y-auto break-all font-mono text-xs">
          {paths.map((path) => (
            <li key={path}>{path}</li>
          ))}
        </ul>
      )}
      <div className="mt-4 flex justify-end gap-2">
        <Button size="sm" variant="secondary" onClick={close} disabled={apply.isPending}>
          {error || apply.data ? t('action.close') : t('action.cancel')}
        </Button>
        {!error && !apply.data && (
          <Button
            size="sm"
            variant="primary"
            onClick={() => apply.mutate()}
            disabled={!client || apply.isPending}
          >
            {t('worktree.apply')}
          </Button>
        )}
      </div>
    </Dialog>
  );
}

export function DiffTab() {
  const { client } = useServer();
  const queryClient = useQueryClient();
  const t = useT();
  const session = useActiveSession();
  const [apply, setApply] = useState<CleanupTarget | null>(null);
  const [scope, setScope] = useState<'baseline' | 'working'>('baseline');
  const baseline = Boolean(session?.worktree_id && scope === 'baseline');
  const [cleanup, setCleanup] = useState<CleanupTarget | null>(null);
  const activeSessionId = useLayoutStore((s) => s.activeSessionId);
  const stream = useStreamStore((s) =>
    activeSessionId ? (s.sessions[activeSessionId] ?? EMPTY_SESSION_STREAM) : EMPTY_SESSION_STREAM,
  );

  const diffQuery = useQuery({
    queryKey: activeSessionId
      ? [...queryKeys.diff(activeSessionId), baseline ? 'baseline' : 'working']
      : queryKeys.git,
    queryFn: async () => {
      if (!client) return null;
      if (activeSessionId) {
        return baseline
          ? client.getSessionDiff(activeSessionId, 'baseline')
          : client.getSessionDiff(activeSessionId);
      }
      const git = await client.getWorkspaceGit('all');
      const combined = [git.staged_diff?.text, git.unstaged_diff?.text].filter(Boolean).join('\n');
      return {
        session_id: '',
        files: (git.status?.entries ?? []).map((entry) => ({
          path: entry.path,
          status:
            entry.kind === 'untracked' || entry.xy.includes('A')
              ? ('created' as const)
              : entry.xy.includes('D')
                ? ('deleted' as const)
                : ('modified' as const),
          additions: 0,
          deletions: 0,
        })),
        unified_diff: combined,
      };
    },
    enabled: Boolean(client && (!activeSessionId || session) && !unavailable(session)),
  });

  const undoQuery = useQuery({
    queryKey: queryKeys.undo(activeSessionId ?? '__none__'),
    queryFn: async () => {
      if (!client || !activeSessionId) return null;
      return client.getSessionUndo(activeSessionId);
    },
    enabled: Boolean(client && activeSessionId && !unavailable(session)),
  });

  const undoMutation = useMutation({
    mutationFn: async (sessionId: string) => {
      if (!client) throw new Error('Server unavailable');
      return client.executeSessionUndo(sessionId);
    },
    onSuccess: (res, sessionId) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.worktrees });
      void queryClient.invalidateQueries({ queryKey: queryKeys.diff(sessionId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.undo(sessionId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.workspace });
      if (res.rolled_back) {
        notifySuccess('Workspace rolled back to previous checkpoint');
      } else {
        notifyError('Rollback unavailable', res.reason ?? undefined);
      }
    },
    onError: (error) => notifyError('Undo rollback failed', error),
  });

  const undoAvailable =
    stream.liveUndoState !== null
      ? stream.liveUndoState.available
      : Boolean(undoQuery.data?.available);
  const canUndo =
    Boolean(activeSessionId) && undoAvailable && !stream.isStreaming && !undoMutation.isPending;

  if (unavailable(session))
    return (
      <p className="p-4 text-sm">
        {session?.worktree_branch} · {unavailableLabel(t, session?.worktree_unavailable_reason)}
      </p>
    );

  const files = diffQuery.data?.files ?? [];
  const unifiedDiff = diffQuery.data?.unified_diff ?? '';

  return (
    <div className="flex h-full flex-col">
      {session?.worktree_id && (
        <div className="space-y-2 border-b border-[var(--border-hairline)] px-3 py-2 text-xs text-[var(--text-secondary)]">
          <div className="truncate font-medium" title={session.worktree_path ?? session.cwd}>
            {t('worktree.name')} · {session.worktree_branch ?? 'HEAD'}
          </div>
          <div className="flex flex-wrap items-center gap-1">
            <Button
              size="sm"
              variant="secondary"
              disabled={stream.isStreaming || undoMutation.isPending}
              onClick={() =>
                setApply({
                  id: session.worktree_id!,
                  branch: session.worktree_branch ?? session.cwd,
                })
              }
            >
              {t('worktree.apply')}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={!window.neuroDesktop?.openPath}
              onClick={() =>
                void window.neuroDesktop
                  ?.openPath(session.worktree_path ?? session.cwd)
                  .catch((error) => notifyError(t('worktree.folderFailed'), error))
              }
            >
              {t('worktree.folder')}
            </Button>
            {!stream.isStreaming && (
              <Button
                size="sm"
                variant="ghost"
                disabled={undoMutation.isPending}
                onClick={() =>
                  setCleanup({
                    id: session.worktree_id!,
                    branch: session.worktree_branch ?? session.cwd,
                  })
                }
              >
                {t('worktree.cleanup')}
              </Button>
            )}
          </div>
          <div className="neuro-acrylic-card inline-flex rounded-full p-0.5">
            {(['baseline', 'working'] as const).map((view) => (
              <button
                type="button"
                key={view}
                onClick={() => setScope(view)}
                aria-pressed={scope === view}
                className="rounded-full px-2.5 py-1 aria-pressed:bg-[var(--bg-active-nav)] aria-pressed:text-[var(--text-primary)]"
              >
                {view === 'baseline' ? t('worktree.baseline') : t('worktree.working')}
              </button>
            ))}
          </div>
        </div>
      )}
      {apply && <ApplyDialog target={apply} close={() => setApply(null)} />}
      {cleanup && <CleanupDialog target={cleanup} close={() => setCleanup(null)} />}
      <div
        className="flex items-center justify-between border-b px-3.5 py-2.5"
        style={{ borderColor: 'var(--border-hairline)' }}
      >
        <span className="tabular-nums text-[13px]" style={{ color: 'var(--text-secondary)' }}>
          {files.length} {files.length === 1 ? t('diff.fileSingular') : t('diff.filePlural')}
        </span>
        <div className="flex items-center gap-1.5">
          <Button
            variant="ghost"
            size="sm"
            aria-label={t('action.refresh')}
            onClick={() => {
              void diffQuery.refetch();
              if (session?.worktree_id)
                void queryClient.invalidateQueries({ queryKey: queryKeys.worktrees });
            }}
            disabled={diffQuery.isFetching}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${diffQuery.isFetching ? 'animate-spin' : ''}`} />
          </Button>
          <Button
            variant="secondary"
            size="sm"
            disabled={!canUndo}
            onClick={() => activeSessionId && undoMutation.mutate(activeSessionId)}
          >
            <RotateCcw className="h-3.5 w-3.5" />
            {undoMutation.isPending ? t('workbench.rollingBack') : t('workbench.undo')}
          </Button>
        </div>
      </div>

      {files.length > 0 ? (
        <div
          className="max-h-40 space-y-1 overflow-y-auto border-b px-3 py-2"
          style={{ borderColor: 'var(--border-hairline)' }}
        >
          {files.map((file) => (
            <div key={file.path} className="flex items-center justify-between gap-2 text-[13px]">
              <span className="truncate font-mono">{file.path}</span>
              <span
                className="shrink-0 rounded-full px-2 py-0.5 text-[11px] uppercase"
                style={{
                  backgroundColor: 'var(--bg-surface-soft)',
                  color: 'var(--text-secondary)',
                }}
              >
                {baseline ? '+' + file.additions + ' -' + file.deletions : file.status}
              </span>
            </div>
          ))}
        </div>
      ) : null}

      <div className="min-h-0 flex-1 overflow-auto py-2">
        {baseline &&
          diffQuery.data &&
          'scan_limited' in diffQuery.data &&
          diffQuery.data.scan_limited && <p className="px-3 text-xs">{t('worktree.truncated')}</p>}
        {diffQuery.error ? (
          <p role="alert" className="p-3 text-xs">
            {diffQuery.error.message}
          </p>
        ) : (
          <UnifiedDiffView
            diffText={unifiedDiff}
            emptyText={baseline ? t('worktree.noChanges') : t('workbench.cleanWorkingTree')}
          />
        )}
      </div>
    </div>
  );
}
