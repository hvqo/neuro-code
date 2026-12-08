"""Shared MCP client connection, collection, and projection base.

为 stdio 和 HTTP/SSE MCP 适配器提供共享的连接调度、集合生命周期与结果投影基类。
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import logging
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol, cast

import mcp.types as mcp_types
from mcp import ClientSession
from mcp.shared.exceptions import McpError

from neuro_code.application.ports.mcp import (
    McpElicitationHandler,
    McpPrompt,
    McpPromptMessage,
    McpResource,
    McpResourceContent,
    McpResourceTemplate,
    McpSamplingHandler,
)
from neuro_code.application.ports.tools import ToolContext
from neuro_code.domain.tools import ToolDefinition, ToolResult
from neuro_code.shared.errors import ToolError
from neuro_code.shared.redaction import redact_sensitive_text

LOGGER = logging.getLogger(__name__)

MAX_MCP_SERVERS = 8
MAX_MCP_SERVER_TOOLS = 128
MAX_MCP_TOTAL_TOOLS = 256
MAX_MCP_TOOL_NAME_BYTES = 128
MAX_MCP_TOOL_DESCRIPTION_BYTES = 8 * 1024
MAX_MCP_TOOL_SCHEMA_BYTES = 64 * 1024
MAX_MCP_TOOL_ARGUMENT_BYTES = 64 * 1024
MAX_MCP_TOOL_RESULT_BYTES = 128 * 1024
MAX_MCP_RESOURCE_BYTES = 512 * 1024
MAX_MCP_RESOURCE_ENTRIES = 256
MAX_MCP_PROMPTS = 128
MAX_MCP_STDIO_FRAME_BYTES = 1024 * 1024
MAX_MCP_LIST_PAGES = 16
MAX_MCP_JSON_DEPTH = 32
MAX_MCP_JSON_NODES = 8_192
MCP_INITIALIZE_TIMEOUT_SECONDS = 30.0
MCP_CLOSE_TIMEOUT_SECONDS = 2.0
MCP_CALL_TIMEOUT_SECONDS = 120.0

# Allow "." and "/" used by real-world namespaced MCP servers (e.g. github.create_issue, fs/read).
_MCP_TOOL_NAME = re.compile(r"[A-Za-z0-9_./-]+\Z")
_MCP_NAMESPACE_SANITIZE = re.compile(r"[^A-Za-z0-9_-]+")
_URI_TEMPLATE_EXPRESSION = re.compile(r"\{([+#./;?&]?[^{}]+)\}")


class McpStdioError(RuntimeError):
    """Bounded, stable failure raised by the session-scoped MCP adapter.

    表示会话范围 MCP 适配器抛出的有界稳定失败."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(slots=True)
class _CallRequest:
    name: str
    arguments: dict[str, Any]
    timeout_seconds: float
    result: asyncio.Future[mcp_types.CallToolResult]
    cancelled: asyncio.Event


@dataclass(slots=True)
class _AuxRequest:
    operation: str
    arguments: dict[str, Any]
    timeout_seconds: float
    result: asyncio.Future[Any]
    cancelled: asyncio.Event


@dataclass(frozen=True, slots=True)
class _McpSnapshot:
    tools: tuple[mcp_types.Tool, ...]
    resources: tuple[mcp_types.Resource, ...]
    resource_templates: tuple[mcp_types.ResourceTemplate, ...]
    prompts: tuple[mcp_types.Prompt, ...]


def _coerce_snapshot(value: object) -> _McpSnapshot:
    """Keep the pre-resource test seam compatible with tool-only snapshots."""

    if isinstance(value, _McpSnapshot):
        return value
    if isinstance(value, tuple) and all(isinstance(tool, mcp_types.Tool) for tool in value):
        return _McpSnapshot(value, (), (), ())
    raise McpStdioError("mcp_server_snapshot_invalid")


class _McpToolConnection(Protocol):
    """The narrow connection behavior shared by MCP transport adapters.

    定义 MCP 传输适配器共享的精简连接行为."""

    explicit_redactions: tuple[str, ...]

    async def call(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        timeout_seconds: float,
    ) -> mcp_types.CallToolResult: ...


class _NamedMcpConfiguration(Protocol):
    @property
    def name(self) -> str: ...


class McpTool:
    """Model tool projection of one official-SDK MCP tool.

    表示一个官方 SDK MCP 工具的模型工具投影."""

    side_effecting = True

    def __init__(
        self,
        *,
        connection: _McpToolConnection,
        definition: ToolDefinition,
        remote_name: str,
    ) -> None:
        self._connection = connection
        self.definition = definition
        self._remote_name = remote_name

    async def execute(
        self,
        arguments: Mapping[str, Any],
        context: ToolContext,
    ) -> ToolResult:
        try:
            copied_arguments = _validated_arguments(arguments)
        except McpStdioError as error:
            raise ToolError(f"invalid MCP tool arguments: {error.reason}") from None
        timeout = context.command_timeout_seconds
        if not math.isfinite(timeout) or timeout <= 0:
            raise ToolError("MCP tool timeout must be positive")
        timeout = min(timeout, MCP_CALL_TIMEOUT_SECONDS)
        output_limit = MAX_MCP_TOOL_RESULT_BYTES
        if (
            isinstance(context.output_byte_limit, int)
            and not isinstance(context.output_byte_limit, bool)
            and context.output_byte_limit > 0
        ):
            output_limit = min(output_limit, context.output_byte_limit)
        try:
            result = await self._connection.call(
                self._remote_name,
                copied_arguments,
                timeout_seconds=timeout,
            )
        except asyncio.CancelledError:
            raise
        except McpStdioError as error:
            raise ToolError(f"MCP tool failed: {error.reason}") from None
        return _render_tool_result(
            result,
            explicit_redactions=self._connection.explicit_redactions,
            max_bytes=output_limit,
        )


def _uri_matches_template(uri: str, uri_template: str) -> bool:
    """Match one concrete resource URI against an RFC 6570 URI template."""

    if not uri or not uri_template or "{" not in uri_template:
        return uri == uri_template
    parts: list[str] = ["^"]
    position = 0
    for match in _URI_TEMPLATE_EXPRESSION.finditer(uri_template):
        parts.append(re.escape(uri_template[position : match.start()]))
        expression = match.group(1)
        operator = expression[0] if expression and expression[0] in "+#./;? &" else ""
        if operator in {"+", "/"}:
            parts.append(r"[^?#]+")
        elif operator == "#":
            parts.append(r"#[^\s]+")
        elif operator in {"?", "&"}:
            parts.append(r"[^\s#]+")
        elif operator == ".":
            parts.append(r"\.[^/?#]+")
        else:
            parts.append(r"[^/?#]+")
        position = match.end()
    parts.append(re.escape(uri_template[position:]))
    parts.append(r"\Z")
    try:
        return re.match("".join(parts), uri) is not None
    except re.error:
        return False


class _BaseMcpServerConnection:
    """Shared command-queue, lifecycle, pagination, and callback base for MCP servers."""

    _error_type: type[McpStdioError] = McpStdioError
    _max_resources: int = MAX_MCP_RESOURCE_ENTRIES
    _max_resource_templates: int = MAX_MCP_RESOURCE_ENTRIES
    _max_prompts: int = MAX_MCP_PROMPTS

    def __init__(
        self,
        configuration: _NamedMcpConfiguration,
        *,
        explicit_redactions: Sequence[str],
        sampling_handler: McpSamplingHandler | None = None,
        elicitation_handler: McpElicitationHandler | None = None,
    ) -> None:
        self._base_configuration = configuration
        self._sampling_handler = sampling_handler
        self._elicitation_handler = elicitation_handler
        self.explicit_redactions = tuple(
            dict.fromkeys(value for value in explicit_redactions if value)
        )
        self._commands: asyncio.Queue[_CallRequest | _AuxRequest | None] = asyncio.Queue()
        self._ready: asyncio.Future[_McpSnapshot] | None = None
        self._owner: asyncio.Task[None] | None = None
        self._current: _CallRequest | _AuxRequest | None = None
        self._closing = False
        self._closed = False
        self._transport_ended: asyncio.Event | None = None
        self._close_lock = asyncio.Lock()
        self.resources: tuple[mcp_types.Resource, ...] = ()
        self.resource_templates: tuple[mcp_types.ResourceTemplate, ...] = ()
        self.prompts: tuple[mcp_types.Prompt, ...] = ()

    def _init_timeout_seconds(self) -> float:
        return MCP_INITIALIZE_TIMEOUT_SECONDS

    def _close_timeout_seconds(self) -> float:
        return MCP_CLOSE_TIMEOUT_SECONDS

    def _task_name(self) -> str:
        return f"neuro-code-mcp-{self._base_configuration.name}"

    async def _run(self) -> None:
        raise NotImplementedError

    async def start(self) -> _McpSnapshot:
        if self._owner is not None:
            raise self._error_type("mcp_server_already_started")
        loop = asyncio.get_running_loop()
        self._ready = loop.create_future()
        self._owner = asyncio.create_task(self._run(), name=self._task_name())
        try:
            return await asyncio.wait_for(
                asyncio.shield(self._ready),
                timeout=self._init_timeout_seconds(),
            )
        except asyncio.CancelledError:
            if self._ready is not None and not self._ready.done():
                self._ready.cancel()
            await asyncio.shield(self.close())
            raise
        except TimeoutError:
            if self._ready is not None and not self._ready.done():
                self._ready.cancel()
            await self.close()
            raise self._error_type("mcp_server_initialization_timeout") from None
        except McpStdioError as error:
            await self.close()
            if self._error_type is McpStdioError:
                raise McpStdioError("mcp_server_initialization_failed") from None
            raise self._error_type(error.reason) from None
        except Exception:
            await self.close()
            raise self._error_type("mcp_server_initialization_failed") from None

    async def refresh(self) -> _McpSnapshot:
        return cast(_McpSnapshot, await self._auxiliary("refresh", {}))

    async def read_resource(self, uri: str) -> mcp_types.ReadResourceResult:
        return cast(
            mcp_types.ReadResourceResult,
            await self._auxiliary("read_resource", {"uri": uri}),
        )

    async def get_prompt(
        self,
        name: str,
        arguments: dict[str, str],
    ) -> mcp_types.GetPromptResult:
        return cast(
            mcp_types.GetPromptResult,
            await self._auxiliary("get_prompt", {"name": name, "arguments": arguments}),
        )

    async def call(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        timeout_seconds: float,
    ) -> mcp_types.CallToolResult:
        if self._closing or self._closed or self._owner is None or self._owner.done():
            raise self._error_type("mcp_server_not_active")
        loop = asyncio.get_running_loop()
        request = _CallRequest(
            name,
            arguments,
            timeout_seconds,
            loop.create_future(),
            asyncio.Event(),
        )
        await self._commands.put(request)
        try:
            return await asyncio.shield(request.result)
        except asyncio.CancelledError:
            request.cancelled.set()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.shield(request.result)
            raise

    async def _auxiliary(self, operation: str, arguments: dict[str, Any]) -> Any:
        if self._closing or self._closed or self._owner is None or self._owner.done():
            raise self._error_type("mcp_server_not_active")
        loop = asyncio.get_running_loop()
        request = _AuxRequest(
            operation,
            arguments,
            MCP_CALL_TIMEOUT_SECONDS,
            loop.create_future(),
            asyncio.Event(),
        )
        await self._commands.put(request)
        try:
            return await asyncio.shield(request.result)
        except asyncio.CancelledError:
            request.cancelled.set()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.shield(request.result)
            raise

    async def close(self) -> None:
        async with self._close_lock:
            if self._closed:
                return
            self._closing = True
            current = self._current
            if current is not None:
                current.cancelled.set()
            await self._commands.put(None)
            owner = self._owner
            if owner is not None and owner is not asyncio.current_task():
                try:
                    await asyncio.wait_for(
                        asyncio.shield(owner),
                        timeout=self._close_timeout_seconds() * 2,
                    )
                except TimeoutError:
                    owner.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await owner
            self._closed = True

    async def _execute_call(
        self,
        session: ClientSession,
        request: _CallRequest,
    ) -> bool:
        call_task = asyncio.create_task(
            session.call_tool(
                request.name,
                request.arguments,
                read_timeout_seconds=timedelta(seconds=request.timeout_seconds),
            )
        )
        cancel_task = asyncio.create_task(request.cancelled.wait())
        waitables: list[asyncio.Task[Any]] = [call_task, cancel_task]
        transport_task: asyncio.Task[bool] | None = None
        if self._transport_ended is not None:
            transport_task = asyncio.create_task(self._transport_ended.wait())
            waitables.append(transport_task)
        done, pending = await asyncio.wait(
            waitables,
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        other_tasks = [t for t in (cancel_task, transport_task) if t is not None]
        if call_task in done:
            try:
                result = call_task.result()
            except McpError as error:
                # Server returned a structured JSON-RPC error while remaining alive.
                # Surface it as a structured ToolResult(is_error=True) without killing
                # the connection for subsequent calls.
                await asyncio.gather(*other_tasks, return_exceptions=True)
                transport_alive = not self._closing and (
                    self._transport_ended is None or not self._transport_ended.is_set()
                )
                if not transport_alive:
                    return False
                error_code = getattr(error.error, "code", None)
                error_message = getattr(error.error, "message", None) or str(error)
                prefix = (
                    f"MCP error ({error_code}): " if isinstance(error_code, int) else "MCP error: "
                )
                if not request.result.done():
                    request.result.set_result(
                        mcp_types.CallToolResult(
                            content=[
                                mcp_types.TextContent(
                                    type="text",
                                    text=f"{prefix}{error_message}",
                                )
                            ],
                            isError=True,
                        )
                    )
                return True
            except Exception:
                await asyncio.gather(*other_tasks, return_exceptions=True)
                return False
            else:
                if not request.result.done():
                    request.result.set_result(result)
            await asyncio.gather(*other_tasks, return_exceptions=True)
            return True

        call_task.cancel()
        await asyncio.gather(call_task, *other_tasks, return_exceptions=True)
        return False

    async def _execute_auxiliary(
        self,
        session: ClientSession,
        request: _AuxRequest,
    ) -> bool:
        try:
            if request.operation == "refresh":
                result: Any = await self._list_snapshot(session)
            elif request.operation == "read_resource":
                result = await asyncio.wait_for(
                    session.read_resource(request.arguments["uri"]),
                    timeout=request.timeout_seconds,
                )
            elif request.operation == "get_prompt":
                result = await asyncio.wait_for(
                    session.get_prompt(
                        request.arguments["name"],
                        request.arguments["arguments"],
                    ),
                    timeout=request.timeout_seconds,
                )
            else:
                raise self._error_type("mcp_auxiliary_operation_unsupported")
            if not request.result.done():
                request.result.set_result(result)
            return True
        except asyncio.CancelledError:
            raise
        except Exception:
            if not request.result.done():
                request.result.set_exception(self._error_type("mcp_auxiliary_request_failed"))
            return True

    async def _sampling_callback(self, _context: Any, params: Any) -> Any:
        handler = self._sampling_handler
        if handler is None:
            raise self._error_type("mcp_sampling_unavailable")
        payload = params.model_dump(by_alias=True, exclude_none=True)
        result = await handler(
            payload.get("messages", []),
            model_preferences=payload.get("modelPreferences"),
            system_prompt=payload.get("systemPrompt"),
            max_tokens=payload.get("maxTokens"),
        )
        return mcp_types.CreateMessageResult.model_validate(result)

    async def _elicitation_callback(self, _context: Any, params: Any) -> Any:
        handler = self._elicitation_handler
        if handler is None:
            raise self._error_type("mcp_elicitation_unavailable")
        payload = params.model_dump(by_alias=True, exclude_none=True)
        result = await handler(
            str(payload.get("message", "")),
            payload.get("requestedSchema"),
            url=payload.get("url"),
        )
        return mcp_types.ElicitResult.model_validate(result)

    async def _list_tools(
        self,
        session: ClientSession,
    ) -> tuple[mcp_types.Tool, ...]:
        tools: list[mcp_types.Tool] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        for _page in range(MAX_MCP_LIST_PAGES):
            result = await session.list_tools(cursor)
            tools.extend(result.tools)
            if len(tools) > MAX_MCP_SERVER_TOOLS:
                raise self._error_type("too_many_mcp_server_tools")
            cursor = result.nextCursor
            if cursor is None:
                return tuple(tools)
            if cursor in seen_cursors:
                raise self._error_type("mcp_tool_cursor_cycle")
            seen_cursors.add(cursor)
        raise self._error_type("too_many_mcp_tool_pages")

    async def _list_snapshot(self, session: ClientSession) -> _McpSnapshot:
        tools = await self._list_tools(session)
        capabilities = session.get_server_capabilities()
        resources = (
            await self._list_resources(session)
            if capabilities is not None and capabilities.resources is not None
            else ()
        )
        resource_templates = (
            await self._list_resource_templates(session)
            if capabilities is not None and capabilities.resources is not None
            else ()
        )
        prompts = (
            await self._list_prompts(session)
            if capabilities is not None and capabilities.prompts is not None
            else ()
        )
        self.resources = resources
        self.resource_templates = resource_templates
        self.prompts = prompts
        return _McpSnapshot(tools, resources, resource_templates, prompts)

    async def _list_resources(
        self,
        session: ClientSession,
    ) -> tuple[mcp_types.Resource, ...]:
        resources: list[mcp_types.Resource] = []
        cursor: str | None = None
        seen: set[str] = set()
        for _page in range(MAX_MCP_LIST_PAGES):
            result = await session.list_resources(cursor)
            resources.extend(result.resources)
            if len(resources) > self._max_resources:
                raise self._error_type("too_many_mcp_resources")
            cursor = result.nextCursor
            if cursor is None:
                return tuple(resources)
            if cursor in seen:
                raise self._error_type("mcp_resource_cursor_cycle")
            seen.add(cursor)
        raise self._error_type("too_many_mcp_resource_pages")

    async def _list_resource_templates(
        self,
        session: ClientSession,
    ) -> tuple[mcp_types.ResourceTemplate, ...]:
        templates: list[mcp_types.ResourceTemplate] = []
        cursor: str | None = None
        seen: set[str] = set()
        for _page in range(MAX_MCP_LIST_PAGES):
            result = await session.list_resource_templates(cursor)
            templates.extend(result.resourceTemplates)
            if len(templates) > self._max_resource_templates:
                raise self._error_type("too_many_mcp_resource_templates")
            cursor = result.nextCursor
            if cursor is None:
                return tuple(templates)
            if cursor in seen:
                raise self._error_type("mcp_resource_template_cursor_cycle")
            seen.add(cursor)
        raise self._error_type("too_many_mcp_resource_template_pages")

    async def _list_prompts(self, session: ClientSession) -> tuple[mcp_types.Prompt, ...]:
        prompts: list[mcp_types.Prompt] = []
        cursor: str | None = None
        seen: set[str] = set()
        for _page in range(MAX_MCP_LIST_PAGES):
            result = await session.list_prompts(cursor)
            prompts.extend(result.prompts)
            if len(prompts) > self._max_prompts:
                raise self._error_type("too_many_mcp_prompts")
            cursor = result.nextCursor
            if cursor is None:
                return tuple(prompts)
            if cursor in seen:
                raise self._error_type("mcp_prompt_cursor_cycle")
            seen.add(cursor)
        raise self._error_type("too_many_mcp_prompt_pages")

    def _set_ready_result(self, snapshot: _McpSnapshot) -> None:
        ready = self._ready
        if ready is not None and not ready.done():
            ready.set_result(snapshot)

    def _set_ready_exception(self, error: Exception) -> None:
        ready = self._ready
        if ready is not None and not ready.done():
            ready.set_exception(error)

    def _reject_queued_calls(self, reason: str) -> None:
        while True:
            try:
                request = self._commands.get_nowait()
            except asyncio.QueueEmpty:
                return
            if request is not None and not request.result.done():
                request.result.set_exception(self._error_type(reason))


class _BaseMcpToolCollection:
    """Shared collection lifecycle and capability projection across MCP transports."""

    _error_type: type[McpStdioError] = McpStdioError

    def __init__(
        self,
        connections: tuple[_BaseMcpServerConnection, ...],
        tools: tuple[McpTool, ...],
        *,
        namespace_tools: bool = False,
    ) -> None:
        self._connections = connections
        self._namespace_tools = namespace_tools
        self.tools = tools
        self.resources: tuple[McpResource, ...] = tuple(
            resource
            for connection in connections
            for resource in _resource_descriptors(
                connection._base_configuration.name,
                connection.resources,
            )
        )
        self.resource_templates: tuple[McpResourceTemplate, ...] = tuple(
            resource
            for connection in connections
            for resource in _resource_template_descriptors(
                connection._base_configuration.name,
                connection.resource_templates,
            )
        )
        self.prompts: tuple[McpPrompt, ...] = tuple(
            prompt
            for connection in connections
            for prompt in _prompt_descriptors(
                connection._base_configuration.name,
                connection.prompts,
            )
        )
        self._closed = False
        self._close_lock = asyncio.Lock()

    def _max_total_tools(self) -> int:
        return MAX_MCP_TOTAL_TOOLS

    async def refresh(self) -> None:
        """Refresh all MCP capability lists through their owning transports."""

        snapshots = await asyncio.gather(
            *(connection.refresh() for connection in self._connections)
        )
        tools: list[McpTool] = []
        resources: list[McpResource] = []
        templates: list[McpResourceTemplate] = []
        prompts: list[McpPrompt] = []
        names: set[str] = set()
        for connection, snapshot in zip(self._connections, snapshots, strict=True):
            server_name = connection._base_configuration.name
            for remote_tool in snapshot.tools:
                definition = _tool_definition(
                    server_name,
                    remote_tool,
                    explicit_redactions=connection.explicit_redactions,
                    namespace_tools=self._namespace_tools,
                )
                if definition.name in names:
                    raise self._error_type("mcp_tool_name_collision")
                names.add(definition.name)
                tools.append(
                    McpTool(
                        connection=connection,
                        definition=definition,
                        remote_name=remote_tool.name,
                    )
                )
            resources.extend(_resource_descriptors(server_name, snapshot.resources))
            templates.extend(
                _resource_template_descriptors(server_name, snapshot.resource_templates)
            )
            prompts.extend(_prompt_descriptors(server_name, snapshot.prompts))
        if len(tools) > self._max_total_tools():
            raise self._error_type("too_many_mcp_tools")
        self.tools = tuple(tools)
        self.resources = tuple(resources)
        self.resource_templates = tuple(templates)
        self.prompts = tuple(prompts)

    async def read_resource(self, uri: str) -> tuple[McpResourceContent, ...]:
        for connection in self._connections:
            if any(str(resource.uri) == uri for resource in connection.resources):
                return _resource_contents(await connection.read_resource(uri))
        for connection in self._connections:
            if any(
                _uri_matches_template(uri, item.uriTemplate)
                for item in connection.resource_templates
            ):
                return _resource_contents(await connection.read_resource(uri))
        raise self._error_type("mcp_resource_not_found")

    async def get_prompt(
        self,
        name: str,
        arguments: Mapping[str, str] | None = None,
    ) -> tuple[McpPromptMessage, ...]:
        for connection in self._connections:
            if any(prompt.name == name for prompt in connection.prompts):
                return _prompt_messages(await connection.get_prompt(name, dict(arguments or {})))
        raise self._error_type("mcp_prompt_not_found")

    async def close(self) -> None:
        async with self._close_lock:
            if self._closed:
                return
            self._closed = True
            await asyncio.gather(
                *(connection.close() for connection in reversed(self._connections)),
                return_exceptions=True,
            )


def _validated_arguments(arguments: Mapping[str, Any]) -> dict[str, Any]:
    copied = dict(arguments)
    try:
        size = len(
            json.dumps(
                copied,
                allow_nan=False,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
        )
    except (TypeError, ValueError):
        raise ToolError("MCP tool arguments must be finite JSON") from None
    if size > MAX_MCP_TOOL_ARGUMENT_BYTES:
        raise ToolError("MCP tool arguments exceed the byte limit")
    _bounded_json(copied, explicit_redactions=(), redact=False)
    return copied


def _namespace_prefix(server_name: str) -> str:
    cleaned = _MCP_NAMESPACE_SANITIZE.sub("_", server_name).strip("_")
    return cleaned or "mcp"


def _tool_definition(
    server_name: str,
    tool: mcp_types.Tool,
    *,
    explicit_redactions: Sequence[str],
    namespace_tools: bool = False,
) -> ToolDefinition:
    remote_name = _bounded_tool_name(tool.name)
    exposed_name = (
        _bounded_tool_name(f"{_namespace_prefix(server_name)}__{remote_name}")
        if namespace_tools
        else remote_name
    )
    description = _bounded_text(
        tool.description or tool.title or "No description provided.",
        MAX_MCP_TOOL_DESCRIPTION_BYTES,
        explicit_redactions=explicit_redactions,
    )
    source = _bounded_text(
        server_name,
        512,
        explicit_redactions=explicit_redactions,
    )
    schema = _bounded_json(
        tool.inputSchema,
        explicit_redactions=explicit_redactions,
        redact=True,
    )
    if not isinstance(schema, dict):
        raise McpStdioError("mcp_tool_schema_invalid")
    if _serialized_size(schema) > MAX_MCP_TOOL_SCHEMA_BYTES:
        raise McpStdioError("mcp_tool_schema_too_large")
    return ToolDefinition(
        exposed_name,
        f"MCP server {source}: {description}",
        schema,
    )


def _bounded_tool_name(name: object) -> str:
    if (
        not isinstance(name, str)
        or not name
        or not _MCP_TOOL_NAME.fullmatch(name)
        or len(name.encode("utf-8")) > MAX_MCP_TOOL_NAME_BYTES
    ):
        raise McpStdioError("mcp_tool_name_invalid")
    return name


def _render_tool_result(
    result: mcp_types.CallToolResult,
    *,
    explicit_redactions: Sequence[str],
    max_bytes: int = MAX_MCP_TOOL_RESULT_BYTES,
) -> ToolResult:
    limit = min(MAX_MCP_TOOL_RESULT_BYTES, max(1, max_bytes))
    parts: list[str] = []
    for block in result.content:
        if isinstance(block, mcp_types.TextContent):
            text = _bounded_text(
                block.text,
                limit,
                explicit_redactions=explicit_redactions,
            )
            if text:
                parts.append(text)
        elif isinstance(block, mcp_types.ResourceLink):
            resource: dict[str, object] = {
                "uri": str(block.uri),
                "name": block.name,
            }
            for field_name, wire_name in (
                ("title", "title"),
                ("description", "description"),
                ("mimeType", "mimeType"),
                ("size", "size"),
            ):
                value = getattr(block, field_name)
                if value is not None:
                    resource[wire_name] = value
            annotations = _annotations_payload(block.annotations)
            if annotations:
                resource["annotations"] = annotations
            safe_resource = _bounded_json(
                resource,
                explicit_redactions=explicit_redactions,
                redact=True,
            )
            parts.append(
                "<resource_link>"
                + json.dumps(
                    safe_resource,
                    allow_nan=False,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                )
                + "</resource_link>"
            )
        elif isinstance(block, mcp_types.ImageContent):
            parts.append("[MCP image content omitted]")
        elif isinstance(block, mcp_types.AudioContent):
            parts.append("[MCP audio content omitted]")
        else:
            parts.append("[MCP embedded resource content omitted]")
    if result.structuredContent is not None:
        structured = _bounded_json(
            result.structuredContent,
            explicit_redactions=explicit_redactions,
            redact=True,
        )
        parts.append(
            "<structured_content>"
            + json.dumps(
                structured,
                allow_nan=False,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            )
            + "</structured_content>"
        )
    rendered = "\n\n".join(part for part in parts if part)
    if not rendered:
        rendered = "(MCP tool returned no model-visible content)"
    return ToolResult(
        _truncate_utf8(rendered, limit),
        is_error=result.isError,
    )


def _resource_descriptors(
    server_name: str,
    resources: Sequence[mcp_types.Resource],
) -> tuple[McpResource, ...]:
    result: list[McpResource] = []
    for resource in resources:
        result.append(
            McpResource(
                server_name=server_name,
                name=_bounded_text(
                    resource.name,
                    MAX_MCP_TOOL_NAME_BYTES,
                    explicit_redactions=(),
                ),
                uri=_bounded_text(
                    str(resource.uri),
                    MAX_MCP_TOOL_SCHEMA_BYTES,
                    explicit_redactions=(),
                ),
                title=(
                    _bounded_text(
                        resource.title, MAX_MCP_TOOL_DESCRIPTION_BYTES, explicit_redactions=()
                    )
                    if resource.title
                    else None
                ),
                description=(
                    _bounded_text(
                        resource.description,
                        MAX_MCP_TOOL_DESCRIPTION_BYTES,
                        explicit_redactions=(),
                    )
                    if resource.description
                    else None
                ),
                mime_type=resource.mimeType,
                size=resource.size,
            )
        )
    return tuple(result)


def _resource_template_descriptors(
    server_name: str,
    templates: Sequence[mcp_types.ResourceTemplate],
) -> tuple[McpResourceTemplate, ...]:
    return tuple(
        McpResourceTemplate(
            server_name=server_name,
            name=_bounded_text(item.name, MAX_MCP_TOOL_NAME_BYTES, explicit_redactions=()),
            uri_template=_bounded_text(
                item.uriTemplate,
                MAX_MCP_TOOL_SCHEMA_BYTES,
                explicit_redactions=(),
            ),
            title=(
                _bounded_text(item.title, MAX_MCP_TOOL_DESCRIPTION_BYTES, explicit_redactions=())
                if item.title
                else None
            ),
            description=(
                _bounded_text(
                    item.description,
                    MAX_MCP_TOOL_DESCRIPTION_BYTES,
                    explicit_redactions=(),
                )
                if item.description
                else None
            ),
            mime_type=item.mimeType,
        )
        for item in templates
    )


def _prompt_descriptors(
    server_name: str,
    prompts: Sequence[mcp_types.Prompt],
) -> tuple[McpPrompt, ...]:
    if len(prompts) > MAX_MCP_PROMPTS:
        raise McpStdioError("too_many_mcp_prompts")
    return tuple(
        McpPrompt(
            server_name=server_name,
            name=_bounded_text(item.name, MAX_MCP_TOOL_NAME_BYTES, explicit_redactions=()),
            title=(
                _bounded_text(item.title, MAX_MCP_TOOL_DESCRIPTION_BYTES, explicit_redactions=())
                if item.title
                else None
            ),
            description=(
                _bounded_text(
                    item.description,
                    MAX_MCP_TOOL_DESCRIPTION_BYTES,
                    explicit_redactions=(),
                )
                if item.description
                else None
            ),
            arguments=tuple(
                argument.model_dump(by_alias=True, exclude_none=True)
                for argument in (item.arguments or ())
            ),
        )
        for item in prompts
    )


def _resource_contents(
    result: mcp_types.ReadResourceResult,
) -> tuple[McpResourceContent, ...]:
    contents: list[McpResourceContent] = []
    for item in result.contents:
        if isinstance(item, mcp_types.TextResourceContents):
            text = _bounded_text(
                item.text,
                MAX_MCP_RESOURCE_BYTES,
                explicit_redactions=(),
            )
            contents.append(McpResourceContent(str(item.uri), item.mimeType, text=text))
        elif isinstance(item, mcp_types.BlobResourceContents):
            blob = item.blob
            try:
                decoded = base64.b64decode(blob, validate=True)
            except (binascii.Error, ValueError):
                raise McpStdioError("mcp_resource_blob_invalid") from None
            if len(decoded) > MAX_MCP_RESOURCE_BYTES:
                raise McpStdioError("mcp_resource_blob_too_large")
            contents.append(McpResourceContent(str(item.uri), item.mimeType, blob=blob))
        else:  # pragma: no cover - official SDK union is exhaustive.
            raise McpStdioError("mcp_resource_content_unsupported")
        if len(contents) > MAX_MCP_RESOURCE_ENTRIES:
            raise McpStdioError("too_many_mcp_resource_contents")
    return tuple(contents)


def _prompt_messages(
    result: mcp_types.GetPromptResult,
) -> tuple[McpPromptMessage, ...]:
    messages: list[McpPromptMessage] = []
    for message in result.messages:
        content = message.content.model_dump(by_alias=True, exclude_none=True)
        bounded = _bounded_json(content, explicit_redactions=(), redact=True)
        if not isinstance(bounded, dict):
            raise McpStdioError("mcp_prompt_content_invalid")
        messages.append(McpPromptMessage(message.role, bounded))
        if len(messages) > MAX_MCP_RESOURCE_ENTRIES:
            raise McpStdioError("too_many_mcp_prompt_messages")
    return tuple(messages)


def _annotations_payload(annotations: mcp_types.Annotations | None) -> dict[str, object]:
    if annotations is None:
        return {}
    payload: dict[str, object] = {}
    if annotations.audience is not None:
        payload["audience"] = list(annotations.audience[:16])
    if annotations.priority is not None and math.isfinite(annotations.priority):
        payload["priority"] = annotations.priority
    return payload


def _bounded_json(
    value: object,
    *,
    explicit_redactions: Sequence[str],
    redact: bool,
) -> object:
    nodes = 0

    def visit(item: object, depth: int) -> object:
        nonlocal nodes
        nodes += 1
        if nodes > MAX_MCP_JSON_NODES or depth > MAX_MCP_JSON_DEPTH:
            raise McpStdioError("mcp_json_too_complex")
        if item is None or isinstance(item, bool | int):
            return item
        if isinstance(item, float):
            if not math.isfinite(item):
                raise McpStdioError("mcp_json_not_finite")
            return item
        if isinstance(item, str):
            return _safe_text(item, explicit_redactions=explicit_redactions) if redact else item
        if isinstance(item, list | tuple):
            return [visit(child, depth + 1) for child in item]
        if isinstance(item, Mapping):
            rendered: dict[str, object] = {}
            for key, child in item.items():
                if not isinstance(key, str):
                    raise McpStdioError("mcp_json_key_invalid")
                if key == "_meta":
                    continue
                safe_key = (
                    _safe_text(key, explicit_redactions=explicit_redactions) if redact else key
                )
                rendered[safe_key] = visit(child, depth + 1)
            return rendered
        raise McpStdioError("mcp_json_type_invalid")

    return visit(value, 0)


def _serialized_size(value: object) -> int:
    try:
        return len(
            json.dumps(
                value,
                allow_nan=False,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
        )
    except (TypeError, ValueError):
        raise McpStdioError("mcp_json_invalid") from None


def _safe_text(text: str, *, explicit_redactions: Sequence[str]) -> str:
    sanitized = "".join(
        character
        if character in {"\n", "\r", "\t"} or ord(character) >= 32
        else "\N{REPLACEMENT CHARACTER}"
        for character in text
    ).replace("\x7f", "\N{REPLACEMENT CHARACTER}")
    return redact_sensitive_text(sanitized, explicit_values=explicit_redactions)


def _bounded_text(
    text: str,
    limit: int,
    *,
    explicit_redactions: Sequence[str],
) -> str:
    return _truncate_utf8(
        _safe_text(text, explicit_redactions=explicit_redactions),
        limit,
    )


def _truncate_utf8(text: str, limit: int) -> str:
    payload = text.encode("utf-8")
    if len(payload) <= limit:
        return text
    marker = "\n… [truncated]".encode()
    retained = payload[: max(0, limit - len(marker))]
    while retained:
        try:
            return retained.decode("utf-8") + marker.decode()
        except UnicodeDecodeError:
            retained = retained[:-1]
    return marker[:limit].decode("utf-8", "ignore")
