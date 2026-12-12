import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useServer } from '../app/ServerContext';
import { Button, Dialog } from '../design-system/primitives';
import { useT } from '../i18n';
import { useLayoutStore } from '../stores/layoutStore';
import { queryKeys } from '../stores/queryClient';
import { notifyError, notifySuccess } from '../stores/toastStore';
import { DesktopApiError } from '../transport/http';
import type { SessionSummarySchema } from '../transport/generated';

export function useWorktrees() {
  const { client } = useServer();
  return useQuery({
    queryKey: queryKeys.worktrees,
    queryFn: () => client!.listWorktrees(),
    enabled: Boolean(client),
  });
}

export function useActiveSession() {
  const { client } = useServer();
  const id = useLayoutStore((s) => s.activeSessionId);
  return useQuery({
    queryKey: queryKeys.sessionDetail(id ?? '__none__'),
    queryFn: () => client!.getSessionDetail(id!),
    enabled: Boolean(client && id),
  }).data?.session;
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
