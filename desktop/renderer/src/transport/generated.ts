/* eslint-disable */
/**
 * AUTO-GENERATED FILE — DO NOT EDIT MANUALLY.
 *
 * Source of truth: contracts/server-schemas.json
 * Regenerate via:  npm run generate:types
 */

/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ClientCommand".
 */
export type ClientCommand =
  | PromptClientCommand
  | CancelClientCommand
  | ApprovalResponseCommand
  | UserInputResponseCommand
  | PingClientCommand;
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ServerEventType".
 */
export type ServerEventType =
  | 'text_delta'
  | 'reasoning_delta'
  | 'thinking_completed'
  | 'tool_requested'
  | 'tool_started'
  | 'tool_progress'
  | 'tool_completed'
  | 'tool_failed'
  | 'approval_requested'
  | 'approval_resolved'
  | 'user_input_requested'
  | 'user_input_resolved'
  | 'context_usage_updated'
  | 'plan_updated'
  | 'workspace_undo_state'
  | 'compaction_started'
  | 'compaction_completed'
  | 'turn_completed'
  | 'turn_failed'
  | 'turn_cancelled'
  | 'error'
  | 'pong';
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TerminalClientCommand".
 */
export type TerminalClientCommand =
  TerminalInputCommand | TerminalResizeCommand | TerminalSignalCommand | TerminalPingCommand;
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TerminalServerEvent".
 */
export type TerminalServerEvent =
  TerminalOutputEvent | TerminalExitEvent | TerminalErrorEvent | TerminalPongEvent;

export interface NeuroCodeDesktopServerContracts {
  ApprovalRequestedPayload?: ApprovalRequestedPayload;
  ApprovalResolvedPayload?: ApprovalResolvedPayload;
  ApprovalResponseCommand?: ApprovalResponseCommand;
  ApprovalScopeCandidateSchema?: ApprovalScopeCandidateSchema;
  AttachmentUploadRequest?: AttachmentUploadRequest;
  AttachmentUploadResponse?: AttachmentUploadResponse;
  BackgroundTaskListResponse?: BackgroundTaskListResponse;
  BackgroundTaskSummary?: BackgroundTaskSummary;
  CancelClientCommand?: CancelClientCommand;
  CheckpointListResponse?: CheckpointListResponse;
  CheckpointSchema?: CheckpointSchema;
  ClientCommand?: ClientCommand;
  CompactSessionResponse?: CompactSessionResponse;
  CompactionCompletedPayload?: CompactionCompletedPayload;
  CompactionStartedPayload?: CompactionStartedPayload;
  ContextUsageSchema?: ContextUsageSchema;
  ContextUsageUpdatedPayload?: ContextUsageUpdatedPayload;
  CreateMcpRequest?: CreateMcpRequest;
  CreateMemoryRequest?: CreateMemoryRequest;
  CreatePermissionRuleRequest?: CreatePermissionRuleRequest;
  CreateProjectRequest?: CreateProjectRequest;
  CreateProviderRequest?: CreateProviderRequest;
  CreateSessionRequest?: CreateSessionRequest;
  CreateSessionResponse?: CreateSessionResponse;
  CreateSkillRequest?: CreateSkillRequest;
  CreateTerminalRequest?: CreateTerminalRequest;
  CreateWorktreeRequest?: CreateWorktreeRequest;
  DiagnosticExtension?: DiagnosticExtension;
  DiagnosticExtensions?: DiagnosticExtensions;
  DiagnosticGit?: DiagnosticGit;
  DiagnosticProvider?: DiagnosticProvider;
  DiagnosticSandbox?: DiagnosticSandbox;
  DiagnosticTrace?: DiagnosticTrace;
  DiagnosticsResponse?: DiagnosticsResponse;
  ErrorEventPayload?: ErrorEventPayload;
  ErrorResponse?: ErrorResponse;
  ExtensionsResponse?: ExtensionsResponse;
  ForkSessionResponse?: ForkSessionResponse;
  GitBranchSummary?: GitBranchSummary;
  GitDiffSectionSchema?: GitDiffSectionSchema;
  GitInspectionResponse?: GitInspectionResponse;
  GitStatusEntrySchema?: GitStatusEntrySchema;
  GitStatusSchema?: GitStatusSchema;
  HealthResponse?: HealthResponse;
  LspExtensionSchema?: LspExtensionSchema;
  McpExtensionSchema?: McpExtensionSchema;
  MemoryDetailResponse?: MemoryDetailResponse;
  MemoryListResponse?: MemoryListResponse;
  MemoryProjectSchema?: MemoryProjectSchema;
  MemorySummarySchema?: MemorySummarySchema;
  PermissionRuleSchema?: PermissionRuleSchema;
  PingClientCommand?: PingClientCommand;
  PlanStepSchema?: PlanStepSchema;
  PlanUpdatedPayload?: PlanUpdatedPayload;
  PongPayload?: PongPayload;
  ProjectListResponse?: ProjectListResponse;
  ProjectSummarySchema?: ProjectSummarySchema;
  PromptAttachmentSchema?: PromptAttachmentSchema;
  PromptClientCommand?: PromptClientCommand;
  PromptCommandSchema?: PromptCommandSchema;
  PromptCommandsResponse?: PromptCommandsResponse;
  ProviderCatalogResponse?: ProviderCatalogResponse;
  ProviderCatalogServiceSchema?: ProviderCatalogServiceSchema;
  ProviderEndpointVariantSchema?: ProviderEndpointVariantSchema;
  ProviderListResponse?: ProviderListResponse;
  ProviderProfileSchema?: ProviderProfileSchema;
  ProviderTestResponse?: ProviderTestResponse;
  ReasoningDeltaPayload?: ReasoningDeltaPayload;
  RestoreCheckpointRequest?: RestoreCheckpointRequest;
  RestoreCheckpointResponse?: RestoreCheckpointResponse;
  ServerEventEnvelope?: ServerEventEnvelope;
  ServerReadyEvent?: ServerReadyEvent;
  SessionDetailResponse?: SessionDetailResponse;
  SessionDiffFileSchema?: SessionDiffFileSchema;
  SessionDiffResponse?: SessionDiffResponse;
  SessionListResponse?: SessionListResponse;
  SessionMessageAttachmentSchema?: SessionMessageAttachmentSchema;
  SessionMessageSchema?: SessionMessageSchema;
  SessionPlanSchema?: SessionPlanSchema;
  SessionSummarySchema?: SessionSummarySchema;
  SessionToolCallSchema?: SessionToolCallSchema;
  SessionTraceResponse?: SessionTraceResponse;
  SettingsResponse?: SettingsResponse;
  SkillDetailResponse?: SkillDetailResponse;
  SkillExtensionSchema?: SkillExtensionSchema;
  SubagentActionRequest?: SubagentActionRequest;
  SubagentActionResponse?: SubagentActionResponse;
  SubagentListResponse?: SubagentListResponse;
  SubagentSummary?: SubagentSummary;
  SwitchProviderRequest?: SwitchProviderRequest;
  SwitchProviderResponse?: SwitchProviderResponse;
  TerminalClientCommand?: TerminalClientCommand;
  TerminalErrorEvent?: TerminalErrorEvent;
  TerminalExitEvent?: TerminalExitEvent;
  TerminalInputCommand?: TerminalInputCommand;
  TerminalListResponse?: TerminalListResponse;
  TerminalOutputEvent?: TerminalOutputEvent;
  TerminalPingCommand?: TerminalPingCommand;
  TerminalPongEvent?: TerminalPongEvent;
  TerminalResizeCommand?: TerminalResizeCommand;
  TerminalServerEvent?: TerminalServerEvent;
  TerminalSessionResponse?: TerminalSessionResponse;
  TerminalSignalCommand?: TerminalSignalCommand;
  TerminalSummary?: TerminalSummary;
  TextDeltaPayload?: TextDeltaPayload;
  ThinkingCompletedPayload?: ThinkingCompletedPayload;
  ToolCompletedPayload?: ToolCompletedPayload;
  ToolFailedPayload?: ToolFailedPayload;
  ToolProgressPayload?: ToolProgressPayload;
  ToolRequestedPayload?: ToolRequestedPayload;
  ToolStartedPayload?: ToolStartedPayload;
  TraceDurationItemSchema?: TraceDurationItemSchema;
  TracePhaseSummarySchema?: TracePhaseSummarySchema;
  TraceRecordSchema?: TraceRecordSchema;
  TraceSnapshotSchema?: TraceSnapshotSchema;
  TraceSummarySchema?: TraceSummarySchema;
  TurnCancelledPayload?: TurnCancelledPayload;
  TurnCompletedPayload?: TurnCompletedPayload;
  TurnFailedPayload?: TurnFailedPayload;
  UndoExecuteResponse?: UndoExecuteResponse;
  UndoStateResponse?: UndoStateResponse;
  UpdateMcpRequest?: UpdateMcpRequest;
  UpdateMemoryRequest?: UpdateMemoryRequest;
  UpdateProjectRequest?: UpdateProjectRequest;
  UpdateProviderRequest?: UpdateProviderRequest;
  UpdateSessionRequest?: UpdateSessionRequest;
  UpdateSettingsRequest?: UpdateSettingsRequest;
  UpdateSkillRequest?: UpdateSkillRequest;
  UserInputOptionSchema?: UserInputOptionSchema;
  UserInputRequestedPayload?: UserInputRequestedPayload;
  UserInputResolvedPayload?: UserInputResolvedPayload;
  UserInputResponseCommand?: UserInputResponseCommand;
  WorkspaceFilesResponse?: WorkspaceFilesResponse;
  WorkspaceMetadataResponse?: WorkspaceMetadataResponse;
  WorkspaceUndoStatePayload?: WorkspaceUndoStatePayload;
  WorktreeApplyResponse?: WorktreeApplyResponse;
  WorktreeListResponse?: WorktreeListResponse;
  WorktreeSummarySchema?: WorktreeSummarySchema;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ApprovalRequestedPayload".
 */
export interface ApprovalRequestedPayload {
  approval_id: string;
  call_id: string;
  decisions?: ('allow_once' | 'allow_session' | 'deny')[];
  intent?: string | null;
  reason: string;
  scope_candidates?: ApprovalScopeCandidateSchema[];
  summary: string;
  tool_name: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ApprovalScopeCandidateSchema".
 */
export interface ApprovalScopeCandidateSchema {
  id: string;
  kind: string;
  label: string;
  pattern: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ApprovalResolvedPayload".
 */
export interface ApprovalResolvedPayload {
  allowed: boolean;
  approval_id: string;
  call_id: string;
  decision: 'allow_once' | 'allow_session' | 'deny';
  reason: string;
  scope?: ApprovalScopeCandidateSchema | null;
  tool_name: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ApprovalResponseCommand".
 */
export interface ApprovalResponseCommand {
  approval_id: string;
  decision: 'allow_once' | 'allow_session' | 'deny';
  reason?: string | null;
  scope_candidate_id?: string | null;
  type?: 'approval_response';
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "AttachmentUploadRequest".
 */
export interface AttachmentUploadRequest {
  data: string;
  filename: string;
  mime_type: 'image/png' | 'image/jpeg' | 'image/webp' | 'image/gif';
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "AttachmentUploadResponse".
 */
export interface AttachmentUploadResponse {
  filename: string;
  mime_type: string;
  path: string;
  size_bytes: number;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "BackgroundTaskListResponse".
 */
export interface BackgroundTaskListResponse {
  tasks: BackgroundTaskSummary[];
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "BackgroundTaskSummary".
 */
export interface BackgroundTaskSummary {
  command: string;
  exit_code: number | null;
  finished_at: string | null;
  output_tail: string;
  started_at: string;
  status: 'running' | 'completed' | 'failed' | 'cancelled';
  task_id: string;
  truncated: boolean;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "CancelClientCommand".
 */
export interface CancelClientCommand {
  type?: 'cancel';
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "CheckpointListResponse".
 */
export interface CheckpointListResponse {
  checkpoints: CheckpointSchema[];
  session_id: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "CheckpointSchema".
 */
export interface CheckpointSchema {
  affected_turns: number;
  available: boolean;
  changed_files: string[];
  checkpoint_id: string;
  created_at: string;
  is_latest: boolean;
  prompt_preview: string;
  turn_id: string;
  unavailable_reason: string | null;
  user_ordinal: number | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "PromptClientCommand".
 */
export interface PromptClientCommand {
  attachments?: PromptAttachmentSchema[];
  text: string;
  type?: 'prompt';
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "PromptAttachmentSchema".
 */
export interface PromptAttachmentSchema {
  filename?: string | null;
  path: string;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "UserInputResponseCommand".
 */
export interface UserInputResponseCommand {
  answer?: string | null;
  request_id: string;
  selected_option?: string | null;
  type?: 'user_input_response';
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "PingClientCommand".
 */
export interface PingClientCommand {
  type?: 'ping';
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "CompactSessionResponse".
 */
export interface CompactSessionResponse {
  compacted: boolean;
  reason?: string | null;
  session_id: string;
  summary?: string | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "CompactionCompletedPayload".
 */
export interface CompactionCompletedPayload {
  compacted?: boolean;
  summary?: string | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "CompactionStartedPayload".
 */
export interface CompactionStartedPayload {
  reason?: string | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ContextUsageSchema".
 */
export interface ContextUsageSchema {
  context_window_tokens?: number | null;
  estimated_tokens?: number | null;
  utilization_ratio?: number | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ContextUsageUpdatedPayload".
 */
export interface ContextUsageUpdatedPayload {
  context_window_tokens?: number | null;
  estimated_tokens?: number | null;
  input_tokens?: number | null;
  output_tokens?: number | null;
  utilization_ratio?: number | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "CreateMcpRequest".
 */
export interface CreateMcpRequest {
  args?: string[] | null;
  command?: string | null;
  enabled?: boolean | null;
  env?: {
    [k: string]: string | null;
  } | null;
  headers?: {
    [k: string]: string | null;
  } | null;
  name: string;
  transport?: ('stdio' | 'http' | 'sse') | null;
  url?: string | null;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "CreateMemoryRequest".
 */
export interface CreateMemoryRequest {
  content: string;
  description: string;
  name: string;
  type?: 'project' | 'feedback' | 'user' | 'reference';
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "CreatePermissionRuleRequest".
 */
export interface CreatePermissionRuleRequest {
  effect: 'allow' | 'ask' | 'deny';
  operation?: string | null;
  path_pattern?: string | null;
  pattern: string;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "CreateProjectRequest".
 */
export interface CreateProjectRequest {
  cwd?: string | null;
  name: string;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "CreateProviderRequest".
 */
export interface CreateProviderRequest {
  api_key: string;
  base_url: string;
  context_window_tokens?: number | null;
  dialect?: string;
  make_default?: boolean;
  model: string;
  name: string;
  protocol:
    | 'openai-chat'
    | 'openai-responses'
    | 'anthropic-messages'
    | 'gemini-generate-content'
    | 'gemini-interactions';
  proxy_mode?: ('environment' | 'direct' | 'explicit') | null;
  proxy_url_env?: string | null;
  service_id?: string | null;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "CreateSessionRequest".
 */
export interface CreateSessionRequest {
  base_revision?: string | null;
  branch_name?: string | null;
  execution_mode?: 'local' | 'worktree';
  project_id?: string | null;
  title?: string | null;
  worktree_id?: string | null;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "CreateSessionResponse".
 */
export interface CreateSessionResponse {
  session: SessionSummarySchema;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SessionSummarySchema".
 */
export interface SessionSummarySchema {
  context_affinity?: string | null;
  created_at: string;
  cwd: string;
  execution_mode?: 'local' | 'worktree';
  id: string;
  model: string;
  project_id?: string | null;
  provider: string;
  sandbox_profile?: string | null;
  snippet?: string | null;
  title?: string | null;
  updated_at: string;
  worktree_branch?: string | null;
  worktree_id?: string | null;
  worktree_path?: string | null;
  worktree_state?: ('creating' | 'ready' | 'removing' | 'removed' | 'orphaned' | 'failed') | null;
  worktree_unavailable_reason?:
    ('directory_missing' | 'identity_mismatch' | 'git_unavailable' | 'removed') | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "CreateSkillRequest".
 */
export interface CreateSkillRequest {
  content: string;
  description: string;
  name: string;
  scope: 'workspace' | 'user';
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "CreateTerminalRequest".
 */
export interface CreateTerminalRequest {
  args?: string[];
  columns?: number;
  command?: string | null;
  cwd?: string;
  rows?: number;
  session_id?: string | null;
  title?: string | null;
  worktree_id?: string | null;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "CreateWorktreeRequest".
 */
export interface CreateWorktreeRequest {
  base_revision?: string | null;
  branch?: string | null;
  label?: string | null;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "DiagnosticExtension".
 */
export interface DiagnosticExtension {
  enabled: boolean;
  name: string;
  transport?: string | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "DiagnosticExtensions".
 */
export interface DiagnosticExtensions {
  lsp_count: number;
  lsp_servers: DiagnosticExtension[];
  mcp_count: number;
  mcp_servers: DiagnosticExtension[];
  skills: string[];
  skills_count: number;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "DiagnosticGit".
 */
export interface DiagnosticGit {
  branch?: string | null;
  head_sha?: string | null;
  is_repository?: boolean;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "DiagnosticProvider".
 */
export interface DiagnosticProvider {
  base_url: string | null;
  has_api_key: boolean;
  is_active: boolean;
  model: string;
  name: string;
  protocol: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "DiagnosticSandbox".
 */
export interface DiagnosticSandbox {
  enabled: boolean;
  profile: string;
  restricts_child_network: boolean;
  workspace_writable: boolean;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "DiagnosticTrace".
 */
export interface DiagnosticTrace {
  dropped_records: number;
  duration_ms: number | null;
  model_steps: number;
  retries: number;
  status: string;
  tool_calls: number;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "DiagnosticsResponse".
 */
export interface DiagnosticsResponse {
  app_version: string;
  extensions: DiagnosticExtensions;
  generated_at: string;
  git: DiagnosticGit;
  platform: string;
  providers: DiagnosticProvider[];
  python_version: string;
  running_terminals_count: number;
  sandbox: DiagnosticSandbox;
  session_trace_summary?: DiagnosticTrace | null;
  workspace: string;
  worktrees_count: number;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ErrorEventPayload".
 */
export interface ErrorEventPayload {
  code: string;
  message: string;
  [k: string]: unknown;
}
/**
 * Sanitized structured error envelope returned by HTTP routes.
 *
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ErrorResponse".
 */
export interface ErrorResponse {
  code: string;
  detail?: {
    [k: string]: unknown;
  } | null;
  message: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ExtensionsResponse".
 */
export interface ExtensionsResponse {
  lsp_servers: LspExtensionSchema[];
  mcp_servers: McpExtensionSchema[];
  skills: SkillExtensionSchema[];
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "LspExtensionSchema".
 */
export interface LspExtensionSchema {
  enabled: boolean;
  languages: string[];
  name: string;
  status: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "McpExtensionSchema".
 */
export interface McpExtensionSchema {
  args: string[];
  args_hidden: boolean;
  command: string | null;
  enabled: boolean;
  env_keys: string[];
  has_secret: boolean;
  header_keys: string[];
  name: string;
  source: 'managed' | 'external';
  status: string;
  transport: string;
  url: string | null;
  url_hidden: boolean;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SkillExtensionSchema".
 */
export interface SkillExtensionSchema {
  description: string;
  location: string;
  name: string;
  source: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ForkSessionResponse".
 */
export interface ForkSessionResponse {
  parent_session_id: string;
  session: SessionSummarySchema;
  [k: string]: unknown;
}
/**
 * Read-only Git repository branch and HEAD summary.
 *
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "GitBranchSummary".
 */
export interface GitBranchSummary {
  ahead?: number | null;
  behind?: number | null;
  branch?: string | null;
  detached?: boolean;
  dirty?: boolean;
  head_sha: string;
  repository_id: string;
  root: string;
  upstream?: string | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "GitDiffSectionSchema".
 */
export interface GitDiffSectionSchema {
  binary_paths: string[];
  byte_count: number;
  completeness: string;
  redacted: boolean;
  text: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "GitInspectionResponse".
 */
export interface GitInspectionResponse {
  available: boolean;
  completeness?: string | null;
  error?: string | null;
  redacted?: boolean;
  repository?: GitBranchSummary | null;
  staged_diff?: GitDiffSectionSchema | null;
  status?: GitStatusSchema | null;
  unstaged_diff?: GitDiffSectionSchema | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "GitStatusSchema".
 */
export interface GitStatusSchema {
  completeness: string;
  entries: GitStatusEntrySchema[];
  staged_count: number;
  unmerged_count: number;
  unstaged_count: number;
  untracked_count: number;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "GitStatusEntrySchema".
 */
export interface GitStatusEntrySchema {
  kind: string;
  original_path?: string | null;
  path: string;
  submodule?: boolean;
  xy: string;
  [k: string]: unknown;
}
/**
 * Minimal unauthenticated liveness payload.
 *
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "HealthResponse".
 */
export interface HealthResponse {
  api_version?: 'v1';
  status?: 'ok';
  version: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "MemoryDetailResponse".
 */
export interface MemoryDetailResponse {
  content: string;
  created_at: string;
  description: string;
  id: string;
  name: string;
  origin_session_id: string;
  type: 'project' | 'feedback' | 'user' | 'reference';
  updated_at: string;
  updated_session_id: string | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "MemoryListResponse".
 */
export interface MemoryListResponse {
  index: string;
  memories: MemorySummarySchema[];
  project_id: string | null;
  projects: MemoryProjectSchema[];
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "MemorySummarySchema".
 */
export interface MemorySummarySchema {
  created_at: string;
  description: string;
  id: string;
  name: string;
  type: 'project' | 'feedback' | 'user' | 'reference';
  updated_at: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "MemoryProjectSchema".
 */
export interface MemoryProjectSchema {
  id: string;
  name: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "PermissionRuleSchema".
 */
export interface PermissionRuleSchema {
  editable?: boolean;
  effect: 'allow' | 'ask' | 'deny';
  index: number;
  operation?: string | null;
  path_pattern?: string | null;
  pattern: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "PlanStepSchema".
 */
export interface PlanStepSchema {
  status: 'pending' | 'in_progress' | 'completed';
  step: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "PlanUpdatedPayload".
 */
export interface PlanUpdatedPayload {
  explanation?: string | null;
  steps: PlanStepSchema[];
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "PongPayload".
 */
export interface PongPayload {
  ok?: boolean;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ProjectListResponse".
 */
export interface ProjectListResponse {
  projects: ProjectSummarySchema[];
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ProjectSummarySchema".
 */
export interface ProjectSummarySchema {
  created_at: string;
  cwd: string;
  id: string;
  name: string;
  updated_at: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "PromptCommandSchema".
 */
export interface PromptCommandSchema {
  description: string;
  name: string;
  source: 'workspace' | 'user';
  template: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "PromptCommandsResponse".
 */
export interface PromptCommandsResponse {
  commands: PromptCommandSchema[];
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ProviderCatalogResponse".
 */
export interface ProviderCatalogResponse {
  protocols: string[];
  services: ProviderCatalogServiceSchema[];
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ProviderCatalogServiceSchema".
 */
export interface ProviderCatalogServiceSchema {
  catalog_strategy: string;
  credential_style: string;
  default_base_url: string;
  default_dialect: string;
  default_protocol: string;
  dialect_by_protocol: {
    [k: string]: string;
  };
  display_name: string;
  endpoint_variants?: ProviderEndpointVariantSchema[];
  service_id: string;
  static_models?: string[];
  supported_protocols: string[];
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ProviderEndpointVariantSchema".
 */
export interface ProviderEndpointVariantSchema {
  base_url_by_protocol: {
    [k: string]: string;
  };
  billing_plan?: string | null;
  display_name: string;
  region?: string | null;
  variant_id: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ProviderListResponse".
 */
export interface ProviderListResponse {
  default_profile?: string | null;
  profiles: ProviderProfileSchema[];
  selected_profile?: string | null;
  [k: string]: unknown;
}
/**
 * Redacted presentation-safe provider profile (never exposes credentials).
 *
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ProviderProfileSchema".
 */
export interface ProviderProfileSchema {
  available: boolean;
  base_url?: string | null;
  context_window_tokens?: number | null;
  credential_configured: boolean;
  default?: boolean;
  dialect?: string;
  managed?: boolean;
  model: string;
  name: string;
  protocol: string;
  proxy_mode?: 'environment' | 'direct' | 'explicit';
  proxy_url_env?: string | null;
  selected?: boolean;
  service_id?: string | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ProviderTestResponse".
 */
export interface ProviderTestResponse {
  error_kind?: string | null;
  latency_ms: number;
  message: string;
  models?: string[];
  ok: boolean;
  profile: string;
  status_code?: number | null;
  truncated?: boolean;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ReasoningDeltaPayload".
 */
export interface ReasoningDeltaPayload {
  text: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "RestoreCheckpointRequest".
 */
export interface RestoreCheckpointRequest {
  mode: 'code_only' | 'code_and_conversation';
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "RestoreCheckpointResponse".
 */
export interface RestoreCheckpointResponse {
  checkpoint_id: string;
  mode: 'code_only' | 'code_and_conversation';
  restored_files: string[];
  restored_prompt: string | null;
  rolled_back_turns: number;
  session_id: string;
  undo_state: UndoStateResponse;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "UndoStateResponse".
 */
export interface UndoStateResponse {
  available: boolean;
  checkpoint_id?: string | null;
  reason?: string | null;
  session_id: string;
  state: 'available' | 'rolling_back' | 'unavailable' | 'rolled_back';
  turn_id?: string | null;
  updated_at?: string | null;
  [k: string]: unknown;
}
/**
 * Canonical server-to-client WebSocket event envelope.
 *
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ServerEventEnvelope".
 */
export interface ServerEventEnvelope {
  payload?: {
    [k: string]: unknown;
  };
  seq: number;
  session_id: string;
  timestamp: string;
  type: ServerEventType;
  [k: string]: unknown;
}
/**
 * Single-line JSON handshake written to stdout once the server is bound.
 *
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ServerReadyEvent".
 */
export interface ServerReadyEvent {
  api_version?: 'v1';
  event?: 'ready';
  host: string;
  pid: number;
  port: number;
  token?: string | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SessionDetailResponse".
 */
export interface SessionDetailResponse {
  context_usage: ContextUsageSchema;
  messages: SessionMessageSchema[];
  plan?: SessionPlanSchema | null;
  session: SessionSummarySchema;
  undo: UndoStateResponse;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SessionMessageSchema".
 */
export interface SessionMessageSchema {
  attachments?: SessionMessageAttachmentSchema[];
  content: string;
  name?: string | null;
  reasoning?: string | null;
  role: string;
  tool_call_id?: string | null;
  tool_calls?: SessionToolCallSchema[];
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SessionMessageAttachmentSchema".
 */
export interface SessionMessageAttachmentSchema {
  attachment_id: string;
  available: boolean;
  filename: string;
  kind: 'image' | 'file';
  mime_type: string;
  size_bytes: number;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SessionToolCallSchema".
 */
export interface SessionToolCallSchema {
  arguments?: {
    [k: string]: unknown;
  };
  call_id: string;
  is_error?: boolean;
  output?: string;
  tool_name: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SessionPlanSchema".
 */
export interface SessionPlanSchema {
  explanation?: string | null;
  steps: PlanStepSchema[];
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SessionDiffFileSchema".
 */
export interface SessionDiffFileSchema {
  additions: number;
  deletions: number;
  diff?: string | null;
  diff_truncated?: boolean;
  hidden_reason?: string | null;
  path: string;
  status: 'created' | 'deleted' | 'modified';
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SessionDiffResponse".
 */
export interface SessionDiffResponse {
  base_commit_sha?: string | null;
  files: SessionDiffFileSchema[];
  omitted_files?: number;
  scan_limited?: boolean;
  session_id: string;
  unified_diff: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SessionListResponse".
 */
export interface SessionListResponse {
  sessions: SessionSummarySchema[];
  total: number;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SessionTraceResponse".
 */
export interface SessionTraceResponse {
  latest?: TraceSnapshotSchema | null;
  session_id: string;
  turns: TraceSnapshotSchema[];
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TraceSnapshotSchema".
 */
export interface TraceSnapshotSchema {
  dropped_records?: number;
  duration_ms?: number | null;
  parent_trace_id?: string | null;
  records: TraceRecordSchema[];
  schema_version?: number;
  source: string;
  started_at: string;
  status: string;
  summary: TraceSummarySchema;
  trace_id: string;
  turn_id: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TraceRecordSchema".
 */
export interface TraceRecordSchema {
  cache_miss_tokens?: number | null;
  cache_read_tokens?: number | null;
  cache_reuse_ratio?: number | null;
  cache_write_tokens?: number | null;
  duration_ms?: number | null;
  input_tokens?: number | null;
  kind: string;
  metadata?: {
    [k: string]: unknown;
  };
  model?: string | null;
  name: string;
  output_tokens?: number | null;
  parent_span_id?: string | null;
  provider?: string | null;
  request_id?: string | null;
  span_id: string;
  start_offset_ms: number;
  started_at: string;
  status: string;
  step?: number | null;
  tool_call_id?: string | null;
  trace_id: string;
  ttft_ms?: number | null;
  turn_id: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TraceSummarySchema".
 */
export interface TraceSummarySchema {
  analysis_backtrack_count?: number;
  analyze_tool_call_count?: number;
  average_ttft_ms?: number | null;
  cache_miss_per_request?: number | null;
  compactions: number;
  context_time_ms: number;
  duration_ms?: number | null;
  explore_backtracks_before_finalize?: number;
  failovers: number;
  finalizer_calls: number;
  finalizer_elapsed_ms: number;
  finalizer_provider_requests: number;
  longest_model_requests?: TraceDurationItemSchema[];
  longest_tools?: TraceDurationItemSchema[];
  main_model_requests: number;
  max_ttft_ms?: number | null;
  model_steps: number;
  parallel_tool_ratio?: number | null;
  permission_wait_ms: number;
  phase_metrics?: {
    [k: string]: TracePhaseSummarySchema;
  };
  provider_time_main_ms: number;
  replans: number;
  retries: number;
  runtime_other_ms?: number | null;
  tool_batches: number;
  tool_calls: number;
  tool_time_ms: number;
  user_visible_ttft_ms?: number | null;
  weighted_cache_reuse?: number | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TraceDurationItemSchema".
 */
export interface TraceDurationItemSchema {
  duration_ms: number;
  name: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TracePhaseSummarySchema".
 */
export interface TracePhaseSummarySchema {
  finalizer_elapsed_ms: number;
  finalizer_output_tokens: number;
  finalizer_provider_requests: number;
  main_model_requests: number;
  main_output_tokens: number;
  provider_time_main_ms: number;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SettingsResponse".
 */
export interface SettingsResponse {
  font_scale?: 'standard' | 'comfortable' | 'large';
  interaction_mode: 'normal' | 'accept-edits' | 'plan' | 'auto';
  interactive_terminal_enabled?: boolean;
  language: 'en' | 'zh-CN';
  permission_rules?: PermissionRuleSchema[];
  project_memory_enabled?: boolean;
  reasoning_effort: 'low' | 'medium' | 'high' | 'xhigh' | 'max';
  sandbox_profile: 'off' | 'workspace' | 'read-only' | 'strict';
  shell?: string;
  state_dir?: string;
  syntax_theme: string;
  theme: string;
  web_fetch_mode?: 'disabled' | 'auto' | 'local' | 'inline';
  web_search_mode?: 'disabled' | 'auto' | 'inline' | 'sidecar';
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SkillDetailResponse".
 */
export interface SkillDetailResponse {
  content: string;
  description: string;
  location: string;
  markdown: string;
  name: string;
  source: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SubagentActionRequest".
 */
export interface SubagentActionRequest {
  action: 'resume' | 'fork' | 'cancel';
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SubagentActionResponse".
 */
export interface SubagentActionResponse {
  child_session_id: string;
  forked_session_id: string | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SubagentListResponse".
 */
export interface SubagentListResponse {
  subagents: SubagentSummary[];
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SubagentSummary".
 */
export interface SubagentSummary {
  alias: string;
  available_actions: ('resume' | 'fork' | 'cancel')[];
  child_session_id: string;
  created_at: string;
  result_preview: string;
  role: string;
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';
  subagent_id: string;
  task_summary: string;
  updated_at: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SwitchProviderRequest".
 */
export interface SwitchProviderRequest {
  model?: string | null;
  profile: string;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "SwitchProviderResponse".
 */
export interface SwitchProviderResponse {
  changed: boolean;
  context_window_tokens?: number | null;
  model: string;
  provider: string;
  selected_profile: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TerminalInputCommand".
 */
export interface TerminalInputCommand {
  data: string;
  type?: 'input';
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TerminalResizeCommand".
 */
export interface TerminalResizeCommand {
  cols: number;
  rows: number;
  type?: 'resize';
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TerminalSignalCommand".
 */
export interface TerminalSignalCommand {
  signal: 'interrupt' | 'terminate' | 'kill';
  type?: 'signal';
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TerminalPingCommand".
 */
export interface TerminalPingCommand {
  type?: 'ping';
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TerminalErrorEvent".
 */
export interface TerminalErrorEvent {
  code: string;
  message: string;
  terminal_id: string;
  type?: 'error';
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TerminalExitEvent".
 */
export interface TerminalExitEvent {
  exit_code?: number | null;
  terminal_id: string;
  type?: 'exit';
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TerminalListResponse".
 */
export interface TerminalListResponse {
  terminals: TerminalSummary[];
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TerminalSummary".
 */
export interface TerminalSummary {
  created_at: string;
  cwd: string;
  exit_code: number | null;
  session_id: string | null;
  status: 'running' | 'exited';
  terminal_id: string;
  title: string;
  worktree_branch: string | null;
  worktree_id: string | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TerminalOutputEvent".
 */
export interface TerminalOutputEvent {
  data: string;
  dropped_bytes?: number;
  offset: number;
  terminal_id: string;
  type?: 'output';
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TerminalPongEvent".
 */
export interface TerminalPongEvent {
  terminal_id: string;
  type?: 'pong';
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TerminalSessionResponse".
 */
export interface TerminalSessionResponse {
  columns: number;
  process_id: number;
  rows: number;
  terminal_id: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TextDeltaPayload".
 */
export interface TextDeltaPayload {
  text: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ThinkingCompletedPayload".
 */
export interface ThinkingCompletedPayload {
  elapsed_ms?: number | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ToolCompletedPayload".
 */
export interface ToolCompletedPayload {
  call_id: string;
  is_error?: boolean;
  metadata?: {
    [k: string]: unknown;
  };
  output: string;
  tool_name: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ToolFailedPayload".
 */
export interface ToolFailedPayload {
  call_id: string;
  error: string;
  tool_name: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ToolProgressPayload".
 */
export interface ToolProgressPayload {
  call_id: string;
  message?: string | null;
  metadata?: {
    [k: string]: unknown;
  };
  tool_name: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ToolRequestedPayload".
 */
export interface ToolRequestedPayload {
  arguments?: {
    [k: string]: unknown;
  };
  call_id: string;
  intent?: string | null;
  tool_name: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "ToolStartedPayload".
 */
export interface ToolStartedPayload {
  call_id: string;
  tool_name: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TurnCancelledPayload".
 */
export interface TurnCancelledPayload {
  reason?: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TurnCompletedPayload".
 */
export interface TurnCompletedPayload {
  response: string;
  steps: number;
  turn_id?: string | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "TurnFailedPayload".
 */
export interface TurnFailedPayload {
  code?: string;
  error: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "UndoExecuteResponse".
 */
export interface UndoExecuteResponse {
  checkpoint_id?: string | null;
  reason?: string | null;
  rolled_back: boolean;
  session_id: string;
  state: 'available' | 'rolling_back' | 'unavailable' | 'rolled_back';
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "UpdateMcpRequest".
 */
export interface UpdateMcpRequest {
  args?: string[] | null;
  command?: string | null;
  enabled?: boolean | null;
  env?: {
    [k: string]: string | null;
  } | null;
  headers?: {
    [k: string]: string | null;
  } | null;
  transport?: ('stdio' | 'http' | 'sse') | null;
  url?: string | null;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "UpdateMemoryRequest".
 */
export interface UpdateMemoryRequest {
  content?: string | null;
  description?: string | null;
  name?: string | null;
  type?: ('project' | 'feedback' | 'user' | 'reference') | null;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "UpdateProjectRequest".
 */
export interface UpdateProjectRequest {
  name: string;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "UpdateProviderRequest".
 */
export interface UpdateProviderRequest {
  api_key?: string | null;
  base_url?: string | null;
  clear_context_window_tokens?: boolean;
  context_window_tokens?: number | null;
  dialect?: string | null;
  make_default?: boolean | null;
  model?: string | null;
  protocol?:
    | (
        | 'openai-chat'
        | 'openai-responses'
        | 'anthropic-messages'
        | 'gemini-generate-content'
        | 'gemini-interactions'
      )
    | null;
  proxy_mode?: ('environment' | 'direct' | 'explicit') | null;
  proxy_url_env?: string | null;
  service_id?: string | null;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "UpdateSessionRequest".
 */
export interface UpdateSessionRequest {
  clear_project?: boolean;
  project_id?: string | null;
  title?: string | null;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "UpdateSettingsRequest".
 */
export interface UpdateSettingsRequest {
  font_scale?: ('standard' | 'comfortable' | 'large') | null;
  interaction_mode?: ('normal' | 'accept-edits' | 'plan' | 'auto') | null;
  interactive_terminal_enabled?: boolean | null;
  language?: ('en' | 'zh-CN') | null;
  project_memory_enabled?: boolean | null;
  reasoning_effort?: ('low' | 'medium' | 'high' | 'xhigh' | 'max') | null;
  sandbox_profile?: ('off' | 'workspace' | 'read-only' | 'strict') | null;
  syntax_theme?: string | null;
  theme?: string | null;
  web_fetch_mode?: ('disabled' | 'auto' | 'local' | 'inline') | null;
  web_search_mode?: ('disabled' | 'auto' | 'inline' | 'sidecar') | null;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "UpdateSkillRequest".
 */
export interface UpdateSkillRequest {
  content: string;
  description: string;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "UserInputOptionSchema".
 */
export interface UserInputOptionSchema {
  description?: string | null;
  id: string;
  label: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "UserInputRequestedPayload".
 */
export interface UserInputRequestedPayload {
  allow_free_text?: boolean;
  options?: UserInputOptionSchema[];
  question: string;
  request_id: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "UserInputResolvedPayload".
 */
export interface UserInputResolvedPayload {
  answer?: string | null;
  cancelled?: boolean;
  request_id: string;
  selected_option?: string | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "WorkspaceFilesResponse".
 */
export interface WorkspaceFilesResponse {
  files: string[];
  [k: string]: unknown;
}
/**
 * Effective workspace, sandbox, mode, and provider metadata.
 *
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "WorkspaceMetadataResponse".
 */
export interface WorkspaceMetadataResponse {
  git?: GitBranchSummary | null;
  interaction_mode: 'normal' | 'accept-edits' | 'plan' | 'auto';
  reasoning_effort: 'low' | 'medium' | 'high' | 'xhigh' | 'max';
  sandbox_profile: string;
  selected_model?: string | null;
  selected_provider?: string | null;
  workspace: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "WorkspaceUndoStatePayload".
 */
export interface WorkspaceUndoStatePayload {
  available: boolean;
  checkpoint_id?: string | null;
  reason?: string | null;
  state: 'available' | 'rolling_back' | 'unavailable' | 'rolled_back';
  turn_id?: string | null;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "WorktreeApplyResponse".
 */
export interface WorktreeApplyResponse {
  applied: boolean;
  files: string[];
  worktree_id: string;
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "WorktreeListResponse".
 */
export interface WorktreeListResponse {
  git_available: boolean;
  worktrees: WorktreeSummarySchema[];
  [k: string]: unknown;
}
/**
 * This interface was referenced by `NeuroCodeDesktopServerContracts`'s JSON-Schema
 * via the `definition` "WorktreeSummarySchema".
 */
export interface WorktreeSummarySchema {
  branch: string | null;
  changed_files: number;
  created_at: string;
  head_sha: string;
  is_dirty: boolean;
  path: string;
  session_id: string | null;
  state: 'creating' | 'ready' | 'removing' | 'removed' | 'orphaned' | 'failed';
  unavailable_reason?:
    ('directory_missing' | 'identity_mismatch' | 'git_unavailable' | 'removed') | null;
  worktree_id: string;
  [k: string]: unknown;
}
