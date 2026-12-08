"""Canonical HTTP and SSE MCP infrastructure owner.

定义规范的 HTTP 和 SSE MCP 基础设施所有者."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal, cast

import httpx
from mcp import ClientSession
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client

from neuro_code.application.ports.mcp import (
    McpElicitationHandler,
    McpSamplingHandler,
)
from neuro_code.infrastructure.mcp._base import (  # noqa: F401 - re-exported compatibility API
    MAX_MCP_LIST_PAGES,
    MAX_MCP_SERVER_TOOLS,
    MAX_MCP_SERVERS,
    MAX_MCP_TOTAL_TOOLS,
    MCP_CALL_TIMEOUT_SECONDS,
    MCP_CLOSE_TIMEOUT_SECONDS,
    MCP_INITIALIZE_TIMEOUT_SECONDS,
    McpStdioError,
    McpTool,
    _AuxRequest,
    _BaseMcpServerConnection,
    _BaseMcpToolCollection,
    _CallRequest,
    _McpSnapshot,
    _prompt_descriptors,
    _prompt_messages,
    _resource_contents,
    _resource_descriptors,
    _resource_template_descriptors,
    _tool_definition,
)

MAX_MCP_HTTP_RESPONSE_BYTES = 1024 * 1024


class McpHttpError(McpStdioError):
    """Bounded, stable failure raised by a remote session-owned MCP adapter.

    表示远程会话拥有 MCP 适配器抛出的有界稳定失败."""


@dataclass(frozen=True, slots=True)
class McpHttpServerConfig:
    """Interface-neutral configuration for one HTTP or SSE MCP server.

    表示一个 HTTP 或 SSE MCP 服务器的接口无关配置."""

    name: str
    url: str
    headers: tuple[tuple[str, str], ...] = ()
    transport: Literal["http", "sse"] = "http"
    namespace_tools: bool = False


class McpHttpToolCollection(_BaseMcpToolCollection):
    """Own all remote MCP connections and model tools for one session.

    管理一个会话的所有远程 MCP 连接和模型工具."""

    _error_type = McpHttpError

    def __init__(
        self,
        connections: tuple[_McpHttpServerConnection, ...],
        tools: tuple[McpTool, ...],
        *,
        namespace_tools: bool = False,
    ) -> None:
        super().__init__(connections, tools, namespace_tools=namespace_tools)

    def _max_total_tools(self) -> int:
        return MAX_MCP_TOTAL_TOOLS

    @classmethod
    async def open(
        cls,
        configurations: Sequence[McpHttpServerConfig],
        *,
        explicit_redactions: Sequence[str] = (),
        sampling_handler: McpSamplingHandler | None = None,
        elicitation_handler: McpElicitationHandler | None = None,
        namespace_tools: bool = False,
    ) -> McpHttpToolCollection:
        if len(configurations) > MAX_MCP_SERVERS:
            raise McpHttpError("too_many_mcp_servers")
        connections: list[_McpHttpServerConnection] = []
        tools: list[McpTool] = []
        names: set[str] = set()
        try:
            for configuration in configurations:
                connection = _McpHttpServerConnection(
                    configuration,
                    explicit_redactions=explicit_redactions,
                    sampling_handler=sampling_handler,
                    elicitation_handler=elicitation_handler,
                )
                connections.append(connection)
                snapshot = await connection.start()
                use_namespace = namespace_tools or configuration.namespace_tools
                for remote_tool in snapshot.tools:
                    definition = _tool_definition(
                        configuration.name,
                        remote_tool,
                        explicit_redactions=connection.explicit_redactions,
                        namespace_tools=use_namespace,
                    )
                    if definition.name in names:
                        raise McpHttpError("mcp_tool_name_collision")
                    names.add(definition.name)
                    tools.append(
                        McpTool(
                            connection=connection,
                            definition=definition,
                            remote_name=remote_tool.name,
                        )
                    )
                    if len(tools) > MAX_MCP_TOTAL_TOOLS:
                        raise McpHttpError("too_many_mcp_tools")
            return cls(tuple(connections), tuple(tools), namespace_tools=namespace_tools)
        except BaseException:
            if connections:
                await asyncio.gather(
                    *(connection.close() for connection in reversed(connections)),
                    return_exceptions=True,
                )
            raise


class _McpHttpServerConnection(_BaseMcpServerConnection):
    _error_type = McpHttpError
    _max_resources = 512
    _max_resource_templates = 512

    def __init__(
        self,
        configuration: McpHttpServerConfig,
        *,
        explicit_redactions: Sequence[str],
        sampling_handler: McpSamplingHandler | None,
        elicitation_handler: McpElicitationHandler | None,
    ) -> None:
        self._configuration = configuration
        super().__init__(
            configuration,
            explicit_redactions=(
                *(value for value in explicit_redactions if value),
                *(value for _, value in configuration.headers if value),
            ),
            sampling_handler=sampling_handler,
            elicitation_handler=elicitation_handler,
        )

    @property
    def configuration(self) -> McpHttpServerConfig:
        return self._configuration

    def _task_name(self) -> str:
        return f"neuro-code-mcp-{self._configuration.transport}-{self._configuration.name}"

    async def _run(self) -> None:
        failure_reason = "mcp_server_connection_closed"
        try:
            async with (
                _remote_transport(self._configuration) as (read_stream, write_stream),
                ClientSession(
                    read_stream,
                    write_stream,
                    read_timeout_seconds=timedelta(seconds=MCP_INITIALIZE_TIMEOUT_SECONDS),
                    sampling_callback=cast(
                        Any,
                        self._sampling_callback if self._sampling_handler is not None else None,
                    ),
                    elicitation_callback=cast(
                        Any,
                        self._elicitation_callback
                        if self._elicitation_handler is not None
                        else None,
                    ),
                ) as session,
            ):
                await session.initialize()
                snapshot = await self._list_snapshot(session)
                self._set_ready_result(snapshot)
                while not self._closing:
                    command = await self._commands.get()
                    if command is None:
                        break
                    self._current = command
                    if isinstance(command, _CallRequest):
                        should_continue = await self._execute_call(session, command)
                    else:
                        should_continue = await self._execute_auxiliary(session, command)
                    if not should_continue:
                        failure_reason = "mcp_tool_call_aborted"
                        break
                    self._current = None
        except asyncio.CancelledError:
            failure_reason = "mcp_server_cancelled"
            self._set_ready_exception(McpHttpError(failure_reason))
            raise
        except McpStdioError as error:
            failure_reason = error.reason
            self._set_ready_exception(McpHttpError(failure_reason))
        except Exception:
            failure_reason = "mcp_server_failure"
            self._set_ready_exception(McpHttpError(failure_reason))
        finally:
            self._closing = True
            current = self._current
            self._reject_queued_calls(failure_reason)
            if current is not None and not current.result.done():
                current.result.set_exception(McpHttpError(failure_reason))
            self._closed = True


@asynccontextmanager
async def _remote_transport(
    configuration: McpHttpServerConfig,
) -> AsyncIterator[tuple[Any, Any]]:
    headers = dict(configuration.headers)
    if configuration.transport == "http":
        async with (
            _mcp_http_client(headers) as client,
            streamable_http_client(
                configuration.url,
                http_client=client,
                terminate_on_close=True,
            ) as (read_stream, write_stream, _get_session_id),
        ):
            yield read_stream, write_stream
        return
    if configuration.transport == "sse":
        async with sse_client(
            configuration.url,
            headers=headers,
            timeout=MCP_INITIALIZE_TIMEOUT_SECONDS,
            sse_read_timeout=MCP_CALL_TIMEOUT_SECONDS,
            httpx_client_factory=_mcp_http_client,
        ) as (read_stream, write_stream):
            yield read_stream, write_stream
        return
    raise McpHttpError("mcp_transport_unsupported")


def _mcp_http_client(
    headers: dict[str, str] | None = None,
    timeout: httpx.Timeout | None = None,
    auth: httpx.Auth | None = None,
) -> httpx.AsyncClient:
    if auth is not None:
        raise McpHttpError("mcp_http_auth_unsupported")
    return httpx.AsyncClient(
        headers=headers,
        timeout=timeout
        or httpx.Timeout(
            MCP_CALL_TIMEOUT_SECONDS,
            connect=MCP_INITIALIZE_TIMEOUT_SECONDS,
            pool=MCP_INITIALIZE_TIMEOUT_SECONDS,
        ),
        follow_redirects=False,
        trust_env=False,
        transport=_BoundedMcpHttpTransport(),
    )


class _BoundedMcpHttpResponseStream(httpx.AsyncByteStream):
    def __init__(self, stream: httpx.AsyncByteStream) -> None:
        self._stream = stream
        self._bytes = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._stream:
            self._bytes += len(chunk)
            if self._bytes > MAX_MCP_HTTP_RESPONSE_BYTES:
                raise McpHttpError("mcp_http_response_too_large")
            yield chunk

    async def aclose(self) -> None:
        await self._stream.aclose()


class _BoundedMcpHttpTransport(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self._transport = httpx.AsyncHTTPTransport(retries=0, trust_env=False)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await self._transport.handle_async_request(request)
        content_length = response.headers.get("content-length")
        if content_length is not None:
            try:
                declared_size = int(content_length)
            except ValueError:
                declared_size = 0
            if declared_size > MAX_MCP_HTTP_RESPONSE_BYTES:
                await response.aclose()
                raise McpHttpError("mcp_http_response_too_large")
        response.stream = _BoundedMcpHttpResponseStream(
            cast(httpx.AsyncByteStream, response.stream)
        )
        return response

    async def aclose(self) -> None:
        await self._transport.aclose()
