"""Health liveness and workspace metadata REST routes."""

from __future__ import annotations

from aiohttp import web

from neuro_code import __version__
from neuro_code.application.ports.git_inspection import GitInspectionError, GitInspectionView
from neuro_code.interfaces.server.routes.common import (
    API_PREFIX,
    get_runtime,
    json_model_response,
)
from neuro_code.interfaces.server.routes.diagnostics import diagnostics_handler
from neuro_code.interfaces.server.schemas import (
    GitBranchSummary,
    HealthResponse,
    WorkspaceMetadataResponse,
)


async def health_handler(request: web.Request) -> web.Response:
    """Minimal unauthenticated liveness endpoint."""

    del request
    return json_model_response(HealthResponse(version=__version__))


async def workspace_metadata_handler(request: web.Request) -> web.Response:
    """Return effective workspace, Git branch, sandbox, mode, and active provider."""

    runtime = get_runtime(request)
    backend = runtime.backend
    mode, effort = await runtime.effective_modes()
    provider_list = backend.list_provider_profiles()
    selected_profile = next(
        (profile for profile in provider_list.profiles if profile.selected),
        None,
    )

    git_summary: GitBranchSummary | None = None
    try:
        inspection = await backend.git_inspection.inspect(
            backend.workspace_root,
            GitInspectionView.STATUS,
        )
        dirty = bool(
            inspection.status.staged_count
            or inspection.status.unstaged_count
            or inspection.status.untracked_count
            or inspection.status.unmerged_count
        )
        git_summary = GitBranchSummary(
            root=str(inspection.repository.root),
            repository_id=inspection.repository.repository_id,
            head_sha=inspection.repository.head_sha,
            branch=inspection.repository.branch,
            detached=inspection.repository.detached,
            upstream=inspection.repository.upstream,
            ahead=inspection.repository.ahead,
            behind=inspection.repository.behind,
            dirty=dirty,
        )
    except GitInspectionError:
        git_summary = None

    payload = WorkspaceMetadataResponse(
        workspace=str(backend.workspace_root),
        sandbox_profile=backend.sandbox_profile.value,
        interaction_mode=mode.value,
        reasoning_effort=effort.value,
        selected_provider=provider_list.selected_profile,
        selected_model=selected_profile.model if selected_profile is not None else None,
        git=git_summary,
    )
    return json_model_response(payload)


def register_health_routes(app: web.Application) -> None:
    app.router.add_get(f"{API_PREFIX}/health", health_handler)
    app.router.add_get(f"{API_PREFIX}/diagnostics", diagnostics_handler)
    app.router.add_get(f"{API_PREFIX}/workspace", workspace_metadata_handler)


__all__ = ["health_handler", "register_health_routes", "workspace_metadata_handler"]
