import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useServer } from '../app/ServerContext';
import { Button, Dialog } from '../design-system/primitives';
import { useT } from '../i18n';
import { useLayoutStore } from '../stores/layoutStore';
import { queryKeys } from '../stores/queryClient';
import { notifyError, notifySuccess } from '../stores/toastStore';
import { DesktopApiError } from '../transport/http';
import type { SessionSummarySchema, WorktreeSummarySchema } from '../transport/generated';

export function useWorktrees() {
  const { client } = useServer();
  return useQuery({
    queryKey: queryKeys.worktrees,
    queryFn: () => client!.listWorktrees(),
    enabled: Boolean(client),
    refetchOnWindowFocus: 'always',
  });
}

// A session list can arrive before Git reconciliation finishes. Prefer the live
// checkout metadata shared by the composer, sidebar and workbench.
export function withWorktree(session: SessionSummarySchema, trees?: WorktreeSummarySchema[]) {
  if (!session.worktree_id || session.worktree_state === 'removed') return session;
  const tree = trees?.find((item) => item.worktree_id === session.worktree_id);
  return tree
    ? {
        ...session,
        worktree_branch: tree.branch,
        worktree_state: tree.state,
        worktree_unavailable_reason: tree.unavailable_reason,
      }
    : session;
}

export function unavailableLabel(
  t: ReturnType<typeof useT>,
  reason: SessionSummarySchema['worktree_unavailable_reason'],
) {
  switch (reason) {
    case 'directory_missing':
      return t('worktree.missing');
    case 'removed':
      return t('worktree.removed');
    case 'identity_mismatch':
      return t('worktree.identity');
    default:
      return t('worktree.gitError');
  }
}

export function creationError(t: ReturnType<typeof useT>, error: unknown) {
  if (error instanceof DesktopApiError && error.code === 'worktree_branch_conflict') {
    const name = error.detail?.conflicting_branch;
    return t('worktree.branchConflict') + (typeof name === 'string' ? ' · ' + name : '');
  }
  return error;
}

export function useActiveSession() {
  return useSessionContext().session;
}

export function useSessionContext() {
  const { client } = useServer();
  const id = useLayoutStore((s) => s.activeSessionId);
  const trees = useWorktrees();
  const session = useQuery({
    queryKey: queryKeys.sessionDetail(id ?? '__none__'),
    queryFn: () => client!.getSessionDetail(id!),
    enabled: Boolean(client && id),
  }).data;
  return {session:session && withWorktree(session.session, trees.data?.worktrees), messages:session?.messages};
}

export function unavailable(session?: SessionSummarySchema) {
  return session?.execution_mode === 'worktree' && session.worktree_state !== 'ready';
}

export interface CleanupTarget {
  id: string;
  branch: string;
}

export function CleanupDialog({ target, close }: { target: CleanupTarget; close: () => void }) {
  const t = useT();
  const { client } = useServer();
  const cache = useQueryClient();
  const [dirty, setDirty] = useState(false);
  const remove = useMutation({
    mutationFn: () => client!.deleteWorktree(target.id, dirty),
    onError(error) {
      if (
        error instanceof DesktopApiError &&
        error.status === 409 &&
        error.code === 'worktree_dirty'
      ) {
        setDirty(true);
        return;
      }
      notifyError(
        t('worktree.failed'),
        error instanceof DesktopApiError && error.code === 'turn_in_progress'
          ? t('worktree.busy')
          : error,
      );
      close();
    },
    onSuccess() {
      for (const key of [
        queryKeys.terminals,
        queryKeys.worktrees,
        ['sessions'],
        ['session-detail'],
        ['session-diff'],
        ['session-undo'],
      ]) {
        void cache.invalidateQueries({ queryKey: key });
      }
      notifySuccess(t('worktree.removed'));
      close();
    },
  });

  return (
    <Dialog
      open
      title={t('worktree.cleanup')}
      description={dirty ? t('worktree.dirty') : t('worktree.confirm')}
      onOpenChange={(open) => {
        if (!open && !remove.isPending) close();
      }}
    >
      <p className="mb-4 break-all font-mono text-xs">{target.branch}</p>
      <div className="flex justify-end gap-2">
        <Button variant="secondary" size="sm" disabled={remove.isPending} onClick={close}>
          {t('action.cancel')}
        </Button>
        <Button
          key={String(dirty)}
          variant="primary"
          size="sm"
          disabled={!client || remove.isPending}
          onClick={() => remove.mutate()}
        >
          {dirty ? t('worktree.discard') : t('worktree.cleanup')}
        </Button>
      </div>
    </Dialog>
  );
}
