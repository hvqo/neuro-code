import { useQueryClient } from '@tanstack/react-query';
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
import { queryKeys } from '../stores/queryClient';
import { useStreamStore } from '../stores/streamStore';
import { resolveServerConnection } from '../transport/connection';
import type { ApprovalResponseCommand, PromptAttachmentSchema } from '../transport/generated';
import { DesktopHttpClient } from '../transport/http';
import { SessionSocketClient } from '../transport/ws';

export interface ServerContextValue {
  connection: DesktopServerConnection | null;
  client: DesktopHttpClient | null;
  bootError: string | null;
  setConnection: (next: DesktopServerConnection) => void;
  sendPrompt: (sessionId: string, text: string, attachments?: PromptAttachmentSchema[]) => Promise<boolean>;
  cancelTurn: (sessionId: string) => void;
  respondApproval: (
    sessionId: string,
    approvalId: string,
    decision: ApprovalResponseCommand['decision'],
    reason?: string,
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
  const [bootError, setBootError] = useState<string | null>(null);
  const socketsRef = useRef<Map<string, SessionSocketClient>>(new Map());

  useEffect(() => {
    if (initialConnection) return;
    let active = true;
    resolveServerConnection()
      .then((conn) => {
        if (active) setConnectionState(conn);
      })
      .catch((error: unknown) => {
        if (active) {
          setBootError(error instanceof Error ? error.message : 'Failed to connect to local server');
        }
      });
    return () => {
      active = false;
    };
  }, [initialConnection]);

  const closeAllSockets = useCallback(() => {
    for (const sock of socketsRef.current.values()) {
      sock.close();
    }
    socketsRef.current.clear();
  }, []);

  useEffect(() => closeAllSockets, [closeAllSockets]);

  const setConnection = useCallback(
    (next: DesktopServerConnection) => {
      closeAllSockets();
      setConnectionState(next);
      setBootError(null);
      void queryClient.invalidateQueries();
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
      if (!connection) return null;
      const existing = socketsRef.current.get(sessionId);
      if (existing) return existing;

      const store = useStreamStore.getState();
      const socket = new SessionSocketClient({
        wsBaseUrl: connection.wsBaseUrl,
        token: connection.token,
        sessionId,
        onStatusChange: (status) => {
          useStreamStore.getState().setConnectionStatus(sessionId, status);
          if (status === 'disconnected' || status === 'reconnecting') {
            useStreamStore.getState().resetOnDisconnect(sessionId);
          }
        },
        onEvent: (envelope) => {
          useStreamStore.getState().applyServerEvent(envelope);
          if (
            envelope.type === 'turn_completed' ||
            envelope.type === 'turn_failed' ||
            envelope.type === 'turn_cancelled'
          ) {
            void queryClient.invalidateQueries({ queryKey: queryKeys.sessionDetail(sessionId) });
            void queryClient.invalidateQueries({ queryKey: queryKeys.diff(sessionId) });
            void queryClient.invalidateQueries({ queryKey: queryKeys.undo(sessionId) });
            void queryClient.invalidateQueries({ queryKey: queryKeys.trace(sessionId) });
            void queryClient.invalidateQueries({ queryKey: ['sessions'] });
            void queryClient.invalidateQueries({ queryKey: queryKeys.workspace });
          } else if (envelope.type === 'workspace_undo_state') {
            void queryClient.invalidateQueries({ queryKey: queryKeys.undo(sessionId) });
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

  const sendPrompt = useCallback(
    async (
      sessionId: string,
      text: string,
      attachments: PromptAttachmentSchema[] = [],
    ): Promise<boolean> => {
      const socket = ensureSessionSocket(sessionId);
      if (!socket) return false;

      // Wait briefly if the socket was just created and is still opening.
      if (socket.getStatus() !== 'connected') {
        const deadline = Date.now() + 4_000;
        while (socket.getStatus() !== 'connected' && Date.now() < deadline) {
          await new Promise((resolve) => setTimeout(resolve, 40));
        }
      }

      const sent = socket.sendPrompt(text, attachments);
      if (sent) {
        useStreamStore.getState().beginTurn(sessionId);
      }
      return sent;
    },
    [ensureSessionSocket],
  );

  const cancelTurn = useCallback((sessionId: string) => {
    socketsRef.current.get(sessionId)?.sendCancel();
  }, []);

  const respondApproval = useCallback(
    (
      sessionId: string,
      approvalId: string,
      decision: ApprovalResponseCommand['decision'],
      reason?: string,
    ) => {
      socketsRef.current.get(sessionId)?.sendApprovalResponse(approvalId, decision, reason);
    },
    [],
  );

  const respondUserInput = useCallback(
    (
      sessionId: string,
      requestId: string,
      payload: { answer?: string; selectedOption?: string },
    ) => {
      socketsRef.current.get(sessionId)?.sendUserInputResponse(requestId, payload);
    },
    [],
  );

  const value = useMemo<ServerContextValue>(
    () => ({
      connection,
      client,
      bootError,
      setConnection,
      sendPrompt,
      cancelTurn,
      respondApproval,
      respondUserInput,
      ensureSessionSocket,
    }),
    [
      connection,
      client,
      bootError,
      setConnection,
      sendPrompt,
      cancelTurn,
      respondApproval,
      respondUserInput,
      ensureSessionSocket,
    ],
  );

  return <ServerContext.Provider value={value}>{children}</ServerContext.Provider>;
}

export function useServer(): ServerContextValue {
  const ctx = useContext(ServerContext);
  if (!ctx) {
    throw new Error('useServer must be used inside ServerProvider');
  }
  return ctx;
}
