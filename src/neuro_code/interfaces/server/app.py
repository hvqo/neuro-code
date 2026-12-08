"""aiohttp web application assembly and loopback serving lifecycle."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import sys
from collections.abc import Callable
from typing import TextIO

from aiohttp import web

from neuro_code import __version__
from neuro_code.interfaces.server.auth import (
    create_auth_middleware,
    validate_loopback_host,
)
from neuro_code.interfaces.server.runtime import DesktopServerRuntime
from neuro_code.interfaces.server.schemas import (
    API_VERSION,
    HealthResponse,
    ServerReadyEvent,
)

API_PREFIX = f"/api/{API_VERSION}"

APP_RUNTIME_KEY: web.AppKey[DesktopServerRuntime] = web.AppKey(
    "desktop_server_runtime",
    DesktopServerRuntime,
)
APP_TOKEN_KEY: web.AppKey[str] = web.AppKey("desktop_server_token", str)
APP_REDACTION_KEY: web.AppKey[Callable[[], tuple[str, ...]]] = web.AppKey(
    "desktop_server_redactions",
    Callable,  # type: ignore[arg-type]
)


async def _health_handler(request: web.Request) -> web.Response:
    del request
    payload = HealthResponse(version=__version__)
    return web.json_response(payload.model_dump(mode="json"))


def create_server_app(
    runtime: DesktopServerRuntime,
    *,
    token: str,
) -> web.Application:
    """Assemble the desktop server ``aiohttp.web.Application``."""

    middleware = create_auth_middleware(
        token,
        redaction_values_provider=runtime.redaction_values,
    )
    app = web.Application(middlewares=[middleware], client_max_size=16 * 1024 * 1024)
    app[APP_RUNTIME_KEY] = runtime
    app[APP_TOKEN_KEY] = token
    app[APP_REDACTION_KEY] = runtime.redaction_values

    app.router.add_get(f"{API_PREFIX}/health", _health_handler)

    async def _on_shutdown(application: web.Application) -> None:
        await application[APP_RUNTIME_KEY].shutdown()

    app.on_shutdown.append(_on_shutdown)
    return app


def _bound_endpoint(site: web.TCPSite, fallback_host: str, fallback_port: int) -> tuple[str, int]:
    server = getattr(site, "_server", None)
    sockets = getattr(server, "sockets", None)
    if sockets:
        sockname = sockets[0].getsockname()
        if isinstance(sockname, tuple) and len(sockname) >= 2:
            return str(sockname[0]), int(sockname[1])
    return fallback_host, fallback_port


def build_ready_handshake(
    *,
    host: str,
    port: int,
    pid: int | None = None,
    include_token: str | None = None,
) -> ServerReadyEvent:
    """Build the stdout handshake payload emitted once the TCP socket is bound."""

    return ServerReadyEvent(
        host=host,
        port=port,
        pid=os.getpid() if pid is None else pid,
        token=include_token,
    )


async def serve_desktop_server(
    runtime: DesktopServerRuntime,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    token: str,
    dev_include_token_in_handshake: bool = False,
    handshake_stream: TextIO | None = None,
    stop_event: asyncio.Event | None = None,
    install_signal_handlers: bool = True,
) -> int:
    """Bind the desktop server on loopback, emit ready JSON, and wait until shutdown."""

    bound_host = validate_loopback_host(host)
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65_535:
        raise ValueError("port must be an integer between 0 and 65535")

    app = create_server_app(runtime, token=token)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()

    shutdown_event = stop_event if stop_event is not None else asyncio.Event()
    loop = asyncio.get_running_loop()
    installed_signals: list[signal.Signals] = []

    if install_signal_handlers:
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, shutdown_event.set)
                installed_signals.append(sig)
            except (NotImplementedError, RuntimeError, ValueError):
                # Windows event loops do not support add_signal_handler; fall back cleanly.
                pass

    try:
        site = web.TCPSite(runner, host=bound_host, port=port)
        await site.start()
        actual_host, actual_port = _bound_endpoint(site, bound_host, port)
        handshake = build_ready_handshake(
            host=actual_host,
            port=actual_port,
            include_token=token if dev_include_token_in_handshake else None,
        )
        stream = sys.stdout if handshake_stream is None else handshake_stream
        line = json.dumps(
            handshake.model_dump(mode="json", exclude_none=True),
            separators=(",", ":"),
        )
        stream.write(f"{line}\n")
        stream.flush()
        await shutdown_event.wait()
        return 0
    finally:
        for sig in installed_signals:
            with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
                loop.remove_signal_handler(sig)
        with contextlib.suppress(BaseException):
            await asyncio.shield(runner.cleanup())
        with contextlib.suppress(BaseException):
            await asyncio.shield(runtime.shutdown())


__all__ = [
    "API_PREFIX",
    "APP_REDACTION_KEY",
    "APP_RUNTIME_KEY",
    "APP_TOKEN_KEY",
    "build_ready_handshake",
    "create_server_app",
    "serve_desktop_server",
]
