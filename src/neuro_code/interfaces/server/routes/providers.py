"""Provider catalog, redacted profile CRUD, active switching, and connectivity tests."""

from __future__ import annotations

from aiohttp import web

from neuro_code.interfaces.server.routes.common import (
    API_PREFIX,
    get_runtime,
    json_model_response,
    parse_json_body,
)
from neuro_code.interfaces.server.schemas import (
    CreateProviderRequest,
    SwitchProviderRequest,
    UpdateProviderRequest,
)


async def provider_catalog_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    return json_model_response(runtime.provider_catalog())


async def list_providers_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    return json_model_response(runtime.backend.list_provider_profiles())


async def create_provider_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    body = await parse_json_body(request, CreateProviderRequest)
    created = await runtime.create_provider(body)
    return json_model_response(created, status=201)


async def update_provider_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    name = request.match_info["name"]
    body = await parse_json_body(request, UpdateProviderRequest)
    updated = await runtime.update_provider(name, body)
    return json_model_response(updated)


async def delete_provider_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    name = request.match_info["name"]
    await runtime.delete_provider(name)
    return web.Response(status=204)


async def test_provider_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    name = request.match_info["name"]
    result = await runtime.test_provider(name)
    return json_model_response(result)


async def switch_active_provider_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    body = await parse_json_body(request, SwitchProviderRequest)
    result = await runtime.switch_active_provider(body.profile, model=body.model)
    return json_model_response(result)


def register_provider_routes(app: web.Application) -> None:
    app.router.add_get(f"{API_PREFIX}/providers/catalog", provider_catalog_handler)
    app.router.add_get(f"{API_PREFIX}/providers", list_providers_handler)
    app.router.add_post(f"{API_PREFIX}/providers", create_provider_handler)
    app.router.add_put(f"{API_PREFIX}/providers/active", switch_active_provider_handler)
    app.router.add_patch(f"{API_PREFIX}/providers/{{name}}", update_provider_handler)
    app.router.add_delete(f"{API_PREFIX}/providers/{{name}}", delete_provider_handler)
    app.router.add_post(f"{API_PREFIX}/providers/{{name}}/test", test_provider_handler)


__all__ = ["register_provider_routes"]
