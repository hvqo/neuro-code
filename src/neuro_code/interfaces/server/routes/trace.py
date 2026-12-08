"""Metadata-only runtime trace waterfall and efficiency summary REST routes."""

from __future__ import annotations

from aiohttp import web

from neuro_code.interfaces.server.routes.common import (
    API_PREFIX,
    get_runtime,
    json_model_response,
)


async def session_trace_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    session_id = request.match_info["session_id"]
    await runtime.backend.session_store.get_session(session_id)
    return json_model_response(runtime.trace_for_session(session_id))


def register_trace_routes(app: web.Application) -> None:
    app.router.add_get(f"{API_PREFIX}/sessions/{{session_id}}/trace", session_trace_handler)


__all__ = ["register_trace_routes"]
