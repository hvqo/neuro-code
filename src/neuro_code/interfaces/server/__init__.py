"""Local HTTP + WebSocket daemon interface for the Neuro Code desktop client.

This package belongs to the ``interfaces`` layer: it exposes bounded HTTP/WS
endpoints backed by ``application`` ports and services, and never imports
``infrastructure`` or ``bootstrap`` directly.
"""

from __future__ import annotations

from neuro_code.interfaces.server.app import (
    API_PREFIX,
    APP_REDACTION_KEY,
    APP_RUNTIME_KEY,
    APP_TOKEN_KEY,
    create_server_app,
    serve_desktop_server,
)
from neuro_code.interfaces.server.auth import (
    SERVER_TOKEN_ENV_VAR,
    ResolvedServerToken,
    create_auth_middleware,
    is_allowed_origin,
    is_loopback_host,
    resolve_server_token,
    validate_loopback_host,
    verify_bearer_token,
    verify_websocket_auth,
)
from neuro_code.interfaces.server.runtime import (
    DesktopServerRuntime,
    ServerBackend,
)
from neuro_code.interfaces.server.schemas import (
    API_VERSION,
    export_contract_models,
)

__all__ = [
    "API_PREFIX",
    "API_VERSION",
    "APP_REDACTION_KEY",
    "APP_RUNTIME_KEY",
    "APP_TOKEN_KEY",
    "SERVER_TOKEN_ENV_VAR",
    "DesktopServerRuntime",
    "ResolvedServerToken",
    "ServerBackend",
    "create_auth_middleware",
    "create_server_app",
    "export_contract_models",
    "is_allowed_origin",
    "is_loopback_host",
    "resolve_server_token",
    "serve_desktop_server",
    "validate_loopback_host",
    "verify_bearer_token",
    "verify_websocket_auth",
]
