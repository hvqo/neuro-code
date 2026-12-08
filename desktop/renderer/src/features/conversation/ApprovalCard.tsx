import { ShieldCheck } from 'lucide-react';
import { useState } from 'react';
import { Button } from '../../design-system/primitives';
import type { ApprovalRequestedPayload, ApprovalResponseCommand } from '../../transport/generated';

export interface ApprovalCardProps {
  approval: ApprovalRequestedPayload;
  onDecision: (
    approvalId: string,
    decision: ApprovalResponseCommand['decision'],
    reason?: string,
  ) => void;
}

export function ApprovalCard({ approval, onDecision }: ApprovalCardProps) {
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
      className="rounded-[20px] p-4 transition-all"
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
          <ShieldCheck className="h-4 w-4" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="text-[13.5px] font-semibold">
              {approval.intent || `Approve ${approval.tool_name}`}
            </span>
            <span
              className="rounded-full px-2 py-0.5 font-mono text-[11px]"
              style={{
                backgroundColor: 'var(--bg-surface-soft)',
                color: 'var(--text-secondary)',
              }}
            >
              {approval.tool_name}
            </span>
          </div>

          <pre
            className="mt-2 max-h-32 overflow-auto whitespace-pre-wrap rounded-xl px-3 py-2 font-mono text-xs"
            style={{
              backgroundColor: 'var(--bg-canvas)',
              color: 'var(--text-primary)',
              boxShadow: '0 0 0 1px var(--border-hairline)',
            }}
          >
            {approval.summary}
          </pre>

          <p className="mt-1.5 text-xs" style={{ color: 'var(--text-muted)' }}>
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
                placeholder="Optional reason for denial…"
                className="flex-1 rounded-full px-3 py-1.5 text-xs outline-none"
                style={{
                  backgroundColor: 'var(--bg-canvas)',
                  boxShadow: '0 0 0 1px var(--border-subtle)',
                }}
              />
              <Button variant="secondary" size="sm" onClick={handleDeny}>
                Confirm Deny
              </Button>
            </div>
          ) : null}

          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Button
              variant="primary"
              size="md"
              onClick={() => onDecision(approval.approval_id, 'allow_once')}
            >
              Allow once
            </Button>
            <Button
              variant="secondary"
              size="md"
              onClick={() => onDecision(approval.approval_id, 'allow_session')}
            >
              Allow session
            </Button>
            <Button
              variant="secondary"
              size="md"
              onClick={() => {
                if (showDenyReason) {
                  handleDeny();
                } else {
                  setShowDenyReason(true);
                }
              }}
            >
              Deny
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
