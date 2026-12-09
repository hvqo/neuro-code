import { HelpCircle } from 'lucide-react';
import { useState } from 'react';
import { Button } from '../../design-system/primitives';
import { useT } from '../../i18n';
import type { UserInputRequestedPayload } from '../../transport/generated';

export interface UserInputCardProps {
  request: UserInputRequestedPayload;
  onRespond: (
    requestId: string,
    payload: { answer?: string; selectedOption?: string },
  ) => void;
}

const KEYCAP_LETTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';

export function UserInputCard({ request, onRespond }: UserInputCardProps) {
  const t = useT();
  const [freeText, setFreeText] = useState('');
  const options = request.options ?? [];

  const submitFreeText = () => {
    const trimmed = freeText.trim();
    if (!trimmed) return;
    onRespond(request.request_id, { answer: trimmed });
    setFreeText('');
  };

  return (
    <div
      role="region"
      aria-label="Agent question"
      className="neuro-acrylic-card neuro-surface-enter rounded-[14px] p-3.5"
    >
      <div className="flex items-start gap-2.5">
        <div
          className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-[8px]"
          style={{
            backgroundColor: 'var(--bg-surface-soft)',
            color: 'var(--text-primary)',
            boxShadow: '0 0 0 0.5px var(--border-hairline)',
          }}
        >
          <HelpCircle className="h-3.5 w-3.5" />
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-[13.5px] font-medium tracking-[-0.01em]">{request.question}</p>

          {options.length > 0 ? (
            <div className="mt-2.5 space-y-1.5">
              {options.map((option, index) => (
                <button
                  key={option.id}
                  type="button"
                  onClick={() =>
                    onRespond(request.request_id, {
                      selectedOption: option.id,
                    })
                  }
                  className="group flex w-full cursor-pointer items-center gap-2.5 rounded-[8px] px-2.5 py-2 text-left text-[13px] transition-[background-color,box-shadow] duration-150 hover:bg-[var(--bg-hover)]"
                  style={{
                    backgroundColor: 'var(--bg-canvas)',
                    color: 'var(--text-primary)',
                    boxShadow: '0 0 0 0.5px var(--border-hairline)',
                  }}
                >
                  <span
                    aria-hidden="true"
                    className="neuro-keycap group-hover:bg-[var(--accent-solid-bg)] group-hover:text-[var(--accent-solid-fg)]"
                  >
                    {KEYCAP_LETTERS[index] ?? index + 1}
                  </span>
                  <span className="min-w-0 flex-1 font-medium tracking-[-0.01em]">
                    {option.label}
                  </span>
                </button>
              ))}
            </div>
          ) : null}

          {request.allow_free_text !== false ? (
            <div
              className="mt-2.5 flex items-center gap-2 rounded-[9px] px-2.5 py-1.5"
              style={{
                backgroundColor: 'var(--bg-canvas)',
                boxShadow: '0 0 0 0.5px var(--border-hairline)',
              }}
            >
              <span aria-hidden="true" className="neuro-keycap">
                {KEYCAP_LETTERS[options.length] ?? '…'}
              </span>
              <input
                value={freeText}
                onChange={(e) => setFreeText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    submitFreeText();
                  }
                }}
                placeholder={t('input.placeholder')}
                className="flex-1 bg-transparent text-[13px] outline-none placeholder:text-[var(--text-muted)]"
              />
              <Button
                variant="primary"
                size="sm"
                disabled={!freeText.trim()}
                onClick={submitFreeText}
              >
                {t('input.reply')}
              </Button>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}
