import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState } from 'react';
import { RotateCcw } from 'lucide-react';
import { RestoreDialog, useCheckpoints } from '../workbench/Checkpoints';
import type { CheckpointSchema } from '../../transport/generated';
import { ConnectionBanner } from '../../app/ConnectionBanner';
import { useServer } from '../../app/ServerContext';
import { NeuroLogo } from '../../design-system/NeuroLogo';
import { useT } from '../../i18n';
import { useLayoutStore } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import {
  type PendingAttachment,
  EMPTY_SESSION_STREAM,
  buildConversationBlocks,
  splitLiveTurn,
  useStreamStore,
} from '../../stores/streamStore';
import { notifyError, notifyInfo, notifySuccess } from '../../stores/toastStore';
import { creationError, unavailable, useWorktrees, withWorktree } from '../worktrees';
import type {
  ContextUsageSchema,
  CreateSessionRequest,
  SettingsResponse,
} from '../../transport/generated';
import { MessageAttachments } from './MessageAttachments';
import { MessageActions } from './MessageActions';
import { ApprovalCard, ApprovalSummary } from './ApprovalCard';
import { Composer } from './Composer';
import { MarkdownContent } from './MarkdownContent';
import { TurnProcessDisclosure } from './TurnProcessDisclosure';
import { UserInputCard } from './UserInputCard';

export function ConversationPane() {
  const {
    client,
    connection,
    setConnection,
    sendPrompt,
    cancelTurn,
    respondApproval,
    respondUserInput,
    ensureSessionSocket,
  } = useServer();
  const queryClient = useQueryClient();
  const t = useT();

  const sidebarOpen = useLayoutStore((s) => s.sidebarOpen);
  const activeSessionId = useLayoutStore((s) => s.activeSessionId);
  const selectSession = useLayoutStore((s) => s.selectSession);
  const openSettings = useLayoutStore((s) => s.openSettings);
  const language = useLayoutStore((s) => s.language);

  const [execution, setExecution] = useState<CreateSessionRequest>({});
  const [creating, setCreating] = useState(false);
  const trees = useWorktrees();
  type Seed = { id: number; text: string; edit?: boolean };
  const [draftSeed, storeSeed] = useState<(Seed & { owner: string | null }) | null>(null);
  const setDraftSeed = (seed: Seed | null) =>
    storeSeed(seed && { ...seed, owner: activeSessionId });

  useEffect(() => {
    setExecution({});
    setDraftSeed(null);
  }, [activeSessionId, connection?.workspace]);

  const [restoreTarget, setRestoreTarget] = useState<CheckpointSchema>();
  const restoredPrompt = useLayoutStore((s) => s.restoredPrompt);
  useEffect(() => {
    if (restoredPrompt && restoredPrompt.sessionId === activeSessionId) {
      setDraftSeed({ id: Date.now(), text: restoredPrompt.text });
      useLayoutStore.setState({ restoredPrompt: undefined });
    }
  }, [restoredPrompt, activeSessionId]);
  useEffect(() => setRestoreTarget(undefined), [activeSessionId]);

  const stream = useStreamStore((s) =>
    activeSessionId ? (s.sessions[activeSessionId] ?? EMPTY_SESSION_STREAM) : EMPTY_SESSION_STREAM,
  );
  const clearError = useStreamStore((s) => s.clearError);

  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const pinnedToBottomRef = useRef(true);

  useEffect(() => {
    pinnedToBottomRef.current = true;
    if (activeSessionId) {
      ensureSessionSocket(activeSessionId);
    }
  }, [activeSessionId, ensureSessionSocket]);

  const workspaceQuery = useQuery({
    queryKey: queryKeys.workspace,
    queryFn: async () => {
      if (!client) throw new Error('Server unavailable');
      return client.getWorkspace();
    },
    enabled: Boolean(client),
  });

  const settingsQuery = useQuery({
    queryKey: queryKeys.settings,
    queryFn: async () => {
      if (!client) throw new Error('Server unavailable');
      return client.getSettings();
    },
    enabled: Boolean(client),
  });

  const providersQuery = useQuery({
    queryKey: queryKeys.providers,
    queryFn: async () => {
      if (!client) throw new Error('Server unavailable');
      return client.listProviders();
    },
    enabled: Boolean(client),
  });

  const detailQuery = useQuery({
    queryKey: queryKeys.sessionDetail(activeSessionId ?? '__none__'),
    queryFn: async () => {
      if (!client || !activeSessionId) return null;
      return client.getSessionDetail(activeSessionId);
    },
    enabled: Boolean(client && activeSessionId),
  });

  const updateSettings = useMutation({
    mutationFn: async (patch: {
      interaction_mode?: SettingsResponse['interaction_mode'];
      reasoning_effort?: SettingsResponse['reasoning_effort'];
    }) => {
      if (!client) throw new Error('Backend server is not connected');
      return client.updateSettings(patch);
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(queryKeys.settings, updated);
      void queryClient.invalidateQueries({ queryKey: queryKeys.workspace });
    },
    onError: (error) => notifyError('Failed to update settings', error),
  });

  const switchProvider = useMutation({
    mutationFn: async (profile: string) => {
      if (!client) throw new Error('Backend server is not connected');
      return client.switchActiveProvider({ profile });
    },
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.providers });
      void queryClient.invalidateQueries({ queryKey: queryKeys.workspace });
      notifySuccess(`Switched to ${res.selected_profile}`, res.model);
    },
    onError: (error) => notifyError('Failed to switch provider', error),
  });

  const compactMutation = useMutation({
    mutationFn: async () => {
      if (!client) throw new Error('Backend server is not connected');
      if (!activeSessionId) throw new Error('Open or start a conversation before compacting');
      return client.compactSession(activeSessionId);
    },
    onSuccess: (res) => {
      if (activeSessionId) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.sessionDetail(activeSessionId) });
      }
      notifySuccess(
        res.compacted ? 'Context compacted' : 'Compaction skipped',
        res.reason ?? undefined,
      );
    },
    onError: (error) => notifyError('Failed to compact context', error),
  });

  const providers = providersQuery.data?.profiles ?? [];
  const hasReadyProvider = providers.some((p) => p.available && p.credential_configured);

  const handleSend = async (promptText: string, attachments: PendingAttachment[]) => {
    if (!client) {
      notifyError('Cannot send message', 'Local Neuro Code backend is not connected.');
      return false;
    }
    if (providersQuery.isSuccess && !hasReadyProvider) {
      notifyError(
        language === 'zh-CN' ? '尚未配置可用模型供应商' : 'No model provider configured',
        language === 'zh-CN'
          ? '请先在“设置 → 模型与供应商”中添加 API Key 后再发送消息。'
          : 'Configure a provider profile and API key in Settings before starting a turn.',
        {
          label: t('banner.configureProvider'),
          onClick: () => openSettings('providers'),
        },
      );
      return false;
    }

    if (blocked) return false;
    try {
      let targetSessionId = activeSessionId;
      const newTree = canChooseEnvironment && execution.execution_mode === 'worktree';
      if (!targetSessionId || newTree) {
        setCreating(true);
        const created = await client.createSession(
          newTree
            ? {
                execution_mode: 'worktree',
                branch_name: execution.branch_name?.trim() || undefined,
                project_id: detailQuery.data?.session.project_id,
              }
            : {},
        );
        void queryClient.invalidateQueries({ queryKey: queryKeys.worktrees });
        targetSessionId = created.session.id;
        selectSession(targetSessionId);
        void queryClient.invalidateQueries({ queryKey: ['sessions'] });
      }
      pinnedToBottomRef.current = true;
      return await sendPrompt(targetSessionId, promptText, attachments);
    } catch (error) {
      notifyError(
        execution.execution_mode === 'worktree'
          ? t('worktree.createFailed')
          : 'Failed to start conversation turn',
        creationError(t, error),
      );
      return false;
    } finally {
      setCreating(false);
    }
  };

  const handleStarterClick = (promptText: string) => {
    if (!hasReadyProvider) {
      // Fill the composer so the user sees the prompt immediately and guide them to configure a provider.
      setDraftSeed({ id: Date.now(), text: promptText });
      notifyInfo(
        language === 'zh-CN' ? '已填入提示词' : 'Prompt filled in composer',
        language === 'zh-CN'
          ? '请先配置模型供应商后即可发送。'
          : 'Configure a model provider in Settings to run this prompt.',
      );
      return;
    }
    void handleSend(promptText, []);
  };

  const handleSelectWorkspace = async () => {
    if (!window.neuroDesktop) {
      notifyInfo(
        language === 'zh-CN' ? '请在桌面端窗口中切换工作区' : 'Available in Electron window',
        workspaceQuery.data?.workspace || connection?.workspace || '.',
      );
      return;
    }
    try {
      const picked = await window.neuroDesktop.selectWorkspaceDirectory();
      if (!picked.cancelled && picked.connection) {
        selectSession(null);
        setConnection(picked.connection);
        notifySuccess(
          language === 'zh-CN' ? '已切换工作区' : 'Workspace switched',
          picked.workspace,
        );
      }
    } catch (error) {
      notifyError('Failed to switch workspace', error);
    }
  };

  const messages = detailQuery.data?.messages ?? [];
  const canChooseEnvironment =
    !activeSessionId ||
    Boolean(
      detailQuery.data &&
      detailQuery.data.session.execution_mode !== 'worktree' &&
      !messages.length &&
      !stream.isStreaming &&
      !stream.pendingUserMessage,
    );
  const currentSession = detailQuery.data
    ? withWorktree(detailQuery.data.session, trees.data?.worktrees)
    : undefined;
  const checkpoints = useCheckpoints(
    activeSessionId,
    !!currentSession && !unavailable(currentSession),
  );
  const nodes = checkpoints.data?.checkpoints;
  const byOrdinal = useMemo(
    () =>
      new Map(
        nodes?.filter((n) => n.available && n.user_ordinal != null).map((n) => [n.user_ordinal, n]),
      ),
    [nodes],
  );
  const gitAvailable = trees.data?.git_available ?? false;
  const blocked =
    creating ||
    Boolean(activeSessionId && !detailQuery.data) ||
    unavailable(currentSession) ||
    (canChooseEnvironment && execution.execution_mode === 'worktree' && !gitAvailable);
  const prompts = messages.filter((m) => m.role === 'user').map((m) => m.content);
  const conversationBlocks = useMemo(() => buildConversationBlocks(messages), [messages]);
  const turnDurationByOrdinal = useMemo(() => {
    const map = new Map<number, number>();
    for (const entry of stream.turnDurations) {
      map.set(entry.userOrdinal, entry.durationMs);
    }
    return map;
  }, [stream.turnDurations]);
  const liveTurn = useMemo(() => splitLiveTurn(stream), [stream.timeline, stream.toolActivities]);
  const liveWorking = stream.isStreaming && !liveTurn.answer;
  const liveProcessDurationMs =
    !liveWorking && liveTurn.answerStartedAt !== null && stream.turnStartedAt !== null
      ? Math.max(0, liveTurn.answerStartedAt - stream.turnStartedAt)
      : null;
  const activeProvider = useMemo(
    () =>
      providers.find((p) => p.selected) ??
      providers.find((p) => p.name === workspaceQuery.data?.selected_provider) ??
      null,
    [providers, workspaceQuery.data?.selected_provider],
  );
  const contextUsage: ContextUsageSchema | null = useMemo(() => {
    const live = stream.liveContextUsage;
    const persisted = detailQuery.data?.context_usage ?? null;
    const estimated = live?.estimated_tokens ?? persisted?.estimated_tokens ?? null;
    const windowTokens =
      live?.context_window_tokens ??
      persisted?.context_window_tokens ??
      activeProvider?.context_window_tokens ??
      null;
    if (estimated === null && windowTokens === null) {
      return null;
    }
    const ratio =
      estimated !== null && windowTokens !== null && windowTokens > 0
        ? Math.round((estimated / windowTokens) * 10000) / 10000
        : (live?.utilization_ratio ?? persisted?.utilization_ratio ?? null);
    return {
      estimated_tokens: estimated,
      context_window_tokens: windowTokens,
      utilization_ratio: ratio,
    };
  }, [
    activeProvider?.context_window_tokens,
    detailQuery.data?.context_usage,
    stream.liveContextUsage,
  ]);

  const shouldShowPendingUserMessage = Boolean(
    stream.pendingUserMessage &&
    !messages.slice(stream.pendingUserMessage.baselineMessageCount).some((m) => m.role === 'user'),
  );

  const handleScroll = () => {
    const el = scrollContainerRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    pinnedToBottomRef.current = distanceFromBottom <= 64;
  };

  useEffect(() => {
    const el = scrollContainerRef.current;
    if (!el || !pinnedToBottomRef.current) return;
    el.scrollTop = el.scrollHeight;
  }, [
    activeSessionId,
    messages.length,
    shouldShowPendingUserMessage,
    stream.streamingText,
    stream.streamingReasoning,
    stream.toolActivities.length,
    stream.pendingApprovals.length,
    stream.pendingUserInputs.length,
  ]);

  const showEmptyState =
    messages.length === 0 &&
    !shouldShowPendingUserMessage &&
    !stream.isStreaming &&
    !stream.streamingText &&
    stream.toolActivities.length === 0;

  const starterSuggestions = [t('empty.prompt1'), t('empty.prompt2'), t('empty.prompt3')];

  return (
    <section
      aria-label="Conversation workspace"
      className={`${
        sidebarOpen ? 'neuro-main-sheet-framed' : 'neuro-main-sheet'
      } relative flex min-w-0 flex-1 flex-col overflow-hidden`}
    >
      <ConnectionBanner />
      {activeSessionId && restoreTarget && nodes && (
        <RestoreDialog
          sessionId={activeSessionId}
          entries={nodes}
          target={restoreTarget}
          close={() => setRestoreTarget(undefined)}
        />
      )}

      {/* Main conversation stream or clean empty state */}
      <div
        ref={scrollContainerRef}
        onScroll={handleScroll}
        className="@container min-h-0 flex-1 overflow-y-auto px-4"
      >
        {showEmptyState ? (
          <div className="mx-auto flex h-full max-w-[680px] flex-col items-center justify-center pb-6 text-center">
            <div className="mb-2.5">
              <NeuroLogo size="lg" />
            </div>
            <p
              className="mt-1 tracking-[-0.01em]"
              style={{
                fontSize: 'var(--font-body)',
                color: 'var(--text-secondary)',
              }}
            >
              {t('empty.subtitle')}
            </p>
            <div className="mt-7 grid w-full grid-cols-1 gap-3 @[520px]:grid-cols-3">
              {starterSuggestions.map((suggestion) => (
                <button
                  key={suggestion}
                  type="button"
                  disabled={blocked}
                  onClick={() => handleStarterClick(suggestion)}
                  className="neuro-card neuro-card-interactive cursor-pointer rounded-[12px] px-4 py-3.5 text-left text-[13.5px] leading-relaxed"
                  style={{
                    color: 'var(--text-secondary)',
                  }}
                >
                  {suggestion}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="mx-auto max-w-[780px] space-y-5 pb-8 pt-4">
            {conversationBlocks.map((block) => {
              if (block.kind === 'user') {
                const node = byOrdinal.get(block.userOrdinal);
                return (
                  <div key={block.key} className="group flex items-center justify-end gap-1.5">
                    <MessageActions
                      text={block.message.content}
                      onEdit={() =>
                        setDraftSeed({ id: Date.now(), text: block.message.content, edit: true })
                      }
                    />
                    {node && !stream.isStreaming && (
                      <button
                        type="button"
                        title={t('checkpoint.before')}
                        aria-label={t('checkpoint.before')}
                        onClick={() => setRestoreTarget(node)}
                        className="rounded-lg p-2 text-[var(--text-muted)] opacity-0 transition-opacity group-hover:opacity-100 hover:bg-[var(--bg-hover)] focus:opacity-100"
                      >
                        <RotateCcw size={14} />
                      </button>
                    )}
                    <div
                      className="max-w-[82%] whitespace-pre-wrap rounded-[18px] px-4 py-2.5"
                      style={{
                        backgroundColor: 'var(--bg-surface-soft)',
                        color: 'var(--text-primary)',
                        fontSize: 'var(--font-body)',
                        lineHeight: 1.65,
                        boxShadow: '0 0 0 0.5px var(--border-hairline)',
                      }}
                    >
                      <MessageAttachments
                        client={client}
                        sessionId={activeSessionId}
                        stored={block.message.attachments}
                      />
                      {block.message.content}
                    </div>
                  </div>
                );
              }
              const recordedDuration =
                block.userOrdinal !== null
                  ? (turnDurationByOrdinal.get(block.userOrdinal) ?? null)
                  : null;
              const prompt = block.userOrdinal === null ? undefined : prompts[block.userOrdinal];
              return (
                <div key={block.key} className="group space-y-1.5">
                  <TurnProcessDisclosure
                    steps={block.turn.process}
                    working={false}
                    durationMs={recordedDuration}
                  />
                  {block.turn.answer ? (
                    <>
                      <MarkdownContent content={block.turn.answer} />
                      <MessageActions
                        text={block.turn.answer}
                        onRetry={
                          !stream.isStreaming && !creating && !blocked && prompt
                            ? () => {
                                if (window.confirm(t('composer.confirmRetry')))
                                  void handleSend(prompt, []);
                              }
                            : undefined
                        }
                      />
                    </>
                  ) : null}
                </div>
              );
            })}

            {/* Optimistic user message bubble visible immediately while turn is running */}
            {shouldShowPendingUserMessage && stream.pendingUserMessage ? (
              <div
                className="neuro-surface-enter flex justify-end"
                data-testid="pending-user-message"
              >
                <div
                  className="max-w-[82%] whitespace-pre-wrap rounded-[18px] px-4 py-2.5"
                  style={{
                    backgroundColor: 'var(--bg-surface-soft)',
                    color: 'var(--text-primary)',
                    fontSize: 'var(--font-body)',
                    lineHeight: 1.65,
                    boxShadow: '0 0 0 0.5px var(--border-hairline)',
                  }}
                >
                  <MessageAttachments
                    client={client}
                    sessionId={activeSessionId}
                    pending={stream.pendingUserMessage.attachments}
                  />
                  {stream.pendingUserMessage.text}
                </div>
              </div>
            ) : null}

            {/* Live streaming turn projection: work process stays open while working, folds automatically when answer starts */}
            {stream.isStreaming || liveTurn.process.length > 0 || liveTurn.answer ? (
              <div className="space-y-1.5">
                <TurnProcessDisclosure
                  steps={liveTurn.process}
                  working={liveWorking}
                  startedAt={stream.turnStartedAt}
                  durationMs={liveProcessDurationMs}
                />
                {liveTurn.answer ? <MarkdownContent content={liveTurn.answer} /> : null}
              </div>
            ) : null}

            {/* Inline error banner if a turn failed */}
            {stream.lastError ? (
              <div
                className="flex items-center justify-between gap-3 rounded-2xl px-4 py-3 text-[13.5px]"
                style={{
                  backgroundColor: 'var(--bg-surface-subtle)',
                  color: 'var(--text-secondary)',
                  boxShadow: '0 0 0 1px var(--border-subtle)',
                }}
              >
                <span>{stream.lastError}</span>
                {activeSessionId ? (
                  <button
                    type="button"
                    onClick={() => clearError(activeSessionId)}
                    className="cursor-pointer font-medium hover:underline"
                  >
                    {t('action.close')}
                  </button>
                ) : null}
              </div>
            ) : null}

            {/* Inline Approval & ask_user cards directly above Composer */}
            {stream.lastApproval && <ApprovalSummary result={stream.lastApproval} />}
            {activeSessionId && stream.pendingApprovals.length > 0 ? (
              <div className="space-y-2.5 pt-2">
                {stream.pendingApprovals.map((approval) => (
                  <ApprovalCard
                    key={approval.approval_id}
                    approval={approval}
                    onDecision={(approvalId, decision, reason, scopeId) =>
                      respondApproval(activeSessionId, approvalId, decision, reason, scopeId)
                    }
                  />
                ))}
              </div>
            ) : null}

            {activeSessionId && stream.pendingUserInputs.length > 0 ? (
              <div className="space-y-2.5 pt-2">
                {stream.pendingUserInputs.map((req) => (
                  <UserInputCard
                    key={req.request_id}
                    request={req}
                    onRespond={(requestId, payload) =>
                      respondUserInput(activeSessionId, requestId, payload)
                    }
                  />
                ))}
              </div>
            ) : null}
          </div>
        )}
      </div>

      {/* Dedicated bottom Composer dock in normal flow so streaming text is never covered */}
      <div
        className="relative z-20 shrink-0 pt-2"
        style={{
          background:
            'linear-gradient(to bottom, var(--composer-fade-top) 0%, var(--composer-fade-bottom) 24px)',
        }}
      >
        <Composer
          key={activeSessionId ?? 'draft'}
          client={client}
          sessionId={activeSessionId}
          workspaceKey={connection?.workspace}
          onStart={async (mode) => {
            if (!client || creating || stream.isStreaming) return;
            setCreating(true);
            try {
              const result =
                mode === 'fork' && activeSessionId
                  ? await client.forkSession(activeSessionId)
                  : await client.createSession({
                      execution_mode: mode === 'worktree' ? 'worktree' : 'local',
                      project_id: currentSession?.project_id,
                    });
              selectSession(result.session.id);
              void queryClient.invalidateQueries({ queryKey: ['sessions'] });
              void queryClient.invalidateQueries({ queryKey: queryKeys.worktrees });
            } catch (error) {
              notifyError(t('slash.failed'), creationError(t, error));
            } finally {
              setCreating(false);
            }
          }}
          onUndo={() => {
            if (
              !activeSessionId ||
              !client ||
              blocked ||
              stream.isStreaming ||
              !window.confirm(t('composer.confirmUndo'))
            )
              return;
            void client
              .executeSessionUndo(activeSessionId)
              .then((result) => {
                if (!result.rolled_back) {
                  notifyError(t('composer.undoError'), result.reason ?? undefined);
                  return;
                }
                for (const queryKey of [
                  queryKeys.diff(activeSessionId),
                  queryKeys.undo(activeSessionId),
                  queryKeys.checkpoints(activeSessionId),
                  queryKeys.worktrees,
                  queryKeys.workspace,
                  queryKeys.git,
                ]) {
                  void queryClient.invalidateQueries({ queryKey });
                }
                notifyInfo(t('checkpoint.restored'));
              })
              .catch((error) => notifyError(t('composer.undoError'), error));
          }}
          session={currentSession}
          gitAvailable={gitAvailable}
          canChooseEnvironment={canChooseEnvironment}
          sending={creating || Boolean(activeSessionId && !detailQuery.data)}
          execution={execution}
          onExecutionChange={setExecution}
          workspace={workspaceQuery.data ?? null}
          settings={settingsQuery.data ?? null}
          providers={providers}
          contextUsage={contextUsage}
          isStreaming={stream.isStreaming}
          isCompacting={stream.isCompacting || compactMutation.isPending}
          draftSeed={draftSeed?.owner === activeSessionId ? draftSeed : null}
          onSend={handleSend}
          onCancel={() => {
            if (activeSessionId) cancelTurn(activeSessionId);
          }}
          onSelectWorkspace={() => void handleSelectWorkspace()}
          onSwitchProvider={(profile) => switchProvider.mutate(profile)}
          onUpdateSettings={(patch) => updateSettings.mutate(patch)}
          onCompact={() => compactMutation.mutate()}
          onOpenProviderSettings={() => openSettings('providers')}
        />
      </div>
    </section>
  );
}
