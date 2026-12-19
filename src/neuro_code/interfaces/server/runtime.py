"""Desktop server runtime: per-session bindings, approval/input bridges, and lifecycle."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol, cast

from aiohttp import web

from neuro_code.application.checkpoints.turn_undo import TurnWorkspaceCheckpointCoordinator
from neuro_code.application.permissions.broker import SessionApprovalBroker
from neuro_code.application.permissions.contracts import (
    PermissionApproval,
    PermissionRequest,
)
from neuro_code.application.permissions.scopes import PermissionScopeCandidate
from neuro_code.application.ports.approval import PermissionApprover
from neuro_code.application.ports.git_inspection import GitInspectionApplication
from neuro_code.application.ports.provider_services import (
    DEFAULT_PROVIDER_SERVICE_CATALOG,
    SUPPORTED_PROTOCOLS,
)
from neuro_code.application.ports.storage import SessionStore
from neuro_code.application.ports.terminal import InteractiveTerminalSession
from neuro_code.application.ports.ui_preferences import UiPreferencesStore
from neuro_code.application.ports.user_interaction import (
    InteractionUnavailable,
    UserInputRequest,
    UserInputResponse,
    UserInteractionPort,
)
from neuro_code.application.ports.worktree import WorktreeError
from neuro_code.application.sessions.attachments import (
    AttachmentError,
    build_attachments,
)
from neuro_code.application.sessions.binding import ConversationBinding
from neuro_code.application.sessions.library import SessionLibraryStore
from neuro_code.application.sessions.service import SessionApplicationService
from neuro_code.application.sessions.summary import SessionSummaryQueryService
from neuro_code.application.trace.collector import TraceCollector
from neuro_code.application.workflows.subagent_runs import SubagentRuns
from neuro_code.domain.conversation.events import AgentEvent, AgentEventKind
from neuro_code.domain.conversation.interaction_mode import InteractionMode
from neuro_code.domain.conversation.messages import Message, Role
from neuro_code.domain.conversation.reasoning import ReasoningEffort
from neuro_code.domain.sandbox.models import SandboxProfile
from neuro_code.domain.workspace_undo import WorkspaceUndoAssociation, WorkspaceUndoState
from neuro_code.interfaces.server.auth import sanitize_error_message, sanitize_text
from neuro_code.interfaces.server.memory import DesktopMemory
from neuro_code.interfaces.server.message_attachments import attachments as message_attachments
from neuro_code.interfaces.server.message_attachments import desktop_input, visible_text
from neuro_code.interfaces.server.schemas import (
    ApprovalDecisionKind,
    ApprovalRequestedPayload,
    ApprovalResolvedPayload,
    ApprovalScopeCandidateSchema,
    CompactionCompletedPayload,
    CompactionStartedPayload,
    ContextUsageUpdatedPayload,
    CreatePermissionRuleRequest,
    CreateProviderRequest,
    ErrorEventPayload,
    ExtensionsResponse,
    FontScaleName,
    McpExtensionSchema,
    PermissionRuleSchema,
    PlanStepSchema,
    PlanUpdatedPayload,
    PongPayload,
    ProviderCatalogResponse,
    ProviderCatalogServiceSchema,
    ProviderEndpointVariantSchema,
    ProviderListResponse,
    ProviderProfileSchema,
    ProviderTestResponse,
    ReasoningDeltaPayload,
    SandboxProfileName,
    ServerEventEnvelope,
    ServerEventType,
    SessionDiffResponse,
    SessionTraceResponse,
    SettingsResponse,
    SkillDetailResponse,
    SwitchProviderResponse,
    TextDeltaPayload,
    ThinkingCompletedPayload,
    ToolCompletedPayload,
    ToolFailedPayload,
    ToolProgressPayload,
    ToolRequestedPayload,
    ToolStartedPayload,
    TraceSnapshotSchema,
    TurnCancelledPayload,
    TurnCompletedPayload,
    TurnFailedPayload,
    UndoStateResponse,
    UpdateMcpRequest,
    UpdateProviderRequest,
    UpdateSettingsRequest,
    UpdateSkillRequest,
    UserInputOptionSchema,
    UserInputRequestedPayload,
    UserInputResolvedPayload,
    WebFetchModeName,
    WebSearchModeName,
    WorkspaceUndoStatePayload,
)
from neuro_code.interfaces.server.terminals import TerminalRegistry
from neuro_code.interfaces.server.worktrees import DesktopWorktrees
from neuro_code.shared.errors import ConfigurationError, NeuroCodeError
from neuro_code.shared.syntax_theme import SyntaxTheme
from neuro_code.shared.ui_language import UiLanguage
from neuro_code.shared.ui_theme import UiTheme


class ServerBackend(Protocol):
    """Bootstrap-injected backend boundary consumed by ``interfaces.server``."""

    async def search_files(self, root: Path, query: str, limit: int) -> list[str]: ...

    async def prompt_commands(
        self, root: Path
    ) -> list[tuple[str, str, str, Literal["workspace", "user"]]]: ...

    def upload_key(self, path: Path) -> str | None: ...

    def upload_exists(self, key: str) -> bool: ...

    async def upload_image(self, data: bytes, suffix: str) -> Path: ...

    async def prune_uploads(self) -> None: ...

    @property
    def workspace_root(self) -> Path: ...

    @property
    def sandbox_profile(self) -> SandboxProfile: ...

    def redaction_values(self) -> tuple[str, ...]: ...

    @property
    def subagent_runs(self) -> SubagentRuns: ...

    @property
    def session_store(self) -> SessionStore: ...

    @property
    def library_store(self) -> SessionLibraryStore: ...

    @property
    def session_service(self) -> SessionApplicationService: ...

    @property
    def session_summary_queries(self) -> SessionSummaryQueryService: ...

    @property
    def git_inspection(self) -> GitInspectionApplication: ...

    @property
    def ui_preferences(self) -> UiPreferencesStore: ...

    def list_provider_profiles(self) -> ProviderListResponse: ...

    async def create_provider_profile(
        self,
        request: CreateProviderRequest,
    ) -> ProviderProfileSchema: ...

    async def update_provider_profile(
        self,
        name: str,
        request: UpdateProviderRequest,
    ) -> ProviderProfileSchema: ...

    async def delete_provider_profile(self, name: str) -> None: ...

    async def test_provider_profile(self, name: str) -> ProviderTestResponse: ...

    def switch_active_provider(
        self,
        profile_name: str,
        *,
        model: str | None = None,
    ) -> SwitchProviderResponse: ...

    async def get_runtime_settings_fields(self) -> dict[str, Any]: ...

    async def apply_runtime_settings_update(
        self,
        *,
        sandbox_profile: SandboxProfileName | None = None,
        font_scale: FontScaleName | None = None,
        web_search_mode: WebSearchModeName | None = None,
        web_fetch_mode: WebFetchModeName | None = None,
        interactive_terminal_enabled: bool | None = None,
        project_memory_enabled: bool | None = None,
    ) -> bool: ...

    async def list_permission_rules(self) -> list[PermissionRuleSchema]: ...

    async def add_permission_rule(
        self,
        request: CreatePermissionRuleRequest,
    ) -> list[PermissionRuleSchema]: ...

    async def delete_permission_rule(self, index: int) -> list[PermissionRuleSchema]: ...

    @property
    def memory(self) -> DesktopMemory: ...

    async def discover_extensions(self) -> ExtensionsResponse: ...
    async def reload_extensions(self) -> ExtensionsResponse: ...
    async def edit_mcp(
        self, name: str, body: UpdateMcpRequest | None, *, create: bool
    ) -> McpExtensionSchema | None: ...
    async def skill(
        self, scope: str, name: str, body: UpdateSkillRequest | None, *, create: bool, delete: bool
    ) -> SkillDetailResponse | None: ...

    async def open_session_binding(
        self,
        session_id: str | None,
        *,
        approver: PermissionApprover,
        user_interaction: UserInteractionPort,
        interaction_mode: InteractionMode,
        reasoning_effort: ReasoningEffort,
    ) -> ConversationBinding: ...

    async def checkpoints(self, session_id: str) -> TurnWorkspaceCheckpointCoordinator: ...

    async def latest_undo_state(self, session_id: str) -> WorkspaceUndoAssociation | None: ...

    async def session_workspace_diff(
        self,
        session_id: str,
        binding: ConversationBinding | None,
        *,
        baseline: bool = False,
    ) -> SessionDiffResponse: ...

    @property
    def worktrees(self) -> DesktopWorktrees: ...

    async def close_terminals(self, root: Path | None = None) -> None: ...

    async def create_terminal_session(
        self,
        *,
        root: Path,
        command: str | None,
        args: Sequence[str],
        cwd: str,
        columns: int,
        rows: int,
    ) -> InteractiveTerminalSession: ...

    async def get_terminal_session(
        self,
        terminal_id: str,
    ) -> InteractiveTerminalSession | None: ...

    async def close(self) -> None: ...


@dataclass(slots=True)
class _PendingApproval:
    approval_id: str
    request: PermissionRequest
    future: asyncio.Future[PermissionApproval]


@dataclass(slots=True)
class _PendingUserInput:
    request_id: str
    request: UserInputRequest
    future: asyncio.Future[UserInputResponse]


def _scopes(
    approval_id: str, request: PermissionRequest
) -> dict[str, tuple[PermissionScopeCandidate, ApprovalScopeCandidateSchema]]:
    scopes = {}
    for index, candidate in enumerate(request.scope_candidates):
        if (
            not candidate.is_broad
            or not request.scope_context
            or candidate.workspace_root != request.scope_context.workspace_root
        ):
            continue
        key = f"{approval_id}-{index}"
        pattern = candidate.command_family.value if candidate.command_family else "workspace_edits"
        label = {
            "test": "Test commands",
            "git_read": "Read-only Git commands",
            "static_check": "Static checks",
            "workspace_edits": "Eligible edits in this workspace",
        }[pattern]
        scopes[key] = (
            candidate,
            ApprovalScopeCandidateSchema(
                id=key, label=label, kind=candidate.kind.value, pattern=pattern
            ),
        )
    return scopes


class _SessionUserInteractionBridge:
    """Bridge ``UserInteractionPort`` requests to connected WebSocket clients."""

    def __init__(self, session: SessionController) -> None:
        self._session = session

    async def request(self, request: UserInputRequest) -> UserInputResponse:
        return await self._session.request_user_input(request)


class SessionController:
    """Own live runtime state, concurrency guards, and WS bridges for one session."""

    def __init__(self, session_id: str, runtime: DesktopServerRuntime) -> None:
        self.session_id = session_id
        self._runtime = runtime
        self._binding: ConversationBinding | None = None
        self._binding_lock = asyncio.Lock()
        self.task_cancellation = asyncio.Lock()
        self.maintenance = asyncio.Lock()
        self._subscribers: set[web.WebSocketResponse] = set()
        self._seq = 0
        self._active_turn: asyncio.Task[None] | None = None
        self._pending_approvals: dict[str, _PendingApproval] = {}
        self._pending_inputs: dict[str, _PendingUserInput] = {}
        self.trace = TraceCollector()
        self.last_estimated_tokens: int | None = None
        self._approver = SessionApprovalBroker()
        self._approver.set_handler(self.request_approval)
        self._user_interaction = _SessionUserInteractionBridge(self)

    @property
    def binding(self) -> ConversationBinding | None:
        return self._binding

    @property
    def has_active_turn(self) -> bool:
        return self._active_turn is not None and not self._active_turn.done()

    @property
    def has_subscribers(self) -> bool:
        return any(not ws.closed for ws in self._subscribers)

    def add_subscriber(self, ws: web.WebSocketResponse) -> None:
        self._subscribers.add(ws)

    async def remove_subscriber(self, ws: web.WebSocketResponse) -> None:
        self._subscribers.discard(ws)
        if not self.has_subscribers:
            await self._fail_closed_pending(reason="client disconnected before response")

    async def ensure_binding(self) -> ConversationBinding:
        async with self._binding_lock:
            if self._binding is not None:
                await self._runtime.backend.worktrees.session_root(self.session_id)
                return self._binding
            mode, effort = await self._runtime.effective_modes()
            binding = await self._runtime.backend.open_session_binding(
                self.session_id,
                approver=self._approver,
                user_interaction=self._user_interaction,
                interaction_mode=mode,
                reasoning_effort=effort,
            )
            self._binding = binding
            return binding

    async def reset_binding(self) -> None:
        """Close the cached binding so subsequent turns pick up updated provider config."""

        async with self._binding_lock:
            binding = self._binding
            self._binding = None
        if binding is not None:
            with contextlib.suppress(BaseException):
                await binding.close()

    def apply_settings(
        self,
        *,
        interaction_mode: InteractionMode | None = None,
        reasoning_effort: ReasoningEffort | None = None,
    ) -> None:
        if self._binding is None:
            return
        if interaction_mode is not None:
            self._binding.runner.set_interaction_mode(
                interaction_mode,
                unrestricted_auto=interaction_mode is InteractionMode.AUTO,
            )
        if reasoning_effort is not None:
            self._binding.runner.set_reasoning_effort(reasoning_effort)

    def next_envelope(
        self,
        event_type: ServerEventType,
        payload: Mapping[str, Any],
    ) -> ServerEventEnvelope:
        self._seq += 1
        return ServerEventEnvelope(
            seq=self._seq,
            session_id=self.session_id,
            type=event_type,
            timestamp=datetime.now(UTC).isoformat(),
            payload=dict(payload),
        )

    async def broadcast(
        self,
        event_type: ServerEventType,
        payload: Mapping[str, Any],
    ) -> ServerEventEnvelope:
        envelope = self.next_envelope(event_type, payload)
        data = envelope.model_dump(mode="json")
        stale: list[web.WebSocketResponse] = []
        for ws in tuple(self._subscribers):
            if ws.closed:
                stale.append(ws)
                continue
            try:
                await ws.send_json(data)
            except (ConnectionResetError, RuntimeError):
                stale.append(ws)
        for ws in stale:
            self._subscribers.discard(ws)
        return envelope

    async def send_to(
        self,
        ws: web.WebSocketResponse,
        event_type: ServerEventType,
        payload: Mapping[str, Any],
    ) -> None:
        if ws.closed:
            return
        envelope = self.next_envelope(event_type, payload)
        with contextlib.suppress(ConnectionResetError, RuntimeError):
            await ws.send_json(envelope.model_dump(mode="json"))

    async def request_approval(self, request: PermissionRequest) -> PermissionApproval:
        if not self.has_subscribers:
            return PermissionApproval.deny("no connected desktop client to approve tool request")
        loop = asyncio.get_running_loop()
        approval_id = f"apr-{uuid.uuid4().hex[:12]}"
        future: asyncio.Future[PermissionApproval] = loop.create_future()
        pending = _PendingApproval(approval_id=approval_id, request=request, future=future)
        self._pending_approvals[approval_id] = pending
        redactions = self._runtime.redaction_values()
        payload = ApprovalRequestedPayload(
            scope_candidates=[schema for _, schema in _scopes(approval_id, request).values()],
            approval_id=approval_id,
            call_id=request.call_id,
            tool_name=request.tool_name,
            intent=(
                sanitize_error_message(request.intent, redaction_values=redactions)
                if request.intent is not None
                else None
            ),
            summary=sanitize_error_message(request.summary, redaction_values=redactions),
            reason=sanitize_error_message(request.reason, redaction_values=redactions),
        )
        await self.broadcast(
            ServerEventType.APPROVAL_REQUESTED,
            payload.model_dump(mode="json"),
        )
        try:
            return await future
        finally:
            self._pending_approvals.pop(approval_id, None)

    async def resolve_approval(
        self,
        approval_id: str,
        decision: ApprovalDecisionKind,
        *,
        scope_candidate_id: str | None = None,
        reason: str | None = None,
    ) -> bool:
        pending = self._pending_approvals.pop(approval_id, None)
        if pending is None or pending.future.done():
            return False
        scope = None
        if decision == "allow_once":
            approval = PermissionApproval.allow_once(reason or "approved once by desktop client")
        elif decision == "allow_session":
            selected = _scopes(approval_id, pending.request).get(scope_candidate_id or "")
            if selected:
                candidate, scope = selected
                approval = PermissionApproval.allow_scope(
                    candidate, "Approved for this session: " + scope.label
                )
            elif scope_candidate_id is None and pending.request.scope_key:
                approval = PermissionApproval.allow_session(
                    "Approved identical action for this session"
                )
            else:
                decision = "allow_once"
                approval = PermissionApproval.allow_once(
                    "Invalid or unavailable scope; approved once only"
                )
        else:
            approval = PermissionApproval.deny(reason or "denied by desktop client")
        pending.future.set_result(approval)
        resolved_payload = ApprovalResolvedPayload(
            scope=scope,
            approval_id=approval_id,
            call_id=pending.request.call_id,
            tool_name=pending.request.tool_name,
            decision=decision,
            allowed=approval.allowed,
            reason=sanitize_error_message(
                approval.reason,
                redaction_values=self._runtime.redaction_values(),
            ),
        )
        await self.broadcast(
            ServerEventType.APPROVAL_RESOLVED,
            resolved_payload.model_dump(mode="json"),
        )
        return True

    async def request_user_input(self, request: UserInputRequest) -> UserInputResponse:
        if not self.has_subscribers:
            raise InteractionUnavailable("no connected desktop client to answer prompt")
        loop = asyncio.get_running_loop()
        future: asyncio.Future[UserInputResponse] = loop.create_future()
        pending = _PendingUserInput(
            request_id=request.request_id,
            request=request,
            future=future,
        )
        self._pending_inputs[request.request_id] = pending
        redactions = self._runtime.redaction_values()
        payload = UserInputRequestedPayload(
            request_id=request.request_id,
            question=sanitize_error_message(
                request.question,
                redaction_values=redactions,
                max_chars=4000,
            ),
            options=[
                UserInputOptionSchema(
                    id=option.id,
                    label=option.label,
                    description=option.description,
                )
                for option in request.options
            ],
            allow_free_text=request.allow_free_text,
        )
        await self.broadcast(
            ServerEventType.USER_INPUT_REQUESTED,
            payload.model_dump(mode="json"),
        )
        try:
            return await future
        finally:
            self._pending_inputs.pop(request.request_id, None)

    async def resolve_user_input(
        self,
        request_id: str,
        *,
        answer: str | None = None,
        selected_option: str | None = None,
    ) -> bool:
        pending = self._pending_inputs.pop(request_id, None)
        if pending is None or pending.future.done():
            return False
        if selected_option is not None:
            response = UserInputResponse(request_id=request_id, selected_option=selected_option)
        elif answer is not None and answer.strip():
            option_ids = {option.id for option in pending.request.options}
            if not pending.request.allow_free_text and answer in option_ids:
                response = UserInputResponse(request_id=request_id, selected_option=answer)
            else:
                response = UserInputResponse(request_id=request_id, text=answer)
        else:
            pending.future.set_exception(
                InteractionUnavailable("empty user input response rejected")
            )
            await self.broadcast(
                ServerEventType.USER_INPUT_RESOLVED,
                UserInputResolvedPayload(request_id=request_id, cancelled=True).model_dump(
                    mode="json"
                ),
            )
            return True
        pending.future.set_result(response)
        await self.broadcast(
            ServerEventType.USER_INPUT_RESOLVED,
            UserInputResolvedPayload(
                request_id=request_id,
                answer=response.text,
                selected_option=response.selected_option,
                cancelled=False,
            ).model_dump(mode="json"),
        )
        return True

    async def start_prompt(
        self,
        text: str,
        *,
        attachment_paths: Sequence[str] = (),
        attachment_names: Sequence[str | None] = (),
        reply_ws: web.WebSocketResponse | None = None,
    ) -> bool:
        if self.has_active_turn or self.maintenance.locked():
            payload = ErrorEventPayload(
                code="turn_in_progress",
                message="a turn is already running for this session",
            ).model_dump(mode="json")
            if reply_ws is not None:
                await self.send_to(reply_ws, ServerEventType.ERROR, payload)
            else:
                await self.broadcast(ServerEventType.ERROR, payload)
            return False

        try:
            if attachment_paths:
                attachments = build_attachments(
                    attachment_paths,
                    workspace=await self._runtime.backend.worktrees.session_root(self.session_id),
                )
                prompt_text, content_parts = desktop_input(
                    text, attachments, attachment_names, self._runtime.backend.upload_key
                )
            else:
                prompt_text = text
                content_parts = ()
        except (AttachmentError, WorktreeError) as error:
            payload = ErrorEventPayload(
                code="invalid_attachment",
                message=sanitize_error_message(
                    str(error),
                    redaction_values=self._runtime.redaction_values(),
                ),
            ).model_dump(mode="json")
            if reply_ws is not None:
                await self.send_to(reply_ws, ServerEventType.ERROR, payload)
            else:
                await self.broadcast(ServerEventType.ERROR, payload)
            return False

        if self.maintenance.locked() or self.has_active_turn:
            await self.broadcast(
                ServerEventType.ERROR, {"code": "turn_in_progress", "message": "Session busy"}
            )
            return False
        self._active_turn = asyncio.create_task(
            self._run_turn(prompt_text, content_parts=content_parts),
            name=f"desktop-turn-{self.session_id}",
        )
        return True

    async def cancel_turn(self) -> bool:
        task = self._active_turn
        if task is None or task.done():
            return False
        await self._fail_closed_pending(reason="turn cancelled by client")
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        return True

    def _active_context_window_tokens(self) -> int | None:
        try:
            provider_list = self._runtime.backend.list_provider_profiles()
        except Exception:
            return None
        selected = next(
            (profile for profile in provider_list.profiles if profile.selected),
            None,
        )
        if selected is None and provider_list.selected_profile is not None:
            selected = next(
                (
                    profile
                    for profile in provider_list.profiles
                    if profile.name == provider_list.selected_profile
                ),
                None,
            )
        return selected.context_window_tokens if selected is not None else None

    async def _run_turn(
        self,
        prompt_text: str,
        *,
        content_parts: Sequence[Any] = (),
    ) -> None:
        turn_id = f"turn-{uuid.uuid4().hex[:12]}"
        self.trace.begin_turn(turn_id=turn_id, source="user")
        redactions = self._runtime.redaction_values()
        context_window_tokens = self._active_context_window_tokens()

        async def _sink(event: AgentEvent) -> None:
            self.trace.observe(event)
            mapped = map_agent_event(
                event,
                redaction_values=redactions,
                context_window_tokens=context_window_tokens,
            )
            if mapped is not None:
                event_type, payload = mapped
                if event_type is ServerEventType.CONTEXT_USAGE_UPDATED:
                    est = _opt_int(payload.get("estimated_tokens"))
                    if est is not None:
                        self.last_estimated_tokens = est
                await self.broadcast(event_type, payload)

        try:
            binding = await self.ensure_binding()
            result = await binding.runner.run(
                prompt_text,
                worktree_notice=await self._runtime.backend.worktrees.turn_notice(self.session_id),
                sink=_sink,
                content_parts=content_parts,
                turn_id=turn_id,
            )
            self.trace.end_turn("succeeded")
            self._active_turn = None
            await self.broadcast(
                ServerEventType.TURN_COMPLETED,
                TurnCompletedPayload(
                    response=sanitize_text(
                        result.response,
                        redaction_values=redactions,
                        max_chars=200_000,
                    ),
                    steps=result.steps,
                    turn_id=turn_id,
                ).model_dump(mode="json"),
            )
        except asyncio.CancelledError:
            self.trace.end_turn("cancelled")
            self._active_turn = None
            await self._fail_closed_pending(reason="turn cancelled")
            await self.broadcast(
                ServerEventType.TURN_CANCELLED,
                TurnCancelledPayload(reason="cancelled by client").model_dump(mode="json"),
            )
            raise
        except (NeuroCodeError, WorktreeError) as error:
            self.trace.end_turn("failed")
            self._active_turn = None
            await self._fail_closed_pending(reason="turn failed")
            await self.broadcast(
                ServerEventType.TURN_FAILED,
                TurnFailedPayload(
                    error=sanitize_error_message(str(error), redaction_values=redactions),
                    code="turn_failed",
                ).model_dump(mode="json"),
            )
        except Exception:
            self.trace.end_turn("failed")
            self._active_turn = None
            await self._fail_closed_pending(reason="turn failed unexpectedly")
            await self.broadcast(
                ServerEventType.TURN_FAILED,
                TurnFailedPayload(
                    error="internal turn execution error",
                    code="internal_error",
                ).model_dump(mode="json"),
            )
        finally:
            if self._active_turn is asyncio.current_task():
                self._active_turn = None

    async def _fail_closed_pending(self, *, reason: str) -> None:
        approvals = list(self._pending_approvals.values())
        self._pending_approvals.clear()
        for pending in approvals:
            if not pending.future.done():
                pending.future.set_result(PermissionApproval.deny(reason))
        inputs = list(self._pending_inputs.values())
        self._pending_inputs.clear()
        for pending_input in inputs:
            if not pending_input.future.done():
                pending_input.future.set_exception(InteractionUnavailable(reason))

    async def close(self) -> None:
        await self.cancel_turn()
        await self._fail_closed_pending(reason="server shutting down")
        for ws in tuple(self._subscribers):
            if not ws.closed:
                with contextlib.suppress(BaseException):
                    await ws.close(code=1001, message=b"server shutting down")
        self._subscribers.clear()
        await self.reset_binding()


def _event_call_id(data: Mapping[str, Any]) -> str:
    raw = data.get("call_id") or data.get("id") or ""
    return str(raw) if raw is not None else ""


def _event_tool_name(data: Mapping[str, Any]) -> str:
    raw = data.get("tool") or data.get("tool_name") or data.get("name") or ""
    return str(raw) if raw is not None else ""


def map_agent_event(
    event: AgentEvent,
    *,
    redaction_values: Sequence[str] = (),
    context_window_tokens: int | None = None,
) -> tuple[ServerEventType, dict[str, Any]] | None:
    """Map an internal ``AgentEvent`` onto the desktop WebSocket protocol."""

    kind = event.kind
    data = event.data

    def _safe_text(value: object, *, max_chars: int = 16_000, strip: bool = False) -> str:
        return sanitize_text(
            str(value),
            redaction_values=redaction_values,
            max_chars=max_chars,
            strip=strip,
        )

    def _safe_error(value: object, *, max_chars: int = 2000) -> str:
        return sanitize_error_message(
            str(value),
            redaction_values=redaction_values,
            max_chars=max_chars,
        )

    if kind is AgentEventKind.TEXT_DELTA:
        text = str(data.get("text", ""))
        return (
            ServerEventType.TEXT_DELTA,
            TextDeltaPayload(
                text=sanitize_text(text, redaction_values=redaction_values, max_chars=65_536)
                if redaction_values
                else text
            ).model_dump(mode="json"),
        )
    if kind is AgentEventKind.REASONING_DELTA:
        text = str(data.get("text", ""))
        return (
            ServerEventType.REASONING_DELTA,
            ReasoningDeltaPayload(
                text=sanitize_text(text, redaction_values=redaction_values, max_chars=65_536)
                if redaction_values
                else text
            ).model_dump(mode="json"),
        )
    if kind is AgentEventKind.MODEL_THINKING_COMPLETED:
        elapsed = data.get("elapsed_ms")
        elapsed_ms: float | None = None
        if isinstance(elapsed, int | float) and not isinstance(elapsed, bool):
            elapsed_ms = float(elapsed)
        else:
            duration_s = data.get("duration_seconds")
            if isinstance(duration_s, int | float) and not isinstance(duration_s, bool):
                elapsed_ms = round(float(duration_s) * 1000.0, 2)
        return (
            ServerEventType.THINKING_COMPLETED,
            ThinkingCompletedPayload(elapsed_ms=elapsed_ms).model_dump(mode="json"),
        )
    if kind is AgentEventKind.TOOL_REQUESTED:
        raw_args = data.get("arguments")
        args_dict = dict(raw_args) if isinstance(raw_args, Mapping) else {}
        intent = data.get("intent") or args_dict.get("intent")
        safe_intent = (
            _safe_text(intent, max_chars=500, strip=True) if isinstance(intent, str) else ""
        )
        return (
            ServerEventType.TOOL_REQUESTED,
            ToolRequestedPayload(
                call_id=_event_call_id(data),
                tool_name=_event_tool_name(data),
                arguments=_sanitize_mapping(args_dict, redaction_values=redaction_values),
                intent=safe_intent or None,
            ).model_dump(mode="json"),
        )
    if kind is AgentEventKind.TOOL_STARTED:
        return (
            ServerEventType.TOOL_STARTED,
            ToolStartedPayload(
                call_id=_event_call_id(data),
                tool_name=_event_tool_name(data),
            ).model_dump(mode="json"),
        )
    if kind is AgentEventKind.TOOL_PROGRESS:
        message = data.get("message") or data.get("status")
        raw_meta = {
            k: v
            for k, v in data.items()
            if k not in {"id", "name", "call_id", "tool", "tool_name", "message"}
        }
        safe_message = (
            _safe_text(message, max_chars=1000, strip=True) if isinstance(message, str) else ""
        )
        return (
            ServerEventType.TOOL_PROGRESS,
            ToolProgressPayload(
                call_id=_event_call_id(data),
                tool_name=_event_tool_name(data),
                message=safe_message or None,
                metadata=_sanitize_mapping(raw_meta, redaction_values=redaction_values),
            ).model_dump(mode="json"),
        )
    if kind is AgentEventKind.TOOL_COMPLETED:
        raw_meta_val = data.get("metadata")
        meta_dict = dict(raw_meta_val) if isinstance(raw_meta_val, Mapping) else {}
        raw_output = data.get("output") if "output" in data else data.get("content", "")
        output_text = str(raw_output) if raw_output is not None else ""
        return (
            ServerEventType.TOOL_COMPLETED,
            ToolCompletedPayload(
                call_id=_event_call_id(data),
                tool_name=_event_tool_name(data),
                output=_safe_text(output_text, max_chars=65_536) if output_text else "",
                is_error=bool(data.get("is_error", False)),
                metadata=_sanitize_mapping(meta_dict, redaction_values=redaction_values),
            ).model_dump(mode="json"),
        )
    if kind is AgentEventKind.TOOL_FAILED:
        raw_error = data.get("error") or data.get("content") or "tool failed"
        return (
            ServerEventType.TOOL_FAILED,
            ToolFailedPayload(
                call_id=_event_call_id(data),
                tool_name=_event_tool_name(data),
                error=_safe_error(raw_error, max_chars=2000),
            ).model_dump(mode="json"),
        )
    if kind is AgentEventKind.CONTEXT_USAGE_UPDATED:
        input_tokens = _opt_int(data.get("input_tokens"))
        output_tokens = _opt_int(data.get("output_tokens"))
        estimated = _first_opt_int(
            data.get("estimated_tokens"),
            data.get("used_tokens"),
            data.get("processed_input_tokens"),
            input_tokens,
        )
        window = _first_opt_int(data.get("context_window_tokens"), context_window_tokens)
        ratio = (
            round(estimated / window, 4)
            if estimated is not None and window is not None and window > 0
            else None
        )
        return (
            ServerEventType.CONTEXT_USAGE_UPDATED,
            ContextUsageUpdatedPayload(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                estimated_tokens=estimated,
                context_window_tokens=window,
                utilization_ratio=ratio,
            ).model_dump(mode="json"),
        )
    if kind is AgentEventKind.PLAN_UPDATED:
        raw_plan = data.get("plan")
        if isinstance(raw_plan, Mapping):
            steps_raw: Any = raw_plan.get("plan", [])
            explanation = raw_plan.get("explanation")
        elif isinstance(raw_plan, Sequence) and not isinstance(raw_plan, str | bytes):
            steps_raw = raw_plan
            explanation = data.get("explanation")
        else:
            steps_raw = []
            explanation = data.get("explanation")
        steps: list[PlanStepSchema] = []
        if isinstance(steps_raw, Sequence) and not isinstance(steps_raw, str | bytes):
            for entry in steps_raw:
                if isinstance(entry, Mapping) and isinstance(entry.get("step"), str):
                    status = str(entry.get("status", "pending"))
                    if status not in {"pending", "in_progress", "completed"}:
                        status = "pending"
                    steps.append(
                        PlanStepSchema(
                            step=entry["step"],
                            status=cast(Literal["pending", "in_progress", "completed"], status),
                        )
                    )
        return (
            ServerEventType.PLAN_UPDATED,
            PlanUpdatedPayload(
                explanation=str(explanation) if isinstance(explanation, str) else None,
                steps=steps,
            ).model_dump(mode="json"),
        )
    if kind is AgentEventKind.WORKSPACE_UNDO_STATE:
        raw_state = str(data.get("state", WorkspaceUndoState.UNAVAILABLE.value))
        if raw_state not in {"available", "rolling_back", "unavailable", "rolled_back"}:
            raw_state = "unavailable"
        return (
            ServerEventType.WORKSPACE_UNDO_STATE,
            WorkspaceUndoStatePayload(
                state=cast(
                    Literal["available", "rolling_back", "unavailable", "rolled_back"],
                    raw_state,
                ),
                available=raw_state == WorkspaceUndoState.AVAILABLE.value,
                turn_id=str(data["turn_id"]) if isinstance(data.get("turn_id"), str) else None,
                checkpoint_id=(
                    str(data["checkpoint_id"])
                    if isinstance(data.get("checkpoint_id"), str)
                    else None
                ),
                reason=str(data["reason"]) if isinstance(data.get("reason"), str) else None,
            ).model_dump(mode="json"),
        )
    if kind is AgentEventKind.CONTEXT_COMPACTION_STARTED:
        return (
            ServerEventType.COMPACTION_STARTED,
            CompactionStartedPayload(
                reason=str(data["reason"]) if isinstance(data.get("reason"), str) else None
            ).model_dump(mode="json"),
        )
    if kind is AgentEventKind.CONTEXT_COMPACTION_COMPLETED:
        return (
            ServerEventType.COMPACTION_COMPLETED,
            CompactionCompletedPayload(
                compacted=True,
                summary=str(data["summary"]) if isinstance(data.get("summary"), str) else None,
            ).model_dump(mode="json"),
        )
    return None


def _opt_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _first_opt_int(*values: object) -> int | None:
    for value in values:
        parsed = _opt_int(value)
        if parsed is not None:
            return parsed
    return None


def _sanitize_mapping(
    values: Mapping[str, Any],
    *,
    redaction_values: Sequence[str],
) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, value in values.items():
        if isinstance(value, str):
            cleaned[key] = sanitize_text(
                value,
                redaction_values=redaction_values,
                max_chars=4000,
            )
        elif isinstance(value, Mapping):
            cleaned[key] = _sanitize_mapping(value, redaction_values=redaction_values)
        elif isinstance(value, list | tuple):
            cleaned[key] = [
                sanitize_text(item, redaction_values=redaction_values, max_chars=1000)
                if isinstance(item, str)
                else item
                for item in value
                if isinstance(item, str | int | float | bool) or item is None
            ]
        elif isinstance(value, int | float | bool) or value is None:
            cleaned[key] = value
    return cleaned


class DesktopServerRuntime:
    """Coordinate all live sessions, settings, and terminals for one server process."""

    def __init__(self, backend: ServerBackend) -> None:
        self.backend = backend
        self.terminals = TerminalRegistry()
        self._sessions: dict[str, SessionController] = {}
        self._sessions_lock = asyncio.Lock()
        self._shutdown_lock = asyncio.Lock()
        self._closed = False
        self._interaction_mode: InteractionMode | None = None
        self._reasoning_effort: ReasoningEffort | None = None
        self._language: UiLanguage | None = None
        self._theme: UiTheme | None = None
        self._syntax_theme: SyntaxTheme | None = None

    def redaction_values(self) -> tuple[str, ...]:
        return self.backend.redaction_values()

    async def effective_modes(self) -> tuple[InteractionMode, ReasoningEffort]:
        if self._interaction_mode is None:
            self._interaction_mode = await self.backend.ui_preferences.load_interaction_mode()
        if self._reasoning_effort is None:
            self._reasoning_effort = await self.backend.ui_preferences.load_reasoning_effort()
        return self._interaction_mode, self._reasoning_effort

    async def get_settings(self) -> SettingsResponse:
        mode, effort = await self.effective_modes()
        if self._language is None:
            self._language = await self.backend.ui_preferences.load_language()
        if self._theme is None:
            self._theme = await self.backend.ui_preferences.load_theme()
        if self._syntax_theme is None:
            self._syntax_theme = await self.backend.ui_preferences.load_syntax_theme()
        extra = await self.backend.get_runtime_settings_fields()
        rules = await self.backend.list_permission_rules()
        return SettingsResponse(
            interaction_mode=mode.value,
            reasoning_effort=effort.value,
            language=self._language.value,
            theme=self._theme.value,
            syntax_theme=self._syntax_theme.value,
            sandbox_profile=self.backend.sandbox_profile.value,
            font_scale=cast(FontScaleName, extra.get("font_scale", "comfortable")),
            web_search_mode=cast(WebSearchModeName, extra.get("web_search_mode", "auto")),
            web_fetch_mode=cast(WebFetchModeName, extra.get("web_fetch_mode", "auto")),
            interactive_terminal_enabled=bool(extra.get("interactive_terminal_enabled", True)),
            shell=str(extra.get("shell", "")),
            state_dir=str(extra.get("state_dir", "")),
            project_memory_enabled=bool(extra.get("project_memory_enabled", True)),
            permission_rules=rules,
        )

    async def update_settings(self, update: UpdateSettingsRequest) -> SettingsResponse:
        if update.interaction_mode is not None:
            mode = InteractionMode(update.interaction_mode)
            await self.backend.ui_preferences.save_interaction_mode(mode)
            self._interaction_mode = mode
            for controller in tuple(self._sessions.values()):
                controller.apply_settings(interaction_mode=mode)
        if update.reasoning_effort is not None:
            effort = ReasoningEffort(update.reasoning_effort)
            await self.backend.ui_preferences.save_reasoning_effort(effort)
            self._reasoning_effort = effort
            for controller in tuple(self._sessions.values()):
                controller.apply_settings(reasoning_effort=effort)
        if update.language is not None:
            language = UiLanguage(update.language)
            await self.backend.ui_preferences.save_language(language)
            self._language = language
        if update.theme is not None:
            theme_aliases = {
                "light": UiTheme.PORCELAIN,
                "dark": UiTheme.GRAPHITE,
                "system": UiTheme.SYSTEM,
            }
            if update.theme in theme_aliases:
                theme = theme_aliases[update.theme]
            else:
                try:
                    theme = UiTheme(update.theme)
                except ValueError as error:
                    raise ConfigurationError(f"unsupported theme: {update.theme}") from error
            await self.backend.ui_preferences.save_theme(theme)
            self._theme = theme
        if update.syntax_theme is not None:
            try:
                syntax_theme = SyntaxTheme(update.syntax_theme)
            except ValueError as error:
                raise ConfigurationError(
                    f"unsupported syntax theme: {update.syntax_theme}"
                ) from error
            await self.backend.ui_preferences.save_syntax_theme(syntax_theme)
            self._syntax_theme = syntax_theme
        if any(
            value is not None
            for value in (
                update.sandbox_profile,
                update.font_scale,
                update.web_search_mode,
                update.web_fetch_mode,
                update.interactive_terminal_enabled,
                update.project_memory_enabled,
            )
        ):
            needs_reset = await self.backend.apply_runtime_settings_update(
                sandbox_profile=update.sandbox_profile,
                font_scale=update.font_scale,
                web_search_mode=update.web_search_mode,
                web_fetch_mode=update.web_fetch_mode,
                interactive_terminal_enabled=update.interactive_terminal_enabled,
                project_memory_enabled=update.project_memory_enabled,
            )
            if needs_reset:
                for controller in tuple(self._sessions.values()):
                    if not controller.has_active_turn:
                        await controller.reset_binding()
        return await self.get_settings()

    async def add_permission_rule(
        self,
        request: CreatePermissionRuleRequest,
    ) -> SettingsResponse:
        await self.backend.add_permission_rule(request)
        for controller in tuple(self._sessions.values()):
            if not controller.has_active_turn:
                await controller.reset_binding()
        return await self.get_settings()

    async def delete_permission_rule(self, index: int) -> SettingsResponse:
        await self.backend.delete_permission_rule(index)
        for controller in tuple(self._sessions.values()):
            if not controller.has_active_turn:
                await controller.reset_binding()
        return await self.get_settings()

    def provider_catalog(self) -> ProviderCatalogResponse:
        services: list[ProviderCatalogServiceSchema] = []
        for service in DEFAULT_PROVIDER_SERVICE_CATALOG.services:
            variants = [
                ProviderEndpointVariantSchema(
                    variant_id=variant.variant_id,
                    display_name=variant.display_name,
                    base_url_by_protocol=dict(variant.base_url_by_protocol),
                    region=variant.region,
                    billing_plan=variant.billing_plan,
                )
                for variant in service.endpoint_variants
            ]
            services.append(
                ProviderCatalogServiceSchema(
                    service_id=service.service_id,
                    display_name=service.display_name,
                    default_protocol=service.default_protocol,
                    supported_protocols=sorted(service.supported_protocols),
                    default_base_url=service.default_base_url,
                    default_dialect=service.default_dialect,
                    dialect_by_protocol=dict(service.dialect_by_protocol),
                    static_models=list(service.static_models),
                    endpoint_variants=variants,
                    credential_style=str(service.credential_style),
                    catalog_strategy=str(service.model_catalog_strategy),
                )
            )
        return ProviderCatalogResponse(
            protocols=sorted(SUPPORTED_PROTOCOLS),
            services=services,
        )

    async def create_provider(self, request: CreateProviderRequest) -> ProviderProfileSchema:
        profile = await self.backend.create_provider_profile(request)
        for controller in tuple(self._sessions.values()):
            if not controller.has_active_turn:
                await controller.reset_binding()
        return profile

    async def update_provider(
        self,
        name: str,
        request: UpdateProviderRequest,
    ) -> ProviderProfileSchema:
        if any(controller.has_active_turn for controller in self._sessions.values()):
            raise ConfigurationError(
                "cannot modify provider profile while a session turn is running"
            )
        profile = await self.backend.update_provider_profile(name, request)
        for controller in tuple(self._sessions.values()):
            await controller.reset_binding()
        return profile

    async def delete_provider(self, name: str) -> None:
        if any(controller.has_active_turn for controller in self._sessions.values()):
            raise ConfigurationError(
                "cannot delete provider profile while a session turn is running"
            )
        await self.backend.delete_provider_profile(name)
        for controller in tuple(self._sessions.values()):
            await controller.reset_binding()

    async def test_provider(self, name: str) -> ProviderTestResponse:
        return await self.backend.test_provider_profile(name)

    async def get_session_controller(self, session_id: str) -> SessionController:
        # Ensure the session exists before creating a controller.
        await self.backend.session_store.get_session(session_id)
        async with self._sessions_lock:
            existing = self._sessions.get(session_id)
            if existing is not None:
                return existing
            controller = SessionController(session_id, self)
            self._sessions[session_id] = controller
            return controller

    def peek_session_controller(self, session_id: str) -> SessionController | None:
        return self._sessions.get(session_id)

    async def close_session_controller(self, session_id: str) -> None:
        async with self._sessions_lock:
            controller = self._sessions.pop(session_id, None)
        if controller is not None:
            await controller.close()

    async def switch_active_provider(
        self,
        profile: str,
        *,
        model: str | None = None,
    ) -> SwitchProviderResponse:
        if any(controller.has_active_turn for controller in self._sessions.values()):
            raise ConfigurationError(
                "cannot switch active provider while a session turn is running"
            )
        result = self.backend.switch_active_provider(profile, model=model)
        if result.changed:
            for controller in tuple(self._sessions.values()):
                await controller.reset_binding()
        return result

    async def undo_state_for_session(
        self, session_id: str, *, worktree_state: str | None = None
    ) -> UndoStateResponse:
        if worktree_state is None:
            identifier = (await self.backend.worktrees.aliases()).get(session_id)
            if identifier:
                worktree_state = (await self.backend.worktrees.inspect(identifier)).state.value
        if worktree_state and worktree_state != "ready":
            return UndoStateResponse(
                session_id=session_id,
                state="unavailable",
                available=False,
                reason=f"worktree_{worktree_state}",
            )
        latest = await self.backend.latest_undo_state(session_id)
        if latest is None:
            return UndoStateResponse(
                session_id=session_id,
                state="unavailable",
                available=False,
                reason="no_checkpoint",
            )
        return UndoStateResponse(
            session_id=session_id,
            state=latest.state.value,
            available=latest.state is WorkspaceUndoState.AVAILABLE,
            turn_id=latest.turn_id,
            checkpoint_id=str(latest.checkpoint_id) if latest.checkpoint_id is not None else None,
            reason=latest.reason.value if latest.reason is not None else None,
            updated_at=latest.updated_at.isoformat(),
        )

    def trace_for_session(self, session_id: str) -> SessionTraceResponse:
        controller = self._sessions.get(session_id)
        if controller is None or not controller.trace.has_turns:
            return SessionTraceResponse(session_id=session_id, latest=None, turns=[])
        snapshots = [
            TraceSnapshotSchema.model_validate(snapshot.to_dict())
            for snapshot in controller.trace.snapshots()
        ]
        latest = snapshots[-1] if snapshots else None
        return SessionTraceResponse(session_id=session_id, latest=latest, turns=snapshots)

    async def shutdown(self) -> None:
        """Idempotently stop all turns, sessions, terminals, and backend resources."""

        async with self._shutdown_lock:
            if self._closed:
                return
            self._closed = True
            controllers = list(self._sessions.values())
            self._sessions.clear()
        await self.terminals.shutdown()
        for controller in controllers:
            with contextlib.suppress(BaseException):
                await controller.close()
        with contextlib.suppress(BaseException):
            await self.backend.close()


def project_visible_messages(
    items: Sequence[Any],
    *,
    redaction_values: Sequence[str] = (),
    session_id: str = "",
    upload_exists: Callable[[str], bool] = lambda _: False,
) -> list[dict[str, Any]]:
    """Project durable session items to redacted user-visible message dicts."""

    tool_outputs: dict[str, str] = {}
    for item in items:
        if isinstance(item, Message) and item.role is Role.TOOL and item.tool_call_id:
            tool_outputs[item.tool_call_id] = sanitize_text(
                item.content,
                redaction_values=redaction_values,
                max_chars=65_536,
            )

    projected: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, Message):
            continue
        if item.role is Role.SYSTEM or item.synthetic_reason is not None:
            continue
        content = sanitize_text(
            visible_text(item),
            redaction_values=redaction_values,
            max_chars=200_000,
        )
        reasoning = (
            sanitize_text(
                item.reasoning_content,
                redaction_values=redaction_values,
                max_chars=65_536,
            )
            if item.reasoning_content
            else None
        )
        tool_calls: list[dict[str, Any]] = []
        if item.role is Role.ASSISTANT and item.tool_calls:
            for call in item.tool_calls:
                output = tool_outputs.get(call.id, "")
                tool_calls.append(
                    {
                        "call_id": call.id,
                        "tool_name": call.name,
                        "arguments": _sanitize_mapping(
                            call.arguments,
                            redaction_values=redaction_values,
                        ),
                        "output": output,
                        "is_error": output.startswith(
                            (
                                "permission denied:",
                                "unknown tool:",
                                "tool call cancelled",
                                "tool call interrupted",
                            )
                        ),
                    }
                )
        metadata = []
        for info, _ in message_attachments(item, session_id, index, upload_exists):
            info.filename = sanitize_text(
                info.filename, redaction_values=redaction_values, max_chars=255
            )
            metadata.append(info.model_dump())
        projected.append(
            {
                "attachments": metadata,
                "role": item.role.value,
                "content": content,
                "name": item.name,
                "tool_call_id": item.tool_call_id,
                "reasoning": reasoning or None,
                "tool_calls": tool_calls,
            }
        )
    return projected


__all__ = [
    "DesktopServerRuntime",
    "PongPayload",
    "ServerBackend",
    "SessionController",
    "map_agent_event",
    "project_visible_messages",
]
