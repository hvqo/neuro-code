"""Strongly-typed Pydantic v2 HTTP & WebSocket contracts for the desktop server.

All models in this module are exported deterministically to
``contracts/server-schemas.json`` via ``scripts/export_server_contracts.py`` so
the Electron + React/TS desktop client can generate matching TypeScript types.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

API_VERSION: Literal["v1"] = "v1"


class _StrictRequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _ResponseModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


# ---------------------------------------------------------------------------
# Handshake & common error contracts
# ---------------------------------------------------------------------------


class ErrorResponse(_ResponseModel):
    """Sanitized structured error envelope returned by HTTP routes."""

    code: str
    message: str
    detail: dict[str, Any] | None = None


class ServerReadyEvent(_ResponseModel):
    """Single-line JSON handshake written to stdout once the server is bound."""

    event: Literal["ready"] = "ready"
    host: str
    port: int
    pid: int
    api_version: Literal["v1"] = API_VERSION
    token: str | None = None


# ---------------------------------------------------------------------------
# Health & workspace metadata
# ---------------------------------------------------------------------------


class DiagnosticGit(_ResponseModel):
    is_repository: bool = False
    branch: str | None = None
    head_sha: str | None = None


class DiagnosticSandbox(_ResponseModel):
    profile: str
    enabled: bool
    workspace_writable: bool
    restricts_child_network: bool


class DiagnosticProvider(_ResponseModel):
    name: str
    protocol: str
    model: str
    base_url: str | None
    has_api_key: bool
    is_active: bool


class DiagnosticExtension(_ResponseModel):
    name: str
    enabled: bool
    transport: str | None = None


class DiagnosticExtensions(_ResponseModel):
    skills_count: int
    skills: list[str]
    mcp_count: int
    mcp_servers: list[DiagnosticExtension]
    lsp_count: int
    lsp_servers: list[DiagnosticExtension]


class DiagnosticTrace(_ResponseModel):
    status: str
    duration_ms: float | None
    model_steps: int
    tool_calls: int
    retries: int
    dropped_records: int


class DiagnosticsResponse(_ResponseModel):
    generated_at: str
    app_version: str
    python_version: str
    platform: str
    workspace: str
    git: DiagnosticGit
    sandbox: DiagnosticSandbox
    providers: list[DiagnosticProvider]
    extensions: DiagnosticExtensions
    worktrees_count: int
    running_terminals_count: int
    session_trace_summary: DiagnosticTrace | None = None


class HealthResponse(_ResponseModel):
    """Minimal unauthenticated liveness payload."""

    status: Literal["ok"] = "ok"
    version: str
    api_version: Literal["v1"] = API_VERSION


class GitBranchSummary(_ResponseModel):
    """Read-only Git repository branch and HEAD summary."""

    root: str
    repository_id: str
    head_sha: str
    branch: str | None = None
    detached: bool = False
    upstream: str | None = None
    ahead: int | None = None
    behind: int | None = None
    dirty: bool = False


class WorkspaceMetadataResponse(_ResponseModel):
    """Effective workspace, sandbox, mode, and provider metadata."""

    workspace: str
    sandbox_profile: str
    interaction_mode: Literal["normal", "accept-edits", "plan", "auto"]
    reasoning_effort: Literal["low", "medium", "high", "xhigh", "max"]
    selected_provider: str | None = None
    selected_model: str | None = None
    git: GitBranchSummary | None = None


# ---------------------------------------------------------------------------
# Projects & sessions
# ---------------------------------------------------------------------------


class ProjectSummarySchema(_ResponseModel):
    id: str
    name: str
    cwd: str
    created_at: str
    updated_at: str


class ProjectListResponse(_ResponseModel):
    projects: list[ProjectSummarySchema]


class CreateProjectRequest(_StrictRequestModel):
    name: str = Field(min_length=1, max_length=120)
    cwd: str | None = None


class UpdateProjectRequest(_StrictRequestModel):
    name: str = Field(min_length=1, max_length=120)


WorktreeStateName = Literal["creating", "ready", "removing", "removed", "orphaned", "failed"]
WorktreeUnavailableReason = Literal[
    "directory_missing", "identity_mismatch", "git_unavailable", "removed"
]
WorktreeIdentifier = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,127}$")]
GitRef = Annotated[str, Field(min_length=1, max_length=512)]


class CreateWorktreeRequest(_StrictRequestModel):
    branch: GitRef | None = None
    base_revision: GitRef | None = None
    label: str | None = Field(default=None, max_length=200)


class WorktreeSummarySchema(_ResponseModel):
    worktree_id: str
    path: str
    branch: str | None
    head_sha: str
    unavailable_reason: WorktreeUnavailableReason | None = None
    state: WorktreeStateName
    is_dirty: bool
    changed_files: int
    session_id: str | None
    created_at: str


class WorktreeApplyResponse(_ResponseModel):
    worktree_id: str
    applied: bool
    files: list[str]


class WorktreeListResponse(_ResponseModel):
    git_available: bool
    worktrees: list[WorktreeSummarySchema]


class SessionSummarySchema(_ResponseModel):
    execution_mode: Literal["local", "worktree"] = "local"
    worktree_id: str | None = None
    worktree_branch: str | None = None
    worktree_path: str | None = None
    worktree_state: WorktreeStateName | None = None
    worktree_unavailable_reason: WorktreeUnavailableReason | None = None
    id: str
    cwd: str
    provider: str
    model: str
    created_at: str
    updated_at: str
    context_affinity: str | None = None
    sandbox_profile: str | None = None
    title: str | None = None
    project_id: str | None = None
    snippet: str | None = None


class SessionListResponse(_ResponseModel):
    sessions: list[SessionSummarySchema]
    total: int


class CreateSessionRequest(_StrictRequestModel):
    execution_mode: Literal["local", "worktree"] = "local"
    worktree_id: WorktreeIdentifier | None = None
    branch_name: GitRef | None = None
    base_revision: GitRef | None = None
    project_id: str | None = None
    title: str | None = Field(default=None, max_length=200)


class CreateSessionResponse(_ResponseModel):
    session: SessionSummarySchema


class SessionToolCallSchema(_ResponseModel):
    call_id: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    output: str = ""
    is_error: bool = False


class SessionMessageAttachmentSchema(_ResponseModel):
    attachment_id: str
    filename: str
    mime_type: str
    kind: Literal["image", "file"]
    size_bytes: int
    available: bool


class SessionMessageSchema(_ResponseModel):
    attachments: list[SessionMessageAttachmentSchema] = Field(default_factory=list)
    role: str
    content: str
    name: str | None = None
    tool_call_id: str | None = None
    reasoning: str | None = None
    tool_calls: list[SessionToolCallSchema] = Field(default_factory=list)


class PlanStepSchema(_ResponseModel):
    step: str
    status: Literal["pending", "in_progress", "completed"]


class SessionPlanSchema(_ResponseModel):
    explanation: str | None = None
    steps: list[PlanStepSchema]


class UndoStateResponse(_ResponseModel):
    session_id: str
    state: Literal["available", "rolling_back", "unavailable", "rolled_back"]
    available: bool
    turn_id: str | None = None
    checkpoint_id: str | None = None
    reason: str | None = None
    updated_at: str | None = None


class CheckpointSchema(_ResponseModel):
    checkpoint_id: str
    turn_id: str
    created_at: str
    prompt_preview: str
    user_ordinal: int | None
    changed_files: list[str]
    available: bool
    unavailable_reason: str | None
    is_latest: bool
    affected_turns: int


class CheckpointListResponse(_ResponseModel):
    session_id: str
    checkpoints: list[CheckpointSchema]


class RestoreCheckpointRequest(_StrictRequestModel):
    mode: Literal["code_only", "code_and_conversation"]


class RestoreCheckpointResponse(_ResponseModel):
    session_id: str
    checkpoint_id: str
    restored_files: list[str]
    rolled_back_turns: int
    mode: Literal["code_only", "code_and_conversation"]
    restored_prompt: str | None
    undo_state: UndoStateResponse


class ContextUsageSchema(_ResponseModel):
    estimated_tokens: int | None = None
    context_window_tokens: int | None = None
    utilization_ratio: float | None = None


class SessionDetailResponse(_ResponseModel):
    session: SessionSummarySchema
    messages: list[SessionMessageSchema]
    plan: SessionPlanSchema | None = None
    undo: UndoStateResponse
    context_usage: ContextUsageSchema


class UpdateSessionRequest(_StrictRequestModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    project_id: str | None = None
    clear_project: bool = False


class ForkSessionResponse(_ResponseModel):
    session: SessionSummarySchema
    parent_session_id: str


class CompactSessionResponse(_ResponseModel):
    session_id: str
    compacted: bool
    summary: str | None = None
    reason: str | None = None


# ---------------------------------------------------------------------------
# Workspace Git, diff, and undo
# ---------------------------------------------------------------------------


class GitStatusEntrySchema(_ResponseModel):
    path: str
    kind: str
    xy: str
    submodule: bool = False
    original_path: str | None = None


class GitStatusSchema(_ResponseModel):
    entries: list[GitStatusEntrySchema]
    staged_count: int
    unstaged_count: int
    untracked_count: int
    unmerged_count: int
    completeness: str


class GitDiffSectionSchema(_ResponseModel):
    text: str
    byte_count: int
    completeness: str
    binary_paths: list[str]
    redacted: bool


class GitInspectionResponse(_ResponseModel):
    available: bool
    repository: GitBranchSummary | None = None
    status: GitStatusSchema | None = None
    staged_diff: GitDiffSectionSchema | None = None
    unstaged_diff: GitDiffSectionSchema | None = None
    completeness: str | None = None
    redacted: bool = False
    error: str | None = None


class SessionDiffFileSchema(_ResponseModel):
    path: str
    status: Literal["created", "deleted", "modified"]
    additions: int
    deletions: int
    diff: str | None = None
    diff_truncated: bool = False
    hidden_reason: str | None = None


class SessionDiffResponse(_ResponseModel):
    session_id: str
    files: list[SessionDiffFileSchema]
    unified_diff: str
    base_commit_sha: str | None = None
    omitted_files: int = 0
    scan_limited: bool = False


class UndoExecuteResponse(_ResponseModel):
    session_id: str
    state: Literal["available", "rolling_back", "unavailable", "rolled_back"]
    rolled_back: bool
    reason: str | None = None
    checkpoint_id: str | None = None


# ---------------------------------------------------------------------------
# Providers, settings, extensions, and trace
# ---------------------------------------------------------------------------


ProviderProtocolName = Literal[
    "openai-chat",
    "openai-responses",
    "anthropic-messages",
    "gemini-generate-content",
    "gemini-interactions",
]
ProxyModeName = Literal["environment", "direct", "explicit"]
SandboxProfileName = Literal["off", "workspace", "read-only", "strict"]
FontScaleName = Literal["standard", "comfortable", "large"]
WebSearchModeName = Literal["disabled", "auto", "inline", "sidecar"]
WebFetchModeName = Literal["disabled", "auto", "local", "inline"]


class ProviderEndpointVariantSchema(_ResponseModel):
    variant_id: str
    display_name: str
    base_url_by_protocol: dict[str, str]
    region: str | None = None
    billing_plan: str | None = None


class ProviderCatalogServiceSchema(_ResponseModel):
    service_id: str
    display_name: str
    default_protocol: str
    supported_protocols: list[str]
    default_base_url: str
    default_dialect: str
    dialect_by_protocol: dict[str, str]
    static_models: list[str] = Field(default_factory=list)
    endpoint_variants: list[ProviderEndpointVariantSchema] = Field(default_factory=list)
    credential_style: str
    catalog_strategy: str


class ProviderCatalogResponse(_ResponseModel):
    protocols: list[str]
    services: list[ProviderCatalogServiceSchema]


class ProviderProfileSchema(_ResponseModel):
    """Redacted presentation-safe provider profile (never exposes credentials)."""

    name: str
    protocol: str
    model: str
    available: bool
    credential_configured: bool
    default: bool = False
    selected: bool = False
    context_window_tokens: int | None = None
    base_url: str | None = None
    service_id: str | None = None
    dialect: str = "standard"
    proxy_mode: ProxyModeName = "environment"
    proxy_url_env: str | None = None
    managed: bool = False


class ProviderListResponse(_ResponseModel):
    selected_profile: str | None = None
    default_profile: str | None = None
    profiles: list[ProviderProfileSchema]


class CreateProviderRequest(_StrictRequestModel):
    name: str = Field(min_length=1, max_length=64)
    protocol: ProviderProtocolName
    model: str = Field(min_length=1, max_length=512)
    base_url: str = Field(min_length=1, max_length=2048)
    api_key: str = Field(min_length=1, max_length=16384)
    service_id: str | None = Field(default=None, max_length=128)
    dialect: str = Field(default="standard", min_length=1, max_length=64)
    context_window_tokens: int | None = Field(default=None, ge=1024, le=10_000_000)
    proxy_mode: ProxyModeName | None = None
    proxy_url_env: str | None = Field(default=None, max_length=128)
    make_default: bool = True


class UpdateProviderRequest(_StrictRequestModel):
    protocol: ProviderProtocolName | None = None
    model: str | None = Field(default=None, min_length=1, max_length=512)
    base_url: str | None = Field(default=None, min_length=1, max_length=2048)
    api_key: str | None = Field(default=None, min_length=1, max_length=16384)
    service_id: str | None = Field(default=None, max_length=128)
    dialect: str | None = Field(default=None, min_length=1, max_length=64)
    context_window_tokens: int | None = Field(default=None, ge=1024, le=10_000_000)
    clear_context_window_tokens: bool = False
    proxy_mode: ProxyModeName | None = None
    proxy_url_env: str | None = Field(default=None, max_length=128)
    make_default: bool | None = None


class ProviderTestResponse(_ResponseModel):
    profile: str
    ok: bool
    latency_ms: int
    models: list[str] = Field(default_factory=list)
    truncated: bool = False
    message: str
    error_kind: str | None = None
    status_code: int | None = None


class SwitchProviderRequest(_StrictRequestModel):
    profile: str = Field(min_length=1, max_length=128)
    model: str | None = Field(default=None, min_length=1, max_length=256)


class SwitchProviderResponse(_ResponseModel):
    selected_profile: str
    provider: str
    model: str
    changed: bool
    context_window_tokens: int | None = None


class PermissionRuleSchema(_ResponseModel):
    index: int
    effect: Literal["allow", "ask", "deny"]
    pattern: str
    path_pattern: str | None = None
    operation: str | None = None
    editable: bool = True


class CreatePermissionRuleRequest(_StrictRequestModel):
    effect: Literal["allow", "ask", "deny"]
    pattern: str = Field(min_length=1, max_length=256)
    path_pattern: str | None = Field(default=None, max_length=512)
    operation: str | None = Field(default=None, max_length=64)


class SettingsResponse(_ResponseModel):
    interaction_mode: Literal["normal", "accept-edits", "plan", "auto"]
    reasoning_effort: Literal["low", "medium", "high", "xhigh", "max"]
    language: Literal["en", "zh-CN"]
    theme: str
    syntax_theme: str
    sandbox_profile: SandboxProfileName
    font_scale: FontScaleName = "comfortable"
    web_search_mode: WebSearchModeName = "auto"
    web_fetch_mode: WebFetchModeName = "auto"
    interactive_terminal_enabled: bool = True
    shell: str = ""
    state_dir: str = ""
    project_memory_enabled: bool = True
    permission_rules: list[PermissionRuleSchema] = Field(default_factory=list)


class UpdateSettingsRequest(_StrictRequestModel):
    interaction_mode: Literal["normal", "accept-edits", "plan", "auto"] | None = None
    reasoning_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    language: Literal["en", "zh-CN"] | None = None
    theme: str | None = None
    syntax_theme: str | None = None
    sandbox_profile: SandboxProfileName | None = None
    font_scale: FontScaleName | None = None
    web_search_mode: WebSearchModeName | None = None
    web_fetch_mode: WebFetchModeName | None = None
    interactive_terminal_enabled: bool | None = None
    project_memory_enabled: bool | None = None


class SkillExtensionSchema(_ResponseModel):
    name: str
    description: str
    source: str
    location: str


class UpdateMcpRequest(_StrictRequestModel):
    transport: Literal["stdio", "http", "sse"] | None = None
    command: str | None = None
    args: list[str] | None = None
    url: str | None = None
    env: dict[str, str | None] | None = None
    headers: dict[str, str | None] | None = None
    enabled: bool | None = Field(default=None, strict=True)


class CreateMcpRequest(UpdateMcpRequest):
    name: str


class UpdateSkillRequest(_StrictRequestModel):
    description: str
    content: str


class CreateSkillRequest(UpdateSkillRequest):
    scope: Literal["workspace", "user"]
    name: str


class SkillDetailResponse(SkillExtensionSchema):
    content: str
    markdown: str


class CreateMemoryRequest(_StrictRequestModel):
    name: str
    description: str
    type: Literal["project", "feedback", "user", "reference"] = "project"
    content: str


class UpdateMemoryRequest(_StrictRequestModel):
    name: str | None = None
    description: str | None = None
    type: Literal["project", "feedback", "user", "reference"] | None = None
    content: str | None = None


class MemorySummarySchema(_ResponseModel):
    id: str
    name: str
    description: str
    type: Literal["project", "feedback", "user", "reference"]
    created_at: str
    updated_at: str


class MemoryDetailResponse(MemorySummarySchema):
    content: str
    origin_session_id: str
    updated_session_id: str | None


class MemoryProjectSchema(_ResponseModel):
    id: str
    name: str


class MemoryListResponse(_ResponseModel):
    projects: list[MemoryProjectSchema]
    project_id: str | None
    memories: list[MemorySummarySchema]
    index: str


class McpExtensionSchema(_ResponseModel):
    source: Literal["managed", "external"]
    command: str | None
    args: list[str]
    url: str | None
    env_keys: list[str]
    header_keys: list[str]
    has_secret: bool
    args_hidden: bool
    url_hidden: bool
    name: str
    transport: str
    enabled: bool
    status: str


class LspExtensionSchema(_ResponseModel):
    name: str
    languages: list[str]
    enabled: bool
    status: str


class ExtensionsResponse(_ResponseModel):
    skills: list[SkillExtensionSchema]
    mcp_servers: list[McpExtensionSchema]
    lsp_servers: list[LspExtensionSchema]


class TraceRecordSchema(_ResponseModel):
    trace_id: str
    span_id: str
    parent_span_id: str | None = None
    turn_id: str
    step: int | None = None
    request_id: str | None = None
    tool_call_id: str | None = None
    kind: str
    name: str
    status: str
    started_at: str
    start_offset_ms: float
    duration_ms: float | None = None
    ttft_ms: float | None = None
    provider: str | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    cache_miss_tokens: int | None = None
    cache_reuse_ratio: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class TracePhaseSummarySchema(_ResponseModel):
    main_model_requests: int
    finalizer_provider_requests: int
    main_output_tokens: int
    finalizer_output_tokens: int
    provider_time_main_ms: float
    finalizer_elapsed_ms: float


class TraceDurationItemSchema(_ResponseModel):
    name: str
    duration_ms: float


class TraceSummarySchema(_ResponseModel):
    duration_ms: float | None = None
    user_visible_ttft_ms: float | None = None
    model_steps: int
    main_model_requests: int
    finalizer_provider_requests: int
    tool_calls: int
    tool_batches: int
    parallel_tool_ratio: float | None = None
    provider_time_main_ms: float
    finalizer_elapsed_ms: float
    tool_time_ms: float
    permission_wait_ms: float
    context_time_ms: float
    runtime_other_ms: float | None = None
    weighted_cache_reuse: float | None = None
    average_ttft_ms: float | None = None
    max_ttft_ms: float | None = None
    cache_miss_per_request: float | None = None
    retries: int
    failovers: int
    replans: int
    compactions: int
    finalizer_calls: int
    phase_metrics: dict[str, TracePhaseSummarySchema] = Field(default_factory=dict)
    analysis_backtrack_count: int = 0
    analyze_tool_call_count: int = 0
    explore_backtracks_before_finalize: int = 0
    longest_model_requests: list[TraceDurationItemSchema] = Field(default_factory=list)
    longest_tools: list[TraceDurationItemSchema] = Field(default_factory=list)


class TraceSnapshotSchema(_ResponseModel):
    schema_version: int = 1
    trace_id: str
    turn_id: str
    source: str
    parent_trace_id: str | None = None
    status: str
    started_at: str
    duration_ms: float | None = None
    summary: TraceSummarySchema
    dropped_records: int = 0
    records: list[TraceRecordSchema]


class SessionTraceResponse(_ResponseModel):
    session_id: str
    latest: TraceSnapshotSchema | None = None
    turns: list[TraceSnapshotSchema]


# ---------------------------------------------------------------------------
# WebSocket session stream contracts
# ---------------------------------------------------------------------------


class ServerEventType(StrEnum):
    TEXT_DELTA = "text_delta"
    REASONING_DELTA = "reasoning_delta"
    THINKING_COMPLETED = "thinking_completed"
    TOOL_REQUESTED = "tool_requested"
    TOOL_STARTED = "tool_started"
    TOOL_PROGRESS = "tool_progress"
    TOOL_COMPLETED = "tool_completed"
    TOOL_FAILED = "tool_failed"
    APPROVAL_REQUESTED = "approval_requested"
    APPROVAL_RESOLVED = "approval_resolved"
    USER_INPUT_REQUESTED = "user_input_requested"
    USER_INPUT_RESOLVED = "user_input_resolved"
    CONTEXT_USAGE_UPDATED = "context_usage_updated"
    PLAN_UPDATED = "plan_updated"
    WORKSPACE_UNDO_STATE = "workspace_undo_state"
    COMPACTION_STARTED = "compaction_started"
    COMPACTION_COMPLETED = "compaction_completed"
    TURN_COMPLETED = "turn_completed"
    TURN_FAILED = "turn_failed"
    TURN_CANCELLED = "turn_cancelled"
    ERROR = "error"
    PONG = "pong"


class TextDeltaPayload(_ResponseModel):
    text: str


class ReasoningDeltaPayload(_ResponseModel):
    text: str


class ThinkingCompletedPayload(_ResponseModel):
    elapsed_ms: float | None = None


class ToolRequestedPayload(_ResponseModel):
    call_id: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    intent: str | None = None


class ToolStartedPayload(_ResponseModel):
    call_id: str
    tool_name: str


class ToolProgressPayload(_ResponseModel):
    call_id: str
    tool_name: str
    message: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ToolCompletedPayload(_ResponseModel):
    call_id: str
    tool_name: str
    output: str
    is_error: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class ToolFailedPayload(_ResponseModel):
    call_id: str
    tool_name: str
    error: str


ApprovalDecisionKind = Literal["allow_once", "allow_session", "deny"]


def _default_approval_decisions() -> list[ApprovalDecisionKind]:
    return ["allow_once", "allow_session", "deny"]


class WorkspaceFilesResponse(_ResponseModel):
    files: list[str]


class PromptCommandSchema(_ResponseModel):
    name: str
    source: Literal["workspace", "user"]
    description: str
    template: str


class PromptCommandsResponse(_ResponseModel):
    commands: list[PromptCommandSchema]


class AttachmentUploadRequest(_StrictRequestModel):
    filename: str = Field(min_length=1, max_length=255)
    mime_type: Literal["image/png", "image/jpeg", "image/webp", "image/gif"]
    data: str


class AttachmentUploadResponse(_ResponseModel):
    path: str
    filename: str
    mime_type: str
    size_bytes: int


class ApprovalScopeCandidateSchema(_ResponseModel):
    id: str
    label: str
    kind: str
    pattern: str


class ApprovalRequestedPayload(_ResponseModel):
    scope_candidates: list[ApprovalScopeCandidateSchema] = Field(default_factory=list)
    approval_id: str
    call_id: str
    tool_name: str
    intent: str | None = None
    summary: str
    reason: str
    decisions: list[ApprovalDecisionKind] = Field(default_factory=_default_approval_decisions)


class ApprovalResolvedPayload(_ResponseModel):
    scope: ApprovalScopeCandidateSchema | None = None
    approval_id: str
    call_id: str
    tool_name: str
    decision: ApprovalDecisionKind
    allowed: bool
    reason: str


class UserInputOptionSchema(_ResponseModel):
    id: str
    label: str
    description: str | None = None


class UserInputRequestedPayload(_ResponseModel):
    request_id: str
    question: str
    options: list[UserInputOptionSchema] = Field(default_factory=list)
    allow_free_text: bool = True


class UserInputResolvedPayload(_ResponseModel):
    request_id: str
    answer: str | None = None
    selected_option: str | None = None
    cancelled: bool = False


class ContextUsageUpdatedPayload(_ResponseModel):
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_tokens: int | None = None
    context_window_tokens: int | None = None
    utilization_ratio: float | None = None


class PlanUpdatedPayload(_ResponseModel):
    explanation: str | None = None
    steps: list[PlanStepSchema]


class WorkspaceUndoStatePayload(_ResponseModel):
    state: Literal["available", "rolling_back", "unavailable", "rolled_back"]
    available: bool
    turn_id: str | None = None
    checkpoint_id: str | None = None
    reason: str | None = None


class CompactionStartedPayload(_ResponseModel):
    reason: str | None = None


class CompactionCompletedPayload(_ResponseModel):
    compacted: bool = True
    summary: str | None = None


class TurnCompletedPayload(_ResponseModel):
    response: str
    steps: int
    turn_id: str | None = None


class TurnFailedPayload(_ResponseModel):
    error: str
    code: str = "turn_failed"


class TurnCancelledPayload(_ResponseModel):
    reason: str = "cancelled by client"


class ErrorEventPayload(_ResponseModel):
    code: str
    message: str


class PongPayload(_ResponseModel):
    ok: bool = True


class ServerEventEnvelope(_ResponseModel):
    """Canonical server-to-client WebSocket event envelope."""

    seq: int
    session_id: str
    type: ServerEventType
    timestamp: str
    payload: dict[str, Any] = Field(default_factory=dict)


class PromptAttachmentSchema(_StrictRequestModel):
    filename: str | None = Field(default=None, max_length=255)
    path: str = Field(min_length=1, max_length=4096)


class PromptClientCommand(_StrictRequestModel):
    type: Literal["prompt"] = "prompt"
    text: str = Field(min_length=1, max_length=200_000)
    attachments: list[PromptAttachmentSchema] = Field(default_factory=list)


class CancelClientCommand(_StrictRequestModel):
    type: Literal["cancel"] = "cancel"


class ApprovalResponseCommand(_StrictRequestModel):
    scope_candidate_id: str | None = Field(default=None, max_length=160)
    type: Literal["approval_response"] = "approval_response"
    approval_id: str = Field(min_length=1, max_length=128)
    decision: ApprovalDecisionKind
    reason: str | None = Field(default=None, max_length=500)


class UserInputResponseCommand(_StrictRequestModel):
    type: Literal["user_input_response"] = "user_input_response"
    request_id: str = Field(min_length=1, max_length=128)
    answer: str | None = Field(default=None, max_length=4000)
    selected_option: str | None = Field(default=None, max_length=256)


class PingClientCommand(_StrictRequestModel):
    type: Literal["ping"] = "ping"


ClientCommand = Annotated[
    PromptClientCommand
    | CancelClientCommand
    | ApprovalResponseCommand
    | UserInputResponseCommand
    | PingClientCommand,
    Field(discriminator="type"),
]

CLIENT_COMMAND_ADAPTER: TypeAdapter[ClientCommand] = TypeAdapter(ClientCommand)


# ---------------------------------------------------------------------------
# Interactive terminal REST & WebSocket contracts
# ---------------------------------------------------------------------------


class TerminalSummary(_ResponseModel):
    terminal_id: str
    title: str
    cwd: str
    session_id: str | None
    worktree_id: str | None
    worktree_branch: str | None
    status: Literal["running", "exited"]
    exit_code: int | None
    created_at: str


class TerminalListResponse(_ResponseModel):
    terminals: list[TerminalSummary]


class SubagentSummary(_ResponseModel):
    subagent_id: str
    alias: str
    child_session_id: str
    status: Literal["queued", "running", "completed", "failed", "cancelled"]
    task_summary: str
    role: str
    result_preview: str
    created_at: str
    updated_at: str
    available_actions: list[Literal["resume", "fork", "cancel"]]


class SubagentListResponse(_ResponseModel):
    subagents: list[SubagentSummary]


class SubagentActionRequest(_StrictRequestModel):
    action: Literal["resume", "fork", "cancel"]


class SubagentActionResponse(_ResponseModel):
    child_session_id: str
    forked_session_id: str | None


class BackgroundTaskSummary(_ResponseModel):
    task_id: str
    command: str
    status: Literal["running", "completed", "failed", "cancelled"]
    exit_code: int | None
    started_at: str
    finished_at: str | None
    output_tail: str
    truncated: bool


class BackgroundTaskListResponse(_ResponseModel):
    tasks: list[BackgroundTaskSummary]


class CreateTerminalRequest(_StrictRequestModel):
    title: str | None = Field(
        default=None, min_length=1, max_length=80, pattern=r"^[^\x00-\x1f\x7f]+$"
    )
    session_id: str | None = Field(default=None, min_length=1, max_length=256)
    worktree_id: WorktreeIdentifier | None = None
    command: str | None = Field(default=None, min_length=1, max_length=512)
    args: list[str] = Field(default_factory=list)
    cwd: str = Field(default=".", min_length=1, max_length=4096)
    columns: int = Field(default=80, ge=1, le=500)
    rows: int = Field(default=24, ge=1, le=500)


class TerminalSessionResponse(_ResponseModel):
    terminal_id: str
    process_id: int
    columns: int
    rows: int


class TerminalInputCommand(_StrictRequestModel):
    type: Literal["input"] = "input"
    data: str = Field(max_length=65_536)


class TerminalResizeCommand(_StrictRequestModel):
    type: Literal["resize"] = "resize"
    cols: int = Field(ge=1, le=500)
    rows: int = Field(ge=1, le=500)


class TerminalSignalCommand(_StrictRequestModel):
    type: Literal["signal"] = "signal"
    signal: Literal["interrupt", "terminate", "kill"]


class TerminalPingCommand(_StrictRequestModel):
    type: Literal["ping"] = "ping"


TerminalClientCommand = Annotated[
    TerminalInputCommand | TerminalResizeCommand | TerminalSignalCommand | TerminalPingCommand,
    Field(discriminator="type"),
]

TERMINAL_CLIENT_COMMAND_ADAPTER: TypeAdapter[TerminalClientCommand] = TypeAdapter(
    TerminalClientCommand
)


class TerminalOutputEvent(_ResponseModel):
    type: Literal["output"] = "output"
    terminal_id: str
    data: str
    offset: int
    dropped_bytes: int = 0


class TerminalExitEvent(_ResponseModel):
    type: Literal["exit"] = "exit"
    terminal_id: str
    exit_code: int | None = None


class TerminalErrorEvent(_ResponseModel):
    type: Literal["error"] = "error"
    terminal_id: str
    code: str
    message: str


class TerminalPongEvent(_ResponseModel):
    type: Literal["pong"] = "pong"
    terminal_id: str


TerminalServerEvent = Annotated[
    TerminalOutputEvent | TerminalExitEvent | TerminalErrorEvent | TerminalPongEvent,
    Field(discriminator="type"),
]

TERMINAL_SERVER_EVENT_ADAPTER: TypeAdapter[TerminalServerEvent] = TypeAdapter(TerminalServerEvent)


# ---------------------------------------------------------------------------
# Deterministic contract export registry
# ---------------------------------------------------------------------------


def export_contract_models() -> dict[str, type[BaseModel]]:
    """Return every exported Pydantic model keyed by stable contract name."""

    models: tuple[type[BaseModel], ...] = (
        ErrorResponse,
        ServerReadyEvent,
        DiagnosticGit,
        DiagnosticSandbox,
        DiagnosticProvider,
        DiagnosticExtension,
        DiagnosticExtensions,
        DiagnosticTrace,
        DiagnosticsResponse,
        HealthResponse,
        GitBranchSummary,
        WorkspaceMetadataResponse,
        ProjectSummarySchema,
        ProjectListResponse,
        CreateProjectRequest,
        UpdateProjectRequest,
        CreateWorktreeRequest,
        WorktreeSummarySchema,
        WorktreeListResponse,
        WorktreeApplyResponse,
        SessionSummarySchema,
        SessionListResponse,
        CreateSessionRequest,
        CreateSessionResponse,
        SessionToolCallSchema,
        SessionMessageAttachmentSchema,
        SessionMessageSchema,
        PlanStepSchema,
        SessionPlanSchema,
        UndoStateResponse,
        CheckpointSchema,
        CheckpointListResponse,
        RestoreCheckpointRequest,
        RestoreCheckpointResponse,
        ContextUsageSchema,
        SessionDetailResponse,
        UpdateSessionRequest,
        ForkSessionResponse,
        CompactSessionResponse,
        GitStatusEntrySchema,
        GitStatusSchema,
        GitDiffSectionSchema,
        GitInspectionResponse,
        SessionDiffFileSchema,
        SessionDiffResponse,
        UndoExecuteResponse,
        ProviderEndpointVariantSchema,
        ProviderCatalogServiceSchema,
        ProviderCatalogResponse,
        ProviderProfileSchema,
        ProviderListResponse,
        CreateProviderRequest,
        UpdateProviderRequest,
        ProviderTestResponse,
        SwitchProviderRequest,
        SwitchProviderResponse,
        PermissionRuleSchema,
        CreatePermissionRuleRequest,
        SettingsResponse,
        UpdateSettingsRequest,
        SkillExtensionSchema,
        UpdateMcpRequest,
        CreateMcpRequest,
        UpdateSkillRequest,
        CreateSkillRequest,
        SkillDetailResponse,
        CreateMemoryRequest,
        UpdateMemoryRequest,
        MemorySummarySchema,
        MemoryDetailResponse,
        MemoryProjectSchema,
        MemoryListResponse,
        McpExtensionSchema,
        LspExtensionSchema,
        ExtensionsResponse,
        TraceRecordSchema,
        TracePhaseSummarySchema,
        TraceDurationItemSchema,
        TraceSummarySchema,
        TraceSnapshotSchema,
        SessionTraceResponse,
        TextDeltaPayload,
        ReasoningDeltaPayload,
        ThinkingCompletedPayload,
        ToolRequestedPayload,
        ToolStartedPayload,
        ToolProgressPayload,
        ToolCompletedPayload,
        ToolFailedPayload,
        WorkspaceFilesResponse,
        PromptCommandSchema,
        PromptCommandsResponse,
        AttachmentUploadRequest,
        AttachmentUploadResponse,
        ApprovalScopeCandidateSchema,
        ApprovalRequestedPayload,
        ApprovalResolvedPayload,
        UserInputOptionSchema,
        UserInputRequestedPayload,
        UserInputResolvedPayload,
        ContextUsageUpdatedPayload,
        PlanUpdatedPayload,
        WorkspaceUndoStatePayload,
        CompactionStartedPayload,
        CompactionCompletedPayload,
        TurnCompletedPayload,
        TurnFailedPayload,
        TurnCancelledPayload,
        ErrorEventPayload,
        PongPayload,
        ServerEventEnvelope,
        PromptAttachmentSchema,
        PromptClientCommand,
        CancelClientCommand,
        ApprovalResponseCommand,
        UserInputResponseCommand,
        PingClientCommand,
        CreateTerminalRequest,
        TerminalSummary,
        TerminalListResponse,
        SubagentSummary,
        SubagentListResponse,
        SubagentActionRequest,
        SubagentActionResponse,
        BackgroundTaskSummary,
        BackgroundTaskListResponse,
        TerminalSessionResponse,
        TerminalInputCommand,
        TerminalResizeCommand,
        TerminalSignalCommand,
        TerminalPingCommand,
        TerminalOutputEvent,
        TerminalExitEvent,
        TerminalErrorEvent,
        TerminalPongEvent,
    )
    return {model.__name__: model for model in models}


def export_contract_unions() -> dict[str, TypeAdapter[Any]]:
    """Return discriminated union TypeAdapters included in the schema bundle."""

    return {
        "ClientCommand": CLIENT_COMMAND_ADAPTER,
        "TerminalClientCommand": TERMINAL_CLIENT_COMMAND_ADAPTER,
        "TerminalServerEvent": TERMINAL_SERVER_EVENT_ADAPTER,
    }


__all__ = [
    "API_VERSION",
    "CLIENT_COMMAND_ADAPTER",
    "TERMINAL_CLIENT_COMMAND_ADAPTER",
    "TERMINAL_SERVER_EVENT_ADAPTER",
    "ApprovalDecisionKind",
    "ApprovalRequestedPayload",
    "ApprovalResolvedPayload",
    "ApprovalResponseCommand",
    "ApprovalScopeCandidateSchema",
    "AttachmentUploadRequest",
    "AttachmentUploadResponse",
    "BackgroundTaskListResponse",
    "BackgroundTaskSummary",
    "CancelClientCommand",
    "CheckpointListResponse",
    "CheckpointSchema",
    "ClientCommand",
    "CompactSessionResponse",
    "CompactionCompletedPayload",
    "CompactionStartedPayload",
    "ContextUsageSchema",
    "ContextUsageUpdatedPayload",
    "CreateMcpRequest",
    "CreateMemoryRequest",
    "CreatePermissionRuleRequest",
    "CreateProjectRequest",
    "CreateProviderRequest",
    "CreateSessionRequest",
    "CreateSessionResponse",
    "CreateSkillRequest",
    "CreateTerminalRequest",
    "DiagnosticExtension",
    "DiagnosticExtensions",
    "DiagnosticGit",
    "DiagnosticProvider",
    "DiagnosticSandbox",
    "DiagnosticTrace",
    "DiagnosticsResponse",
    "ErrorEventPayload",
    "ErrorResponse",
    "ExtensionsResponse",
    "FontScaleName",
    "ForkSessionResponse",
    "GitBranchSummary",
    "GitDiffSectionSchema",
    "GitInspectionResponse",
    "GitStatusEntrySchema",
    "GitStatusSchema",
    "HealthResponse",
    "LspExtensionSchema",
    "McpExtensionSchema",
    "MemoryDetailResponse",
    "MemoryListResponse",
    "MemoryProjectSchema",
    "MemorySummarySchema",
    "PermissionRuleSchema",
    "PingClientCommand",
    "PlanStepSchema",
    "PlanUpdatedPayload",
    "PongPayload",
    "ProjectListResponse",
    "ProjectSummarySchema",
    "PromptAttachmentSchema",
    "PromptClientCommand",
    "PromptCommandSchema",
    "PromptCommandsResponse",
    "ProviderCatalogResponse",
    "ProviderCatalogServiceSchema",
    "ProviderEndpointVariantSchema",
    "ProviderListResponse",
    "ProviderProfileSchema",
    "ProviderProtocolName",
    "ProviderTestResponse",
    "ProxyModeName",
    "ReasoningDeltaPayload",
    "RestoreCheckpointRequest",
    "RestoreCheckpointResponse",
    "SandboxProfileName",
    "ServerEventEnvelope",
    "ServerEventType",
    "ServerReadyEvent",
    "SessionDetailResponse",
    "SessionDiffFileSchema",
    "SessionDiffResponse",
    "SessionListResponse",
    "SessionMessageAttachmentSchema",
    "SessionMessageSchema",
    "SessionPlanSchema",
    "SessionSummarySchema",
    "SessionToolCallSchema",
    "SessionTraceResponse",
    "SettingsResponse",
    "SkillDetailResponse",
    "SkillExtensionSchema",
    "SubagentActionRequest",
    "SubagentActionResponse",
    "SubagentListResponse",
    "SubagentSummary",
    "SwitchProviderRequest",
    "SwitchProviderResponse",
    "TerminalClientCommand",
    "TerminalErrorEvent",
    "TerminalExitEvent",
    "TerminalInputCommand",
    "TerminalListResponse",
    "TerminalOutputEvent",
    "TerminalPingCommand",
    "TerminalPongEvent",
    "TerminalResizeCommand",
    "TerminalServerEvent",
    "TerminalSessionResponse",
    "TerminalSignalCommand",
    "TerminalSummary",
    "TextDeltaPayload",
    "ThinkingCompletedPayload",
    "ToolCompletedPayload",
    "ToolFailedPayload",
    "ToolProgressPayload",
    "ToolRequestedPayload",
    "ToolStartedPayload",
    "TraceDurationItemSchema",
    "TracePhaseSummarySchema",
    "TraceRecordSchema",
    "TraceSnapshotSchema",
    "TraceSummarySchema",
    "TurnCancelledPayload",
    "TurnCompletedPayload",
    "TurnFailedPayload",
    "UndoExecuteResponse",
    "UndoStateResponse",
    "UpdateMcpRequest",
    "UpdateMemoryRequest",
    "UpdateProjectRequest",
    "UpdateProviderRequest",
    "UpdateSessionRequest",
    "UpdateSettingsRequest",
    "UpdateSkillRequest",
    "UserInputOptionSchema",
    "UserInputRequestedPayload",
    "UserInputResolvedPayload",
    "UserInputResponseCommand",
    "WebFetchModeName",
    "WebSearchModeName",
    "WorkspaceFilesResponse",
    "WorkspaceMetadataResponse",
    "WorkspaceUndoStatePayload",
    "export_contract_models",
    "export_contract_unions",
]
