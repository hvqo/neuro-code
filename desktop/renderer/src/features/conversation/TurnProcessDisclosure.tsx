import { ChevronDown, ChevronRight } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useT } from '../../i18n';
import { type DesktopLanguage, useLayoutStore } from '../../stores/layoutStore';
import type { TurnProcessStep } from '../../stores/streamStore';
import { MarkdownContent } from './MarkdownContent';
import { ThinkingDisclosure } from './ThinkingDisclosure';
import { ToolActivityList } from './ToolActivityGroup';

export function formatElapsedDuration(ms: number, language: DesktopLanguage): string {
  const totalSeconds = Math.max(0, Math.round(ms / 1000));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  if (language === 'zh-CN') {
    if (hours > 0) return minutes > 0 ? `${hours}小时 ${minutes}分钟` : `${hours}小时`;
    if (minutes > 0) return seconds > 0 ? `${minutes}分钟 ${seconds}秒` : `${minutes}分钟`;
    return `${seconds}秒`;
  }
  if (hours > 0) return minutes > 0 ? `${hours}h ${minutes}m` : `${hours}h`;
  if (minutes > 0) return seconds > 0 ? `${minutes}m ${seconds}s` : `${minutes}m`;
  return `${seconds}s`;
}

function countToolCalls(steps: TurnProcessStep[]): number {
  return steps.reduce((sum, step) => (step.kind === 'tools' ? sum + step.items.length : sum), 0);
}

export interface TurnProcessDisclosureProps {
  steps: TurnProcessStep[];
  /** True while the agent is still working (no final answer yet). */
  working?: boolean;
  /** Turn start timestamp, used for the live elapsed timer. */
  startedAt?: number | null;
  /** Frozen duration once work finished (live answer streaming or recorded on completion). */
  durationMs?: number | null;
}

/**
 * Single folded summary row for a turn's thinking, tool calls and intermediate narration.
 * Expanded automatically only while the agent is still working; folds as soon as the final
 * answer starts so the conversation stays compact. Users can always reopen it manually.
 */
export function TurnProcessDisclosure({
  steps,
  working = false,
  startedAt = null,
  durationMs = null,
}: TurnProcessDisclosureProps) {
  const t = useT();
  const language = useLayoutStore((s) => s.language);
  const [manualExpanded, setManualExpanded] = useState<boolean | null>(null);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (!working || startedAt === null) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [working, startedAt]);

  // Re-arm automatic folding whenever the work phase flips (e.g. answer starts streaming).
  useEffect(() => {
    setManualExpanded(null);
  }, [working]);

  if (!working && steps.length === 0) return null;

  const expanded = manualExpanded ?? working;
  const toolCalls = countToolCalls(steps);

  let label: string;
  if (working) {
    const elapsed = startedAt !== null ? formatElapsedDuration(now - startedAt, language) : null;
    label = elapsed ? `${t('process.working')} · ${elapsed}` : t('process.working');
  } else if (durationMs !== null) {
    label = `${t('process.workedFor')} ${formatElapsedDuration(durationMs, language)}`;
  } else if (toolCalls > 0) {
    label =
      language === 'zh-CN'
        ? `${t('process.label')} · ${toolCalls} ${t('process.toolCalls')}`
        : `${t('process.label')} · ${toolCalls} ${toolCalls === 1 ? t('process.toolCall') : t('process.toolCalls')}`;
  } else {
    label = t('process.label');
  }

  const lastReasoningIndex = (() => {
    for (let i = steps.length - 1; i >= 0; i -= 1) {
      if (steps[i]?.kind === 'reasoning') return i;
    }
    return -1;
  })();

  return (
    <div className="my-1" data-testid="turn-process">
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setManualExpanded(!expanded)}
        className="-ml-2 inline-flex cursor-pointer items-center gap-1 rounded-[8px] px-2 py-1 text-[13px] transition-colors duration-150 hover:bg-[var(--bg-hover)]"
        style={{ color: working ? 'var(--text-secondary)' : 'var(--text-muted)' }}
      >
        <span
          className={`tabular-nums font-medium tracking-[-0.01em] ${working ? 'neuro-shimmer' : ''}`}
        >
          {label}
        </span>
        {expanded ? (
          <ChevronDown className="h-3.5 w-3.5" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5" />
        )}
      </button>

      {expanded && steps.length > 0 ? (
        <div
          className="neuro-surface-enter mt-1 mb-2 space-y-0.5 pl-3"
          style={{ borderLeft: '1px solid var(--border-hairline)' }}
        >
          {steps.map((step, index) => {
            if (step.kind === 'reasoning') {
              return (
                <ThinkingDisclosure
                  key={step.key}
                  reasoning={step.text}
                  elapsedMs={null}
                  streaming={working && index === lastReasoningIndex && index === steps.length - 1}
                />
              );
            }
            if (step.kind === 'tools') {
              return <ToolActivityList key={step.key} items={step.items} />;
            }
            return (
              <div
                key={step.key}
                className="neuro-process-narration py-0.5"
                style={{ color: 'var(--text-secondary)' }}
              >
                <MarkdownContent content={step.text} />
              </div>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}
