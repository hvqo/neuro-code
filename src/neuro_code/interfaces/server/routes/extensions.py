"""Authenticated extension and project memory management."""

from __future__ import annotations

import re

from aiohttp import web

from neuro_code.interfaces.server.routes.common import (
    API_PREFIX,
    get_runtime,
    json_model_response,
    parse_json_body,
)
from neuro_code.interfaces.server.schemas import (
    CreateMcpRequest,
    CreateMemoryRequest,
    CreateSkillRequest,
    UpdateMcpRequest,
    UpdateMemoryRequest,
    UpdateSkillRequest,
)
from neuro_code.shared.errors import ConfigurationError


async def mcp(request: web.Request) -> web.Response:
    backend = get_runtime(request).backend
    body: UpdateMcpRequest | None
    try:
        if request.method == "POST":
            body = await parse_json_body(request, CreateMcpRequest)
            name = body.name
        else:
            name = request.match_info["name"]
            body = (
                await parse_json_body(request, UpdateMcpRequest)
                if request.method == "PATCH"
                else None
            )
    except ConfigurationError as error:
        raise ValueError("Invalid MCP request") from error
    try:
        result = await backend.edit_mcp(name, body, create=request.method == "POST")
    except FileExistsError as error:
        raise web.HTTPConflict(
            reason="MCP name exists or belongs to an external profile"
        ) from error
    except FileNotFoundError as error:
        raise web.HTTPNotFound from error
    if result is None:
        return web.Response(status=204)
    return json_model_response(result, status=201 if request.method == "POST" else 200)


async def skills(request: web.Request) -> web.Response:
    backend = get_runtime(request).backend
    scope: str
    body: UpdateSkillRequest | None = None
    if request.method == "POST":
        body = await parse_json_body(request, CreateSkillRequest)
        scope, name = body.scope, body.name
    else:
        scope, name = request.match_info["scope"], request.match_info["name"]
        if request.method == "PUT":
            body = await parse_json_body(request, UpdateSkillRequest)
    try:
        result = await backend.skill(
            scope, name, body, create=request.method == "POST", delete=request.method == "DELETE"
        )
    except FileExistsError as error:
        raise web.HTTPConflict(reason="Skill already exists") from error
    except FileNotFoundError as error:
        raise web.HTTPNotFound from error
    if result is None:
        return web.Response(status=204)
    return json_model_response(result, status=201 if request.method == "POST" else 200)


async def reload_extensions(request: web.Request) -> web.Response:
    return json_model_response(await get_runtime(request).backend.reload_extensions())


async def memory(request: web.Request) -> web.Response:
    service = get_runtime(request).backend.memory
    selected = request.query.get("project_id")
    mid = request.match_info.get("memory_id")
    if mid is not None and not re.fullmatch("mem-[0-9a-f]{32}", mid):
        raise ValueError("Invalid memory id")
    if request.method == "GET" and mid is None:
        return json_model_response(await service.list(selected))
    if request.method == "DELETE":
        await service.delete(selected, mid)
        return web.Response(status=204)
    body: CreateMemoryRequest | UpdateMemoryRequest | None = None
    if request.method == "POST":
        body = await parse_json_body(request, CreateMemoryRequest)
    elif request.method == "PATCH":
        body = await parse_json_body(request, UpdateMemoryRequest)
    return json_model_response(
        await service.entry(selected, mid, body), status=201 if request.method == "POST" else 200
    )


def register_extension_routes(app: web.Application) -> None:
    ext = f"{API_PREFIX}/extensions"
    app.router.add_post(ext + "/mcp", mcp)
    app.router.add_patch(ext + "/mcp/{name}", mcp)
    app.router.add_delete(ext + "/mcp/{name}", mcp)
    app.router.add_post(ext + "/skills", skills)
    detail = ext + "/skills/{scope}/{name}"
    app.router.add_get(detail, skills)
    app.router.add_put(detail, skills)
    app.router.add_delete(detail, skills)
    app.router.add_post(ext + "/reload", reload_extensions)
    root = f"{API_PREFIX}/memory"
    app.router.add_get(root, memory)
    app.router.add_post(root, memory)
    app.router.add_delete(root, memory)
    app.router.add_get(root + "/{memory_id}", memory)
    app.router.add_patch(root + "/{memory_id}", memory)
    app.router.add_delete(root + "/{memory_id}", memory)
