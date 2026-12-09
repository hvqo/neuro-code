"""WebSocket route registration for the Neuro Code desktop server."""

from __future__ import annotations

from aiohttp import web

from neuro_code.interfaces.server.ws.sessions import register_session_ws_routes
from neuro_code.interfaces.server.ws.terminals import register_terminal_ws_routes


def register_ws_routes(app: web.Application) -> None:
    """Mount session and interactive-terminal WebSocket endpoints."""

    register_session_ws_routes(app)
    register_terminal_ws_routes(app)


__all__ = ["register_ws_routes"]
