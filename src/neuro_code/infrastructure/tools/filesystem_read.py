"""Read-only file query tool.

This module owns targeted single-file UTF-8 reads. Independent files are read
concurrently by issuing parallel ``read_file`` calls in one model step.
只读文件查询工具. 本模块拥有单文件 UTF-8 读取, 多文件通过同轮并发调用实现.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from neuro_code.application.ports.tools import ToolContext
from neuro_code.application.ports.workspace import (
    FilesystemAccessOperation,
    FilesystemAccessPlan,
    FilesystemTargetRequest,
)
from neuro_code.domain.tools import ToolDefinition, ToolResult
from neuro_code.infrastructure.tools.filesystem_output import _numbered_lines
from neuro_code.infrastructure.tools.filesystem_security import (
    _prepare_local_targets,
    _require_string,
    _resolve_path,
    _track_primary_workspace_path,
)
from neuro_code.shared.async_utils import run_blocking
from neuro_code.shared.errors import ToolError

MAX_READ_FILE_BYTES = 16 * 1024 * 1024


class ReadFileTool:
    definition = ToolDefinition(
        name="read_file",
        description=(
            "Read one targeted UTF-8 workspace file or line range. "
            "Call read_file in parallel in one turn to inspect multiple independent files."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "start_line": {"type": "integer", "minimum": 1},
                "max_lines": {"type": "integer", "minimum": 1, "maximum": 5000},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    )
    side_effecting = False

    def prepare_filesystem_targets(
        self,
        arguments: Mapping[str, Any],
        context: ToolContext,
        /,
    ) -> FilesystemAccessPlan | None:
        requested = _require_string(arguments, "path")
        return _prepare_local_targets(
            "read_file",
            context,
            (FilesystemTargetRequest(requested, FilesystemAccessOperation.READ, must_exist=True),),
        )

    async def execute(self, arguments: Mapping[str, Any], context: ToolContext) -> ToolResult:
        start_line = arguments.get("start_line", 1)
        max_lines = arguments.get("max_lines", 500)
        if isinstance(start_line, bool) or not isinstance(start_line, int) or start_line < 1:
            raise ToolError("start_line must be a positive integer")
        if (
            isinstance(max_lines, bool)
            or not isinstance(max_lines, int)
            or not 1 <= max_lines <= 5000
        ):
            raise ToolError("max_lines must be between 1 and 5000")

        requested = _require_string(arguments, "path")
        client_file_system = context.client_file_system
        path = _resolve_path(
            context,
            requested,
            must_exist=client_file_system is None,
            operation=FilesystemAccessOperation.READ,
        )
        if client_file_system is not None:
            if not client_file_system.supports_read:
                raise ToolError("ACP client does not support text-file reads")
            content = await client_file_system.read_text_file(
                path,
                line=start_line,
                limit=max_lines,
            )
            numbered = _numbered_lines(content, start_line=start_line)
            if len(numbered.encode()) > context.output_byte_limit:
                numbered = numbered.encode()[: context.output_byte_limit].decode("utf-8", "ignore")
                numbered += "\n[output truncated]"
            _track_primary_workspace_path(context, path)
            return ToolResult(
                numbered,
                metadata={"path": str(path), "client_delegated": True},
            )

        if not path.is_file():
            raise ToolError(f"not a file: {path}")
        # Notify the instruction tracker so AGENTS.md files from root to this
        # directory are discovered for the next model step.
        _track_primary_workspace_path(context, path)

        def read() -> tuple[str, int]:
            size = path.stat().st_size
            if size > MAX_READ_FILE_BYTES:
                raise ToolError(
                    f"file exceeds maximum readable size of {MAX_READ_FILE_BYTES} bytes"
                )
            selected: list[str] = []
            stop_line = start_line + max_lines
            total_lines = 0
            with path.open("r", encoding="utf-8") as file:
                for line_number, line in enumerate(file, start=1):
                    total_lines = line_number
                    if start_line <= line_number < stop_line:
                        selected.append(line.rstrip("\r\n"))
            numbered = "\n".join(
                f"{number:>6}\t{line}" for number, line in enumerate(selected, start=start_line)
            )
            return numbered, total_lines

        content, total_lines = await run_blocking(read)
        if len(content.encode()) > context.output_byte_limit:
            content = content.encode()[: context.output_byte_limit].decode("utf-8", "ignore")
            content += "\n[output truncated]"
        return ToolResult(content, metadata={"path": str(path), "total_lines": total_lines})


__all__ = ["ReadFileTool"]
