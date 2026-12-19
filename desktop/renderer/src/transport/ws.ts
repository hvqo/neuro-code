import type {
  ApprovalResponseCommand,
  ClientCommand,
  PromptAttachmentSchema,
  ServerEventEnvelope,
  TerminalClientCommand,
  TerminalErrorEvent,
  TerminalExitEvent,
  TerminalOutputEvent,
  TerminalServerEvent,
} from './generated';

export type SocketConnectionStatus = 'disconnected' | 'connecting' | 'connected' | 'reconnecting';

export interface WebSocketLike {
  readonly readyState: number;
  onopen: ((ev: Event) => unknown) | null;
  onmessage: ((ev: MessageEvent) => unknown) | null;
  onerror: ((ev: Event) => unknown) | null;
  onclose: ((ev: CloseEvent) => unknown) | null;
  send(data: string): void;
  close(code?: number, reason?: string): void;
}

export type WebSocketFactory = (url: string) => WebSocketLike;

const WS_OPEN = 1;

export interface SessionSocketOptions {
  wsBaseUrl: string;
  token: string;
  sessionId: string;
  onEvent: (envelope: ServerEventEnvelope) => void;
  onStatusChange?: (status: SocketConnectionStatus) => void;
  heartbeatIntervalMs?: number;
  initialReconnectMs?: number;
  maxReconnectMs?: number;
  webSocketFactory?: WebSocketFactory;
}

export class SessionSocketClient {
  private readonly wsBaseUrl: string;
  private readonly token: string;
  private readonly sessionId: string;
  private readonly onEvent: (envelope: ServerEventEnvelope) => void;
  private readonly onStatusChange?: (status: SocketConnectionStatus) => void;
  private readonly heartbeatIntervalMs: number;
  private readonly initialReconnectMs: number;
  private readonly maxReconnectMs: number;
  private readonly createSocket: WebSocketFactory;

  private socket: WebSocketLike | null = null;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private reconnectAttempt = 0;
  private lastSeq = 0;
  private intentionallyClosed = false;
  private status: SocketConnectionStatus = 'disconnected';

  constructor(options: SessionSocketOptions) {
    this.wsBaseUrl = options.wsBaseUrl.replace(/\/+$/, '');
    this.token = options.token;
    this.sessionId = options.sessionId;
    this.onEvent = options.onEvent;
    this.onStatusChange = options.onStatusChange;
    this.heartbeatIntervalMs = options.heartbeatIntervalMs ?? 25_000;
    this.initialReconnectMs = options.initialReconnectMs ?? 500;
    this.maxReconnectMs = options.maxReconnectMs ?? 10_000;
    this.createSocket = options.webSocketFactory ?? ((url) => new WebSocket(url));
  }

  getStatus(): SocketConnectionStatus {
    return this.status;
  }

  getLastSeq(): number {
    return this.lastSeq;
  }

  connect(): void {
    this.intentionallyClosed = false;
    this.clearReconnectTimer();
    this.openSocket(this.reconnectAttempt > 0 ? 'reconnecting' : 'connecting');
  }

  close(): void {
    this.intentionallyClosed = true;
    this.clearHeartbeat();
    this.clearReconnectTimer();
    const active = this.socket;
    this.socket = null;
    if (active) {
      active.onopen = null;
      active.onmessage = null;
      active.onerror = null;
      active.onclose = null;
      try {
        active.close(1000, 'client closed');
      } catch {
        // Ignore already-closed sockets.
      }
    }
    this.setStatus('disconnected');
  }

  sendCommand(command: ClientCommand): boolean {
    if (!this.socket || this.socket.readyState !== WS_OPEN) {
      return false;
    }
    this.socket.send(JSON.stringify(command));
    return true;
  }

  sendPrompt(text: string, attachments: PromptAttachmentSchema[] = []): boolean {
    return this.sendCommand({
      type: 'prompt',
      text,
      attachments,
    });
  }

  sendCancel(): boolean {
    return this.sendCommand({ type: 'cancel' });
  }

  sendApprovalResponse(
    approvalId: string,
    decision: ApprovalResponseCommand['decision'],
    reason?: string,
    scopeCandidateId?: string,
  ): boolean {
    return this.sendCommand({
      type: 'approval_response',
      approval_id: approvalId,
      ...(scopeCandidateId ? { scope_candidate_id: scopeCandidateId } : {}),
      decision,
      ...(reason ? { reason } : {}),
    });
  }

  sendUserInputResponse(
    requestId: string,
    payload: { answer?: string; selectedOption?: string },
  ): boolean {
    return this.sendCommand({
      type: 'user_input_response',
      request_id: requestId,
      ...(payload.answer !== undefined ? { answer: payload.answer } : {}),
      ...(payload.selectedOption !== undefined ? { selected_option: payload.selectedOption } : {}),
    });
  }

  private openSocket(nextStatus: SocketConnectionStatus): void {
    this.setStatus(nextStatus);
    const url = `${this.wsBaseUrl}/api/v1/ws/sessions/${encodeURIComponent(this.sessionId)}?token=${encodeURIComponent(this.token)}`;
    const ws = this.createSocket(url);
    this.socket = ws;

    ws.onopen = () => {
      if (this.socket !== ws) return;
      this.reconnectAttempt = 0;
      this.setStatus('connected');
      this.startHeartbeat();
    };

    ws.onmessage = (event) => {
      if (this.socket !== ws || typeof event.data !== 'string') return;
      try {
        const envelope = JSON.parse(event.data) as ServerEventEnvelope;
        if (typeof envelope.seq !== 'number' || typeof envelope.type !== 'string') {
          return;
        }
        // Deduplicate by monotonic seq per session stream.
        if (envelope.seq <= this.lastSeq) {
          return;
        }
        this.lastSeq = envelope.seq;
        this.onEvent(envelope);
      } catch {
        // Ignore malformed server frames cleanly.
      }
    };

    ws.onerror = () => {
      // Close handler schedules backoff reconnect.
    };

    ws.onclose = () => {
      if (this.socket !== ws) return;
      this.socket = null;
      this.clearHeartbeat();
      if (this.intentionallyClosed) {
        this.setStatus('disconnected');
        return;
      }
      this.scheduleReconnect();
    };
  }

  private startHeartbeat(): void {
    this.clearHeartbeat();
    this.heartbeatTimer = setInterval(() => {
      this.sendCommand({ type: 'ping' });
    }, this.heartbeatIntervalMs);
  }

  private clearHeartbeat(): void {
    if (this.heartbeatTimer !== null) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
  }

  private scheduleReconnect(): void {
    this.clearReconnectTimer();
    const delay = Math.min(
      this.initialReconnectMs * 2 ** this.reconnectAttempt,
      this.maxReconnectMs,
    );
    this.reconnectAttempt += 1;
    this.setStatus('reconnecting');
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      if (!this.intentionallyClosed) {
        this.openSocket('reconnecting');
      }
    }, delay);
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private setStatus(next: SocketConnectionStatus): void {
    if (this.status !== next) {
      this.status = next;
      this.onStatusChange?.(next);
    }
  }
}

export interface TerminalSocketOptions {
  wsBaseUrl: string;
  token: string;
  terminalId: string;
  onOpen?: () => void;
  onOutput: (event: TerminalOutputEvent) => void;
  onExit?: (event: TerminalExitEvent) => void;
  onError?: (event: TerminalErrorEvent) => void;
  onClose?: () => void;
  webSocketFactory?: WebSocketFactory;
}

export class TerminalSocketClient {
  private readonly wsBaseUrl: string;
  private readonly token: string;
  private readonly terminalId: string;
  private readonly onOpen?: () => void;
  private readonly onOutput: (event: TerminalOutputEvent) => void;
  private readonly onExit?: (event: TerminalExitEvent) => void;
  private readonly onError?: (event: TerminalErrorEvent) => void;
  private readonly onClose?: () => void;
  private readonly createSocket: WebSocketFactory;
  private socket: WebSocketLike | null = null;

  constructor(options: TerminalSocketOptions) {
    this.wsBaseUrl = options.wsBaseUrl.replace(/\/+$/, '');
    this.token = options.token;
    this.terminalId = options.terminalId;
    this.onOpen = options.onOpen;
    this.onOutput = options.onOutput;
    this.onExit = options.onExit;
    this.onError = options.onError;
    this.onClose = options.onClose;
    this.createSocket = options.webSocketFactory ?? ((url) => new WebSocket(url));
  }

  connect(): void {
    const url = `${this.wsBaseUrl}/api/v1/ws/terminals/${encodeURIComponent(this.terminalId)}?token=${encodeURIComponent(this.token)}`;
    const ws = this.createSocket(url);
    this.socket = ws;
    ws.onopen = () => {
      if (this.socket === ws) this.onOpen?.();
    };

    ws.onmessage = (event) => {
      if (this.socket !== ws || typeof event.data !== 'string') return;
      try {
        const parsed = JSON.parse(event.data) as TerminalServerEvent;
        if (parsed.type === 'output') {
          this.onOutput(parsed);
        } else if (parsed.type === 'exit') {
          this.onExit?.(parsed);
        } else if (parsed.type === 'error') {
          this.onError?.(parsed);
        }
      } catch {
        // Ignore malformed frames.
      }
    };

    ws.onclose = () => {
      if (this.socket === ws) {
        this.socket = null;
        this.onClose?.();
      }
    };
  }

  private send(command: TerminalClientCommand): boolean {
    if (!this.socket || this.socket.readyState !== WS_OPEN) {
      return false;
    }
    this.socket.send(JSON.stringify(command));
    return true;
  }

  sendInput(data: string): boolean {
    return this.send({ type: 'input', data });
  }

  sendResize(cols: number, rows: number): boolean {
    return this.send({ type: 'resize', cols, rows });
  }

  sendSignal(signal: 'interrupt' | 'terminate' | 'kill'): boolean {
    return this.send({ type: 'signal', signal });
  }

  sendPing(): boolean {
    return this.send({ type: 'ping' });
  }

  close(): void {
    const active = this.socket;
    this.socket = null;
    if (active) {
      active.onmessage = null;
      active.onclose = null;
      try {
        active.close(1000, 'terminal closed');
      } catch {
        // Ignore already-closed sockets.
      }
    }
  }
}
