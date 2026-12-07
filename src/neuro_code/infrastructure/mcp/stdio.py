"""Canonical stdio MCP infrastructure owner.

The legacy adapter remains a compatibility facade for existing imports.

定义规范的 stdio MCP 基础设施所有者. 旧适配器保留为现有导入路径的兼容门面.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import ntpath
import os
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import anyio
import mcp.types as mcp_types
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream
from mcp import ClientSession
from mcp.client.stdio import get_default_environment
from mcp.shared.message import SessionMessage
from pydantic import ValidationError

from neuro_code.application.ports.mcp import (
    McpElicitationHandler,
    McpSamplingHandler,
)
from neuro_code.application.ports.sandbox import (
    LocalProcessEnvironmentPolicy,
    LocalProcessFilesystemPolicy,
    LocalProcessLifecycle,
    LocalProcessLifecycleCapability,
    LocalProcessNetworkPolicy,
    LocalProcessPurpose,
    LocalProcessSandbox,
    LocalProcessStdioMode,
    LocalWorkspaceAccess,
    LocalWorkspaceAccessMode,
    OwnedLocalProcess,
    SandboxedProcessRequest,
)
from neuro_code.domain.sandbox.models import SandboxProfile
from neuro_code.domain.tools import ToolDefinition
from neuro_code.infrastructure.mcp import _base
from neuro_code.infrastructure.mcp._base import (  # noqa: F401 - re-exported compatibility API
    MAX_MCP_JSON_DEPTH,
    MAX_MCP_JSON_NODES,
    MAX_MCP_LIST_PAGES,
    MAX_MCP_PROMPTS,
    MAX_MCP_RESOURCE_BYTES,
    MAX_MCP_RESOURCE_ENTRIES,
    MAX_MCP_SERVER_TOOLS,
    MAX_MCP_SERVERS,
    MAX_MCP_STDIO_FRAME_BYTES,
    MAX_MCP_TOOL_ARGUMENT_BYTES,
    MAX_MCP_TOOL_DESCRIPTION_BYTES,
    MAX_MCP_TOOL_NAME_BYTES,
    MAX_MCP_TOOL_RESULT_BYTES,
    MAX_MCP_TOOL_SCHEMA_BYTES,
    MAX_MCP_TOTAL_TOOLS,
    MCP_CALL_TIMEOUT_SECONDS,
    MCP_CLOSE_TIMEOUT_SECONDS,
    MCP_INITIALIZE_TIMEOUT_SECONDS,
    McpStdioError,
    McpTool,
    _annotations_payload,
    _AuxRequest,
    _BaseMcpServerConnection,
    _BaseMcpToolCollection,
    _bounded_json,
    _bounded_text,
    _bounded_tool_name,
    _CallRequest,
    _coerce_snapshot,
    _McpSnapshot,
    _McpToolConnection,
    _prompt_descriptors,
    _prompt_messages,
    _render_tool_result,
    _resource_contents,
    _resource_descriptors,
    _resource_template_descriptors,
    _safe_text,
    _serialized_size,
    _truncate_utf8,
    _uri_matches_template,
)
from neuro_code.infrastructure.sandbox.local_process import ProcessTreeLocalProcessSandbox
from neuro_code.shared.async_utils import run_blocking

LOGGER = logging.getLogger(__name__)
MAX_CONSECUTIVE_STRAY_STDOUT_LINES = 64

# Kept as a compatibility spelling for the pre-HTTP adapter API.
McpStdioTool = McpTool


@dataclass(frozen=True, slots=True)
class McpStdioServerConfig:
    """Interface-neutral configuration for one session-owned stdio MCP server.

    表示一个会话拥有的 stdio MCP 服务器的接口无关配置."""

    name: str
    command: str
    args: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    namespace_tools: bool = False


def _validated_arguments(arguments: Mapping[str, Any]) -> dict[str, Any]:
    previous = _base.MAX_MCP_TOOL_ARGUMENT_BYTES
    _base.MAX_MCP_TOOL_ARGUMENT_BYTES = MAX_MCP_TOOL_ARGUMENT_BYTES
    try:
        return _base._validated_arguments(arguments)
    finally:
        _base.MAX_MCP_TOOL_ARGUMENT_BYTES = previous


def _tool_definition(
    server_name: str,
    tool: mcp_types.Tool,
    *,
    explicit_redactions: Sequence[str],
    namespace_tools: bool = False,
) -> ToolDefinition:
    previous = _base.MAX_MCP_TOOL_SCHEMA_BYTES
    _base.MAX_MCP_TOOL_SCHEMA_BYTES = MAX_MCP_TOOL_SCHEMA_BYTES
    try:
        return _base._tool_definition(
            server_name,
            tool,
            explicit_redactions=explicit_redactions,
            namespace_tools=namespace_tools,
        )
    finally:
        _base.MAX_MCP_TOOL_SCHEMA_BYTES = previous


class McpStdioToolCollection(_BaseMcpToolCollection):
    """Own all stdio MCP servers and model tools for one session.

    管理一个会话的所有 stdio MCP 服务器和模型工具."""

    _error_type = McpStdioError

    def __init__(
        self,
        connections: tuple[_McpServerConnection, ...],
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
        configurations: Sequence[McpStdioServerConfig],
        *,
        cwd: Path,
        explicit_redactions: Sequence[str] = (),
        local_process_sandbox: LocalProcessSandbox | None = None,
        sandbox_profile: SandboxProfile = SandboxProfile.OFF,
        sampling_handler: McpSamplingHandler | None = None,
        elicitation_handler: McpElicitationHandler | None = None,
        namespace_tools: bool = False,
    ) -> McpStdioToolCollection:
        if len(configurations) > MAX_MCP_SERVERS:
            raise McpStdioError("too_many_mcp_servers")
        if sandbox_profile.enabled and local_process_sandbox is None:
            raise McpStdioError("mcp_child_sandbox_unavailable")
        connections: list[_McpServerConnection] = []
        tools: list[McpTool] = []
        names: set[str] = set()
        launcher = (
            local_process_sandbox
            if local_process_sandbox is not None
            else ProcessTreeLocalProcessSandbox()
        )
        resolved_cwd = await run_blocking(_normalized_cwd, cwd)
        try:
            for configuration in configurations:
                connection = _McpServerConnection(
                    configuration,
                    cwd=resolved_cwd,
                    explicit_redactions=explicit_redactions,
                    local_process_sandbox=launcher,
                    sandbox_profile=sandbox_profile,
                    sampling_handler=sampling_handler,
                    elicitation_handler=elicitation_handler,
                )
                snapshot = _coerce_snapshot(await connection.start())
                connections.append(connection)
                use_namespace = namespace_tools or configuration.namespace_tools
                for remote_tool in snapshot.tools:
                    definition = _tool_definition(
                        configuration.name,
                        remote_tool,
                        explicit_redactions=connection.explicit_redactions,
                        namespace_tools=use_namespace,
                    )
                    if definition.name in names:
                        raise McpStdioError("mcp_tool_name_collision")
                    names.add(definition.name)
                    tools.append(
                        McpTool(
                            connection=connection,
                            definition=definition,
                            remote_name=remote_tool.name,
                        )
                    )
                    if len(tools) > MAX_MCP_TOTAL_TOOLS:
                        raise McpStdioError("too_many_mcp_tools")
            return cls(tuple(connections), tuple(tools), namespace_tools=namespace_tools)
        except BaseException:
            if connections:
                await asyncio.gather(
                    *(connection.close() for connection in reversed(connections)),
                    return_exceptions=True,
                )
            raise


class _McpServerConnection(_BaseMcpServerConnection):
    _error_type = McpStdioError

    def __init__(
        self,
        configuration: McpStdioServerConfig,
        *,
        cwd: Path,
        explicit_redactions: Sequence[str],
        local_process_sandbox: LocalProcessSandbox,
        sandbox_profile: SandboxProfile,
        sampling_handler: McpSamplingHandler | None = None,
        elicitation_handler: McpElicitationHandler | None = None,
    ) -> None:
        self._configuration = configuration
        self._cwd = cwd
        self._local_process_sandbox = local_process_sandbox
        self._sandbox_profile = sandbox_profile
        self._explicit_environment_names = frozenset(name for name, _ in configuration.env)
        super().__init__(
            configuration,
            explicit_redactions=(
                *(value for value in explicit_redactions if value),
                *(value for _, value in configuration.env if value),
            ),
            sampling_handler=sampling_handler,
            elicitation_handler=elicitation_handler,
        )
        self._transport_ended = asyncio.Event()

    @property
    def configuration(self) -> McpStdioServerConfig:
        return self._configuration

    def _init_timeout_seconds(self) -> float:
        return MCP_INITIALIZE_TIMEOUT_SECONDS

    def _close_timeout_seconds(self) -> float:
        return MCP_CLOSE_TIMEOUT_SECONDS

    async def _run(self) -> None:
        process: OwnedLocalProcess | None = None
        transport_tasks: list[asyncio.Task[None]] = []
        read_send: MemoryObjectSendStream[SessionMessage | Exception] | None = None
        write_send: MemoryObjectSendStream[SessionMessage] | None = None
        failure_reason = "mcp_server_connection_closed"
        assert self._transport_ended is not None
        try:
            environment = _server_environment(self._configuration)
            executable = await _resolved_executable(
                self._configuration.command,
                cwd=self._cwd,
                environment=environment,
            )
            arguments = self._configuration.args
            if os.name == "nt":
                executable, arguments = _windows_server_command(
                    executable,
                    arguments,
                    environment,
                )
            process = await self._local_process_sandbox.spawn(
                self._process_request(
                    executable,
                    arguments,
                    environment,
                )
            )
            read_send, read_receive = anyio.create_memory_object_stream[SessionMessage | Exception](
                16
            )
            write_send, write_receive = anyio.create_memory_object_stream[SessionMessage](16)
            transport_tasks = [
                asyncio.create_task(
                    self._stdout_reader(process, read_send),
                    name=f"neuro-code-mcp-stdout-{self._configuration.name}",
                ),
                asyncio.create_task(
                    self._stdin_writer(process, write_receive),
                    name=f"neuro-code-mcp-stdin-{self._configuration.name}",
                ),
                asyncio.create_task(
                    self._stderr_drainer(process),
                    name=f"neuro-code-mcp-stderr-{self._configuration.name}",
                ),
                asyncio.create_task(
                    self._process_watcher(process, read_send),
                    name=f"neuro-code-mcp-wait-{self._configuration.name}",
                ),
            ]
            sampling_callback = self._sampling_callback if self._sampling_handler else None
            elicitation_callback = self._elicitation_callback if self._elicitation_handler else None
            async with ClientSession(
                read_receive,
                write_send,
                read_timeout_seconds=timedelta(seconds=MCP_INITIALIZE_TIMEOUT_SECONDS),
                sampling_callback=cast(Any, sampling_callback),
                elicitation_callback=cast(Any, elicitation_callback),
            ) as session:
                await session.initialize()
                snapshot = await self._list_snapshot(session)
                self._set_ready_result(snapshot)
                while True:
                    if self._closing or self._transport_ended.is_set():
                        break
                    command = await self._next_command()
                    if command is None:
                        break
                    self._current = command
                    if self._connection_closing():
                        failure_reason = "mcp_server_connection_closed"
                        break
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
            self._set_ready_exception(McpStdioError(failure_reason))
            raise
        except Exception:
            failure_reason = "mcp_server_failure"
            self._set_ready_exception(McpStdioError(failure_reason))
        finally:
            self._closing = True
            current = self._current
            self._reject_queued_calls(failure_reason)
            if write_send is not None:
                with contextlib.suppress(BaseException):
                    await write_send.aclose()
            if read_send is not None:
                with contextlib.suppress(BaseException):
                    await read_send.aclose()
            for task in transport_tasks:
                task.cancel()
            if transport_tasks:
                await asyncio.gather(*transport_tasks, return_exceptions=True)
            if process is not None:
                await self._close_process(process)
            if current is not None and not current.result.done():
                current.result.set_exception(McpStdioError(failure_reason))
            self._closed = True

    def _connection_closing(self) -> bool:
        return self._closing

    async def _next_command(self) -> _CallRequest | _AuxRequest | None:
        assert self._transport_ended is not None
        command_task = asyncio.create_task(self._commands.get())
        ended_task = asyncio.create_task(self._transport_ended.wait())
        done, pending = await asyncio.wait(
            (command_task, ended_task),
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        if command_task in done:
            command = command_task.result()
            await asyncio.gather(ended_task, return_exceptions=True)
            return command
        command_task.cancel()
        await asyncio.gather(command_task, ended_task, return_exceptions=True)
        return None

    async def _stdout_reader(
        self,
        process: OwnedLocalProcess,
        send_stream: MemoryObjectSendStream[SessionMessage | Exception],
    ) -> None:
        assert self._transport_ended is not None
        stream = process.stdout
        if stream is None:
            self._transport_ended.set()
            return
        buffer = bytearray()
        consecutive_stray_lines = 0
        try:
            async with send_stream:
                while True:
                    chunk = await stream.read(64 * 1024)
                    if not chunk:
                        if buffer:
                            raise McpStdioError("mcp_frame_missing_newline")
                        return
                    buffer.extend(chunk)
                    while True:
                        newline = buffer.find(b"\n")
                        if newline < 0:
                            if len(buffer) > MAX_MCP_STDIO_FRAME_BYTES:
                                raise McpStdioError("mcp_frame_too_large")
                            break
                        if newline > MAX_MCP_STDIO_FRAME_BYTES:
                            raise McpStdioError("mcp_frame_too_large")
                        frame = bytes(buffer[:newline])
                        del buffer[: newline + 1]
                        stripped = frame.strip()
                        if not stripped:
                            continue
                        try:
                            message = mcp_types.JSONRPCMessage.model_validate_json(stripped)
                        except (ValidationError, ValueError):
                            consecutive_stray_lines += 1
                            LOGGER.debug(
                                "Ignoring non-JSON-RPC stdout line from MCP server %s",
                                self._configuration.name,
                            )
                            if consecutive_stray_lines > MAX_CONSECUTIVE_STRAY_STDOUT_LINES:
                                raise McpStdioError("mcp_frame_invalid") from None
                            continue
                        consecutive_stray_lines = 0
                        await send_stream.send(SessionMessage(message))
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        finally:
            self._transport_ended.set()

    async def _stdin_writer(
        self,
        process: OwnedLocalProcess,
        receive_stream: MemoryObjectReceiveStream[SessionMessage],
    ) -> None:
        assert self._transport_ended is not None
        try:
            async with receive_stream:
                async for session_message in receive_stream:
                    payload = session_message.message.model_dump_json(
                        by_alias=True,
                        exclude_none=True,
                    ).encode("utf-8")
                    if len(payload) > MAX_MCP_STDIO_FRAME_BYTES:
                        raise McpStdioError("mcp_frame_too_large")
                    await process.write_stdin(payload + b"\n")
        except asyncio.CancelledError:
            raise
        except Exception:
            self._transport_ended.set()

    @staticmethod
    async def _stderr_drainer(process: OwnedLocalProcess) -> None:
        stream = process.stderr
        if stream is None:
            return
        with contextlib.suppress(asyncio.CancelledError, Exception):
            while await stream.read(64 * 1024):
                pass

    async def _process_watcher(
        self,
        process: OwnedLocalProcess,
        read_send: MemoryObjectSendStream[SessionMessage | Exception],
    ) -> None:
        assert self._transport_ended is not None
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await process.wait()
            await asyncio.sleep(0.05)
        self._transport_ended.set()
        with contextlib.suppress(BaseException):
            await read_send.aclose()

    async def _close_process(self, process: OwnedLocalProcess) -> None:
        with contextlib.suppress(BaseException):
            await process.close_stdin()
        try:
            await asyncio.wait_for(
                process.wait(),
                timeout=MCP_CLOSE_TIMEOUT_SECONDS,
            )
        except BaseException:
            with contextlib.suppress(BaseException):
                await asyncio.shield(
                    process.terminate(
                        grace_seconds=0.5,
                    )
                )

    def _process_request(
        self,
        executable: str,
        arguments: tuple[str, ...],
        environment: Mapping[str, str],
    ) -> SandboxedProcessRequest:
        workspace_mode = (
            LocalWorkspaceAccessMode.READ_ONLY
            if self._sandbox_profile is SandboxProfile.READ_ONLY
            else LocalWorkspaceAccessMode.READ_WRITE
        )
        return SandboxedProcessRequest.exec(
            executable,
            arguments,
            purpose=LocalProcessPurpose.MCP_STDIO,
            cwd=self._cwd,
            sandbox_profile=self._sandbox_profile,
            filesystem_policy=LocalProcessFilesystemPolicy(
                (LocalWorkspaceAccess(self._cwd, workspace_mode),),
                private_home=self._sandbox_profile.enabled,
                private_temporary_directory=self._sandbox_profile.enabled,
            ),
            network_policy=(
                LocalProcessNetworkPolicy.ISOLATED
                if self._sandbox_profile.restricts_child_network
                else LocalProcessNetworkPolicy.INHERIT
            ),
            environment_policy=LocalProcessEnvironmentPolicy(
                environment,
                explicitly_authorized_names=self._explicit_environment_names,
            ),
            stdio_mode=LocalProcessStdioMode.PROTOCOL,
            lifecycle=LocalProcessLifecycle(
                required_capability=LocalProcessLifecycleCapability.PROCESS_GROUP_BEST_EFFORT,
                termination_grace_seconds=0.5,
                force_wait_seconds=MCP_CLOSE_TIMEOUT_SECONDS,
            ),
        )


async def _resolved_executable(
    command: str,
    *,
    cwd: Path,
    environment: Mapping[str, str],
) -> str:
    def resolve() -> str | None:
        located = shutil.which(command, path=environment.get("PATH"))
        if located is not None:
            return located
        candidate = Path(command)
        if not candidate.is_absolute():
            candidate = cwd / candidate
        if candidate.is_file():
            return str(candidate.resolve())
        return None

    located = await run_blocking(resolve)
    if located is None:
        raise McpStdioError("mcp_server_command_not_found")
    return located


def _normalized_cwd(cwd: Path) -> Path:
    return cwd.expanduser().resolve()


def _windows_server_command(
    executable: str,
    arguments: tuple[str, ...],
    environment: Mapping[str, str],
) -> tuple[str, tuple[str, ...]]:
    suffix = ntpath.splitext(executable)[1].casefold()
    if suffix not in {".bat", ".cmd"}:
        if suffix == ".ps1":
            raise McpStdioError("mcp_windows_powershell_wrapper_unsupported")
        return executable, arguments

    values = (executable, *arguments)
    if any(any(character in value for character in '"%\r\n') for value in values):
        raise McpStdioError("mcp_windows_batch_argument_unsupported")
    folded_environment = {name.casefold(): value for name, value in environment.items()}
    command_processor = folded_environment.get("comspec")
    if command_processor is None:
        system_root = folded_environment.get("systemroot")
        if system_root:
            command_processor = ntpath.join(system_root, "System32", "cmd.exe")
    if command_processor is None or not ntpath.isabs(command_processor):
        raise McpStdioError("mcp_windows_command_processor_unavailable")

    command = '"' + " ".join(f'"{value}"' for value in values) + '"'
    return command_processor, ("/d", "/s", "/v:off", "/c", command)


def _server_environment(configuration: McpStdioServerConfig) -> dict[str, str]:
    environment = get_default_environment()
    environment.update(configuration.env)
    return environment


__all__ = [
    "MAX_MCP_SERVERS",
    "MAX_MCP_TOTAL_TOOLS",
    "McpStdioError",
    "McpStdioServerConfig",
    "McpStdioTool",
    "McpStdioToolCollection",
]
