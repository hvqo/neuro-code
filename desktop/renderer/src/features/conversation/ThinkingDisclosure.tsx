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
    <div className="my-1.5">
      <button
        type="button"
        onClick={() => setExpanded((prev) => !prev)}
        className="inline-flex cursor-pointer items-center gap-1.5 rounded-[8px] px-2 py-1 text-[12.5px] transition-colors duration-150 hover:bg-[var(--bg-hover)]"
        style={{ color: streaming ? 'var(--text-secondary)' : 'var(--text-muted)' }}
      >
        {expanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        <span
          className={`tabular-nums font-medium tracking-[-0.01em] ${streaming ? 'neuro-shimmer' : ''}`}
        >
          {label}
        </span>
      </button>

      <div className="neuro-collapse" data-open={expanded ? 'true' : 'false'}>
        <div>
          <div
            className="mt-1.5 whitespace-pre-wrap rounded-[12px] px-3.5 py-2.5 text-[12.5px] leading-relaxed"
            style={{
              backgroundColor: 'var(--bg-surface-well)',
              color: 'var(--text-secondary)',
              boxShadow: '0 0 0 0.5px var(--border-hairline)',
            }}
          >
            {reasoning}
          </div>
        </div>
      </div>
    </div>
  );
}
