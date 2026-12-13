import { Check, Copy, Pencil, RefreshCw } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useT } from '../../i18n';
import { notifyError } from '../../stores/toastStore';

export function useCopyText(text: string) {
  const t = useT();
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timeout = setTimeout(() => setCopied(false), 1600);
    return () => clearTimeout(timeout);
  }, [copied]);
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch (error) {
      notifyError(t('composer.copyFailed'), error);
    }
  }
  return { copied, copy };
}

export function MessageActions({
  text,
  onEdit,
  onRetry,
}: {
  text: string;
  onEdit?: () => void;
  onRetry?: () => void;
}) {
  const t = useT();
  const { copied, copy } = useCopyText(text);
  const copyLabel = t(copied ? 'action.copied' : 'action.copy');
  return (
    <div className="flex shrink-0 items-center text-[var(--text-secondary)] opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100 [&>button]:rounded-lg [&>button]:p-1.5 [&>button:hover]:bg-[var(--bg-active-nav)]">
      <button type="button" aria-label={copyLabel} title={copyLabel} onClick={copy}>
        {copied ? <Check size={14} /> : <Copy size={14} />}
      </button>
      {onEdit && (
        <button
          type="button"
          aria-label={t('composer.edit')}
          title={t('composer.edit')}
          onClick={onEdit}
        >
          <Pencil size={14} />
        </button>
      )}
      {onRetry && (
        <button
          type="button"
          aria-label={t('composer.retry')}
          title={t('composer.retry')}
          onClick={onRetry}
        >
          <RefreshCw size={14} />
        </button>
      )}
    </div>
  );
}
