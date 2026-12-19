import { flushSync } from 'react-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import type { DesktopServerConnection } from '../../../electron/bridge';
import { mapBackendThemeToMode, useLayoutStore } from '../stores/layoutStore';
import { translate, type TranslationKey } from '../i18n';
import { queryKeys } from '../stores/queryClient';
import { useStreamStore, type PendingAttachment } from '../stores/streamStore';
import { notifyError, notifyInfo } from '../stores/toastStore';
import { resolveServerConnection } from '../transport/connection';
import type {
  ApprovalResponseCommand,
  SessionDetailResponse,
  SessionListResponse,
  ServerEventEnvelope,
} from '../transport/generated';
import { DesktopHttpClient } from '../transport/http';
import { SessionSocketClient } from '../transport/ws';

export function notifyTurn(event: ServerEventEnvelope, title?: string | null) {
  const bridge = window.neuroDesktop;
  const { language, notifications } = useLayoutStore.getState();
  if (!bridge?.notifyUser || !notifications) return;
  const headings: Partial<Record<ServerEventEnvelope['type'], TranslationKey>> = {
    approval_requested: 'notify.approval',
    user_input_requested: 'notify.question',
    turn_completed: 'notify.done',
    turn_failed: 'notify.failed',
    turn_cancelled: 'notify.stopped',
  };
  const heading = headings[event.type];
  if (!heading) return;
  const tool = event.type === 'approval_requested' ? event.payload?.tool_name : null;
  const body = [
    typeof tool === 'string' ? tool : null,
    title || translate(language, 'nav.untitledConversation'),
  ]
    .filter(Boolean)
    .join(' · ');
  void bridge
    .notifyUser({ sessionId: event.session_id, title: translate(language, heading), body })
    .catch(() => undefined);
}

export type BackendConnectionState = 'connecting' | 'connected' | 'error';

export interface ServerContextValue {
  connection: DesktopServerConnection | null;
  client: DesktopHttpClient | null;
  connectionState: BackendConnectionState;
  bootError: string | null;
  isSwitchingWorkspace: boolean;
  switchWorkspace: (
    select: () => Promise<DesktopServerConnection | null | undefined>,
  ) => Promise<DesktopServerConnection | undefined>;
  retryConnection: () => Promise<void>;
  sendPrompt: (
    sessionId: string,
    text: string,
    attachments?: PendingAttachment[],
  ) => Promise<boolean>;
  cancelTurn: (sessionId: string) => void;
  respondApproval: (
    sessionId: string,
    approvalId: string,
    decision: ApprovalResponseCommand['decision'],
    reason?: string,
    scopeCandidateId?: string,
  ) => void;
  respondUserInput: (
    sessionId: string,
    requestId: string,
    payload: { answer?: string; selectedOption?: string },
  ) => void;
  ensureSessionSocket: (sessionId: string) => SessionSocketClient | null;
}

const ServerContext = createContext<ServerContextValue | null>(null);

export function ServerProvider({
  children,
  initialConnection,
  httpClientOverride,
}: {
  children: ReactNode;
  initialConnection?: DesktopServerConnection;
  httpClientOverride?: DesktopHttpClient;
}) {
  const queryClient = useQueryClient();
  const [connection, setConnectionState] = useState<DesktopServerConnection | null>(
    initialConnection ?? null,
  );
  const [connectionState, setBackendState] = useState<BackendConnectionState>(
    initialConnection ? 'connected' : 'connecting',
  );
  const [bootError, setBootError] = useState<string | null>(null);
  const socketsRef = useRef<Map<string, SessionSocketClient>>(new Map());
  const switching = useRef(false);
  const [isSwitchingWorkspace, setSwitching] = useState(false);
  const generation = useRef(0);

  useEffect(() => {
    if (connection?.workspace) useLayoutStore.getState().rememberWorkspace(connection.workspace);
  }, [connection?.workspace]);
  useEffect(
    () =>
      window.neuroDesktop?.onNotificationClick?.((id) => {
        useLayoutStore.setState({ searchOpen: false });
        useLayoutStore.getState().selectSession(id);
      }),
    [],
  );

  // Keep `system` theme mode synchronized with OS appearance changes.
  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const onChange = () => useLayoutStore.getState().syncSystemTheme();
    mq.addEventListener?.('change', onChange);
    return () => mq.removeEventListener?.('change', onChange);
  }, []);

  const connectAndVerify = useCallback(async () => {
    if (switching.current) return;
    const attempt = ++generation.current;
    setBackendState('connecting');
    setBootError(null);
    try {
      const conn = await resolveServerConnection();
      const probeClient =
        httpClientOverride ??
        new DesktopHttpClient({
          baseUrl: conn.baseUrl,
          token: conn.token,
        });
      await probeClient.getHealth();
      if (generation.current !== attempt) return;
      setConnectionState(conn);
      setBackendState('connected');
      void queryClient.invalidateQueries();
    } catch (error: unknown) {
      if (generation.current !== attempt) return;
      const msg = error instanceof Error ? error.message : 'Failed to connect to local server';
      setBootError(msg);
      setBackendState('error');
    }
  }, [httpClientOverride, queryClient]);

  useEffect(() => {
    if (initialConnection) return;
    void connectAndVerify();
  }, [initialConnection, connectAndVerify]);

  const closeAllSockets = useCallback(() => {
    const previous = socketsRef.current;
    socketsRef.current = new Map();
    for (const sock of previous.values()) {
      sock.close();
    }
  }, []);

  useEffect(() => closeAllSockets, [closeAllSockets]);

  const setConnection = useCallback(
    (next: DesktopServerConnection) => {
      closeAllSockets();
      queryClient.clear();
      useStreamStore.setState({ sessions: {} });
      useLayoutStore.setState({
        activeView: 'workspace',
        activeSessionId: null,
        history: [null],
        historyIndex: 0,
        restoredPrompt: undefined,
        searchOpen: false,
        collapsedProjects: {},
        showCheckpoints: false,
      });
      setConnectionState(next);
      setBackendState('connected');
      setBootError(null);
    },
    [closeAllSockets, queryClient],
  );

  const client = useMemo(() => {
    if (httpClientOverride) return httpClientOverride;
    if (!connection) return null;
    return new DesktopHttpClient({
      baseUrl: connection.baseUrl,
      token: connection.token,
    });
  }, [connection, httpClientOverride]);

  const ensureSessionSocket = useCallback(
    (sessionId: string): SessionSocketClient | null => {
      if (!connection || switching.current) return null;
      const existing = socketsRef.current.get(sessionId);
      if (existing) return existing;

      const store = useStreamStore.getState();
      const socket = new SessionSocketClient({
        wsBaseUrl: connection.wsBaseUrl,
        token: connection.token,
        sessionId,
        onStatusChange: (status) => {
          if (socketsRef.current.get(sessionId) !== socket) return;
          useStreamStore.getState().setConnectionStatus(sessionId, status);
          if (status === 'disconnected' || status === 'reconnecting') {
            useStreamStore.getState().resetOnDisconnect(sessionId);
          }
        },
        onEvent: (envelope) => {
          if (socketsRef.current.get(sessionId) !== socket) return;
          useStreamStore.getState().applyServerEvent(envelope);
          const title =
            queryClient.getQueryData<SessionDetailResponse>(queryKeys.sessionDetail(sessionId))
              ?.session.title ??
            queryClient
              .getQueryData<SessionListResponse>(queryKeys.sessions())
              ?.sessions.find((session) => session.id === sessionId)?.title;
          notifyTurn(envelope, title);
          if (
            envelope.type === 'tool_started' ||
            envelope.type === 'tool_completed' ||
            envelope.type === 'tool_failed' ||
            envelope.type.startsWith('turn_')
          ) {
            void queryClient.invalidateQueries({ queryKey: queryKeys.subagents(sessionId) });
            void queryClient.invalidateQueries({ queryKey: queryKeys.backgroundTasks(sessionId) });
          }
          if (envelope.type === 'turn_failed') {
            const errMsg =
              typeof envelope.payload?.error === 'string' ? envelope.payload.error : 'Turn failed';
            const needsProvider =
              /provider|credential|api key|not configured|unknown provider/i.test(errMsg);
            notifyError(
              'Agent turn failed',
              errMsg,
              needsProvider
                ? {
                    label: 'Open Settings',
                    onClick: () => useLayoutStore.getState().openSettings('providers'),
                  }
                : undefined,
            );
          } else if (envelope.type === 'error') {
            const errMsg =
              typeof envelope.payload?.message === 'string'
                ? envelope.payload.message
                : 'Server error';
            notifyError('Session error', errMsg);
          }

          if (
            envelope.type === 'turn_completed' ||
            envelope.type === 'turn_failed' ||
            envelope.type === 'turn_cancelled'
          ) {
            void queryClient
              .invalidateQueries({ queryKey: queryKeys.sessionDetail(sessionId) })
              .finally(() => {
                useStreamStore.getState().clearPendingUserMessage(sessionId);
              });
            void queryClient.invalidateQueries({ queryKey: queryKeys.diff(sessionId) });
            void queryClient.invalidateQueries({ queryKey: queryKeys.undo(sessionId) });
            void queryClient.invalidateQueries({ queryKey: queryKeys.checkpoints(sessionId) });
            void queryClient.invalidateQueries({ queryKey: queryKeys.trace(sessionId) });
            void queryClient.invalidateQueries({ queryKey: ['sessions'] });
            void queryClient.invalidateQueries({ queryKey: queryKeys.worktrees });
            void queryClient.invalidateQueries({ queryKey: queryKeys.terminals });
            void queryClient.invalidateQueries({ queryKey: queryKeys.workspace });
          } else if (envelope.type === 'workspace_undo_state') {
            void queryClient.invalidateQueries({ queryKey: queryKeys.undo(sessionId) });
            void queryClient.invalidateQueries({ queryKey: queryKeys.checkpoints(sessionId) });
            void queryClient.invalidateQueries({ queryKey: queryKeys.diff(sessionId) });
          } else if (envelope.type === 'compaction_completed') {
            void queryClient.invalidateQueries({ queryKey: queryKeys.sessionDetail(sessionId) });
          }
        },
      });
      store.setConnectionStatus(sessionId, 'connecting');
      socketsRef.current.set(sessionId, socket);
      socket.connect();
      return socket;
    },
    [connection, queryClient],
  );

  const switchWorkspace = useCallback<ServerContextValue['switchWorkspace']>(
    async (select) => {
      if (switching.current) return;
      switching.current = true;
      generation.current++;
      const previous = [...socketsRef.current.keys()];
      closeAllSockets();
      // Commit terminal cleanup before Electron can retire the old process.
      flushSync(() => setSwitching(true));
      let changed = false;
      try {
        const next = await select();
        if (!next) return;
        flushSync(() => setConnection(next));
        changed = true;
        return next;
      } finally {
        switching.current = false;
        setSwitching(false);
        if (!changed) for (const id of previous) ensureSessionSocket(id);
      }
    },
    [closeAllSockets, ensureSessionSocket, setConnection],
  );

  const sendPrompt = useCallback(
    async (
      sessionId: string,
      text: string,
      attachments: PendingAttachment[] = [],
    ): Promise<boolean> => {
      const socket = ensureSessionSocket(sessionId);
      if (!socket) {
        notifyError('Cannot send message', 'Local Neuro Code backend is not connected.', {
          label: 'Retry',
          onClick: () => {
            void connectAndVerify();
          },
        });
        return false;
      }

      const cached = queryClient.getQueryData<SessionDetailResponse | null>(
        queryKeys.sessionDetail(sessionId),
      );
      const pending = {
        text,
        attachments,
        baselineMessageCount: cached?.messages.length ?? 0,
        userOrdinal: cached?.messages.filter((message) => message.role === 'user').length ?? 0,
      };
      if (socket.getStatus() !== 'connected') {
        useStreamStore.getState().stagePrompt(sessionId, pending);
        const deadline = Date.now() + 5_000;
        while (socket.getStatus() !== 'connected' && Date.now() < deadline) {
          await new Promise((resolve) => setTimeout(resolve, 40));
        }
      }

      let sent = false;
      try {
        sent = socket.sendPrompt(
          text,
          attachments.map(({ path, name }) => ({ path, filename: name })),
        );
      } finally {
        if (!sent) useStreamStore.getState().clearPendingUserMessage(sessionId);
      }
      if (sent) {
        useStreamStore.getState().beginTurn(sessionId, pending);
      } else {
        notifyError(
          'WebSocket not connected',
          'Could not deliver message to the session stream. Please retry.',
          {
            label: 'Retry',
            onClick: () => {
              void connectAndVerify();
            },
          },
        );
      }
      return sent;
    },
    [connectAndVerify, ensureSessionSocket],
  );

  const cancelTurn = useCallback((sessionId: string) => {
    const ok = socketsRef.current.get(sessionId)?.sendCancel();
    if (ok) {
      notifyInfo('Cancelling current turn…');
    }
  }, []);

  const respondApproval = useCallback(
    (
      sessionId: string,
      approvalId: string,
      decision: ApprovalResponseCommand['decision'],
      reason?: string,
      scopeCandidateId?: string,
    ) => {
      const ok = socketsRef.current
        .get(sessionId)
        ?.sendApprovalResponse(approvalId, decision, reason, scopeCandidateId);
      if (!ok) {
        notifyError('Approval response not sent', 'Session WebSocket is disconnected.');
      }
    },
    [],
  );

  const respondUserInput = useCallback(
    (
      sessionId: string,
      requestId: string,
      payload: { answer?: string; selectedOption?: string },
    ) => {
      const ok = socketsRef.current.get(sessionId)?.sendUserInputResponse(requestId, payload);
      if (!ok) {
        notifyError('Reply not sent', 'Session WebSocket is disconnected.');
      }
    },
    [],
  );

  const value = useMemo<ServerContextValue>(
    () => ({
      connection,
      client,
      connectionState,
      bootError,
      switchWorkspace,
      isSwitchingWorkspace,
      retryConnection: connectAndVerify,
      sendPrompt,
      cancelTurn,
      respondApproval,
      respondUserInput,
      ensureSessionSocket,
    }),
    [
      connection,
      client,
      connectionState,
      bootError,
      switchWorkspace,
      isSwitchingWorkspace,
      connectAndVerify,
      sendPrompt,
      cancelTurn,
      respondApproval,
      respondUserInput,
      ensureSessionSocket,
    ],
  );

  return (
    <ServerContext.Provider key={connection?.baseUrl} value={value}>
      {client && connectionState === 'connected' && <SyncPreferences client={client} />}
      {children}
    </ServerContext.Provider>
  );
}

export function useServer(): ServerContextValue {
  const ctx = useContext(ServerContext);
  if (!ctx) {
    throw new Error('useServer must be used inside ServerProvider');
  }
  return ctx;
}

// The same query receives startup, refetch and successful PATCH responses.
function SyncPreferences({ client }: { client: DesktopHttpClient }) {
  const { data, error } = useQuery({
    queryKey: queryKeys.settings,
    queryFn: () => client.getSettings(),
    retry: false,
  });
  useEffect(() => {
    const layout = useLayoutStore.getState();
    if (error) notifyError(translate(layout.language, 'native.settingsFailed'));
    if (!data) return;
    if (data.language !== layout.language) layout.setLanguage(data.language);
    const mode = mapBackendThemeToMode(data.theme);
    if (mode && mode !== layout.themeMode) layout.setThemeMode(mode);
  }, [data, error]);
  return null;
}
