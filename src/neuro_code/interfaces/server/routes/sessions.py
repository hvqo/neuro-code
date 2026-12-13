"""Projects and sessions CRUD, FTS5 search, fork, and compaction REST routes."""

from __future__ import annotations

import asyncio

from aiohttp import web

from neuro_code.application.ports.worktree import WorktreeError, WorktreeFailureKind
from neuro_code.application.sessions.item_queries import LoadSessionItemsRequest
from neuro_code.application.sessions.lifecycle import ForkSessionRequest
from neuro_code.application.sessions.summary import GetSessionSummaryRequest
from neuro_code.domain.sessions import SessionProject, SessionSummary
from neuro_code.interfaces.server.auth import json_error_response
from neuro_code.interfaces.server.routes.common import (
    API_PREFIX,
    get_runtime,
    json_model_response,
    parse_json_body,
)
from neuro_code.interfaces.server.runtime import project_visible_messages
from neuro_code.interfaces.server.schemas import (
    CompactSessionResponse,
    ContextUsageSchema,
    CreateProjectRequest,
    CreateSessionRequest,
    CreateSessionResponse,
    CreateWorktreeRequest,
    ForkSessionResponse,
    PlanStepSchema,
    ProjectListResponse,
    ProjectSummarySchema,
    SessionDetailResponse,
    SessionListResponse,
    SessionMessageSchema,
    SessionPlanSchema,
    SessionSummarySchema,
    UpdateProjectRequest,
    UpdateSessionRequest,
)
from neuro_code.interfaces.server.worktrees import SESSION_NAMESPACE
from neuro_code.shared.errors import ConfigurationError


def _project_schema(project: SessionProject) -> ProjectSummarySchema:
    return ProjectSummarySchema(
        id=project.id,
        name=project.name,
        cwd=project.cwd,
        created_at=project.created_at.isoformat(),
        updated_at=project.updated_at.isoformat(),
    )


def _session_schema(
    summary: SessionSummary,
    *,
    snippet: str | None = None,
) -> SessionSummarySchema:
    return SessionSummarySchema(
        id=summary.id,
        cwd=summary.cwd,
        provider=summary.provider,
        model=summary.model,
        created_at=summary.created_at.isoformat(),
        updated_at=summary.updated_at.isoformat(),
        context_affinity=summary.context_affinity,
        sandbox_profile=(
            summary.sandbox_profile.value if summary.sandbox_profile is not None else None
        ),
        title=summary.title,
        project_id=summary.project_id,
        snippet=snippet,
    )


def _parse_limit(request: web.Request, *, default: int = 50, maximum: int = 200) -> int:
    raw = request.query.get("limit")
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise ConfigurationError("limit must be an integer") from error
    if not 1 <= value <= maximum:
        raise ConfigurationError(f"limit must be between 1 and {maximum}")
    return value


async def list_projects_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    projects = await runtime.backend.library_store.list_projects()
    return json_model_response(
        ProjectListResponse(projects=[_project_schema(project) for project in projects])
    )


async def create_project_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    body = await parse_json_body(request, CreateProjectRequest)
    cwd = (
        body.cwd
        if body.cwd is not None and body.cwd.strip()
        else str(runtime.backend.workspace_root)
    )
    project = await runtime.backend.library_store.create_project(body.name, cwd)
    return json_model_response(_project_schema(project), status=201)


async def update_project_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    project_id = request.match_info["project_id"]
    body = await parse_json_body(request, UpdateProjectRequest)
    project = await runtime.backend.library_store.rename_project(project_id, body.name)
    return json_model_response(_project_schema(project))


async def delete_project_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    project_id = request.match_info["project_id"]
    await runtime.backend.library_store.delete_project(project_id)
    return web.Response(status=204)


async def list_sessions_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    backend = runtime.backend
    limit = _parse_limit(request)
    project_id = request.query.get("project_id")
    query = request.query.get("q")

    if query is not None and query.strip():
        page = await backend.session_store.search_sessions(
            query.strip(),
            limit=limit,
            include_content=True,
        )
        items = [
            _session_schema(hit.summary, snippet=hit.snippet)
            for hit in page.results
            if project_id is None or hit.summary.project_id == project_id
        ]
        await backend.worktrees.annotate(items)
        return json_model_response(SessionListResponse(sessions=items, total=len(items)))

    summaries = await backend.session_store.list_sessions(limit=limit)
    items = [
        _session_schema(summary)
        for summary in summaries
        if project_id is None or summary.project_id == project_id
    ]
    await backend.worktrees.annotate(items)
    return json_model_response(SessionListResponse(sessions=items, total=len(items)))


async def create_session_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    backend = runtime.backend
    body = await parse_json_body(request, CreateSessionRequest, allow_empty=True)
    provider_list = backend.list_provider_profiles()
    selected = next((p for p in provider_list.profiles if p.selected), None)
    provider_name = (
        selected.name if selected is not None else (provider_list.selected_profile or "default")
    )
    model_name = selected.model if selected is not None else "unknown"

    trees = backend.worktrees
    if body.execution_mode == "local":
        if body.worktree_id or body.branch_name or body.base_revision:
            raise ConfigurationError("Worktree options require worktree mode")
        session_id = await backend.session_store.create_session(
            str(backend.workspace_root),
            provider_name,
            model_name,
            sandbox_profile=backend.sandbox_profile,
            project_id=body.project_id,
        )
    else:
        if body.worktree_id and (body.branch_name or body.base_revision):
            raise ConfigurationError("An existing worktree cannot specify a branch or base")
        if body.project_id and not any(
            project.id == body.project_id for project in await backend.library_store.list_projects()
        ):
            raise ConfigurationError("Unknown project")
        identifier = body.worktree_id
        if not identifier:
            created = await trees.create(
                CreateWorktreeRequest(
                    branch=body.branch_name, base_revision=body.base_revision, label=body.title
                )
            )
            identifier = created.worktree_id.value
        async with trees.lock(identifier):
            if identifier in (await trees.aliases()).values():
                raise WorktreeError(
                    "Worktree already has a session", kind=WorktreeFailureKind.PATH_CONFLICT
                )
            root = await trees.root(identifier)
            session_id = await backend.session_store.create_session(
                str(root),
                provider_name,
                model_name,
                sandbox_profile=backend.sandbox_profile,
                project_id=body.project_id,
                alias=(SESSION_NAMESPACE, identifier),
            )
    if body.title is not None and body.title.strip():
        summary = await backend.library_store.update_session_title(session_id, body.title)
    else:
        summary = await backend.session_summary_queries.get_session_summary(
            GetSessionSummaryRequest(session_id)
        )
    session = _session_schema(summary)
    await trees.annotate([session])
    return json_model_response(
        CreateSessionResponse(session=session),
        status=201,
    )


async def get_session_detail_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    backend = runtime.backend
    session_id = request.match_info["session_id"]
    summary = await backend.session_summary_queries.get_session_summary(
        GetSessionSummaryRequest(session_id)
    )
    items = await backend.session_service.load_session_items(LoadSessionItemsRequest(session_id))
    messages = [
        SessionMessageSchema.model_validate(entry)
        for entry in await asyncio.to_thread(
            project_visible_messages,
            items,
            redaction_values=runtime.redaction_values(),
            session_id=session_id,
            upload_exists=backend.upload_exists,
        )
    ]

    raw_plan = await backend.session_store.load_session_plan(session_id)
    plan_schema: SessionPlanSchema | None = None
    if raw_plan is not None:
        plan_schema = SessionPlanSchema(
            explanation=raw_plan.explanation,
            steps=[
                PlanStepSchema(step=step.step, status=step.status.value) for step in raw_plan.steps
            ],
        )

    session = _session_schema(summary)
    await backend.worktrees.annotate([session], live=True)
    undo = await runtime.undo_state_for_session(session_id, worktree_state=session.worktree_state)

    controller = runtime.peek_session_controller(session_id)
    raw_estimate = (
        getattr(controller.binding.runner, "active_context_tokens_estimate", None)
        if controller is not None and controller.binding is not None
        else None
    )
    estimated_tokens: int | None
    if isinstance(raw_estimate, int) and not isinstance(raw_estimate, bool):
        estimated_tokens = raw_estimate
    elif controller is not None and controller.last_estimated_tokens is not None:
        estimated_tokens = controller.last_estimated_tokens
    elif messages:
        estimated_tokens = sum(max(1, len(msg.content) // 4) for msg in messages)
    else:
        estimated_tokens = 0
    provider_list = backend.list_provider_profiles()
    matching_profile = next(
        (profile for profile in provider_list.profiles if profile.name == summary.provider),
        None,
    )
    selected_profile = next(
        (profile for profile in provider_list.profiles if profile.selected),
        None,
    )
    window_tokens = (
        matching_profile.context_window_tokens
        if matching_profile is not None and matching_profile.context_window_tokens is not None
        else (selected_profile.context_window_tokens if selected_profile is not None else None)
    )
    ratio = (
        round(estimated_tokens / window_tokens, 4)
        if estimated_tokens is not None and window_tokens is not None and window_tokens > 0
        else None
    )
    usage = ContextUsageSchema(
        estimated_tokens=estimated_tokens,
        context_window_tokens=window_tokens,
        utilization_ratio=ratio,
    )
    return json_model_response(
        SessionDetailResponse(
            session=session,
            messages=messages,
            plan=plan_schema,
            undo=undo,
            context_usage=usage,
        )
    )


async def update_session_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    backend = runtime.backend
    session_id = request.match_info["session_id"]
    body = await parse_json_body(request, UpdateSessionRequest)
    if body.title is None and body.project_id is None and not body.clear_project:
        raise ConfigurationError("update session requires title, project_id, or clear_project")

    summary = await backend.session_summary_queries.get_session_summary(
        GetSessionSummaryRequest(session_id)
    )
    if body.title is not None:
        summary = await backend.library_store.update_session_title(session_id, body.title)
    if body.clear_project:
        summary = await backend.library_store.assign_session_project(session_id, None)
    elif body.project_id is not None:
        summary = await backend.library_store.assign_session_project(session_id, body.project_id)
    session = _session_schema(summary)
    await backend.worktrees.annotate([session])
    return json_model_response(session)


async def delete_session_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    session_id = request.match_info["session_id"]
    controller = await runtime.get_session_controller(session_id)
    async with controller.maintenance:
        if controller.has_active_turn:
            return json_error_response(
                status=409,
                code="turn_in_progress",
                message="cannot delete a session while a turn is running",
                redaction_values=runtime.redaction_values(),
            )
        await runtime.backend.library_store.delete_session(session_id)
        await runtime.close_session_controller(session_id)
    return web.Response(status=204)


async def fork_session_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    backend = runtime.backend
    session_id = request.match_info["session_id"]
    if session_id in await backend.worktrees.aliases():
        raise WorktreeError(
            "Create a separate worktree from this branch instead",
            kind=WorktreeFailureKind.PATH_CONFLICT,
        )
    forked_id = await backend.session_service.fork_session(ForkSessionRequest(session_id))
    forked_summary = await backend.session_summary_queries.get_session_summary(
        GetSessionSummaryRequest(forked_id)
    )
    return json_model_response(
        ForkSessionResponse(
            session=_session_schema(forked_summary),
            parent_session_id=session_id,
        ),
        status=201,
    )


async def compact_session_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    session_id = request.match_info["session_id"]
    controller = await runtime.get_session_controller(session_id)
    async with controller.maintenance:
        if controller.has_active_turn:
            return json_error_response(
                status=409,
                code="turn_in_progress",
                message="cannot compact a session while a turn is running",
                redaction_values=runtime.redaction_values(),
            )
        binding = await controller.ensure_binding()
        result = await binding.runner.compact_now()
    compacted = bool(result.triggered and result.compaction_id is not None)
    return json_model_response(
        CompactSessionResponse(
            session_id=session_id,
            compacted=compacted,
            summary=result.compaction_id,
            reason=result.status.value,
        )
    )


def register_session_routes(app: web.Application) -> None:
    app.router.add_get(f"{API_PREFIX}/projects", list_projects_handler)
    app.router.add_post(f"{API_PREFIX}/projects", create_project_handler)
    app.router.add_patch(f"{API_PREFIX}/projects/{{project_id}}", update_project_handler)
    app.router.add_delete(f"{API_PREFIX}/projects/{{project_id}}", delete_project_handler)

    app.router.add_get(f"{API_PREFIX}/sessions", list_sessions_handler)
    app.router.add_post(f"{API_PREFIX}/sessions", create_session_handler)
    app.router.add_get(f"{API_PREFIX}/sessions/{{session_id}}", get_session_detail_handler)
    app.router.add_patch(f"{API_PREFIX}/sessions/{{session_id}}", update_session_handler)
    app.router.add_delete(f"{API_PREFIX}/sessions/{{session_id}}", delete_session_handler)
    app.router.add_post(f"{API_PREFIX}/sessions/{{session_id}}/fork", fork_session_handler)
    app.router.add_post(f"{API_PREFIX}/sessions/{{session_id}}/compact", compact_session_handler)


__all__ = ["register_session_routes"]
