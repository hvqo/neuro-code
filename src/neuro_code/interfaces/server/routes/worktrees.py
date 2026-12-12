"""Authenticated management of linked checkouts in the current repository."""

from __future__ import annotations

from contextlib import nullcontext

from aiohttp import web

from neuro_code.application.ports.worktree import WorktreeError, WorktreeFailureKind
from neuro_code.domain.worktree import WorktreeRemoveRequest
from neuro_code.interfaces.server.auth import json_error_response
from neuro_code.interfaces.server.routes.common import (
    API_PREFIX,
    get_runtime,
    json_model_response,
    parse_json_body,
)
from neuro_code.interfaces.server.schemas import CreateWorktreeRequest, WorktreeApplyResponse
from neuro_code.shared.errors import ConfigurationError


async def list_worktrees(request: web.Request) -> web.Response:
    return json_model_response(await get_runtime(request).backend.worktrees.list_current())


async def create_worktree(request: web.Request) -> web.Response:
    trees = get_runtime(request).backend.worktrees
    body = await parse_json_body(request, CreateWorktreeRequest, allow_empty=True)
    return json_model_response(trees.project(await trees.create(body), {}), status=201)


async def inspect_worktree(request: web.Request) -> web.Response:
    trees = get_runtime(request).backend.worktrees
    snapshot = await trees.inspect(request.match_info["worktree_id"])
    return json_model_response(trees.project(snapshot, await trees.aliases()))


async def apply_worktree(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    trees = runtime.backend.worktrees
    identifier = request.match_info["worktree_id"]
    snapshot = await trees.record(identifier)
    async with trees.lock(identifier):
        owner = trees.project(snapshot, await trees.aliases()).session_id
        controller = await runtime.get_session_controller(owner) if owner else None
        async with controller.maintenance if controller else nullcontext():
            if controller and controller.has_active_turn:
                return json_error_response(
                    status=409,
                    code="turn_in_progress",
                    message="Cannot apply a worktree during an active turn",
                )
            patch = await trees.service.baseline_patch(identifier, apply=True)
    return json_model_response(
        WorktreeApplyResponse(
            worktree_id=identifier,
            applied=bool(patch.files),
            files=[item.path for item in patch.files],
        )
    )


async def delete_worktree(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    trees = runtime.backend.worktrees
    identifier = request.match_info["worktree_id"]
    force = request.query.getall("force", ["false"])
    if force not in (["true"], ["false"]):
        raise ConfigurationError("force must be true or false")
    snapshot = await trees.record(identifier)
    async with trees.lock(identifier):
        owner = trees.project(snapshot, await trees.aliases()).session_id
        controller = await runtime.get_session_controller(owner) if owner else None
        async with controller.maintenance if controller else nullcontext():
            if controller and controller.has_active_turn:
                return json_error_response(
                    status=409,
                    code="turn_in_progress",
                    message="Cannot remove a worktree during an active turn",
                )
            current = await trees.inspect(identifier)
            if current.status and current.status.dirty and force != ["true"]:
                raise WorktreeError(
                    "Worktree contains uncommitted changes", kind=WorktreeFailureKind.DIRTY
                )
            if controller:
                await controller.reset_binding()
            await runtime.terminals.shutdown(current.canonical_path)
            await runtime.backend.close_terminals(current.canonical_path)
            await trees.service.remove(
                WorktreeRemoveRequest(snapshot.worktree_id, force=force == ["true"])
            )
    return web.Response(status=204)


def register_worktree_routes(app: web.Application) -> None:
    app.router.add_get(f"{API_PREFIX}/worktrees", list_worktrees)
    app.router.add_post(f"{API_PREFIX}/worktrees", create_worktree)
    app.router.add_get(f"{API_PREFIX}/worktrees/{{worktree_id}}", inspect_worktree)
    app.router.add_post(f"{API_PREFIX}/worktrees/{{worktree_id}}/apply", apply_worktree)
    app.router.add_delete(f"{API_PREFIX}/worktrees/{{worktree_id}}", delete_worktree)
