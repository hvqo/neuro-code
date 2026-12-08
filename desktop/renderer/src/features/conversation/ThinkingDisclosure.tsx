import { ChevronDown, ChevronRight } from 'lucide-react';
import { useState } from 'react';
import { useT } from '../../i18n';

export function ThinkingDisclosure({
  reasoning,
  elapsedMs,
  streaming = false,
}: {
  reasoning: string;
  elapsedMs: number | null;
  streaming?: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const t = useT();

  if (!reasoning.trim()) {
    return null;
  }

  const label = streaming
    ? t('thinking.streaming')
    : elapsedMs !== null
      ? `${t('thinking.thoughtFor')} ${(elapsedMs / 1000).toFixed(1)}s`
      : t('thinking.label');

  return (
    <div className="my-2">
      <button
        type="button"
        onClick={() => setExpanded((prev) => !prev)}
        className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-2 py-1 text-xs transition-colors hover:bg-[var(--bg-hover)]"
        style={{ color: 'var(--text-muted)' }}
      >
        {expanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        <span className="tabular-nums font-medium">{label}</span>
      </button>

      {expanded ? (
        <div
          className="mt-1.5 whitespace-pre-wrap rounded-xl border-l-2 px-3.5 py-2 text-xs leading-relaxed"
          style={{
            borderColor: 'var(--border-subtle)',
            color: 'var(--text-secondary)',
            backgroundColor: 'var(--bg-surface-subtle)',
          }}
        >
          {reasoning}
        </div>
      ) : null}
    </div>
  );
}
