import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ServerEventEnvelope } from './generated';
import { DesktopApiError, DesktopHttpClient } from './http';
import { SessionSocketClient, type SocketConnectionStatus, type WebSocketLike } from './ws';

class MockWebSocket implements WebSocketLike {
  readonly url: string;
  readyState = 0; // CONNECTING
  onopen: ((ev: Event) => unknown) | null = null;
  onmessage: ((ev: MessageEvent) => unknown) | null = null;
  onerror: ((ev: Event) => unknown) | null = null;
  onclose: ((ev: CloseEvent) => unknown) | null = null;
  readonly sent: string[] = [];
  closed = false;

  constructor(url: string) {
    this.url = url;
  }

  send(data: string): void {
    this.sent.push(data);
  }

  close(): void {
    this.closed = true;
    this.readyState = 3;
  }

  simulateOpen(): void {
    this.readyState = 1;
    this.onopen?.(new Event('open'));
  }

  simulateMessage(data: unknown): void {
    const raw = typeof data === 'string' ? data : JSON.stringify(data);
    this.onmessage?.(new MessageEvent('message', { data: raw }));
  }

  simulateClose(): void {
    this.readyState = 3;
    this.onclose?.(new CloseEvent('close'));
  }
}

describe('DesktopHttpClient', () => {
  it('injects Bearer token on authenticated routes and omits it on /api/v1/health', async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const fetchMock: typeof fetch = async (input, init) => {
      calls.push({ url: String(input), init });
      return new Response(JSON.stringify({ status: 'ok', api_version: 'v1' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    };

    const client = new DesktopHttpClient({
      baseUrl: 'http://127.0.0.1:43210/',
      token: 'secret-token-123',
      fetchImpl: fetchMock,
    });

    await client.getHealth();
    await client.listSessions({ project_id: 'proj 1', q: 'hello world', limit: 20 });

    expect(calls[0]?.url).toBe('http://127.0.0.1:43210/api/v1/health');
    expect((calls[0]?.init?.headers as Record<string, string>)?.Authorization).toBeUndefined();

    expect(calls[1]?.url).toBe(
      'http://127.0.0.1:43210/api/v1/sessions?project_id=proj+1&q=hello+world&limit=20',
    );
    expect((calls[1]?.init?.headers as Record<string, string>)?.Authorization).toBe(
      'Bearer secret-token-123',
    );
  });

  it('throws DesktopApiError with parsed backend code/message on non-2xx responses', async () => {
    const fetchMock: typeof fetch = async () =>
      new Response(
        JSON.stringify({
          code: 'session_busy',
          message: 'A turn is already running in this session',
          detail: { session_id: 's1' },
        }),
        { status: 409, headers: { 'Content-Type': 'application/json' } },
      );

    const client = new DesktopHttpClient({
      baseUrl: 'http://127.0.0.1:43210',
      token: 'tok',
      fetchImpl: fetchMock,
    });

    await expect(client.deleteSession('s1')).rejects.toMatchObject({
      name: 'DesktopApiError',
      status: 409,
      code: 'session_busy',
      message: 'A turn is already running in this session',
      detail: { session_id: 's1' },
    } satisfies Partial<DesktopApiError>);
  });

  it('returns undefined on 204 empty responses', async () => {
    const fetchMock: typeof fetch = async () => new Response(null, { status: 204 });
    const client = new DesktopHttpClient({
      baseUrl: 'http://127.0.0.1:43210',
      token: 'tok',
      fetchImpl: fetchMock,
    });

    await expect(client.deleteSession('sess-1')).resolves.toBeUndefined();
  });

  it('calls provider catalog, CRUD, test, and permission rule routes cleanly', async () => {
    const requests: Array<{ method: string; url: string; body?: string }> = [];
    const fetchMock: typeof fetch = async (input, init) => {
      requests.push({
        method: init?.method ?? 'GET',
        url: String(input),
        body: typeof init?.body === 'string' ? init.body : undefined,
      });
      if (init?.method === 'DELETE' && String(input).includes('/providers/')) {
        return new Response(null, { status: 204 });
      }
      return new Response(JSON.stringify({ ok: true, services: [], protocols: [] }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    };

    const client = new DesktopHttpClient({
      baseUrl: '',
      token: 'dev-tok',
      fetchImpl: fetchMock,
    });

    await client.getProviderCatalog();
    await client.createProvider({
      name: 'deepseek',
      protocol: 'openai-chat',
      model: 'deepseek-chat',
      base_url: 'https://api.deepseek.com/v1',
      api_key: 'sk-test',
    });
    await client.testProvider('deepseek');
    await client.deleteProvider('deepseek');
    await client.addPermissionRule({ effect: 'deny', pattern: 'bash:rm *' });
    await client.deletePermissionRule(0);

    expect(requests.map((r) => `${r.method} ${r.url}`)).toEqual([
      'GET /api/v1/providers/catalog',
      'POST /api/v1/providers',
      'POST /api/v1/providers/deepseek/test',
      'DELETE /api/v1/providers/deepseek',
      'POST /api/v1/settings/permission-rules',
      'DELETE /api/v1/settings/permission-rules/0',
    ]);
  });

  it('wraps network fetch errors as DesktopApiError(0, network_error)', async () => {
    const fetchMock: typeof fetch = async () => {
      throw new TypeError('Failed to fetch');
    };
    const client = new DesktopHttpClient({
      baseUrl: 'http://127.0.0.1:43210',
      token: 'tok',
      fetchImpl: fetchMock,
    });

    await expect(client.getSettings()).rejects.toMatchObject({
      name: 'DesktopApiError',
      status: 0,
      code: 'network_error',
    });
  });
});

describe('SessionSocketClient', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('connects with encoded token, deduplicates seq, sends heartbeats, and reconnects with backoff', () => {
    vi.useFakeTimers();
    const sockets: MockWebSocket[] = [];
    const received: ServerEventEnvelope[] = [];
    const statuses: SocketConnectionStatus[] = [];

    const client = new SessionSocketClient({
      wsBaseUrl: 'ws://127.0.0.1:43210',
      token: 'tok+abc',
      sessionId: 'sess/1',
      heartbeatIntervalMs: 1000,
      initialReconnectMs: 200,
      maxReconnectMs: 1000,
      onEvent: (ev) => received.push(ev),
      onStatusChange: (status) => statuses.push(status),
      webSocketFactory: (url) => {
        const ws = new MockWebSocket(url);
        sockets.push(ws);
        return ws;
      },
    });

    client.connect();
    expect(sockets).toHaveLength(1);
    expect(sockets[0]?.url).toBe('ws://127.0.0.1:43210/api/v1/ws/sessions/sess%2F1?token=tok%2Babc');

    sockets[0]?.simulateOpen();
    expect(client.getStatus()).toBe('connected');

    // Outbound commands serialize cleanly
    expect(client.sendPrompt('Inspect diff', [{ path: 'README.md' }])).toBe(true);
    expect(client.sendApprovalResponse('apr-1', 'allow_once')).toBe(true);
    expect(client.sendCancel()).toBe(true);
    expect(sockets[0]?.sent.map((raw) => JSON.parse(raw))).toEqual([
      { type: 'prompt', text: 'Inspect diff', attachments: [{ path: 'README.md' }] },
      { type: 'approval_response', approval_id: 'apr-1', decision: 'allow_once' },
      { type: 'cancel' },
    ]);

    // Heartbeat ping fires after interval
    vi.advanceTimersByTime(1000);
    expect(JSON.parse(sockets[0]?.sent[3] ?? '{}')).toEqual({ type: 'ping' });

    // Monotonic seq deduplication
    sockets[0]?.simulateMessage({
      seq: 1,
      session_id: 'sess/1',
      timestamp: '2026-12-08T00:00:00Z',
      type: 'text_delta',
      payload: { text: 'A' },
    });
    sockets[0]?.simulateMessage({
      seq: 1,
      session_id: 'sess/1',
      timestamp: '2026-12-08T00:00:00Z',
      type: 'text_delta',
      payload: { text: 'DUPLICATE' },
    });
    sockets[0]?.simulateMessage({
      seq: 2,
      session_id: 'sess/1',
      timestamp: '2026-12-08T00:00:01Z',
      type: 'text_delta',
      payload: { text: 'B' },
    });
    expect(received.map((e) => e.seq)).toEqual([1, 2]);
    expect(client.getLastSeq()).toBe(2);

    // Unexpected close triggers exponential backoff reconnect (200ms)
    sockets[0]?.simulateClose();
    expect(client.getStatus()).toBe('reconnecting');
    vi.advanceTimersByTime(199);
    expect(sockets).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(sockets).toHaveLength(2);

    // Second failure waits 400ms
    sockets[1]?.simulateClose();
    vi.advanceTimersByTime(399);
    expect(sockets).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(sockets).toHaveLength(3);

    // Explicit close stops reconnecting cleanly
    client.close();
    expect(client.getStatus()).toBe('disconnected');
    vi.advanceTimersByTime(5000);
    expect(sockets).toHaveLength(3);
    expect(statuses).toContain('connected');
    expect(statuses).toContain('reconnecting');
  });
});
