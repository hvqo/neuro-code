"""Canonical ACP transport and framing boundary.

ACP 传输和帧处理的规范边界.

This module owns only the ACP SDK connection, stdio framing, and WebSocket
framing/lifecycle adapters.  The injected agent facade and its focused
controllers own ACP protocol semantics, capabilities, session state, and
application orchestration.
本模块只负责 ACP SDK connection、stdio framing 以及 WebSocket framing/lifecycle
适配. 注入的 Agent facade 及其专用控制器负责 ACP 协议语义、能力、会话状态和
application 编排.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Protocol, cast

from acp.agent.connection import _CREATE_ELICITATION_RESPONSE_ADAPTER, _create_elicitation_request
from acp.agent.router import build_agent_router
from acp.core import Connection
from acp.interfaces import Agent, Client
from acp.meta import AGENT_METHODS, CLIENT_METHODS
from acp.router import MessageRouter
from acp.schema import (
    CompleteElicitationNotification,
    CreateElicitationResponse,
    CreateTerminalRequest,
    CreateTerminalResponse,
    DeleteSessionRequest,
    ElicitationMode,
    EnvVariable,
    KillTerminalRequest,
    KillTerminalResponse,
    PermissionOption,
    ReadTextFileRequest,
    ReadTextFileResponse,
    ReleaseTerminalRequest,
    ReleaseTerminalResponse,
    RequestPermissionRequest,
    RequestPermissionResponse,
    SessionNotification,
    TerminalOutputRequest,
    TerminalOutputResponse,
    ToolCallUpdate,
    WaitForTerminalExitRequest,
    WaitForTerminalExitResponse,
    WriteTextFileRequest,
    WriteTextFileResponse,
)
from acp.stdio import stdio_streams
from acp.utils import (
    normalize_result,
    notify_model,
    request_model,
    request_optional_model,
    serialize_params,
)

from neuro_code.shared.errors import ConfigurationError

ACP_STDIO_BUFFER_LIMIT_BYTES = 1024 * 1024
_LOOPBACK_ORIGIN_PATTERN = re.compile(
    r"^https?://(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?$",
    re.IGNORECASE,
)
ALLOWED_WEBSOCKET_ORIGINS: tuple[str | re.Pattern[str] | None, ...] = (
    None,
    _LOOPBACK_ORIGIN_PATTERN,
)


class _TransportAgent(Protocol):
    def on_connect(self, conn: Client) -> None: ...

    async def shutdown(self) -> None: ...


_ConnectionFactory = Callable[
    [_TransportAgent, asyncio.StreamWriter, asyncio.StreamReader], "_AcpSdkConnection"
]
_StdioStreamsFactory = Callable[
    ...,
    Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]],
]
_WebSocketWriterFactory = Callable[[Any], Any]


def _build_acp_router(agent: Agent) -> MessageRouter:
    """Extend the SDK 0.11 router with its generated stable delete route.

    使用生成的稳定删除路由扩展 SDK 0.11 路由器.
    """

    router = build_agent_router(agent, use_unstable_protocol=True)
    router.route_request(
        AGENT_METHODS["session_delete"],
        DeleteSessionRequest,
        agent,
        "delete_session",
        adapt_result=normalize_result,
    )
    return router


class _AcpSdkConnection:
    """Full ACP SDK connection adapter extending the agent router with session/delete.

    实现完整 ACP Client 协议并注册 session/delete 路由的 SDK 连接适配器.
    """

    def __init__(
        self,
        agent: _TransportAgent,
        writer: asyncio.StreamWriter,
        reader: asyncio.StreamReader,
    ) -> None:
        self._connection = Connection(
            _build_acp_router(cast(Agent, agent)),
            writer,
            reader,
            listening=False,
        )
        agent.on_connect(self)

    async def listen(self) -> None:
        await self._connection.main_loop()

    async def close(self) -> None:
        await self._connection.close()

    async def session_update(
        self,
        session_id: str,
        update: Any,
        **kwargs: Any,
    ) -> None:
        await notify_model(
            self._connection,
            CLIENT_METHODS["session_update"],
            SessionNotification(
                session_id=session_id,
                update=update,
                field_meta=kwargs or None,
            ),
        )

    async def request_permission(
        self,
        session_id: str,
        tool_call: ToolCallUpdate,
        options: list[PermissionOption],
        **kwargs: Any,
    ) -> RequestPermissionResponse:
        return await request_model(
            self._connection,
            CLIENT_METHODS["session_request_permission"],
            RequestPermissionRequest(
                session_id=session_id,
                tool_call=tool_call,
                options=options,
                field_meta=kwargs or None,
            ),
            RequestPermissionResponse,
        )

    async def read_text_file(
        self,
        session_id: str,
        path: str,
        line: int | None = None,
        limit: int | None = None,
        **kwargs: Any,
    ) -> ReadTextFileResponse:
        return await request_model(
            self._connection,
            CLIENT_METHODS["fs_read_text_file"],
            ReadTextFileRequest(
                path=path,
                session_id=session_id,
                limit=limit,
                line=line,
                field_meta=kwargs or None,
            ),
            ReadTextFileResponse,
        )

    async def write_text_file(
        self,
        session_id: str,
        path: str,
        content: str,
        **kwargs: Any,
    ) -> WriteTextFileResponse | None:
        return await request_optional_model(
            self._connection,
            CLIENT_METHODS["fs_write_text_file"],
            WriteTextFileRequest(
                content=content,
                path=path,
                session_id=session_id,
                field_meta=kwargs or None,
            ),
            WriteTextFileResponse,
        )

    async def create_terminal(
        self,
        session_id: str,
        command: str,
        args: list[str] | None = None,
        env: list[EnvVariable] | None = None,
        cwd: str | None = None,
        output_byte_limit: int | None = None,
        **kwargs: Any,
    ) -> CreateTerminalResponse:
        return await request_model(
            self._connection,
            CLIENT_METHODS["terminal_create"],
            CreateTerminalRequest(
                command=command,
                session_id=session_id,
                args=args,
                cwd=cwd,
                env=env,
                output_byte_limit=output_byte_limit,
                field_meta=kwargs or None,
            ),
            CreateTerminalResponse,
        )

    async def terminal_output(
        self,
        session_id: str,
        terminal_id: str,
        **kwargs: Any,
    ) -> TerminalOutputResponse:
        return await request_model(
            self._connection,
            CLIENT_METHODS["terminal_output"],
            TerminalOutputRequest(
                session_id=session_id,
                terminal_id=terminal_id,
                field_meta=kwargs or None,
            ),
            TerminalOutputResponse,
        )

    async def release_terminal(
        self,
        session_id: str,
        terminal_id: str,
        **kwargs: Any,
    ) -> ReleaseTerminalResponse | None:
        return await request_optional_model(
            self._connection,
            CLIENT_METHODS["terminal_release"],
            ReleaseTerminalRequest(
                session_id=session_id,
                terminal_id=terminal_id,
                field_meta=kwargs or None,
            ),
            ReleaseTerminalResponse,
        )

    async def wait_for_terminal_exit(
        self,
        session_id: str,
        terminal_id: str,
        **kwargs: Any,
    ) -> WaitForTerminalExitResponse:
        return await request_model(
            self._connection,
            CLIENT_METHODS["terminal_wait_for_exit"],
            WaitForTerminalExitRequest(
                session_id=session_id,
                terminal_id=terminal_id,
                field_meta=kwargs or None,
            ),
            WaitForTerminalExitResponse,
        )

    async def kill_terminal(
        self,
        session_id: str,
        terminal_id: str,
        **kwargs: Any,
    ) -> KillTerminalResponse | None:
        return await request_optional_model(
            self._connection,
            CLIENT_METHODS["terminal_kill"],
            KillTerminalRequest(
                session_id=session_id,
                terminal_id=terminal_id,
                field_meta=kwargs or None,
            ),
            KillTerminalResponse,
        )

    async def create_elicitation(
        self,
        message: str,
        mode: ElicitationMode,
        **kwargs: Any,
    ) -> CreateElicitationResponse:
        request = _create_elicitation_request(message, mode, kwargs or None)
        response = await self._connection.send_request(
            CLIENT_METHODS["elicitation_create"],
            serialize_params(request),
        )
        return cast(
            CreateElicitationResponse,
            _CREATE_ELICITATION_RESPONSE_ADAPTER.validate_python(response),
        )

    async def complete_elicitation(
        self,
        elicitation_id: str,
        **kwargs: Any,
    ) -> None:
        await notify_model(
            self._connection,
            CLIENT_METHODS["elicitation_complete"],
            CompleteElicitationNotification(
                elicitation_id=elicitation_id,
                field_meta=kwargs or None,
            ),
        )

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        result = await self._connection.send_request(f"_{method}", params)
        return cast(dict[str, Any], result)

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        await self._connection.send_notification(f"_{method}", params)

    def on_connect(self, conn: Agent) -> None:
        del conn


class _WebSocketWriter:
    """Minimal asyncio writer bridge sending one UTF-8 text frame per JSON-RPC message."""

    def __init__(self, websocket: Any) -> None:
        self._websocket = websocket
        self._pending = bytearray()
        self._closed = False

    def write(self, data: bytes) -> None:
        if self._closed:
            raise ConnectionError("WebSocket ACP writer is closed")
        self._pending.extend(data)

    async def drain(self) -> None:
        if self._closed or not self._pending:
            return
        if b"\n" in self._pending:
            frames: list[str] = []
            while True:
                newline = self._pending.find(b"\n")
                if newline < 0:
                    break
                raw_line = bytes(self._pending[:newline])
                del self._pending[: newline + 1]
                if raw_line.endswith(b"\r"):
                    raw_line = raw_line[:-1]
                if raw_line:
                    frames.append(raw_line.decode("utf-8"))
            for frame in frames:
                await self._websocket.send(frame)
            return
        payload = bytes(self._pending)
        self._pending.clear()
        await self._websocket.send(payload.decode("utf-8"))

    def close(self) -> None:
        self._closed = True

    async def wait_closed(self) -> None:
        return

    def is_closing(self) -> bool:
        return self._closed

    def get_extra_info(self, name: str, default: object = None) -> object:
        return default


def _bound_websocket_address(
    server: Any,
    *,
    fallback_host: str,
    fallback_port: int,
) -> tuple[str, int]:
    sockets = getattr(server, "sockets", None)
    if sockets:
        for sock in sockets:
            try:
                sockname = sock.getsockname()
            except OSError:
                continue
            if isinstance(sockname, tuple) and len(sockname) >= 2:
                return str(sockname[0]), int(sockname[1])
    return fallback_host, fallback_port


async def serve_websocket(
    agent_factory: Callable[[], _TransportAgent],
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    origins: Sequence[str | re.Pattern[str] | None] | None = ALLOWED_WEBSOCKET_ORIGINS,
    on_listening: Callable[[str, int], None] | None = None,
    connection_factory: _ConnectionFactory = _AcpSdkConnection,
    writer_factory: _WebSocketWriterFactory = _WebSocketWriter,
) -> None:
    """Serve one injected ACP Agent per WebSocket connection.

    每个 WebSocket connection 使用一个由调用方注入的 ACP Agent.

    The optional factories are narrow compatibility seams for the historical
    private ACP tests.  They do not change ownership or provide a second
    transport implementation.
    """

    if not isinstance(host, str) or not host or "\x00" in host or len(host.encode("utf-8")) > 256:
        raise ConfigurationError("WebSocket ACP host is invalid")
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise ConfigurationError("WebSocket ACP port is invalid")
    try:
        from websockets.asyncio.server import serve
    except ImportError:
        raise ConfigurationError(
            "WebSocket ACP support requires the websockets dependency"
        ) from None

    async def handle(websocket: Any) -> None:
        agent = agent_factory()
        reader = asyncio.StreamReader(limit=ACP_STDIO_BUFFER_LIMIT_BYTES)
        writer = writer_factory(websocket)
        connection = connection_factory(agent, cast(asyncio.StreamWriter, writer), reader)
        feeder: asyncio.Task[None] | None = None

        async def feed_messages() -> None:
            try:
                async for message in websocket:
                    if isinstance(message, str):
                        data = message.encode("utf-8")
                    elif isinstance(message, bytes):
                        data = message
                    else:
                        raise ConnectionError("WebSocket ACP message type is unsupported")
                    if not data or len(data) > ACP_STDIO_BUFFER_LIMIT_BYTES:
                        raise ConnectionError("WebSocket ACP message exceeds the size limit")
                    if not data.endswith(b"\n"):
                        data += b"\n"
                    reader.feed_data(data)
            finally:
                reader.feed_eof()

        try:
            feeder = asyncio.create_task(feed_messages(), name="neuro-code-acp-websocket-reader")
            await connection.listen()
        finally:
            if feeder is not None and not feeder.done():
                feeder.cancel()
            if feeder is not None:
                await asyncio.gather(feeder, return_exceptions=True)
            await asyncio.shield(connection.close())
            await asyncio.shield(agent.shutdown())

    async with serve(
        handle,
        host,
        port,
        origins=origins,  # type: ignore[arg-type]
        max_size=ACP_STDIO_BUFFER_LIMIT_BYTES,
        max_queue=16,
    ) as server:
        if on_listening is not None:
            bound_host, bound_port = _bound_websocket_address(
                server,
                fallback_host=host,
                fallback_port=port,
            )
            on_listening(bound_host, bound_port)
        await asyncio.Future()


async def serve_stdio(
    agent: _TransportAgent,
    *,
    streams_factory: _StdioStreamsFactory = stdio_streams,
    connection_factory: _ConnectionFactory = _AcpSdkConnection,
) -> None:
    """Serve an injected ACP Agent on stdio through the official SDK framing."""

    connection: _AcpSdkConnection | None = None
    try:
        reader, writer = await streams_factory(limit=ACP_STDIO_BUFFER_LIMIT_BYTES)
        connection = connection_factory(agent, writer, reader)
        await connection.listen()
    finally:
        if connection is not None:
            await asyncio.shield(connection.close())
        await asyncio.shield(agent.shutdown())


__all__ = [
    "ACP_STDIO_BUFFER_LIMIT_BYTES",
    "ALLOWED_WEBSOCKET_ORIGINS",
    "serve_stdio",
    "serve_websocket",
    "stdio_streams",
]
