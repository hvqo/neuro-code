import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { RefreshCw, GitFork, Square, ArrowUpRight, TerminalSquare } from 'lucide-react';
import { useServer } from '../../app/ServerContext';
import { Button } from '../../design-system/primitives';
import { useT } from '../../i18n';
import { useLayoutStore } from '../../stores/layoutStore';
import { useStreamStore } from '../../stores/streamStore';
import { queryKeys } from '../../stores/queryClient';
import { notifyError, notifySuccess } from '../../stores/toastStore';
import type { SubagentActionRequest, SubagentSummary } from '../../transport/generated';

const card = 'min-w-0 space-y-2 rounded-2xl border border-[var(--border-hairline)] p-3';
const muted = 'text-[11px] text-[var(--text-muted)]';
const preview =
  'mt-2 max-h-60 overflow-auto whitespace-pre-wrap break-all rounded-xl bg-[var(--bg-surface-soft)] p-2 text-xs';
function Status({ state }: { state: SubagentSummary['status'] }) {
  const t = useT();
  return (
    <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-[var(--bg-surface-soft)] px-2 py-0.5 text-[11px]">
      <span
        className={
          'size-1.5 rounded-full border border-current ' +
          (state === 'running' ? 'bg-current' : 'opacity-50')
        }
      />
      {t(`runs.${state}`)}
    </span>
  );
}

export function RunsTab() {
  const id = useLayoutStore((s) => s.activeSessionId);
  const t = useT();
  return id ? (
    <SessionRuns key={id} id={id} />
  ) : (
    <p className={'p-4 ' + muted}>{t('runs.select')}</p>
  );
}

function SessionRuns({ id }: { id: string }) {
  const { client } = useServer();
  const cache = useQueryClient();
  const t = useT();
  // tool_started can arrive before the child link is durable.
  const spawning = useStreamStore((state) => {
    const stream = state.sessions[id];
    return (
      !!stream?.isStreaming &&
      stream.toolActivities.some((tool) => tool.isSubagent && tool.status === 'running')
    );
  });
  const agents = useQuery({
    queryKey: queryKeys.subagents(id),
    queryFn: () => client!.getSubagents(id),
    enabled: !!client,
    refetchInterval: (q) =>
      spawning || q.state.data?.subagents.some((a) => a.available_actions.includes('cancel'))
        ? 2500
        : false,
  });
  const background = useQuery({
    queryKey: queryKeys.backgroundTasks(id),
    queryFn: () => client!.getBackgroundTasks(id),
    enabled: !!client,
    refetchInterval: (q) =>
      q.state.data?.tasks.some((a) => a.status === 'running') ? 2500 : false,
  });
  const refresh = () => {
    void agents.refetch();
    void background.refetch();
  };
  const child = useMutation({
    mutationFn: ({
      agent,
      action,
    }: {
      agent: SubagentSummary;
      action: SubagentActionRequest['action'];
    }) => client!.subagentAction(id, agent.subagent_id, { action }),
    onSuccess: (data, { action }) => {
      if (action === 'cancel') notifySuccess(t('runs.requested'));
      else {
        void cache.invalidateQueries({ queryKey: ['sessions'] });
        if (useLayoutStore.getState().activeSessionId === id)
          useLayoutStore.getState().selectSession(data.forked_session_id ?? data.child_session_id);
      }
    },
    onError: (error) => notifyError(t('runs.error'), error),
    onSettled: () => cache.invalidateQueries({ queryKey: queryKeys.subagents(id) }),
  });
  const stop = useMutation({
    mutationFn: (task: string) => client!.cancelBackgroundTask(id, task),
    onSuccess: () => notifySuccess(t('runs.cancelled')),
    onError: (error) => notifyError(t('runs.error'), error),
    onSettled: () => cache.invalidateQueries({ queryKey: queryKeys.backgroundTasks(id) }),
  });
  const children = agents.data?.subagents ?? [];
  const tasks = background.data?.tasks ?? [];
  return (
    <div className="h-full min-w-0 space-y-5 overflow-y-auto p-3 text-xs">
      <section className="space-y-2">
        <header className="flex items-center gap-2 font-medium">
          <GitFork size={14} />
          {t('runs.children')} ({children.length})
          <Button
            variant="icon"
            size="sm"
            className="ml-auto"
            aria-label={t('action.refresh')}
            onClick={refresh}
          >
            <RefreshCw
              size={14}
              className={agents.isFetching || background.isFetching ? 'animate-spin' : ''}
            />
          </Button>
        </header>
        {agents.isError ? (
          <p role="alert">{t('runs.load')}</p>
        ) : agents.isPending ? (
          <p>{t('runs.loading')}</p>
        ) : !children.length ? (
          <p className={muted}>{t('runs.emptyChildren')}</p>
        ) : null}
        <div className="ml-1.5 space-y-2 border-l border-[var(--border-hairline)] pl-3">
          {children.map((agent) => (
            <article key={agent.subagent_id} className={card}>
              <header className="flex items-center gap-2">
                <strong className="min-w-0 flex-1 truncate">{agent.alias}</strong>
                <Status state={agent.status} />
              </header>
              <p className={muted}>
                {agent.role === 'read_only' ? t('runs.readOnly') : agent.role} ·{' '}
                {new Date(agent.updated_at).toLocaleString()}
              </p>
              <p className="break-words">{agent.task_summary || agent.subagent_id}</p>
              {agent.result_preview && (
                <details>
                  <summary className="cursor-pointer">{t('runs.result')}</summary>
                  <p className={preview}>{agent.result_preview}</p>
                </details>
              )}
              <div className="flex flex-wrap gap-1">
                {agent.child_session_id && (
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={child.isPending}
                    onClick={() =>
                      agent.available_actions.includes('resume')
                        ? child.mutate({ agent, action: 'resume' })
                        : useLayoutStore.getState().selectSession(agent.child_session_id)
                    }
                  >
                    {t('runs.view')}
                    <ArrowUpRight size={13} />
                  </Button>
                )}
                {agent.available_actions.includes('fork') && (
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={child.isPending}
                    onClick={() => child.mutate({ agent, action: 'fork' })}
                  >
                    {t('runs.fork')}
                  </Button>
                )}
                {agent.available_actions.includes('cancel') && (
                  <Button
                    size="sm"
                    disabled={child.isPending}
                    onClick={() => child.mutate({ agent, action: 'cancel' })}
                  >
                    <Square size={11} />
                    {t('runs.stop')}
                  </Button>
                )}
              </div>
            </article>
          ))}
        </div>
      </section>
      <section className="space-y-2 border-t border-[var(--border-hairline)] pt-4">
        <header className="flex items-center gap-2 font-medium">
          <TerminalSquare size={14} />
          {t('runs.tasks')} ({tasks.length})
        </header>
        {background.isError ? (
          <p role="alert">{t('runs.load')}</p>
        ) : background.isPending ? (
          <p>{t('runs.loading')}</p>
        ) : !tasks.length ? (
          <p className={muted}>{t('runs.emptyTasks')}</p>
        ) : null}
        {tasks.map((task) => {
          const ms =
            (task.finished_at ? Date.parse(task.finished_at) : Date.now()) -
            Date.parse(task.started_at);
          return (
            <article key={task.task_id} className={card}>
              <div className="flex flex-wrap items-center gap-2">
                <Status state={task.status} />
                <span className={muted}>
                  {Math.max(0, Math.floor(ms / 1000))} {t('runs.seconds')}
                  {task.exit_code != null ? ' · ' + t('runs.exit') + ' ' + task.exit_code : ''}
                </span>
                {task.status === 'running' && (
                  <Button
                    size="sm"
                    className="ml-auto"
                    disabled={stop.isPending}
                    onClick={() => stop.mutate(task.task_id)}
                  >
                    <Square size={11} />
                    {t('runs.stop')}
                  </Button>
                )}
              </div>
              <code className="block whitespace-pre-wrap break-all">{task.command}</code>
              <details>
                <summary className="cursor-pointer">
                  {t('runs.output')}
                  {task.truncated ? ' · ' + t('runs.truncated') : ''}
                </summary>
                <pre className={preview}>{task.output_tail || t('runs.noOutput')}</pre>
              </details>
            </article>
          );
        })}
      </section>
    </div>
  );
}
