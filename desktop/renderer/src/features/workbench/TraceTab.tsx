import { useQuery } from '@tanstack/react-query';
import { useServer } from '../../app/ServerContext';
import { useT } from '../../i18n';
import { useLayoutStore } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';

function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '—';
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)}s` : `${Math.round(ms)}ms`;
}

function formatPercent(ratio: number | null | undefined): string {
  if (ratio === null || ratio === undefined) return '—';
  return `${Math.round(ratio * 100)}%`;
}

export function TraceTab() {
  const { client } = useServer();
  const t = useT();
  const activeSessionId = useLayoutStore((s) => s.activeSessionId);

  const traceQuery = useQuery({
    queryKey: queryKeys.trace(activeSessionId ?? '__none__'),
    queryFn: async () => {
      if (!client || !activeSessionId) return null;
      return client.getSessionTrace(activeSessionId);
    },
    enabled: Boolean(client && activeSessionId),
  });

  const latest = traceQuery.data?.latest ?? null;
  if (!latest) {
    return (
      <div className="flex h-full items-center justify-center p-6 text-center">
        <p className="text-[13.5px]" style={{ color: 'var(--text-muted)' }}>
          {t('workbench.noTrace')}
        </p>
      </div>
    );
  }

  const summary = latest.summary;
  const totalDuration = Math.max(1, latest.duration_ms ?? summary.duration_ms ?? 1);

  return (
    <div className="h-full space-y-4 overflow-y-auto p-4">
      {/* Compact monochrome efficiency metrics */}
      <div className="grid grid-cols-2 gap-2">
        {[
          { key: 'duration', label: t('trace.totalDuration'), value: formatMs(summary.duration_ms) },
          {
            key: 'ttft',
            label: t('trace.ttft'),
            value: formatMs(summary.user_visible_ttft_ms ?? summary.average_ttft_ms),
          },
          {
            key: 'cache',
            label: t('trace.cacheReuse'),
            value: formatPercent(summary.weighted_cache_reuse),
          },
          {
            key: 'tools',
            label: t('trace.toolsParallel'),
            value: `${summary.tool_calls} (${formatPercent(summary.parallel_tool_ratio)})`,
          },
        ].map((metric) => (
          <div
            key={metric.key}
            className="rounded-xl p-2.5"
            style={{ backgroundColor: 'var(--bg-surface-subtle)' }}
          >
            <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
              {metric.label}
            </div>
            <div className="tabular-nums mt-0.5 text-sm font-semibold">{metric.value}</div>
          </div>
        ))}
      </div>

      {/* Time breakdown */}
      <div
        className="space-y-1 rounded-xl p-3 text-xs"
        style={{ backgroundColor: 'var(--bg-surface-subtle)' }}
      >
        <div className="mb-1.5 text-[11px] font-medium" style={{ color: 'var(--text-muted)' }}>
          {t('trace.timeBreakdown')}
        </div>
        {[
          [t('trace.modelMain'), formatMs(summary.provider_time_main_ms)],
          [t('trace.tools'), formatMs(summary.tool_time_ms)],
          [t('trace.approvalWait'), formatMs(summary.permission_wait_ms)],
          [t('trace.contextBuild'), formatMs(summary.context_time_ms)],
        ].map(([label, value]) => (
          <div key={label} className="flex items-center justify-between">
            <span style={{ color: 'var(--text-secondary)' }}>{label}</span>
            <span className="tabular-nums font-mono">{value}</span>
          </div>
        ))}
      </div>

      {/* Monochrome span waterfall */}
      <div className="space-y-2">
        <div className="text-[11px] font-medium" style={{ color: 'var(--text-muted)' }}>
          {t('trace.waterfall')} ({latest.records.length} {t('trace.spans')})
        </div>
        <div className="space-y-1.5">
          {latest.records.map((record) => {
            const leftPct = Math.min(95, Math.max(0, (record.start_offset_ms / totalDuration) * 100));
            const widthPct = Math.min(
              100 - leftPct,
              Math.max(2, ((record.duration_ms ?? 1) / totalDuration) * 100),
            );
            return (
              <div key={record.span_id} className="space-y-0.5 text-[11px]">
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate font-mono">
                    <span style={{ color: 'var(--text-muted)' }}>{record.kind}</span> {record.name}
                  </span>
                  <span className="tabular-nums shrink-0 font-mono" style={{ color: 'var(--text-muted)' }}>
                    {formatMs(record.duration_ms)}
                  </span>
                </div>
                <div
                  className="relative h-1.5 w-full overflow-hidden rounded-full"
                  style={{ backgroundColor: 'var(--bg-surface-soft)' }}
                >
                  <div
                    className="absolute top-0 h-full rounded-full"
                    style={{
                      left: `${leftPct}%`,
                      width: `${widthPct}%`,
                      backgroundColor:
                        record.status === 'failed'
                          ? 'var(--text-primary)'
                          : 'var(--text-secondary)',
                    }}
                  />
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
