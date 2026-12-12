"""Interactive terminal REST creation and bidirectional WebSocket streaming."""

from __future__ import annotations

import asyncio
import contextlib
import json
from contextlib import nullcontext

from aiohttp import WSMsgType, web
from pydantic import ValidationError

from neuro_code.application.ports.terminal import InteractiveTerminalSession
from neuro_code.domain.terminal.models import TerminalSignal, TerminalSize
from neuro_code.interfaces.server.auth import json_error_response, sanitize_error_message
from neuro_code.interfaces.server.routes.common import (
    API_PREFIX,
    get_runtime,
    json_model_response,
    parse_json_body,
)
from neuro_code.interfaces.server.schemas import (
    TERMINAL_CLIENT_COMMAND_ADAPTER,
    CreateTerminalRequest,
    TerminalErrorEvent,
    TerminalExitEvent,
    TerminalInputCommand,
    TerminalOutputEvent,
    TerminalPingCommand,
    TerminalPongEvent,
    TerminalResizeCommand,
    TerminalSessionResponse,
    TerminalSignalCommand,
)
from neuro_code.shared.errors import ConfigurationError, TerminalError, ToolError
from neuro_code.shared.redaction import redact_sensitive_text


def _accepted_ws_protocols(request: web.Request) -> tuple[str, ...]:
    header = request.headers.get("Sec-WebSocket-Protocol")
    if not header:
        return ()
    return tuple(entry.strip() for entry in header.split(",") if entry.strip())


async def create_terminal_handler(request: web.Request) -> web.Response:
    """Create a workspace-scoped, sandboxed interactive terminal session."""

    runtime = get_runtime(request)
    body = await parse_json_body(request, CreateTerminalRequest, allow_empty=True)
    if body.session_id and body.worktree_id:
        raise ConfigurationError("Specify session_id or worktree_id, not both")
    trees = runtime.backend.worktrees
    identifier = (
        (await trees.aliases()).get(body.session_id) if body.session_id else body.worktree_id
    )
    async with trees.lock(identifier) if identifier else nullcontext():
        if body.session_id:
            root = await trees.session_root(body.session_id)
        elif identifier:
            root = await trees.root(identifier)
        else:
            root = runtime.backend.workspace_root
        try:
            session = await runtime.backend.create_terminal_session(
                root=root,
                command=body.command,
                args=body.args,
                cwd=body.cwd,
                columns=body.columns,
                rows=body.rows,
            )
        except ToolError as error:
            raise TerminalError("Invalid terminal workspace path") from error
    return json_model_response(
        TerminalSessionResponse(
            terminal_id=session.session_id,
            process_id=session.process_id,
            columns=session.size.columns,
            rows=session.size.rows,
        ),
        status=201,
    )


async def _pump_terminal_output(
    *,
    terminal_id: str,
    session: InteractiveTerminalSession,
    ws: web.WebSocketResponse,
    redaction_values: tuple[str, ...],
) -> None:
    offset = 0
    try:
        while not ws.closed:
            chunk = await session.read(
                after_offset=offset,
                max_bytes=16_384,
                wait_seconds=0.25,
            )
            offset = chunk.next_offset
            if chunk.data or chunk.dropped_bytes > 0:
                decoded = chunk.data.decode("utf-8", errors="replace")
                if redaction_values:
                    decoded = redact_sensitive_text(decoded, explicit_values=redaction_values)
                event = TerminalOutputEvent(
                    terminal_id=terminal_id,
                    data=decoded,
                    offset=offset,
                    dropped_bytes=chunk.dropped_bytes,
                )
                await ws.send_json(event.model_dump(mode="json"))
            if chunk.eof:
                exit_code = await session.wait(timeout_seconds=0.5)
                exit_event = TerminalExitEvent(
                    terminal_id=terminal_id,
                    exit_code=exit_code,
                )
                await ws.send_json(exit_event.model_dump(mode="json"))
                return
    except asyncio.CancelledError:
        raise
    except TerminalError as error:
        if not ws.closed:
            err_event = TerminalErrorEvent(
                terminal_id=terminal_id,
                code="terminal_error",
                message=sanitize_error_message(str(error), redaction_values=redaction_values),
            )
            with contextlib.suppress(ConnectionResetError, RuntimeError):
                await ws.send_json(err_event.model_dump(mode="json"))
    except (ConnectionResetError, RuntimeError):
        return


async def terminal_ws_handler(request: web.Request) -> web.StreamResponse:
    """Stream terminal I/O and resize/signal commands over WebSocket.

    Ensures the child PTY session is always closed when the WebSocket closes.
    """

    runtime = get_runtime(request)
    terminal_id = request.match_info["terminal_id"]
    session = await runtime.backend.get_terminal_session(terminal_id)
    if session is None:
        return json_error_response(
            status=404,
            code="terminal_not_found",
            message=f"terminal session not found: {terminal_id}",
            redaction_values=runtime.redaction_values(),
        )

    ws = web.WebSocketResponse(
        heartbeat=30.0,
        protocols=_accepted_ws_protocols(request),
    )
    await ws.prepare(request)
    redactions = runtime.redaction_values()
    pump_task = asyncio.create_task(
        _pump_terminal_output(
            terminal_id=terminal_id,
            session=session,
            ws=ws,
            redaction_values=redactions,
        ),
        name=f"desktop-terminal-pump-{terminal_id}",
    )

    try:
        async for message in ws:
            if message.type == WSMsgType.TEXT:
                try:
                    raw = json.loads(message.data)
                    command = TERMINAL_CLIENT_COMMAND_ADAPTER.validate_python(raw)
                except (json.JSONDecodeError, ValidationError):
                    err = TerminalErrorEvent(
                        terminal_id=terminal_id,
                        code="invalid_command",
                        message="invalid terminal WebSocket command payload",
                    )
                    await ws.send_json(err.model_dump(mode="json"))
                    continue

                try:
                    if isinstance(command, TerminalPingCommand):
                        await ws.send_json(
                            TerminalPongEvent(terminal_id=terminal_id).model_dump(mode="json")
                        )
                    elif isinstance(command, TerminalInputCommand):
                        await session.write(command.data.encode("utf-8"))
                    elif isinstance(command, TerminalResizeCommand):
                        await session.resize(TerminalSize(command.cols, command.rows))
                    elif isinstance(command, TerminalSignalCommand):
                        await session.send_signal(TerminalSignal(command.signal))
                except TerminalError as error:
                    err = TerminalErrorEvent(
                        terminal_id=terminal_id,
                        code="terminal_error",
                        message=sanitize_error_message(str(error), redaction_values=redactions),
                    )
                    await ws.send_json(err.model_dump(mode="json"))
            elif message.type in {WSMsgType.ERROR, WSMsgType.CLOSE, WSMsgType.CLOSED}:
                break
    finally:
        pump_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, BaseException):
            await pump_task
        with contextlib.suppress(BaseException):
            await session.close()
    return ws


def register_terminal_ws_routes(app: web.Application) -> None:
    app.router.add_post(f"{API_PREFIX}/terminals", create_terminal_handler)
    app.router.add_get(f"{API_PREFIX}/ws/terminals/{{terminal_id}}", terminal_ws_handler)


__all__ = ["create_terminal_handler", "register_terminal_ws_routes", "terminal_ws_handler"]
