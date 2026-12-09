import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Minus, PanelLeft, PanelRight, Square, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { ConnectionBanner } from '../../app/ConnectionBanner';
import { useServer } from '../../app/ServerContext';
import { NeuroLogo } from '../../design-system/NeuroLogo';
import { Button, Tooltip } from '../../design-system/primitives';
import { useT } from '../../i18n';
import { useLayoutStore } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import {
  EMPTY_SESSION_STREAM,
  persistedToolCallsToActivities,
  useStreamStore,
} from '../../stores/streamStore';
import { notifyError, notifyInfo, notifySuccess } from '../../stores/toastStore';
import type { ContextUsageSchema, SettingsResponse } from '../../transport/generated';
import { ApprovalCard } from './ApprovalCard';
import { Composer } from './Composer';
import { MarkdownContent } from './MarkdownContent';
import { ThinkingDisclosure } from './ThinkingDisclosure';
import { ToolActivityList } from './ToolActivityGroup';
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
  const toggleSidebar = useLayoutStore((s) => s.toggleSidebar);
  const workbenchOpen = useLayoutStore((s) => s.workbenchOpen);
  const toggleWorkbench = useLayoutStore((s) => s.toggleWorkbench);
  const activeSessionId = useLayoutStore((s) => s.activeSessionId);
  const selectSession = useLayoutStore((s) => s.selectSession);
  const openSettings = useLayoutStore((s) => s.openSettings);
  const language = useLayoutStore((s) => s.language);

  const [draftSeed, setDraftSeed] = useState<{ id: number; text: string } | null>(null);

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

  const handleSend = async (promptText: string, attachmentPaths: string[]) => {
    if (!client) {
      notifyError('Cannot send message', 'Local Neuro Code backend is not connected.');
      return;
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
      return;
    }

    try {
      let targetSessionId = activeSessionId;
      if (!targetSessionId) {
        const created = await client.createSession({});
        targetSessionId = created.session.id;
        selectSession(targetSessionId);
        void queryClient.invalidateQueries({ queryKey: ['sessions'] });
      }
      const attachments = attachmentPaths.map((filePath) => ({ path: filePath }));
      pinnedToBottomRef.current = true;
      await sendPrompt(targetSessionId, promptText, attachments);
    } catch (error) {
      notifyError('Failed to start conversation turn', error);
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
      !messages
        .slice(stream.pendingUserMessage.baselineMessageCount)
        .some((m) => m.role === 'user'),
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
  const isElectronNonMac =
    Boolean(window.neuroDesktop) && connection?.platform !== 'darwin';

  const starterSuggestions = [t('empty.prompt1'), t('empty.prompt2'), t('empty.prompt3')];

  return (
    <section
      aria-label="Conversation workspace"
      className="neuro-acrylic-canvas relative flex min-w-0 flex-1 flex-col overflow-hidden"
    >
      {/* Frosted acrylic sticky header: crisp 0.5px bottom hairline + blur behind scrolled chat */}
      <header className="neuro-acrylic-header drag-region z-20 flex h-11 shrink-0 items-center justify-between px-3">
        <div className="no-drag flex items-center gap-1.5">
          {!sidebarOpen ? (
            <Tooltip content={t('nav.expandSidebar')}>
              <Button
                variant="icon"
                size="sm"
                aria-label={t('nav.expandSidebar')}
                onClick={toggleSidebar}
              >
                <PanelLeft className="h-4 w-4" />
              </Button>
            </Tooltip>
          ) : null}
        </div>

        <div className="no-drag flex items-center gap-1">
          <Tooltip content={t('nav.toggleWorkbench')}>
            <Button
              variant="icon"
              size="sm"
              aria-label={t('nav.toggleWorkbench')}
              aria-pressed={workbenchOpen}
              onClick={toggleWorkbench}
            >
              <PanelRight className="h-4 w-4" />
            </Button>
          </Tooltip>

          {isElectronNonMac ? (
            <div className="ml-1 flex items-center gap-0.5 pl-1">
              <Button
                variant="icon"
                size="sm"
                aria-label="Minimize window"
                onClick={() => void window.neuroDesktop?.windowControls.minimize()}
              >
                <Minus className="h-3.5 w-3.5" />
              </Button>
              <Button
                variant="icon"
                size="sm"
                aria-label="Maximize window"
                onClick={() => void window.neuroDesktop?.windowControls.toggleMaximize()}
              >
                <Square className="h-3 w-3" />
              </Button>
              <Button
                variant="icon"
                size="sm"
                aria-label="Close window"
                onClick={() => void window.neuroDesktop?.windowControls.close()}
              >
                <X className="h-3.5 w-3.5" />
              </Button>
            </div>
          ) : null}
        </div>
      </header>

      <ConnectionBanner />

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
            {messages.map((message, index) => {
              if (message.role === 'user') {
                return (
                  <div key={`msg-${index}`} className="flex justify-end">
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
                      {message.content}
                    </div>
                  </div>
                );
              }
              if (message.role === 'assistant') {
                const persistedTools = persistedToolCallsToActivities(message.tool_calls);
                if (!message.reasoning && !message.content && persistedTools.length === 0) {
                  return null;
                }
                return (
                  <div key={`msg-${index}`} className="space-y-1">
                    {message.reasoning ? (
                      <ThinkingDisclosure reasoning={message.reasoning} elapsedMs={null} />
                    ) : null}
                    {persistedTools.length > 0 ? <ToolActivityList items={persistedTools} /> : null}
                    {message.content ? <MarkdownContent content={message.content} /> : null}
                  </div>
                );
              }
              return null;
            })}

            {/* Optimistic user message bubble visible immediately while turn is running */}
            {shouldShowPendingUserMessage && stream.pendingUserMessage ? (
              <div className="neuro-surface-enter flex justify-end" data-testid="pending-user-message">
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
                  {stream.pendingUserMessage.text}
                </div>
              </div>
            ) : null}

            {/* Live streaming turn projection */}
            {stream.isStreaming ||
            stream.streamingText ||
            stream.streamingReasoning ||
            stream.toolActivities.length > 0 ? (
              <div className="space-y-2">
                {stream.streamingReasoning ? (
                  <ThinkingDisclosure
                    reasoning={stream.streamingReasoning}
                    elapsedMs={stream.thinkingElapsedMs}
                    streaming={stream.isStreaming && !stream.streamingText}
                  />
                ) : null}

                <ToolActivityList items={stream.toolActivities} />

                {stream.streamingText ? (
                  <MarkdownContent content={stream.streamingText} />
                ) : stream.isStreaming && stream.toolActivities.length === 0 ? (
                  <div className="flex items-center gap-2 py-1">
                    <span
                      className="h-1.5 w-1.5 animate-pulse rounded-full"
                      style={{ backgroundColor: 'var(--text-secondary)' }}
                    />
                    <span
                      className="neuro-shimmer text-[13px] font-medium tracking-[-0.01em]"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      {t('conversation.working')}
                    </span>
                  </div>
                ) : null}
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
            {activeSessionId && stream.pendingApprovals.length > 0 ? (
              <div className="space-y-2.5 pt-2">
                {stream.pendingApprovals.map((approval) => (
                  <ApprovalCard
                    key={approval.approval_id}
                    approval={approval}
                    onDecision={(approvalId, decision, reason) =>
                      respondApproval(activeSessionId, approvalId, decision, reason)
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
            workspace={workspaceQuery.data ?? null}
            settings={settingsQuery.data ?? null}
            providers={providers}
            contextUsage={contextUsage}
            isStreaming={stream.isStreaming}
            isCompacting={stream.isCompacting || compactMutation.isPending}
            draftSeed={draftSeed}
            onSend={(promptText, paths) => void handleSend(promptText, paths)}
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
