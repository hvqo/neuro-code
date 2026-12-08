import {
  ArrowUp,
  Check,
  ChevronDown,
  GitBranch,
  Lock,
  Monitor,
  Paperclip,
  Plus,
  Square,
  X,
} from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import {
  Button,
  DropdownContent,
  DropdownItem,
  DropdownLabel,
  DropdownRoot,
  DropdownSeparator,
  DropdownTrigger,
  PopoverContent,
  PopoverRoot,
  PopoverTrigger,
} from '../../design-system/primitives';
import type {
  ContextUsageSchema,
  ProviderProfileSchema,
  SettingsResponse,
  WorkspaceMetadataResponse,
} from '../../transport/generated';
import { workspaceBasename } from '../sidebar/relativeTime';

export interface ComposerProps {
  workspace: WorkspaceMetadataResponse | null;
  settings: SettingsResponse | null;
  providers: ProviderProfileSchema[];
  contextUsage: ContextUsageSchema | null;
  isStreaming: boolean;
  isCompacting: boolean;
  onSend: (text: string, attachmentPaths: string[]) => void;
  onCancel: () => void;
  onSelectWorkspace: () => void;
  onSwitchProvider: (profile: string) => void;
  onUpdateSettings: (patch: {
    interaction_mode?: SettingsResponse['interaction_mode'];
    reasoning_effort?: SettingsResponse['reasoning_effort'];
  }) => void;
  onCompact: () => void;
}

const MODE_LABELS: Record<SettingsResponse['interaction_mode'], string> = {
  normal: 'Normal',
  'accept-edits': 'Accept Edits',
  plan: 'Plan',
  auto: 'Auto',
};

const EFFORT_LEVELS: SettingsResponse['reasoning_effort'][] = [
  'low',
  'medium',
  'high',
  'xhigh',
  'max',
];

export function Composer({
  workspace,
  settings,
  providers,
  contextUsage,
  isStreaming,
  isCompacting,
  onSend,
  onCancel,
  onSelectWorkspace,
  onSwitchProvider,
  onUpdateSettings,
  onCompact,
}: ComposerProps) {
  const [text, setText] = useState('');
  const [attachments, setAttachments] = useState<string[]>([]);
  const [attachOpen, setAttachOpen] = useState(false);
  const [attachPath, setAttachPath] = useState('');
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`;
  }, [text]);

  const handleSubmit = () => {
    const trimmed = text.trim();
    if (!trimmed || isStreaming) return;
    onSend(trimmed, attachments);
    setText('');
    setAttachments([]);
  };

  const addAttachment = () => {
    const cleaned = attachPath.trim();
    if (!cleaned) return;
    if (!attachments.includes(cleaned)) {
      setAttachments((prev) => [...prev, cleaned]);
    }
    setAttachPath('');
    setAttachOpen(false);
  };

  const workspaceLabel = workspace ? workspaceBasename(workspace.workspace) : 'workspace';
  const branchLabel = workspace?.git
    ? workspace.git.branch || workspace.git.head_sha.slice(0, 7)
    : null;
  const activeMode = settings?.interaction_mode ?? workspace?.interaction_mode ?? 'normal';
  const activeEffort = settings?.reasoning_effort ?? workspace?.reasoning_effort ?? 'high';
  const activeModel = workspace?.selected_model || workspace?.selected_provider || 'Model';

  const ratio = contextUsage?.utilization_ratio ?? 0;
  const percent = Math.min(100, Math.max(0, Math.round(ratio * 100)));

  return (
    <div className="mx-auto w-full max-w-[780px] px-4 pb-4 pt-2">
      {/* Upper recessed soft-gray capsule strip: Local · <workspace> · <branch> */}
      <div className="mb-1.5 flex items-center justify-start px-2">
        <button
          type="button"
          onClick={onSelectWorkspace}
          title={workspace?.workspace || 'Switch workspace directory'}
          className="inline-flex max-w-full cursor-pointer items-center gap-1.5 rounded-full px-3 py-1 text-xs transition-colors hover:bg-[var(--bg-hover)]"
          style={{
            backgroundColor: 'var(--bg-surface-subtle)',
            color: 'var(--text-secondary)',
          }}
        >
          <Monitor className="h-3 w-3 shrink-0" style={{ color: 'var(--text-muted)' }} />
          <span>Local</span>
          <span style={{ color: 'var(--text-muted)' }}>·</span>
          <span className="truncate font-medium" style={{ color: 'var(--text-primary)' }}>
            {workspaceLabel}
          </span>
          {branchLabel ? (
            <>
              <span style={{ color: 'var(--text-muted)' }}>·</span>
              <span className="inline-flex items-center gap-1 truncate font-mono text-[11px]">
                <GitBranch className="h-3 w-3 shrink-0" style={{ color: 'var(--text-muted)' }} />
                {branchLabel}
              </span>
            </>
          ) : null}
        </button>
      </div>

      {/* Lower main iOS rounded floating card (22px radius) */}
      <div
        className="rounded-[22px] px-3.5 pb-2.5 pt-3"
        style={{
          backgroundColor: 'var(--bg-canvas)',
          boxShadow: 'var(--shadow-composer)',
        }}
      >
        {attachments.length > 0 ? (
          <div className="mb-2 flex flex-wrap gap-1.5">
            {attachments.map((filePath) => (
              <span
                key={filePath}
                className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 font-mono text-[11px]"
                style={{
                  backgroundColor: 'var(--bg-surface-soft)',
                  color: 'var(--text-secondary)',
                }}
              >
                <Paperclip className="h-3 w-3" />
                {filePath}
                <button
                  type="button"
                  aria-label={`Remove ${filePath}`}
                  onClick={() => setAttachments((prev) => prev.filter((p) => p !== filePath))}
                  className="cursor-pointer hover:text-[var(--text-primary)]"
                >
                  <X className="h-3 w-3" />
                </button>
              </span>
            ))}
          </div>
        ) : null}

        <textarea
          ref={textareaRef}
          rows={1}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              handleSubmit();
            }
          }}
          placeholder="Ask anything, @ to mention, / for actions"
          aria-label="Prompt input"
          className="max-h-[200px] min-h-[28px] w-full resize-none bg-transparent px-1 text-[14.5px] leading-relaxed outline-none placeholder:text-[var(--text-muted)]"
        />

        {/* Single-row bottom control bar */}
        <div className="mt-2.5 flex items-center justify-between gap-2">
          {/* Left cluster: + attachment, Model + Effort pill */}
          <div className="flex min-w-0 items-center gap-1.5">
            <PopoverRoot open={attachOpen} onOpenChange={setAttachOpen}>
              <PopoverTrigger asChild>
                <Button variant="icon" size="sm" aria-label="Attach file">
                  <Plus className="h-4 w-4" />
                </Button>
              </PopoverTrigger>
              <PopoverContent align="start" side="top" className="w-72">
                <div className="mb-2 text-xs font-medium">Attach workspace file</div>
                <div className="flex gap-1.5">
                  <input
                    autoFocus
                    value={attachPath}
                    onChange={(e) => setAttachPath(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        e.preventDefault();
                        addAttachment();
                      }
                    }}
                    placeholder="Relative or absolute file path…"
                    className="flex-1 rounded-lg px-2.5 py-1.5 font-mono text-xs outline-none"
                    style={{ backgroundColor: 'var(--bg-surface-soft)' }}
                  />
                  <Button variant="primary" size="sm" onClick={addAttachment}>
                    Add
                  </Button>
                </div>
              </PopoverContent>
            </PopoverRoot>

            <DropdownRoot>
              <DropdownTrigger asChild>
                <button
                  type="button"
                  aria-label="Select model and reasoning effort"
                  className="inline-flex h-7 max-w-[240px] cursor-pointer items-center gap-1.5 rounded-full px-2.5 text-xs transition-colors hover:bg-[var(--bg-hover)]"
                  style={{
                    backgroundColor: 'var(--bg-surface-soft)',
                    color: 'var(--text-primary)',
                  }}
                >
                  <span className="truncate font-medium">{activeModel}</span>
                  <span style={{ color: 'var(--text-muted)' }}>·</span>
                  <span className="uppercase" style={{ color: 'var(--text-secondary)' }}>
                    {activeEffort}
                  </span>
                  <ChevronDown className="h-3 w-3 shrink-0" style={{ color: 'var(--text-muted)' }} />
                </button>
              </DropdownTrigger>
              <DropdownContent align="start" side="top" className="w-60">
                <DropdownLabel>Model</DropdownLabel>
                {providers.map((profile) => {
                  const selectable = profile.available && profile.credential_configured;
                  return (
                    <DropdownItem
                      key={profile.name}
                      disabled={!selectable}
                      onSelect={() => onSwitchProvider(profile.name)}
                    >
                      <span className="truncate">
                        {profile.model}{' '}
                        <span className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                          ({profile.name})
                        </span>
                      </span>
                      {profile.selected ? <Check className="h-3.5 w-3.5 shrink-0" /> : null}
                    </DropdownItem>
                  );
                })}
                <DropdownSeparator />
                <DropdownLabel>Reasoning Effort</DropdownLabel>
                {EFFORT_LEVELS.map((level) => (
                  <DropdownItem
                    key={level}
                    onSelect={() => onUpdateSettings({ reasoning_effort: level })}
                  >
                    <span className="uppercase">{level}</span>
                    {activeEffort === level ? <Check className="h-3.5 w-3.5" /> : null}
                  </DropdownItem>
                ))}
              </DropdownContent>
            </DropdownRoot>
          </div>

          {/* Right cluster: Permission mode, ultra-thin Context Meter, circular Send/Stop */}
          <div className="flex shrink-0 items-center gap-2">
            <DropdownRoot>
              <DropdownTrigger asChild>
                <button
                  type="button"
                  aria-label="Permission mode"
                  className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-full px-2.5 text-xs transition-colors hover:bg-[var(--bg-hover)]"
                  style={{ color: 'var(--text-secondary)' }}
                >
                  <Lock className="h-3 w-3" />
                  <span>{MODE_LABELS[activeMode]}</span>
                  <ChevronDown className="h-3 w-3" style={{ color: 'var(--text-muted)' }} />
                </button>
              </DropdownTrigger>
              <DropdownContent align="end" side="top">
                <DropdownLabel>Permission Mode</DropdownLabel>
                {(Object.keys(MODE_LABELS) as SettingsResponse['interaction_mode'][]).map((mode) => (
                  <DropdownItem
                    key={mode}
                    onSelect={() => onUpdateSettings({ interaction_mode: mode })}
                  >
                    <span>{MODE_LABELS[mode]}</span>
                    {activeMode === mode ? <Check className="h-3.5 w-3.5" /> : null}
                  </DropdownItem>
                ))}
              </DropdownContent>
            </DropdownRoot>

            <PopoverRoot>
              <PopoverTrigger asChild>
                <button
                  type="button"
                  aria-label={`Context usage ${percent}%`}
                  className="inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-full px-2 text-[11px] transition-colors hover:bg-[var(--bg-hover)]"
                  style={{ color: 'var(--text-muted)' }}
                >
                  <span
                    className="h-1 w-9 overflow-hidden rounded-full"
                    style={{ backgroundColor: 'var(--bg-surface-soft)' }}
                  >
                    <span
                      className="block h-full rounded-full transition-all"
                      style={{
                        width: `${percent}%`,
                        backgroundColor: 'var(--text-primary)',
                      }}
                    />
                  </span>
                  <span className="tabular-nums">{percent}%</span>
                </button>
              </PopoverTrigger>
              <PopoverContent align="end" side="top" className="w-60">
                <div className="space-y-2">
                  <div className="flex items-center justify-between text-xs">
                    <span style={{ color: 'var(--text-secondary)' }}>Context Window</span>
                    <span className="tabular-nums font-medium">{percent}%</span>
                  </div>
                  <div className="tabular-nums text-xs" style={{ color: 'var(--text-muted)' }}>
                    {(contextUsage?.estimated_tokens ?? 0).toLocaleString()} /{' '}
                    {(contextUsage?.context_window_tokens ?? 0).toLocaleString()} tokens
                  </div>
                  <Button
                    variant="secondary"
                    size="sm"
                    className="w-full"
                    disabled={isStreaming || isCompacting}
                    onClick={onCompact}
                  >
                    {isCompacting ? 'Compacting…' : 'Compact context (/compact)'}
                  </Button>
                </div>
              </PopoverContent>
            </PopoverRoot>

            {isStreaming ? (
              <Button
                variant="circle"
                size="md"
                aria-label="Stop generation"
                onClick={onCancel}
              >
                <Square className="h-3 w-3 fill-current" />
              </Button>
            ) : (
              <Button
                variant="circle"
                size="md"
                aria-label="Send message"
                disabled={!text.trim()}
                onClick={handleSubmit}
              >
                <ArrowUp className="h-4 w-4" />
              </Button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
