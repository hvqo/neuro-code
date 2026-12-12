"""Workspace Git inspection, session diff, and /undo REST routes."""

from __future__ import annotations

from aiohttp import web

from neuro_code.application.checkpoints.timeline import RestoreConflict
from neuro_code.application.checkpoints.turn_undo import binding_has_live_mutators
from neuro_code.application.ports.checkpoints import WorkspaceCheckpointError
from neuro_code.application.ports.git_inspection import (
    GitDiffProjection,
    GitInspectionError,
    GitInspectionView,
)
from neuro_code.application.ports.worktree import WorktreeError
from neuro_code.application.trace.collector import TraceCollector
from neuro_code.domain.workspace_undo import WorkspaceUndoState
from neuro_code.interfaces.server.auth import (
    json_error_response,
    sanitize_error_message,
    sanitize_text,
)
from neuro_code.interfaces.server.routes.common import (
    API_PREFIX,
    get_runtime,
    json_model_response,
    parse_json_body,
)
from neuro_code.interfaces.server.schemas import (
    CheckpointListResponse,
    CheckpointSchema,
    GitBranchSummary,
    GitDiffSectionSchema,
    GitInspectionResponse,
    GitStatusEntrySchema,
    GitStatusSchema,
    RestoreCheckpointRequest,
    RestoreCheckpointResponse,
    ServerEventType,
    UndoExecuteResponse,
    WorkspaceUndoStatePayload,
)
from neuro_code.shared.errors import ConfigurationError


def _diff_section(section: GitDiffProjection | None) -> GitDiffSectionSchema | None:
    if section is None:
        return None
    return GitDiffSectionSchema(
        text=section.text,
        byte_count=section.byte_count,
        completeness=section.completeness.value,
        binary_paths=list(section.binary_paths),
        redacted=section.redacted,
    )


async def workspace_git_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    backend = runtime.backend
    raw_view = request.query.get("view", GitInspectionView.ALL.value)
    try:
        view = GitInspectionView(raw_view)
    except ValueError as error:
        raise ConfigurationError(f"unsupported git inspection view: {raw_view}") from error

    try:
        result = await backend.git_inspection.inspect(backend.workspace_root, view)
    except GitInspectionError as error:
        return json_model_response(
            GitInspectionResponse(
                available=False,
                error=sanitize_error_message(
                    str(error),
                    redaction_values=runtime.redaction_values(),
                ),
            )
        )

    dirty = bool(
        result.status.staged_count
        or result.status.unstaged_count
        or result.status.untracked_count
        or result.status.unmerged_count
    )
    payload = GitInspectionResponse(
        available=True,
        repository=GitBranchSummary(
            root=str(result.repository.root),
            repository_id=result.repository.repository_id,
            head_sha=result.repository.head_sha,
            branch=result.repository.branch,
            detached=result.repository.detached,
            upstream=result.repository.upstream,
            ahead=result.repository.ahead,
            behind=result.repository.behind,
            dirty=dirty,
        ),
        status=GitStatusSchema(
            entries=[
                GitStatusEntrySchema(
                    path=entry.path,
                    kind=entry.kind.value,
                    xy=entry.xy,
                    submodule=entry.submodule,
                    original_path=entry.original_path,
                )
                for entry in result.status.entries
            ],
            staged_count=result.status.staged_count,
            unstaged_count=result.status.unstaged_count,
            untracked_count=result.status.untracked_count,
            unmerged_count=result.status.unmerged_count,
            completeness=result.status.completeness.value,
        ),
        staged_diff=_diff_section(result.staged_diff),
        unstaged_diff=_diff_section(result.unstaged_diff),
        completeness=result.completeness.value,
        redacted=result.redacted,
    )
    return json_model_response(payload)


async def session_diff_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    session_id = request.match_info["session_id"]
    await runtime.backend.session_store.get_session(session_id)
    controller = runtime.peek_session_controller(session_id)
    scope = request.query.get("scope", "working")
    if scope not in {"baseline", "working"}:
        raise ConfigurationError("Unknown diff scope")
    diff = await runtime.backend.session_workspace_diff(
        session_id,
        controller.binding if controller is not None else None,
        baseline=scope == "baseline",
    )
    return json_model_response(diff)


async def session_undo_status_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    session_id = request.match_info["session_id"]
    await runtime.backend.session_store.get_session(session_id)
    state = await runtime.undo_state_for_session(session_id)
    return json_model_response(state)


async def session_undo_execute_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    session_id = request.match_info["session_id"]
    controller = await runtime.get_session_controller(session_id)
    async with controller.maintenance:
        if controller.has_active_turn:
            return json_error_response(
                status=409,
                code="turn_in_progress",
                message="cannot undo workspace changes while a turn is running",
                redaction_values=runtime.redaction_values(),
            )
        binding = await controller.ensure_binding()
        result = await binding.runner.undo_workspace()
    latest = await runtime.backend.latest_undo_state(session_id)
    checkpoint_id = (
        str(latest.checkpoint_id)
        if latest is not None and latest.checkpoint_id is not None
        else None
    )
    await controller.broadcast(
        ServerEventType.WORKSPACE_UNDO_STATE,
        WorkspaceUndoStatePayload(
            state=result.state.value,
            available=result.state is WorkspaceUndoState.AVAILABLE,
            turn_id=latest.turn_id if latest is not None else None,
            checkpoint_id=checkpoint_id,
            reason=result.reason.value if result.reason is not None else None,
        ).model_dump(mode="json"),
    )
    return json_model_response(
        UndoExecuteResponse(
            session_id=session_id,
            state=result.state.value,
            rolled_back=result.restored,
            reason=result.reason.value if result.reason is not None else None,
            checkpoint_id=checkpoint_id,
        )
    )


async def list_checkpoints(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    sid = request.match_info["session_id"]
    coordinator = await runtime.backend.checkpoints(sid)
    timeline = await coordinator.timeline(sid)
    redactions = runtime.redaction_values()
    return json_model_response(
        CheckpointListResponse(
            session_id=sid,
            checkpoints=[
                CheckpointSchema(
                    checkpoint_id=str(n.association.checkpoint_id),
                    turn_id=n.association.turn_id,
                    created_at=n.created_at.isoformat(),
                    user_ordinal=n.user_ordinal,
                    prompt_preview=sanitize_text(
                        n.prompt, redaction_values=redactions, max_chars=160
                    ),
                    changed_files=list(n.association.changed_files),
                    available=n.reason is None,
                    unavailable_reason=n.reason,
                    is_latest=i == 0,
                    affected_turns=n.turns,
                )
                for i, n in enumerate(timeline.entries)
            ],
        )
    )


async def restore_checkpoint(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    sid = request.match_info["session_id"]
    cid = request.match_info["checkpoint_id"]
    body = await parse_json_body(request, RestoreCheckpointRequest)
    controller = await runtime.get_session_controller(sid)
    async with controller.maintenance:
        try:
            if controller.has_active_turn:
                raise RestoreConflict("turn_in_progress")
            binding = controller.binding
            if binding and any(
                await binding_has_live_mutators(
                    binding.background_tasks, binding.interactive_terminals
                )
            ):
                raise RestoreConflict("live_mutator")
            coordinator = await runtime.backend.checkpoints(sid)
            truncate = body.mode == "code_and_conversation"
            paths, count, prompt = await coordinator.restore_checkpoint(sid, cid, truncate=truncate)
        except LookupError as error:
            raise web.HTTPNotFound from error
        except (RestoreConflict, WorktreeError, WorkspaceCheckpointError) as error:
            return json_error_response(
                status=409,
                code="checkpoint_unavailable",
                message=str(error)
                if isinstance(error, RestoreConflict)
                else "Workspace restore failed",
                redaction_values=runtime.redaction_values(),
            )
        if truncate:
            await controller.reset_binding()
            controller.last_estimated_tokens = None
            controller.trace = TraceCollector()
        state = await runtime.undo_state_for_session(sid)
        await controller.broadcast(
            ServerEventType.WORKSPACE_UNDO_STATE,
            WorkspaceUndoStatePayload(
                state=state.state,
                available=state.available,
                turn_id=state.turn_id,
                checkpoint_id=state.checkpoint_id,
                reason=state.reason,
            ).model_dump(mode="json"),
        )
        return json_model_response(
            RestoreCheckpointResponse(
                session_id=sid,
                checkpoint_id=cid,
                mode=body.mode,
                restored_files=list(paths),
                rolled_back_turns=count,
                restored_prompt=sanitize_text(prompt, redaction_values=runtime.redaction_values())
                if prompt is not None
                else None,
                undo_state=state,
            )
        )


def register_workspace_routes(app: web.Application) -> None:
    checkpoints = f"{API_PREFIX}/sessions/{{session_id}}/checkpoints"
    app.router.add_get(checkpoints, list_checkpoints)
    app.router.add_post(checkpoints + "/{checkpoint_id}/restore", restore_checkpoint)
    app.router.add_get(f"{API_PREFIX}/workspace/git", workspace_git_handler)
    app.router.add_get(f"{API_PREFIX}/sessions/{{session_id}}/diff", session_diff_handler)
    app.router.add_get(f"{API_PREFIX}/sessions/{{session_id}}/undo", session_undo_status_handler)
    app.router.add_post(f"{API_PREFIX}/sessions/{{session_id}}/undo", session_undo_execute_handler)


__all__ = ["register_workspace_routes"]
