import type {
  AttachmentUploadRequest,
  AttachmentUploadResponse,
  WorkspaceFilesResponse,
  PromptCommandsResponse,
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
  CreateMcpRequest, UpdateMcpRequest, McpExtensionSchema,
  CreateSkillRequest, UpdateSkillRequest, SkillDetailResponse,
  CreateMemoryRequest, UpdateMemoryRequest, MemoryListResponse, MemoryDetailResponse,
  ForkSessionResponse,
  GitInspectionResponse,
  DiagnosticsResponse,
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
  TerminalListResponse,
  SubagentListResponse,
  SubagentActionRequest,
  SubagentActionResponse,
  BackgroundTaskListResponse,
  BackgroundTaskSummary,
  UndoExecuteResponse,
  CheckpointListResponse, RestoreCheckpointRequest, RestoreCheckpointResponse,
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

  searchFiles(query: string, sessionId?: string) {
    const params = new URLSearchParams({ q: query, limit: '50' });
    if (sessionId) params.set('session_id', sessionId);
    return this.request<WorkspaceFilesResponse>('GET', '/api/v1/workspace/files?' + params);
  }

  async getSessionAttachment(
    sessionId: string,
    attachmentId: string,
    signal?: AbortSignal,
  ): Promise<Blob> {
    const path = `/api/v1/sessions/${encodeURIComponent(sessionId)}/attachments/${encodeURIComponent(attachmentId)}`;
    const response = await this.fetchImpl(this.baseUrl + path, {
      signal,
      redirect: 'error',
      headers: { Authorization: `Bearer ${this.token}` },
    });
    const mime = response.headers.get('Content-Type') ?? '';
    if (!response.ok || !['image/png', 'image/jpeg', 'image/webp', 'image/gif'].includes(mime)) {
      throw new DesktopApiError(response.status, 'attachment_unavailable', 'Image unavailable');
    }
    return response.blob();
  }

  getCommands(sessionId?: string) {
    const suffix = sessionId ? '?session_id=' + encodeURIComponent(sessionId) : '';
    return this.request<PromptCommandsResponse>('GET', '/api/v1/commands' + suffix);
  }

  uploadAttachment(body: AttachmentUploadRequest) {
    return this.request<AttachmentUploadResponse>('POST', '/api/v1/attachments/upload', { body });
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

  getCheckpoints(sessionId: string): Promise<CheckpointListResponse> {
    return this.request('GET', `/api/v1/sessions/${encodeURIComponent(sessionId)}/checkpoints`);
  }

  restoreCheckpoint(sessionId: string, checkpointId: string, body: RestoreCheckpointRequest): Promise<RestoreCheckpointResponse> {
    return this.request('POST', `/api/v1/sessions/${encodeURIComponent(sessionId)}/checkpoints/${encodeURIComponent(checkpointId)}/restore`, { body });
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
  getDiagnostics(sessionId?: string | null): Promise<DiagnosticsResponse> {
    const query = sessionId ? '?session_id=' + encodeURIComponent(sessionId) : '';
    return this.request<DiagnosticsResponse>('GET', '/api/v1/diagnostics' + query);
  }

  getSettings(): Promise<SettingsResponse> {
    return this.request<SettingsResponse>('GET', '/api/v1/settings');
  }

  // Serialize preference changes across the palette, composer and settings page.
  private settingsQueue = Promise.resolve();
  updateSettings(body: UpdateSettingsRequest): Promise<SettingsResponse> {
    const next = this.settingsQueue.then(() =>
      this.request<SettingsResponse>('PATCH', '/api/v1/settings', { body }),
    );
    this.settingsQueue = next.then(() => undefined, () => undefined);
    return next;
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

  reloadExtensions(): Promise<ExtensionsResponse> {
    return this.request('POST', '/api/v1/extensions/reload');
  }

  createMcp(body: CreateMcpRequest): Promise<McpExtensionSchema> {
    return this.request('POST', '/api/v1/extensions/mcp', { body });
  }

  updateMcp(name: string, body: UpdateMcpRequest): Promise<McpExtensionSchema> {
    return this.request('PATCH', `/api/v1/extensions/mcp/${encodeURIComponent(name)}`, { body });
  }

  deleteMcp(name: string): Promise<void> {
    return this.request('DELETE', `/api/v1/extensions/mcp/${encodeURIComponent(name)}`, { expectEmpty: true });
  }

  private skillPath(scope: string, name: string): string {
    return `/api/v1/extensions/skills/${encodeURIComponent(scope)}/${encodeURIComponent(name)}`;
  }

  getSkill(scope: string, name: string): Promise<SkillDetailResponse> {
    return this.request('GET', this.skillPath(scope, name));
  }

  createSkill(body: CreateSkillRequest): Promise<SkillDetailResponse> {
    return this.request('POST', '/api/v1/extensions/skills', { body });
  }

  updateSkill(scope: string, name: string, body: UpdateSkillRequest): Promise<SkillDetailResponse> {
    return this.request('PUT', this.skillPath(scope, name), { body });
  }

  deleteSkill(scope: string, name: string): Promise<void> {
    return this.request('DELETE', this.skillPath(scope, name), { expectEmpty: true });
  }

  private memoryPath(projectId?: string, id?: string): string {
    const query = projectId ? `?project_id=${encodeURIComponent(projectId)}` : '';
    return `/api/v1/memory${id !== undefined ? '/' + encodeURIComponent(id) : ''}${query}`;
  }

  listMemory(projectId?: string): Promise<MemoryListResponse> {
    return this.request('GET', this.memoryPath(projectId));
  }

  getMemory(id: string, projectId?: string): Promise<MemoryDetailResponse> {
    return this.request('GET', this.memoryPath(projectId, id));
  }

  createMemory(body: CreateMemoryRequest, projectId?: string): Promise<MemoryDetailResponse> {
    return this.request('POST', this.memoryPath(projectId), { body });
  }

  updateMemory(id: string, body: UpdateMemoryRequest, projectId?: string): Promise<MemoryDetailResponse> {
    return this.request('PATCH', this.memoryPath(projectId, id), { body });
  }

  deleteMemory(id: string, projectId?: string): Promise<void> {
    return this.request('DELETE', this.memoryPath(projectId, id), { expectEmpty: true });
  }

  clearMemory(projectId?: string): Promise<void> {
    return this.request('DELETE', this.memoryPath(projectId), { expectEmpty: true });
  }

  getSessionTrace(sessionId: string): Promise<SessionTraceResponse> {
    return this.request<SessionTraceResponse>(
      'GET',
      `/api/v1/sessions/${encodeURIComponent(sessionId)}/trace`,
    );
  }

  getSubagents(id: string) {
    return this.request<SubagentListResponse>('GET', `/api/v1/sessions/${encodeURIComponent(id)}/subagents`);
  }

  subagentAction(id: string, child: string, body: SubagentActionRequest) {
    return this.request<SubagentActionResponse>('POST', `/api/v1/sessions/${encodeURIComponent(id)}/subagents/${encodeURIComponent(child)}/actions`, { body });
  }

  getBackgroundTasks(id: string) {
    return this.request<BackgroundTaskListResponse>('GET', `/api/v1/sessions/${encodeURIComponent(id)}/background-tasks`);
  }

  cancelBackgroundTask(id: string, task: string) {
    return this.request<BackgroundTaskSummary>('POST', `/api/v1/sessions/${encodeURIComponent(id)}/background-tasks/${encodeURIComponent(task)}/cancel`);
  }

  // Terminals
  getTerminals() {
    return this.request<TerminalListResponse>('GET', '/api/v1/terminals');
  }

  deleteTerminal(id: string) {
    return this.request<void>('DELETE', `/api/v1/terminals/${encodeURIComponent(id)}`, { expectEmpty: true });
  }

  createTerminal(body: CreateTerminalRequest = {}): Promise<TerminalSessionResponse> {
    return this.request<TerminalSessionResponse>('POST', '/api/v1/terminals', { body });
  }
}
