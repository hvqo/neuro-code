import { Bot, Check, ChevronDown, ChevronRight, Loader2, Terminal, Wrench, X } from 'lucide-react';
import { useState } from 'react';
import { useT } from '../../i18n';
import { useLayoutStore } from '../../stores/layoutStore';
import {
  groupToolActivities,
  type ToolActivityGroup,
  type ToolActivityItem,
} from '../../stores/streamStore';

function StatusIcon({ status }: { status: ToolActivityItem['status'] }) {
  if (status === 'running' || status === 'requested') {
    return <Loader2 className="h-3.5 w-3.5 animate-spin" style={{ color: 'var(--text-secondary)' }} />;
  }
  if (status === 'failed') {
    return <X className="h-3.5 w-3.5" style={{ color: 'var(--text-primary)' }} />;
  }
  return <Check className="h-3.5 w-3.5" style={{ color: 'var(--text-muted)' }} />;
}

function formatDuration(item: ToolActivityItem): string | null {
  if (item.completedAt === null) return null;
  const ms = Math.max(0, item.completedAt - item.startedAt);
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.round(ms)}ms`;
}

function ReadonlyBatchRow({
  group,
}: {
  group: Extract<ToolActivityGroup, { kind: 'readonly_batch' }>;
}) {
  const [expanded, setExpanded] = useState(false);
  const running = group.items.some((i) => i.status === 'running' || i.status === 'requested');
  const durationText =
    group.totalDurationMs > 0
      ? group.totalDurationMs >= 1000
        ? `${(group.totalDurationMs / 1000).toFixed(1)}s`
        : `${Math.round(group.totalDurationMs)}ms`
      : '';

  return (
    <div className="my-1.5">
      <div className="neuro-card overflow-hidden rounded-[12px]">
        <button
          type="button"
          onClick={() => setExpanded((prev) => !prev)}
          className="flex w-full cursor-pointer items-center justify-between gap-2 px-3 py-2 text-left text-[12.5px] transition-colors duration-150 hover:bg-[var(--bg-hover)]"
          style={{ color: 'var(--text-secondary)' }}
        >
          <span className="flex min-w-0 items-center gap-2">
            {running ? (
              <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" style={{ color: 'var(--text-secondary)' }} />
            ) : expanded ? (
              <ChevronDown className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
            ) : (
              <ChevronRight className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
            )}
            <span
              className={`truncate font-medium tracking-[-0.01em] ${running ? 'neuro-shimmer' : ''}`}
              style={{ color: 'var(--text-primary)' }}
            >
              {group.summary}
            </span>
          </span>
          {durationText ? (
            <span
              className="tabular-nums shrink-0 font-mono text-[11.5px]"
              style={{ color: 'var(--text-muted)' }}
            >
              {durationText}
            </span>
          ) : null}
        </button>

        {expanded ? (
          <div
            className="border-hairline-t neuro-surface-enter space-y-1 px-3 py-2"
            style={{ backgroundColor: 'var(--bg-surface-well)' }}
          >
            {group.items.map((item) => {
              const target =
                typeof item.arguments.path === 'string'
                  ? item.arguments.path
                  : typeof item.arguments.query === 'string'
                    ? item.arguments.query
                    : typeof item.arguments.pattern === 'string'
                      ? item.arguments.pattern
                      : '';
              const duration = formatDuration(item);
              return (
                <div
                  key={item.callId}
                  className="grid grid-cols-[16px_minmax(0,1fr)_auto] items-center gap-2 py-0.5 text-[12px]"
                >
                  <StatusIcon status={item.status} />
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="shrink-0 font-mono font-medium">{item.toolName}</span>
                    {target ? (
                      <span
                        className="truncate font-mono text-[11.5px]"
                        style={{ color: 'var(--text-muted)' }}
                      >
                        {target}
                      </span>
                    ) : null}
                  </div>
                  {duration ? (
                    <span
                      className="tabular-nums shrink-0 font-mono text-[11px]"
                      style={{ color: 'var(--text-muted)' }}
                    >
                      {duration}
                    </span>
                  ) : (
                    <span />
                  )}
                </div>
              );
            })}
          </div>
        ) : null}
      </div>
    </div>
  );
}

function SubagentCard({ item }: { item: ToolActivityItem }) {
  const [expanded, setExpanded] = useState(false);
  const t = useT();
  const running = item.status === 'running' || item.status === 'requested';
  const roleLabel =
    typeof item.arguments.role === 'string'
      ? item.arguments.role
      : item.intent || t('tools.subagentDefault');
  const duration = formatDuration(item);

  return (
    <div className="neuro-card my-2 overflow-hidden rounded-[12px]">
      <button
        type="button"
        onClick={() => setExpanded((prev) => !prev)}
        className="flex w-full cursor-pointer items-center justify-between gap-2 px-3 py-2.5 text-left transition-colors duration-150 hover:bg-[var(--bg-hover)]"
      >
        <div className="flex min-w-0 items-center gap-2">
          <Bot className="h-4 w-4 shrink-0" style={{ color: 'var(--text-secondary)' }} />
          <span
            className={`truncate text-[13px] font-medium tracking-[-0.01em] ${running ? 'neuro-shimmer' : ''}`}
          >
            {roleLabel}
          </span>
          <StatusIcon status={item.status} />
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {duration ? (
            <span className="tabular-nums font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
              {duration}
            </span>
          ) : null}
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5" style={{ color: 'var(--text-muted)' }} />
          ) : (
            <ChevronRight className="h-3.5 w-3.5" style={{ color: 'var(--text-muted)' }} />
          )}
        </div>
      </button>

      {item.progressMessages.length > 0 ? (
        <div
          className="border-hairline-t px-3 py-1.5 text-[12px]"
          style={{ color: 'var(--text-secondary)' }}
        >
          {item.progressMessages[item.progressMessages.length - 1]}
        </div>
      ) : null}

      {item.output || item.error ? (
        <div className="neuro-collapse" data-open={expanded ? 'true' : 'false'}>
          <div>
            <pre
              className="border-hairline-t m-0 max-h-48 overflow-auto whitespace-pre-wrap px-3 py-2.5 font-mono text-[11.5px]"
              style={{
                backgroundColor: 'var(--bg-surface-well)',
                color: 'var(--text-secondary)',
              }}
            >
              {item.error || item.output}
            </pre>
          </div>
        </div>
      ) : null}
    </div>
  );
}

function SingleToolRow({ item }: { item: ToolActivityItem }) {
  const [expanded, setExpanded] = useState(false);
  if (item.isSubagent) {
    return <SubagentCard item={item} />;
  }
  const running = item.status === 'running' || item.status === 'requested';
  const duration = formatDuration(item);
  const Icon = item.toolName === 'bash' ? Terminal : Wrench;
  const label = item.intent || item.toolName;

  return (
    <div className="neuro-card my-1.5 overflow-hidden rounded-[12px]">
      <button
        type="button"
        onClick={() => setExpanded((prev) => !prev)}
        className="flex w-full cursor-pointer items-center justify-between gap-2 px-3 py-2 text-left transition-colors duration-150 hover:bg-[var(--bg-hover)]"
      >
        <div className="flex min-w-0 items-center gap-2">
          <StatusIcon status={item.status} />
          <Icon className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
          <span
            className={`truncate text-[12.5px] font-medium tracking-[-0.01em] ${running ? 'neuro-shimmer' : ''}`}
            style={{ color: 'var(--text-primary)' }}
          >
            {label}
          </span>
          {item.intent ? (
            <span
              className="rounded-[5px] px-1.5 py-0.5 font-mono text-[11px]"
              style={{
                backgroundColor: 'var(--bg-surface-soft)',
                color: 'var(--text-muted)',
              }}
            >
              {item.toolName}
            </span>
          ) : null}
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {duration ? (
            <span className="tabular-nums font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
              {duration}
            </span>
          ) : null}
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5" style={{ color: 'var(--text-muted)' }} />
          ) : (
            <ChevronRight className="h-3.5 w-3.5" style={{ color: 'var(--text-muted)' }} />
          )}
        </div>
      </button>

      {item.output || item.error ? (
        <div className="neuro-collapse" data-open={expanded ? 'true' : 'false'}>
          <div>
            <pre
              className="border-hairline-t m-0 max-h-48 overflow-auto whitespace-pre-wrap px-3 py-2.5 font-mono text-[11.5px]"
              style={{
                backgroundColor: 'var(--bg-surface-well)',
                color: 'var(--text-secondary)',
              }}
            >
              {item.error || item.output}
            </pre>
          </div>
        </div>
      ) : null}
    </div>
  );
}

export function ToolActivityList({ items }: { items: ToolActivityItem[] }) {
  const language = useLayoutStore((s) => s.language);
  if (items.length === 0) return null;
  const groups = groupToolActivities(items, language);
  return (
    <div className="my-2">
      {groups.map((group) =>
        group.kind === 'readonly_batch' ? (
          <ReadonlyBatchRow key={group.id} group={group} />
        ) : (
          <SingleToolRow key={group.id} item={group.item} />
        ),
      )}
    </div>
  );
}
