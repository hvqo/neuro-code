"""REST route registration for the Neuro Code desktop server."""

from __future__ import annotations

from aiohttp import web

from neuro_code.interfaces.server.routes.composer import register_composer_routes
from neuro_code.interfaces.server.routes.extensions import register_extension_routes
from neuro_code.interfaces.server.routes.health import register_health_routes
from neuro_code.interfaces.server.routes.providers import register_provider_routes
from neuro_code.interfaces.server.routes.runs import register_run_routes
from neuro_code.interfaces.server.routes.sessions import register_session_routes
from neuro_code.interfaces.server.routes.settings import register_settings_routes
from neuro_code.interfaces.server.routes.trace import register_trace_routes
from neuro_code.interfaces.server.routes.workspace import register_workspace_routes
from neuro_code.interfaces.server.routes.worktrees import register_worktree_routes


def register_rest_routes(app: web.Application) -> None:
    """Mount all ``/api/v1`` REST endpoints onto the aiohttp application."""

    register_composer_routes(app)
    register_extension_routes(app)
    register_health_routes(app)
    register_session_routes(app)
    register_run_routes(app)
    register_workspace_routes(app)
    register_worktree_routes(app)
    register_provider_routes(app)
    register_settings_routes(app)
    register_trace_routes(app)


__all__ = ["register_rest_routes"]
