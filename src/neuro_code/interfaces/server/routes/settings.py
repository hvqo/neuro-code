"""Interactive settings, permission rules, and extensions REST routes."""

from __future__ import annotations

from aiohttp import web

from neuro_code.interfaces.server.routes.common import (
    API_PREFIX,
    get_runtime,
    json_model_response,
    parse_json_body,
)
from neuro_code.interfaces.server.schemas import (
    CreatePermissionRuleRequest,
    UpdateSettingsRequest,
)
from neuro_code.shared.errors import ConfigurationError


async def get_settings_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    return json_model_response(await runtime.get_settings())


async def patch_settings_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    body = await parse_json_body(request, UpdateSettingsRequest)
    return json_model_response(await runtime.update_settings(body))


async def add_permission_rule_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    body = await parse_json_body(request, CreatePermissionRuleRequest)
    return json_model_response(await runtime.add_permission_rule(body), status=201)


async def delete_permission_rule_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    raw_index = request.match_info["index"]
    try:
        index = int(raw_index)
    except ValueError as error:
        raise ConfigurationError("permission rule index must be a non-negative integer") from error
    if index < 0:
        raise ConfigurationError("permission rule index must be a non-negative integer")
    return json_model_response(await runtime.delete_permission_rule(index))


async def get_extensions_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    return json_model_response(await runtime.backend.discover_extensions())


def register_settings_routes(app: web.Application) -> None:
    app.router.add_get(f"{API_PREFIX}/settings", get_settings_handler)
    app.router.add_patch(f"{API_PREFIX}/settings", patch_settings_handler)
    app.router.add_post(f"{API_PREFIX}/settings/permission-rules", add_permission_rule_handler)
    app.router.add_delete(
        f"{API_PREFIX}/settings/permission-rules/{{index}}",
        delete_permission_rule_handler,
    )
    app.router.add_get(f"{API_PREFIX}/extensions", get_extensions_handler)


__all__ = ["register_settings_routes"]
