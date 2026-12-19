import {
  ArrowUp,
  Check,
  ChevronDown,
  FolderOpen,
  GitBranch,
  Lock,
  Monitor,
  Paperclip,
  Plus,
  Settings,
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
import type { DesktopHttpClient } from '../../transport/http';
import type { PendingAttachment } from '../../stores/streamStore';
import { useDraft, localFile, useFileInput } from './useDraft';
import { useSuggestions } from './Suggestions';
import { useT } from '../../i18n';
import { unavailableLabel } from '../worktrees';
import { notifyError } from '../../stores/toastStore';
import type {
  ContextUsageSchema,
  CreateSessionRequest,
  SessionSummarySchema,
  ProviderProfileSchema,
  SettingsResponse,
  WorkspaceMetadataResponse,
} from '../../transport/generated';
import { workspaceBasename } from '../sidebar/relativeTime';

export interface ComposerProps {
  client?: DesktopHttpClient | null;
  sessionId?: string | null;
  workspaceKey?: string;
  onUndo?: () => void;
  onStart?: (mode: 'local' | 'worktree' | 'fork') => void;
  workspace: WorkspaceMetadataResponse | null;
  session?: SessionSummarySchema;
  canChooseEnvironment?: boolean;
  gitAvailable?: boolean;
  sending?: boolean;
  execution?: CreateSessionRequest;
  onExecutionChange?: (execution: CreateSessionRequest) => void;
  settings: SettingsResponse | null;
  providers: ProviderProfileSchema[];
  contextUsage: ContextUsageSchema | null;
  isStreaming: boolean;
  isCompacting: boolean;
  draftSeed?: { id: number; text: string; edit?: boolean } | null;
  onSend: (text: string, attachments: PendingAttachment[]) => void | Promise<boolean>;
  onCancel: () => void;
  onSelectWorkspace: () => void;
  onSwitchProvider: (profile: string) => void;
  onUpdateSettings: (patch: {
    interaction_mode?: SettingsResponse['interaction_mode'];
    reasoning_effort?: SettingsResponse['reasoning_effort'];
  }) => void;
  onCompact: () => void;
  onOpenProviderSettings?: () => void;
}

const EFFORT_LEVELS: SettingsResponse['reasoning_effort'][] = [
  'low',
  'medium',
  'high',
  'xhigh',
  'max',
];

type PermissionTier = 'normal' | 'accept-edits' | 'auto';

const PERMISSION_MODES: PermissionTier[] = ['normal', 'accept-edits', 'auto'];

function normalizePermissionTier(
  mode: SettingsResponse['interaction_mode'] | undefined,
): PermissionTier {
  if (mode === 'accept-edits' || mode === 'auto') {
    return mode;
  }
  return 'normal';
}

function formatCompactTokens(tokens: number): string {
  if (tokens >= 1_000_000) return `${(tokens / 1_000_000).toFixed(1)}M`;
  if (tokens >= 1_000) return `${(tokens / 1_000).toFixed(1)}k`;
  return `${tokens}`;
}

export function Composer(props: ComposerProps) {
  const id = props.sessionId ?? props.session?.id;
  const key = JSON.stringify([
    props.workspaceKey ?? props.workspace?.workspace ?? '',
    id ?? '__new__',
  ]);
  return <DraftComposer key={key} {...props} sessionId={id} storageId={key} />;
}

function DraftComposer({
  client,
  sessionId,
  storageId,
  onStart,
  onUndo,
  workspace,
  session,
  canChooseEnvironment = !session,
  gitAvailable = Boolean(workspace?.git),
  sending = false,
  execution = {},
  onExecutionChange,
  settings,
  providers,
  contextUsage,
  isStreaming,
  isCompacting,
  draftSeed,
  onSend,
  onCancel,
  onSelectWorkspace,
  onSwitchProvider,
  onUpdateSettings,
  onCompact,
  onOpenProviderSettings,
}: ComposerProps & { storageId: string }) {
  const t = useT();
  const { text, setText, attachments, setAttachments, clear } = useDraft(storageId);
  const media = useFileInput(client, (items) =>
    setAttachments((prev) => [...new Map([...prev, ...items].map((a) => [a.path, a])).values()]),
  );
  const [submitting, setSubmitting] = useState(false);
  const [attachOpen, setAttachOpen] = useState(false);
  const [attachPath, setAttachPath] = useState('');
  const fileInput = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    if (draftSeed?.text) {
      if (draftSeed.edit) {
        if ((text || attachments.length) && !window.confirm(t('composer.replace'))) return;
        setAttachments([]);
      }
      setText(draftSeed.text);
      textareaRef.current?.focus();
    }
  }, [draftSeed]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  }, [text]);

  const bound = session?.execution_mode === 'worktree';
  const choosing = canChooseEnvironment && !bound;
  const draftTree = choosing && execution.execution_mode === 'worktree';
  const unavailable = bound && session.worktree_state !== 'ready';
  const disabled =
    unavailable || sending || submitting || media.busy || (draftTree && !gitAvailable);
  const suggestions = useSuggestions({
    input: textareaRef,
    client: unavailable ? null : client,
    sessionId: sessionId ?? undefined,
    text,
    setText,
    onStart,
    onUndo,
    onCompact,
    busy: isStreaming || disabled || isCompacting,
  });

  const handleSubmit = () => {
    const trimmed = text.trim();
    if (!trimmed || isStreaming || disabled) return;
    suggestions.close();
    const sent = onSend(trimmed, attachments);
    if (!sent) {
      clear();
      return;
    }
    setSubmitting(true);
    void sent
      .then((ok) => {
        if (ok) clear();
      })
      .finally(() => setSubmitting(false));
  };

  const addAttachment = () => {
    const cleaned = attachPath.trim();
    if (!cleaned) return;
    if (!attachments.some((file) => file.path === cleaned)) {
      setAttachments((prev) => [...prev, localFile(cleaned)]);
    }
    setAttachPath('');
    setAttachOpen(false);
  };

  const pickFilesFromDisk = async () => {
    if (!window.neuroDesktop || typeof window.neuroDesktop.getPathForFile === 'function') {
      fileInput.current?.click();
      return;
    }
    if (!window.neuroDesktop.selectAttachmentFiles) return;
    try {
      const picked = await window.neuroDesktop.selectAttachmentFiles();
      if (!picked.cancelled && picked.paths.length > 0) {
        setAttachments((prev) => [
          ...prev,
          ...picked.paths.filter((path) => !prev.some((file) => file.path === path)).map(localFile),
        ]);
        setAttachOpen(false);
      }
    } catch (error) {
      notifyError('Failed to select files', error);
    }
  };

  const workspaceLabel = workspace ? workspaceBasename(workspace.workspace) : 'workspace';
  const branchLabel = workspace?.git
    ? workspace.git.branch || workspace.git.head_sha.slice(0, 7)
    : null;
  const activeMode = normalizePermissionTier(
    settings?.interaction_mode ?? workspace?.interaction_mode,
  );
  const activeEffort = settings?.reasoning_effort ?? workspace?.reasoning_effort ?? 'high';
  const activeModel = workspace?.selected_model || workspace?.selected_provider || 'Model';

  const estimatedTokens = contextUsage?.estimated_tokens ?? 0;
  const windowTokens = contextUsage?.context_window_tokens ?? null;
  const hasWindow = typeof windowTokens === 'number' && windowTokens > 0;
  const computedRatio = hasWindow
    ? (contextUsage?.utilization_ratio ?? estimatedTokens / windowTokens)
    : 0;
  const clampedRatio = Math.min(1, Math.max(0, computedRatio));
  const percent = Math.round(clampedRatio * 100);
  const meterLabel = hasWindow
    ? estimatedTokens > 0 && clampedRatio > 0 && percent === 0
      ? '<1%'
      : `${percent}%`
    : formatCompactTokens(estimatedTokens);
  const meterBarWidth = hasWindow
    ? estimatedTokens > 0 && clampedRatio > 0 && percent === 0
      ? 2
      : percent
    : 0;

  return (
    <div className="mx-auto w-full max-w-[780px] px-4 pb-4 pt-1">
      <div
        className="mb-1.5 flex min-w-0 flex-wrap items-center gap-1.5 px-1.5 text-[var(--text-secondary)]"
        style={{ fontSize: 'var(--font-composer-control)' }}
      >
        <div className="neuro-acrylic-card inline-flex max-w-full items-center gap-1 rounded-full p-1">
          {bound ? (
            <span
              title={session.worktree_path ?? session.cwd}
              className="inline-flex min-w-0 items-center gap-1.5 px-2"
            >
              <Lock className="h-3 w-3 shrink-0" />
              {t('worktree.name')} ·
              <span className="truncate font-mono">{session.worktree_branch ?? 'HEAD'}</span>
            </span>
          ) : (
            <>
              <button
                type="button"
                disabled={!choosing || sending}
                aria-pressed={!draftTree}
                onClick={() => onExecutionChange?.({})}
                className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 aria-pressed:bg-[var(--bg-active-nav)]"
              >
                <Monitor className="h-3.5 w-3.5" />
                {t('composer.local')}
              </button>
              {choosing && (
                <span title={gitAvailable ? undefined : t('worktree.disabled')}>
                  <button
                    type="button"
                    disabled={!gitAvailable || sending}
                    aria-pressed={draftTree}
                    onClick={() => onExecutionChange?.({ execution_mode: 'worktree' })}
                    className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 aria-pressed:bg-[var(--bg-active-nav)] disabled:opacity-40"
                  >
                    <GitBranch className="h-3.5 w-3.5" />
                    {t('worktree.name')}
                  </button>
                </span>
              )}
              <button
                type="button"
                title={workspace?.workspace}
                onClick={onSelectWorkspace}
                className="inline-flex min-w-0 items-center gap-1.5 rounded-full px-2 py-0.5 hover:bg-[var(--bg-hover)]"
              >
                <span className="truncate font-medium text-[var(--text-primary)]">
                  {workspaceLabel}
                </span>
                {!draftTree && branchLabel && (
                  <>
                    <GitBranch className="h-3 w-3 shrink-0" />
                    <span className="truncate font-mono text-xs">{branchLabel}</span>
                  </>
                )}
              </button>
            </>
          )}
        </div>
        {draftTree && (
          <input
            aria-label={t('worktree.branch')}
            placeholder={t('worktree.auto')}
            className="neuro-acrylic-card w-72 max-w-full rounded-full px-3 py-1 font-mono text-xs"
            maxLength={512}
            value={execution.branch_name ?? ''}
            disabled={sending}
            onChange={(e) =>
              onExecutionChange?.({ execution_mode: 'worktree', branch_name: e.target.value })
            }
          />
        )}
        {unavailable && (
          <span role="status">{unavailableLabel(t, session.worktree_unavailable_reason)}</span>
        )}
      </div>

      {/* Lower main translucent acrylic floating composer card (20px radius) */}
      <div
        className="neuro-acrylic-composer relative rounded-[20px] px-4 pb-3 pt-3.5"
        onDragOver={(event) => {
          if (Array.from(event.dataTransfer.types).includes('Files')) {
            event.preventDefault();
            media.setDrag(true);
          }
        }}
        onDragLeave={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node | null))
            media.setDrag(false);
        }}
        onDrop={(event) => {
          event.preventDefault();
          media.setDrag(false);
          void media.attach(Array.from(event.dataTransfer.files), false);
        }}
      >
        {suggestions.panel}
        {media.drag && (
          <div className="pointer-events-none absolute inset-0 z-30 grid place-items-center rounded-[20px] border border-dashed border-current text-xs backdrop-blur-md">
            {t('composer.drop')}
          </div>
        )}
        {media.busy && (
          <p role="status" className="text-xs">
            {t('composer.busy')}
          </p>
        )}
        {attachments.length > 0 ? (
          <div className="mb-2.5 flex flex-wrap gap-1.5">
            {attachments.map(({ path: filePath, name, preview }) => (
              <span
                key={filePath}
                className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 font-mono text-[12px]"
                style={{
                  backgroundColor: 'var(--bg-surface-soft)',
                  color: 'var(--text-secondary)',
                }}
              >
                {preview ? (
                  <img src={preview} alt={name} className="size-9 rounded-lg object-cover" />
                ) : (
                  <Paperclip className="h-3 w-3" />
                )}
                <span className="max-w-44 truncate" title={filePath}>
                  {name}
                </span>
                <button
                  type="button"
                  aria-label={t('composer.remove') + ' ' + name}
                  onClick={() => setAttachments((prev) => prev.filter((p) => p.path !== filePath))}
                  className="cursor-pointer hover:text-[var(--text-primary)]"
                >
                  <X className="h-3 w-3" />
                </button>
              </span>
            ))}
          </div>
        ) : null}

        <textarea
          data-composer-input
          ref={textareaRef}
          rows={1}
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            suggestions.track(e.target);
          }}
          onClick={(e) => suggestions.track(e.currentTarget)}
          onBlur={suggestions.close}
          onKeyUp={(e) => {
            if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key))
              suggestions.track(e.currentTarget);
          }}
          onPaste={(event) => {
            const pictures = Array.from(event.clipboardData.items ?? [])
              .filter((item) => item.type.startsWith('image/'))
              .map((item) => item.getAsFile())
              .filter((f): f is File => !!f);
            const images = pictures.length
              ? pictures
              : Array.from(event.clipboardData.files ?? []).filter((f) =>
                  f.type.startsWith('image/'),
                );
            if (images.length) {
              event.preventDefault();
              void media.attach(images, true);
            }
          }}
          onKeyDown={(e) => {
            if (suggestions.keyDown(e)) return;
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              handleSubmit();
            }
          }}
          placeholder={t('composer.placeholder')}
          aria-label="Prompt input"
          className="max-h-[220px] min-h-[30px] w-full resize-none bg-transparent px-1 leading-relaxed outline-none placeholder:text-[var(--text-muted)]"
          style={{ fontSize: 'var(--font-composer)' }}
        />

        {/* Single-row bottom control bar (wraps cleanly when center pane is narrow) */}
        <div className="mt-2.5 flex flex-wrap items-center justify-between gap-x-2 gap-y-2">
          {/* Left cluster: + attachment, Model + Effort pill */}
          <div className="flex min-w-0 items-center gap-1.5">
            <input
              ref={fileInput}
              type="file"
              hidden
              multiple
              accept={window.neuroDesktop ? undefined : 'image/png,image/jpeg,image/webp,image/gif'}
              aria-label={t('composer.chooseFromDisk')}
              onChange={(event) => {
                const files = Array.from(event.target.files ?? []);
                event.target.value = '';
                setAttachOpen(false);
                void media.attach(files, false);
              }}
            />
            <PopoverRoot open={attachOpen} onOpenChange={setAttachOpen}>
              <PopoverTrigger asChild>
                <Button variant="icon" size="sm" aria-label={t('composer.attachFile')}>
                  <Plus className="h-4 w-4" />
                </Button>
              </PopoverTrigger>
              <PopoverContent align="start" side="top" className="w-80">
                <div className="mb-2 text-[13px] font-medium">{t('composer.attachFile')}</div>
                <Button
                  variant="secondary"
                  size="sm"
                  className="mb-2.5 w-full"
                  onClick={() => void pickFilesFromDisk()}
                >
                  <FolderOpen className="h-3.5 w-3.5" />
                  {t('composer.chooseFromDisk')}
                </Button>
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
                    placeholder={t('composer.attachPathPlaceholder')}
                    className="flex-1 rounded-lg px-2.5 py-1.5 font-mono text-[12.5px] outline-none"
                    style={{ backgroundColor: 'var(--bg-surface-soft)' }}
                  />
                  <Button variant="primary" size="sm" onClick={addAttachment}>
                    {t('action.add')}
                  </Button>
                </div>
              </PopoverContent>
            </PopoverRoot>

            <DropdownRoot>
              <DropdownTrigger asChild>
                <button
                  type="button"
                  aria-label="Select model and reasoning effort"
                  className="inline-flex h-7 max-w-[200px] min-w-0 cursor-pointer items-center gap-1.5 rounded-full px-2.5 transition-[background-color,box-shadow,transform] duration-150 active:scale-[0.97] hover:bg-[var(--bg-hover)]"
                  style={{
                    fontSize: 'var(--font-composer-control)',
                    backgroundColor: 'var(--bg-surface-soft)',
                    color: 'var(--text-primary)',
                    boxShadow: '0 0 0 0.5px var(--border-hairline)',
                  }}
                >
                  <span className="truncate font-medium">{activeModel}</span>
                  <span className="shrink-0" style={{ color: 'var(--text-muted)' }}>
                    ·
                  </span>
                  <span className="shrink-0 uppercase" style={{ color: 'var(--text-secondary)' }}>
                    {activeEffort}
                  </span>
                  <ChevronDown
                    className="h-3.5 w-3.5 shrink-0"
                    style={{ color: 'var(--text-muted)' }}
                  />
                </button>
              </DropdownTrigger>
              <DropdownContent align="start" side="top" className="w-64">
                <DropdownLabel>{t('composer.modelAndEffort')}</DropdownLabel>
                {providers.length === 0 ? (
                  <DropdownItem onSelect={() => onOpenProviderSettings?.()}>
                    <span className="flex items-center gap-2 text-[13px]">
                      <Settings className="h-3.5 w-3.5" />
                      {t('composer.noProvidersConfigured')}
                    </span>
                  </DropdownItem>
                ) : (
                  providers.map((profile) => {
                    const selectable = profile.available && profile.credential_configured;
                    return (
                      <DropdownItem
                        key={profile.name}
                        disabled={!selectable}
                        onSelect={() => onSwitchProvider(profile.name)}
                      >
                        <span className="truncate">
                          {profile.model}{' '}
                          <span className="text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                            ({profile.name})
                          </span>
                        </span>
                        {profile.selected ? <Check className="h-3.5 w-3.5 shrink-0" /> : null}
                      </DropdownItem>
                    );
                  })
                )}
                {onOpenProviderSettings ? (
                  <>
                    <DropdownSeparator />
                    <DropdownItem onSelect={onOpenProviderSettings}>
                      <span className="flex items-center gap-2">
                        <Settings className="h-3.5 w-3.5" />
                        {t('settings.nav.providers')}…
                      </span>
                    </DropdownItem>
                  </>
                ) : null}
                <DropdownSeparator />
                <DropdownLabel>{t('composer.reasoningEffort')}</DropdownLabel>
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
                  aria-label={t('composer.permissionMode')}
                  className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-full px-2.5 transition-colors hover:bg-[var(--bg-hover)]"
                  style={{
                    fontSize: 'var(--font-composer-control)',
                    color: 'var(--text-secondary)',
                  }}
                >
                  <Lock className="h-3.5 w-3.5" />
                  <span>{t(`mode.${activeMode}`)}</span>
                  <ChevronDown className="h-3 w-3" style={{ color: 'var(--text-muted)' }} />
                </button>
              </DropdownTrigger>
              <DropdownContent align="end" side="top" className="w-[268px]">
                <DropdownLabel>{t('composer.permissionMode')}</DropdownLabel>
                {PERMISSION_MODES.map((mode) => {
                  const isSelected = activeMode === mode;
                  return (
                    <DropdownItem
                      key={mode}
                      onSelect={() => onUpdateSettings({ interaction_mode: mode })}
                      className="items-start py-2"
                    >
                      <div className="min-w-0 flex-1 pr-2">
                        <div
                          className="text-[13px] leading-snug"
                          style={{
                            fontWeight: isSelected ? 500 : 400,
                            color: 'var(--text-primary)',
                          }}
                        >
                          {t(`mode.${mode}`)}
                        </div>
                        <div
                          className="mt-0.5 text-[11.5px] leading-snug"
                          style={{ color: 'var(--text-muted)' }}
                        >
                          {t(`mode.${mode}Desc`)}
                        </div>
                      </div>
                      {isSelected ? (
                        <Check
                          className="mt-0.5 h-3.5 w-3.5 shrink-0"
                          style={{ color: 'var(--text-primary)' }}
                        />
                      ) : null}
                    </DropdownItem>
                  );
                })}
              </DropdownContent>
            </DropdownRoot>

            <PopoverRoot>
              <PopoverTrigger asChild>
                <button
                  type="button"
                  aria-label={`Context usage ${meterLabel}`}
                  className="inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-full px-2 text-[12px] transition-colors hover:bg-[var(--bg-hover)]"
                  style={{ color: 'var(--text-muted)' }}
                >
                  {hasWindow ? (
                    <span
                      className="h-1 w-9 overflow-hidden rounded-full"
                      style={{ backgroundColor: 'var(--bg-surface-soft)' }}
                    >
                      <span
                        className="block h-full rounded-full transition-all"
                        style={{
                          width: `${meterBarWidth}%`,
                          backgroundColor: 'var(--text-primary)',
                        }}
                      />
                    </span>
                  ) : null}
                  <span className="tabular-nums">{meterLabel}</span>
                </button>
              </PopoverTrigger>
              <PopoverContent align="end" side="top" className="w-64">
                <div className="space-y-2.5">
                  <div className="flex items-center justify-between text-[13px]">
                    <span style={{ color: 'var(--text-secondary)' }}>
                      {t('composer.contextWindow')}
                    </span>
                    <span className="tabular-nums font-medium">{meterLabel}</span>
                  </div>
                  <div
                    className="tabular-nums text-[12.5px]"
                    style={{ color: 'var(--text-muted)' }}
                  >
                    {hasWindow
                      ? `${estimatedTokens.toLocaleString()} / ${windowTokens.toLocaleString()} tokens`
                      : `${estimatedTokens.toLocaleString()} tokens`}
                  </div>
                  <Button
                    variant="secondary"
                    size="sm"
                    className="w-full"
                    disabled={isStreaming || isCompacting}
                    onClick={onCompact}
                  >
                    {isCompacting ? t('composer.compacting') : t('composer.compactNow')}
                  </Button>
                </div>
              </PopoverContent>
            </PopoverRoot>

            {isStreaming ? (
              <Button variant="circle" size="md" aria-label={t('composer.stop')} onClick={onCancel}>
                <Square className="h-3 w-3 fill-current" />
              </Button>
            ) : (
              <Button
                variant="circle"
                size="md"
                aria-label={t('composer.send')}
                disabled={!text.trim() || disabled}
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
