import { useQuery } from '@tanstack/react-query';
import { Check, Circle, Dot } from 'lucide-react';
import { useServer } from '../../app/ServerContext';
import { useT } from '../../i18n';
import { useLayoutStore } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import { EMPTY_SESSION_STREAM, useStreamStore } from '../../stores/streamStore';

export function PlanTab() {
  const { client } = useServer();
  const t = useT();
  const activeSessionId = useLayoutStore((s) => s.activeSessionId);
  const livePlan = useStreamStore((s) =>
    activeSessionId ? (s.sessions[activeSessionId] ?? EMPTY_SESSION_STREAM).livePlan : null,
  );

  const detailQuery = useQuery({
    queryKey: queryKeys.sessionDetail(activeSessionId ?? '__none__'),
    queryFn: async () => {
      if (!client || !activeSessionId) return null;
      return client.getSessionDetail(activeSessionId);
    },
    enabled: Boolean(client && activeSessionId),
  });

  const plan = livePlan ?? detailQuery.data?.plan ?? null;

  if (!plan || plan.steps.length === 0) {
    return (
      <div className="flex h-full items-center justify-center p-6 text-center">
        <p className="text-[13.5px]" style={{ color: 'var(--text-muted)' }}>
          {t('workbench.noPlan')}
        </p>
      </div>
    );
  }

  return (
    <div className="h-full space-y-4 overflow-y-auto p-4">
      {plan.explanation ? (
        <p
          className="rounded-xl p-3 text-xs leading-relaxed"
          style={{
            backgroundColor: 'var(--bg-surface-subtle)',
            color: 'var(--text-secondary)',
          }}
        >
          {plan.explanation}
        </p>
      ) : null}

      <ol className="space-y-2">
        {plan.steps.map((step, index) => (
          <li
            key={`${index}-${step.step}`}
            className="flex items-start gap-2.5 rounded-xl px-3 py-2.5 text-xs"
            style={{ backgroundColor: 'var(--bg-surface-subtle)' }}
          >
            <span className="mt-0.5 shrink-0" style={{ color: 'var(--text-primary)' }}>
              {step.status === 'completed' ? (
                <Check className="h-3.5 w-3.5" />
              ) : step.status === 'in_progress' ? (
                <Dot className="h-4 w-4 animate-pulse" />
              ) : (
                <Circle className="h-3 w-3" style={{ color: 'var(--text-muted)' }} />
              )}
            </span>
            <span
              className="flex-1 leading-relaxed"
              style={{
                color:
                  step.status === 'completed' ? 'var(--text-muted)' : 'var(--text-primary)',
                textDecoration: step.status === 'completed' ? 'line-through' : 'none',
              }}
            >
              {step.step}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}
