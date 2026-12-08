"""Interactive settings and read-only extensions projection REST routes."""

from __future__ import annotations

from aiohttp import web

from neuro_code.interfaces.server.routes.common import (
    API_PREFIX,
    get_runtime,
    json_model_response,
    parse_json_body,
)
from neuro_code.interfaces.server.schemas import UpdateSettingsRequest


async def get_settings_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    return json_model_response(await runtime.get_settings())


async def patch_settings_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    body = await parse_json_body(request, UpdateSettingsRequest)
    return json_model_response(await runtime.update_settings(body))


async def get_extensions_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    return json_model_response(runtime.backend.discover_extensions())


def register_settings_routes(app: web.Application) -> None:
    app.router.add_get(f"{API_PREFIX}/settings", get_settings_handler)
    app.router.add_patch(f"{API_PREFIX}/settings", patch_settings_handler)
    app.router.add_get(f"{API_PREFIX}/extensions", get_extensions_handler)


__all__ = ["register_settings_routes"]
