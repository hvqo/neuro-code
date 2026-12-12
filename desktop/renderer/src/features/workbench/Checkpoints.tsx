import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { History, RotateCcw } from 'lucide-react';
import { useState } from 'react';
import { useServer } from '../../app/ServerContext';
import { Button, Dialog } from '../../design-system/primitives';
import { useT } from '../../i18n';
import { useLayoutStore } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import { useStreamStore } from '../../stores/streamStore';
import { notifyError, notifySuccess } from '../../stores/toastStore';
import type { CheckpointSchema, RestoreCheckpointRequest } from '../../transport/generated';

export function useCheckpoints(sessionId: string | null, enabled = true) {
  const { client } = useServer();
  return useQuery({
    queryKey: queryKeys.checkpoints(sessionId ?? ''),
    queryFn: () => client!.getCheckpoints(sessionId!),
    enabled: !!client && !!sessionId && enabled,
  });
}

export function RestoreDialog({
  sessionId,
  target,
  entries,
  close,
}: {
  sessionId: string;
  target: CheckpointSchema;
  entries: CheckpointSchema[];
  close: () => void;
}) {
  const t = useT();
  const { client } = useServer();
  const cache = useQueryClient();
  const [mode, setMode] = useState<RestoreCheckpointRequest['mode']>('code_only');
  const streaming = useStreamStore((s) => s.sessions[sessionId]?.isStreaming);
  const index = entries.findIndex((item) => item.checkpoint_id === target.checkpoint_id);
  const files = [
    ...new Set(
      entries
        .slice(0, index + 1)
        .filter((n) => n.available)
        .flatMap((n) => n.changed_files),
    ),
  ];
  const restore = useMutation({
    mutationFn: () => client!.restoreCheckpoint(sessionId, target.checkpoint_id, { mode }),
    onSuccess: (result) => {
      useStreamStore.getState().clearSessionStream(sessionId);
      cache.setQueryData(queryKeys.undo(sessionId), result.undo_state);
      if (result.mode === 'code_and_conversation' && result.restored_prompt != null) {
        useLayoutStore.setState({ restoredPrompt: { sessionId, text: result.restored_prompt } });
      }
      for (const queryKey of [
        queryKeys.sessionDetail(sessionId),
        queryKeys.diff(sessionId),
        queryKeys.undo(sessionId),
        queryKeys.checkpoints(sessionId),
        queryKeys.trace(sessionId),
        queryKeys.worktrees,
        queryKeys.workspace,
        queryKeys.git,
        ['sessions'],
      ]) {
        void cache.invalidateQueries({ queryKey });
      }
      notifySuccess(t(result.mode === 'code_only' ? 'checkpoint.restored' : 'checkpoint.refilled'));
      close();
    },
    onError: () => {
      notifyError(t('checkpoint.failed'));
      void cache.invalidateQueries({ queryKey: queryKeys.checkpoints(sessionId) });
    },
  });
  return (
    <Dialog
      open
      title={t('checkpoint.before')}
      description={target.prompt_preview}
      onOpenChange={(open) => {
        if (!open && !restore.isPending) close();
      }}
    >
      <p className="mb-2 text-sm">
        {t('checkpoint.impact')
          .replace('{count}', String(entries[index]?.affected_turns ?? target.affected_turns))
          .replace('{files}', String(files.length))}
      </p>
      <ul className="mb-4 max-h-36 overflow-auto break-all rounded-xl bg-[var(--bg-surface-soft)] font-mono text-xs">
        {files.map((file) => (
          <li key={file} className="px-3 py-1.5">
            {file}
          </li>
        ))}
      </ul>
      {(['code_only', 'code_and_conversation'] as const).map((value) => (
        <label
          key={value}
          className="mb-2 flex cursor-pointer gap-2 rounded-xl border border-[var(--border-hairline)] p-3 text-[13px] has-checked:bg-[var(--bg-active)]"
        >
          <input
            className="accent-[var(--text-primary)]"
            type="radio"
            name="restore-mode"
            disabled={
              restore.isPending ||
              (value === 'code_and_conversation' && target.user_ordinal == null)
            }
            checked={mode === value}
            onChange={() => setMode(value)}
          />
          {t(`checkpoint.${value}`)}
        </label>
      ))}
      {mode === 'code_and_conversation' && (
        <p className="text-xs text-[var(--text-muted)]">{t('checkpoint.replace')}</p>
      )}
      <div className="mt-5 flex justify-end gap-2">
        <Button disabled={restore.isPending} onClick={close}>
          {t('action.cancel')}
        </Button>
        <Button
          variant="primary"
          disabled={streaming || restore.isPending || !entries[index]?.available}
          onClick={() => restore.mutate()}
        >
          {t(restore.isPending ? 'workbench.rollingBack' : 'checkpoint.confirm')}
        </Button>
      </div>
    </Dialog>
  );
}

export function Timeline({
  sessionId,
  entries,
}: {
  sessionId: string;
  entries: CheckpointSchema[];
}) {
  const t = useT();
  const streaming = useStreamStore((s) => s.sessions[sessionId]?.isStreaming);
  const [target, setTarget] = useState<CheckpointSchema>();
  return (
    <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-3">
      {!entries.length && (
        <p className="py-8 text-center text-xs text-[var(--text-muted)]">{t('checkpoint.empty')}</p>
      )}
      {entries.map((node) => {
        const reason = node.unavailable_reason;
        const status = node.available
          ? 'ready'
          : reason === 'already_rolled_back'
            ? 'rolled'
            : reason === 'snapshot_missing'
              ? 'missing'
              : reason === 'active_turn'
                ? 'busy'
                : reason === 'workspace_changed'
                  ? 'changed'
                  : 'unavailable';
        return (
          <article
            key={node.checkpoint_id}
            className="space-y-2 rounded-2xl border border-[var(--border-hairline)] p-3"
          >
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-muted)]">
              <History size={13} />
              {new Date(node.created_at).toLocaleString()}
              {node.is_latest && <span>{t('checkpoint.latest')}</span>}
            </div>
            <p className="line-clamp-3 break-words text-[13px]">
              {node.prompt_preview || node.turn_id}
            </p>
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-secondary)]">
              <span>
                {node.changed_files.length}{' '}
                {t(node.changed_files.length === 1 ? 'diff.fileSingular' : 'diff.filePlural')} ·{' '}
                {t(`checkpoint.${status}`)}
              </span>
              <Button
                size="sm"
                disabled={!node.available || streaming}
                onClick={() => setTarget(node)}
              >
                <RotateCcw size={13} />
                {t('checkpoint.restore')}
              </Button>
            </div>
          </article>
        );
      })}
      {target && (
        <RestoreDialog
          sessionId={sessionId}
          target={target}
          entries={entries}
          close={() => setTarget(undefined)}
        />
      )}
    </div>
  );
}
