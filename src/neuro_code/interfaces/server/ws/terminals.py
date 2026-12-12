"""Interactive terminal REST creation and bidirectional WebSocket streaming."""

from __future__ import annotations

import asyncio
import contextlib
import json
from contextlib import nullcontext
from datetime import UTC, datetime

from aiohttp import WSMsgType, web
from pydantic import ValidationError

from neuro_code.domain.terminal.models import TerminalSignal, TerminalSize
from neuro_code.interfaces.server.auth import (
    json_error_response,
    sanitize_error_message,
    sanitize_text,
)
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
    TerminalListResponse,
    TerminalOutputEvent,
    TerminalPingCommand,
    TerminalPongEvent,
    TerminalResizeCommand,
    TerminalSessionResponse,
    TerminalSignalCommand,
    TerminalSummary,
)
from neuro_code.interfaces.server.terminals import ManagedTerminal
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
        branch = (await trees.record(identifier)).branch if identifier else None
        registry = runtime.terminals
        async with registry.lock:
            if not await registry.admit():
                return json_error_response(
                    status=409,
                    code="terminal_limit",
                    message="At most 8 terminals can run at once",
                    redaction_values=runtime.redaction_values(),
                )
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
            summary = TerminalSummary(
                terminal_id=session.session_id,
                title=sanitize_text(
                    (body.title or "").strip() or body.command or "Shell",
                    redaction_values=runtime.redaction_values(),
                    max_chars=80,
                ),
                cwd=str((root / body.cwd).resolve()),
                session_id=body.session_id,
                worktree_id=identifier,
                worktree_branch=branch,
                status="running",
                exit_code=None,
                created_at=datetime.now(UTC).isoformat(),
            )
            registry.add(ManagedTerminal(session, root, summary))
    return json_model_response(
        TerminalSessionResponse(
            terminal_id=session.session_id,
            process_id=session.process_id,
            columns=session.size.columns,
            rows=session.size.rows,
        ),
        status=201,
    )


async def list_terminals(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    entries = tuple(runtime.terminals.entries.values())
    branches: dict[str, str | None] = {}
    for entry in entries:
        identifier = entry.summary.worktree_id
        if identifier and identifier not in branches:
            branches[identifier] = (await runtime.backend.worktrees.inspect(identifier)).branch
    return json_model_response(
        TerminalListResponse(
            terminals=[
                item.summary.model_copy(
                    update={"worktree_branch": branches[item.summary.worktree_id]}
                )
                if item.summary.worktree_id
                else item.summary
                for item in entries
            ]
        )
    )


async def delete_terminal(request: web.Request) -> web.Response:
    registry = get_runtime(request).terminals
    async with registry.lock:
        key = request.match_info["terminal_id"]
        item = registry.entries.get(key)
        if not item:
            raise web.HTTPNotFound
        await item.close()
        del registry.entries[key]
    return web.Response(status=204)


async def _pump_terminal_output(
    *,
    terminal_id: str,
    item: ManagedTerminal,
    ws: web.WebSocketResponse,
    redaction_values: tuple[str, ...],
) -> None:
    session = item.session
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
            # ConPTY can keep its output pipe open after the shell has exited.
            if (
                not chunk.data
                and not chunk.eof
                and await session.wait(timeout_seconds=0) is not None
            ):
                await session.close()
                continue
            if chunk.eof:
                exit_code = await session.wait(timeout_seconds=0.5)
                if exit_code is not None:
                    item.exited(exit_code)
                    await session.close()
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

    Detach without terminating a still-running shell.
    """

    runtime = get_runtime(request)
    terminal_id = request.match_info["terminal_id"]
    item = runtime.terminals.entries.get(terminal_id)
    if item is None:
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
    session = item.session
    async with runtime.terminals.lock:
        if runtime.terminals.entries.get(terminal_id) is not item:
            raise web.HTTPNotFound
        await ws.prepare(request)
        item.sockets.add(ws)
    redactions = runtime.redaction_values()
    pump_task = asyncio.create_task(
        _pump_terminal_output(
            terminal_id=terminal_id,
            item=item,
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
        item.sockets.discard(ws)
        if not item.sockets and item.summary.status == "exited":
            with contextlib.suppress(TerminalError):
                await session.close()
    return ws


def register_terminal_ws_routes(app: web.Application) -> None:
    app.router.add_get(f"{API_PREFIX}/terminals", list_terminals)
    app.router.add_delete(f"{API_PREFIX}/terminals/{{terminal_id}}", delete_terminal)
    app.router.add_post(f"{API_PREFIX}/terminals", create_terminal_handler)
    app.router.add_get(f"{API_PREFIX}/ws/terminals/{{terminal_id}}", terminal_ws_handler)


__all__ = ["create_terminal_handler", "register_terminal_ws_routes", "terminal_ws_handler"]
