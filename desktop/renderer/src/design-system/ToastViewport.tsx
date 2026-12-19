import { AlertCircle, CheckCircle2, Info, X } from 'lucide-react';
import { useToastStore } from '../stores/toastStore';

export function ToastViewport() {
  const items = useToastStore((s) => s.items);
  const dismiss = useToastStore((s) => s.dismiss);

  if (items.length === 0) return null;

  return (
    <div
      aria-live="polite"
      aria-label="Notifications"
      className="pointer-events-none fixed top-14 left-1/2 -translate-x-1/2 z-[60] flex w-[360px] max-w-[clamp(180px,calc(100vw-688px),360px)] flex-col gap-2"
    >
      {items.map((toast) => {
        const Icon =
          toast.kind === 'error'
            ? AlertCircle
            : toast.kind === 'success'
              ? CheckCircle2
              : Info;
        return (
          <div
            key={toast.id}
            role={toast.kind === 'error' ? 'alert' : 'status'}
            className="neuro-acrylic-popover neuro-surface-enter pointer-events-auto flex items-start gap-2.5 rounded-[14px] px-3.5 py-3"
            style={{
              boxShadow:
                toast.kind === 'error'
                  ? 'var(--glass-specular), 0 0 0 0.5px var(--border-strong), 0 10px 30px rgba(0, 0, 0, 0.14)'
                  : 'var(--shadow-popover)',
            }}
          >
            <Icon
              className="mt-0.5 h-4 w-4 shrink-0"
              style={{
                color: toast.kind === 'error' ? 'var(--text-primary)' : 'var(--text-secondary)',
              }}
            />
            <div className="min-w-0 flex-1">
              <div className="text-[13.5px] font-medium leading-snug">{toast.title}</div>
              {toast.description ? (
                <p
                  className="mt-0.5 break-words text-[12.5px] leading-relaxed"
                  style={{ color: 'var(--text-secondary)' }}
                >
                  {toast.description}
                </p>
              ) : null}
              {toast.actionLabel && toast.onAction ? (
                <button
                  type="button"
                  onClick={() => {
                    toast.onAction?.();
                    dismiss(toast.id);
                  }}
                  className="mt-2 inline-flex cursor-pointer items-center rounded-full px-3 py-1 text-xs font-medium transition-opacity hover:opacity-85"
                  style={{
                    backgroundColor: 'var(--accent-solid)',
                    color: 'var(--accent-solid-fg)',
                  }}
                >
                  {toast.actionLabel}
                </button>
              ) : null}
            </div>
            <button
              type="button"
              aria-label="Dismiss notification"
              onClick={() => dismiss(toast.id)}
              className="inline-flex h-5 w-5 shrink-0 cursor-pointer items-center justify-center rounded-full hover:bg-[var(--bg-hover)]"
              style={{ color: 'var(--text-muted)' }}
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        );
      })}
    </div>
  );
}
