"""Provider profile listing (redacted) and active selection REST routes."""

from __future__ import annotations

from aiohttp import web

from neuro_code.interfaces.server.routes.common import (
    API_PREFIX,
    get_runtime,
    json_model_response,
    parse_json_body,
)
from neuro_code.interfaces.server.schemas import SwitchProviderRequest


async def list_providers_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    return json_model_response(runtime.backend.list_provider_profiles())


async def switch_active_provider_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    body = await parse_json_body(request, SwitchProviderRequest)
    result = await runtime.switch_active_provider(body.profile, model=body.model)
    return json_model_response(result)


def register_provider_routes(app: web.Application) -> None:
    app.router.add_get(f"{API_PREFIX}/providers", list_providers_handler)
    app.router.add_put(f"{API_PREFIX}/providers/active", switch_active_provider_handler)


__all__ = ["register_provider_routes"]
