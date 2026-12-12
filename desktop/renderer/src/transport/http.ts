import type {
  CompactSessionResponse,
  CreatePermissionRuleRequest,
  CreateProjectRequest,
  CreateProviderRequest,
  CreateSessionRequest,
  CreateSessionResponse,
  CreateTerminalRequest,
  CreateWorktreeRequest,
  WorktreeApplyResponse,
  WorktreeListResponse,
  WorktreeSummarySchema,
  ErrorResponse,
  ExtensionsResponse,
  ForkSessionResponse,
  GitInspectionResponse,
  HealthResponse,
  ProjectListResponse,
  ProjectSummarySchema,
  ProviderCatalogResponse,
  ProviderListResponse,
  ProviderProfileSchema,
  ProviderTestResponse,
  SessionDetailResponse,
  SessionDiffResponse,
  SessionListResponse,
  SessionSummarySchema,
  SessionTraceResponse,
  SettingsResponse,
  SwitchProviderRequest,
  SwitchProviderResponse,
  TerminalSessionResponse,
  UndoExecuteResponse,
  UndoStateResponse,
  UpdateProjectRequest,
  UpdateProviderRequest,
  UpdateSessionRequest,
  UpdateSettingsRequest,
  WorkspaceMetadataResponse,
} from './generated';

export class DesktopApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly detail: Record<string, unknown> | null;

  constructor(
    status: number,
    code: string,
    message: string,
    detail: Record<string, unknown> | null = null,
  ) {
    super(message);
    this.name = 'DesktopApiError';
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

export interface HttpClientConfig {
  baseUrl: string;
  token: string;
  fetchImpl?: typeof fetch;
}

export class DesktopHttpClient {
  readonly baseUrl: string;
  readonly token: string;
  private readonly fetchImpl: typeof fetch;

  constructor(config: HttpClientConfig) {
    this.baseUrl = config.baseUrl.replace(/\/+$/, '');
    this.token = config.token;
    this.fetchImpl = config.fetchImpl ?? globalThis.fetch.bind(globalThis);
  }

  private async request<T>(
    method: string,
    path: string,
    options?: {
      body?: unknown;
      authenticated?: boolean;
      expectEmpty?: boolean;
    },
  ): Promise<T> {
    const authenticated = options?.authenticated ?? true;
    const headers: Record<string, string> = {
      Accept: 'application/json',
    };
    if (authenticated) {
      headers.Authorization = `Bearer ${this.token}`;
    }
    let bodyText: string | undefined;
    if (options?.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      bodyText = JSON.stringify(options.body);
    }

    let response: Response;
    try {
      response = await this.fetchImpl(`${this.baseUrl}${path}`, {
        method,
        headers,
        body: bodyText,
      });
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      throw new DesktopApiError(0, 'network_error', `Backend unreachable: ${detail}`);
    }

    if (!response.ok) {
      let code = 'http_error';
      let message = `Request failed with status ${response.status}`;
      let detail: Record<string, unknown> | null = null;
      try {
        const parsed = (await response.json()) as Partial<ErrorResponse>;
        if (typeof parsed.code === 'string') code = parsed.code;
        if (typeof parsed.message === 'string') message = parsed.message;
        if (parsed.detail && typeof parsed.detail === 'object') {
          detail = parsed.detail as Record<string, unknown>;
        }
      } catch {
        // Fallback to status message when body is non-JSON.
      }
      throw new DesktopApiError(response.status, code, message, detail);
    }

    if (options?.expectEmpty || response.status === 204) {
      return undefined as T;
    }

    return (await response.json()) as T;
  }

  // Health & workspace metadata
  getHealth(): Promise<HealthResponse> {
    return this.request<HealthResponse>('GET', '/api/v1/health', { authenticated: false });
  }

  getWorkspace(): Promise<WorkspaceMetadataResponse> {
    return this.request<WorkspaceMetadataResponse>('GET', '/api/v1/workspace');
  }

  // Projects
  listProjects(): Promise<ProjectListResponse> {
    return this.request<ProjectListResponse>('GET', '/api/v1/projects');
  }

  createProject(body: CreateProjectRequest): Promise<ProjectSummarySchema> {
    return this.request<ProjectSummarySchema>('POST', '/api/v1/projects', { body });
  }

  updateProject(projectId: string, body: UpdateProjectRequest): Promise<ProjectSummarySchema> {
    return this.request<ProjectSummarySchema>(
      'PATCH',
      `/api/v1/projects/${encodeURIComponent(projectId)}`,
      { body },
    );
  }

  deleteProject(projectId: string): Promise<void> {
    return this.request<void>('DELETE', `/api/v1/projects/${encodeURIComponent(projectId)}`, {
      expectEmpty: true,
    });
  }

  listWorktrees(): Promise<WorktreeListResponse> {
    return this.request('GET', '/api/v1/worktrees');
  }

  createWorktree(body: CreateWorktreeRequest = {}): Promise<WorktreeSummarySchema> {
    return this.request('POST', '/api/v1/worktrees', { body });
  }

  getWorktree(id: string): Promise<WorktreeSummarySchema> {
    return this.request('GET', '/api/v1/worktrees/' + encodeURIComponent(id));
  }

  applyWorktree(id: string): Promise<WorktreeApplyResponse> {
    return this.request('POST', '/api/v1/worktrees/' + encodeURIComponent(id) + '/apply');
  }

  deleteWorktree(id: string, force = false): Promise<void> {
    return this.request(
      'DELETE',
      '/api/v1/worktrees/' + encodeURIComponent(id) + (force ? '?force=true' : ''),
      { expectEmpty: true },
    );
  }

  // Sessions
  listSessions(params?: {
    project_id?: string;
    q?: string;
    limit?: number;
  }): Promise<SessionListResponse> {
    const query = new URLSearchParams();
    if (params?.project_id) query.set('project_id', params.project_id);
    if (params?.q && params.q.trim()) query.set('q', params.q.trim());
    if (params?.limit !== undefined) query.set('limit', String(params.limit));
    const suffix = query.toString() ? `?${query.toString()}` : '';
    return this.request<SessionListResponse>('GET', `/api/v1/sessions${suffix}`);
  }

  createSession(body: CreateSessionRequest = {}): Promise<CreateSessionResponse> {
    return this.request<CreateSessionResponse>('POST', '/api/v1/sessions', { body });
  }

  getSessionDetail(sessionId: string): Promise<SessionDetailResponse> {
    return this.request<SessionDetailResponse>(
      'GET',
      `/api/v1/sessions/${encodeURIComponent(sessionId)}`,
    );
  }

  updateSession(sessionId: string, body: UpdateSessionRequest): Promise<SessionSummarySchema> {
    return this.request<SessionSummarySchema>(
      'PATCH',
      `/api/v1/sessions/${encodeURIComponent(sessionId)}`,
      { body },
    );
  }

  deleteSession(sessionId: string): Promise<void> {
    return this.request<void>('DELETE', `/api/v1/sessions/${encodeURIComponent(sessionId)}`, {
      expectEmpty: true,
    });
  }

  forkSession(sessionId: string): Promise<ForkSessionResponse> {
    return this.request<ForkSessionResponse>(
      'POST',
      `/api/v1/sessions/${encodeURIComponent(sessionId)}/fork`,
    );
  }

  compactSession(sessionId: string): Promise<CompactSessionResponse> {
    return this.request<CompactSessionResponse>(
      'POST',
      `/api/v1/sessions/${encodeURIComponent(sessionId)}/compact`,
    );
  }

  // Workspace Git, Diff & Undo
  getWorkspaceGit(view: 'all' | 'status' | 'diff' = 'all'): Promise<GitInspectionResponse> {
    return this.request<GitInspectionResponse>(
      'GET',
      `/api/v1/workspace/git?view=${encodeURIComponent(view)}`,
    );
  }

  getSessionDiff(
    sessionId: string,
    scope: 'working' | 'baseline' = 'working',
  ): Promise<SessionDiffResponse> {
    return this.request<SessionDiffResponse>(
      'GET',
      `/api/v1/sessions/${encodeURIComponent(sessionId)}/diff` +
        (scope === 'baseline' ? '?scope=baseline' : ''),
    );
  }

  getSessionUndo(sessionId: string): Promise<UndoStateResponse> {
    return this.request<UndoStateResponse>(
      'GET',
      `/api/v1/sessions/${encodeURIComponent(sessionId)}/undo`,
    );
  }

  executeSessionUndo(sessionId: string): Promise<UndoExecuteResponse> {
    return this.request<UndoExecuteResponse>(
      'POST',
      `/api/v1/sessions/${encodeURIComponent(sessionId)}/undo`,
    );
  }

  // Providers (catalog, CRUD, test, active switch)
  getProviderCatalog(): Promise<ProviderCatalogResponse> {
    return this.request<ProviderCatalogResponse>('GET', '/api/v1/providers/catalog');
  }

  listProviders(): Promise<ProviderListResponse> {
    return this.request<ProviderListResponse>('GET', '/api/v1/providers');
  }

  createProvider(body: CreateProviderRequest): Promise<ProviderProfileSchema> {
    return this.request<ProviderProfileSchema>('POST', '/api/v1/providers', { body });
  }

  updateProvider(name: string, body: UpdateProviderRequest): Promise<ProviderProfileSchema> {
    return this.request<ProviderProfileSchema>(
      'PATCH',
      `/api/v1/providers/${encodeURIComponent(name)}`,
      { body },
    );
  }

  deleteProvider(name: string): Promise<void> {
    return this.request<void>('DELETE', `/api/v1/providers/${encodeURIComponent(name)}`, {
      expectEmpty: true,
    });
  }

  testProvider(name: string): Promise<ProviderTestResponse> {
    return this.request<ProviderTestResponse>(
      'POST',
      `/api/v1/providers/${encodeURIComponent(name)}/test`,
    );
  }

  switchActiveProvider(body: SwitchProviderRequest): Promise<SwitchProviderResponse> {
    return this.request<SwitchProviderResponse>('PUT', '/api/v1/providers/active', { body });
  }

  // Settings, Permission Rules, Extensions & Trace
  getSettings(): Promise<SettingsResponse> {
    return this.request<SettingsResponse>('GET', '/api/v1/settings');
  }

  updateSettings(body: UpdateSettingsRequest): Promise<SettingsResponse> {
    return this.request<SettingsResponse>('PATCH', '/api/v1/settings', { body });
  }

  addPermissionRule(body: CreatePermissionRuleRequest): Promise<SettingsResponse> {
    return this.request<SettingsResponse>('POST', '/api/v1/settings/permission-rules', { body });
  }

  deletePermissionRule(index: number): Promise<SettingsResponse> {
    return this.request<SettingsResponse>(
      'DELETE',
      `/api/v1/settings/permission-rules/${encodeURIComponent(String(index))}`,
    );
  }

  getExtensions(): Promise<ExtensionsResponse> {
    return this.request<ExtensionsResponse>('GET', '/api/v1/extensions');
  }

  getSessionTrace(sessionId: string): Promise<SessionTraceResponse> {
    return this.request<SessionTraceResponse>(
      'GET',
      `/api/v1/sessions/${encodeURIComponent(sessionId)}/trace`,
    );
  }

  // Terminals
  createTerminal(body: CreateTerminalRequest = {}): Promise<TerminalSessionResponse> {
    return this.request<TerminalSessionResponse>('POST', '/api/v1/terminals', { body });
  }
}
