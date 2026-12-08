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
      className="rounded-[20px] p-4"
      style={{
        backgroundColor: 'var(--bg-surface-subtle)',
        boxShadow: '0 0 0 1px var(--border-hairline)',
      }}
    >
      <div className="flex items-start gap-3">
        <div
          className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full"
          style={{
            backgroundColor: 'var(--bg-surface-soft)',
            color: 'var(--text-primary)',
          }}
        >
          <HelpCircle className="h-4 w-4" />
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-[14.5px] font-medium">{request.question}</p>

          {options.length > 0 ? (
            <div className="mt-3 flex flex-wrap gap-2">
              {options.map((option) => (
                <Button
                  key={option.id}
                  variant="secondary"
                  size="md"
                  onClick={() =>
                    onRespond(request.request_id, {
                      selectedOption: option.id,
                    })
                  }
                >
                  {option.label}
                </Button>
              ))}
            </div>
          ) : null}

          {request.allow_free_text !== false ? (
            <div className="mt-3 flex items-center gap-2">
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
                className="flex-1 rounded-full px-3.5 py-1.5 text-[13.5px] outline-none"
                style={{
                  backgroundColor: 'var(--bg-canvas)',
                  boxShadow: '0 0 0 1px var(--border-subtle)',
                }}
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
