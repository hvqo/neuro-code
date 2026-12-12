"""Session-scoped child relationships and owned shell tasks."""

from __future__ import annotations

from typing import Literal

from aiohttp import web

from neuro_code.application.sessions.subagent_lifecycle import (
    SubagentRelationshipActionRequest,
    SubagentRelationshipLifecycleService,
)
from neuro_code.application.sessions.subagent_queries import (
    GetSubagentRelationshipRequest,
    ListSubagentRelationshipsRequest,
    SubagentRelationshipAction,
    SubagentRelationshipProjection,
    SubagentRelationshipQueryService,
)
from neuro_code.domain.background_tasks.models import (
    BackgroundTaskKillOutcome,
    BackgroundTaskSnapshot,
    BackgroundTaskStatus,
)
from neuro_code.domain.session_tasks import SubagentLink
from neuro_code.interfaces.server.auth import sanitize_text
from neuro_code.interfaces.server.routes.common import (
    API_PREFIX,
    get_runtime,
    json_model_response,
    parse_json_body,
)
from neuro_code.interfaces.server.runtime import DesktopServerRuntime
from neuro_code.interfaces.server.schemas import (
    BackgroundTaskListResponse,
    BackgroundTaskSummary,
    SubagentActionRequest,
    SubagentActionResponse,
    SubagentListResponse,
    SubagentSummary,
)
from neuro_code.shared.errors import ConfigurationError
from neuro_code.shared.redaction import redact_sensitive_text

TAIL_LIMIT = 4096


def _project(
    runtime: DesktopServerRuntime, row: SubagentRelationshipProjection, worktrees: dict[str, str]
) -> SubagentSummary:
    link = SubagentLink(
        row.parent_session_id, row.parent_task_id, row.child_session_id, row.created_at
    )
    runs = runtime.backend.subagent_runs
    prompt, result = runs.preview(link)
    actions: list[Literal["resume", "fork", "cancel"]] = []
    if row.task_status.active and runs.can_cancel(link):
        actions.append("cancel")
    if SubagentRelationshipAction.RESUME in row.available_actions:
        actions.append("resume")
    if (
        SubagentRelationshipAction.FORK in row.available_actions
        and row.child_session_id not in worktrees
        and row.parent_session_id not in worktrees
    ):
        actions.append("fork")
    secrets = runtime.redaction_values()
    return SubagentSummary(
        subagent_id=row.parent_task_id,
        alias=sanitize_text(row.child_model, redaction_values=secrets, max_chars=96),
        child_session_id=row.child_session_id,
        status=row.task_status.value,
        role="read_only",
        task_summary=sanitize_text(prompt, redaction_values=secrets, max_chars=240),
        result_preview=sanitize_text(result, redaction_values=secrets, max_chars=2048),
        created_at=row.created_at.isoformat(),
        updated_at=row.child_updated_at.isoformat(),
        available_actions=actions,
    )


async def subagents(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    sid = request.match_info["session_id"]
    backend = runtime.backend
    await backend.session_store.get_session(sid)
    rows = await SubagentRelationshipQueryService(
        backend.session_store
    ).list_subagent_relationships(ListSubagentRelationshipsRequest(sid, limit=100))
    aliases = await backend.worktrees.aliases()
    return json_model_response(
        SubagentListResponse(subagents=[_project(runtime, row, aliases) for row in rows])
    )


async def action(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    backend = runtime.backend
    body = await parse_json_body(request, SubagentActionRequest)
    sid = request.match_info["session_id"]
    key = GetSubagentRelationshipRequest(sid, request.match_info["subagent_id"])
    row = await SubagentRelationshipQueryService(backend.session_store).get_subagent_relationship(
        key
    )
    if not row:
        raise web.HTTPNotFound
    if (
        body.action
        not in _project(runtime, row, await backend.worktrees.aliases()).available_actions
    ):
        raise web.HTTPConflict
    lifecycle = SubagentRelationshipLifecycleService(backend.session_store, backend.session_service)
    forked = None
    if body.action == "cancel":
        if not await lifecycle.cancel(key, backend.subagent_runs):
            raise web.HTTPConflict
    else:
        try:
            result = await lifecycle.execute(
                SubagentRelationshipActionRequest(
                    sid, key.parent_task_id, SubagentRelationshipAction(body.action)
                )
            )
        except ConfigurationError as error:
            raise web.HTTPConflict from error
        forked = result.forked_session_id
    return json_model_response(
        SubagentActionResponse(child_session_id=row.child_session_id, forked_session_id=forked)
    )


def _summary(runtime: DesktopServerRuntime, task: BackgroundTaskSnapshot) -> BackgroundTaskSummary:
    secrets = runtime.redaction_values()
    # Redact before taking the tail so a cut cannot reveal half a credential.
    output = redact_sensitive_text(task.output.replace("\x00", ""), explicit_values=secrets)
    return BackgroundTaskSummary(
        task_id=task.task_id,
        command=sanitize_text(task.command, redaction_values=secrets, max_chars=1024),
        status="running"
        if task.status is BackgroundTaskStatus.RUNNING
        else "completed"
        if task.status is BackgroundTaskStatus.COMPLETED
        else "cancelled"
        if task.status is BackgroundTaskStatus.CANCELLED
        else "failed",
        exit_code=task.exit_code,
        started_at=task.started_at.isoformat(),
        finished_at=task.finished_at.isoformat() if task.finished_at else None,
        output_tail=output[-TAIL_LIMIT:],
        truncated=task.truncated or len(output) > TAIL_LIMIT,
    )


async def background(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    sid = request.match_info["session_id"]
    await runtime.backend.session_store.get_session(sid)
    controller = runtime.peek_session_controller(sid)
    binding = controller.binding if controller else None
    scope = binding.background_tasks if binding else None
    if request.method == "GET":
        snapshots = await scope.list() if scope else ()
        return json_model_response(
            BackgroundTaskListResponse(tasks=[_summary(runtime, t) for t in snapshots])
        )
    if not scope or not controller:
        raise web.HTTPNotFound
    async with controller.task_cancellation:
        result = await scope.kill(request.match_info["task_id"])
        if result is None:
            raise web.HTTPNotFound
        if result.outcome is BackgroundTaskKillOutcome.ALREADY_EXITED:
            raise web.HTTPConflict
        return json_model_response(_summary(runtime, result.snapshot))


def register_run_routes(app: web.Application) -> None:
    base = f"{API_PREFIX}/sessions/{{session_id}}"
    app.router.add_get(base + "/subagents", subagents)
    app.router.add_post(base + "/subagents/{subagent_id}/actions", action)
    app.router.add_get(base + "/background-tasks", background)
    app.router.add_post(base + "/background-tasks/{task_id}/cancel", background)
