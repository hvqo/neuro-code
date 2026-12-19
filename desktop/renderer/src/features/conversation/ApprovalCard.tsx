import { ShieldCheck } from 'lucide-react';
import { useState } from 'react';
import { Button } from '../../design-system/primitives';
import { useT } from '../../i18n';
import type {
  ApprovalRequestedPayload,
  ApprovalResponseCommand,
  ApprovalResolvedPayload,
  ApprovalScopeCandidateSchema,
} from '../../transport/generated';

export interface ApprovalCardProps {
  approval: ApprovalRequestedPayload;
  onDecision: (
    approvalId: string,
    decision: ApprovalResponseCommand['decision'],
    reason?: string,
    scopeCandidateId?: string,
  ) => void;
}

export function ApprovalCard({ approval, onDecision }: ApprovalCardProps) {
  const t = useT();
  const [showDenyReason, setShowDenyReason] = useState(false);
  const [denyReason, setDenyReason] = useState('');

  const handleDeny = () => {
    onDecision(approval.approval_id, 'deny', denyReason.trim() || undefined);
    setDenyReason('');
    setShowDenyReason(false);
  };

  return (
    <div
      role="region"
      aria-label={`Approval requested for ${approval.tool_name}`}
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
          <ShieldCheck className="h-3.5 w-3.5" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[13.5px] font-medium tracking-[-0.01em]">
              {approval.intent || `Approve ${approval.tool_name}`}
            </span>
            <span
              className="rounded-[6px] px-1.5 py-0.5 font-mono text-[11.5px]"
              style={{
                backgroundColor: 'var(--bg-surface-soft)',
                color: 'var(--text-secondary)',
                boxShadow: '0 0 0 0.5px var(--border-hairline)',
              }}
            >
              {approval.tool_name}
            </span>
          </div>

          <pre
            className="mt-2 max-h-36 overflow-auto whitespace-pre-wrap rounded-[9px] px-3 py-2 font-mono text-[12.5px] leading-relaxed"
            style={{
              backgroundColor: 'var(--bg-surface-well)',
              color: 'var(--text-primary)',
              boxShadow: '0 0 0 0.5px var(--border-hairline)',
            }}
          >
            {approval.summary}
          </pre>

          <p className="mt-1.5 text-[12.5px]" style={{ color: 'var(--text-muted)' }}>
            {approval.reason}
          </p>

          {showDenyReason ? (
            <div className="mt-2.5 flex items-center gap-2">
              <input
                autoFocus
                value={denyReason}
                onChange={(e) => setDenyReason(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    handleDeny();
                  }
                }}
                placeholder={t('approval.denyPlaceholder')}
                className="flex-1 rounded-[8px] px-3 py-1.5 text-[12.5px] outline-none"
                style={{
                  backgroundColor: 'var(--bg-canvas)',
                  boxShadow: '0 0 0 0.5px var(--border-subtle)',
                }}
              />
              <Button variant="secondary" size="sm" onClick={handleDeny}>
                {t('approval.confirmDeny')}
              </Button>
            </div>
          ) : null}

          <div className="mt-3 flex flex-wrap items-center gap-1.5">
            <Button
              variant="primary"
              size="sm"
              onClick={() => onDecision(approval.approval_id, 'allow_once')}
            >
              {t('approval.allowOnce')}
            </Button>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => onDecision(approval.approval_id, 'allow_session')}
            >
              {t('approval.allowSession')}
              {approval.scope_candidates?.length ? ' · ' + t('approval.exact') : null}
            </Button>
            {approval.scope_candidates?.map((scope) => (
              <Button
                key={scope.id}
                variant="secondary"
                size="sm"
                onClick={() =>
                  onDecision(approval.approval_id, 'allow_session', undefined, scope.id)
                }
              >
                {t('approval.scope')} · {scopeLabel(t, scope)}
              </Button>
            ))}
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                if (showDenyReason) {
                  handleDeny();
                } else {
                  setShowDenyReason(true);
                }
              }}
            >
              {t('approval.deny')}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}

function scopeLabel(t: ReturnType<typeof useT>, scope: ApprovalScopeCandidateSchema) {
  const pattern = scope.pattern;
  switch (pattern) {
    case 'test':
    case 'git_read':
    case 'static_check':
    case 'workspace_edits':
      return t(`approval.${pattern}`);
    default:
      return scope.label;
  }
}
export function ApprovalSummary({ result }: { result: ApprovalResolvedPayload }) {
  const t = useT();
  const label =
    result.decision === 'allow_session'
      ? t('approval.granted') +
        ' · ' +
        (result.scope ? scopeLabel(t, result.scope) : t('approval.exact'))
      : result.decision === 'deny'
        ? t('approval.denied')
        : result.reason.startsWith('Invalid or unavailable scope')
          ? t('approval.fallback')
          : t('approval.once');
  return (
    <p role="status" className="flex items-center gap-1.5 text-xs text-[var(--text-secondary)]">
      <ShieldCheck size={14} />
      {result.tool_name} · {label}
    </p>
  );
}
