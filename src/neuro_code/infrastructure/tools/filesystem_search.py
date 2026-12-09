"""Bounded workspace content search tool.

本模块拥有 grep 的查询、匹配、上下文和结果限制语义.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from neuro_code.application.ports.tools import ToolContext
from neuro_code.application.ports.workspace import (
    FilesystemAccessOperation,
    FilesystemAccessPlan,
    FilesystemTargetRequest,
)
from neuro_code.domain.tools import ToolDefinition, ToolResult
from neuro_code.infrastructure.tools.filesystem_discovery import _WorkspaceFileSelector
from neuro_code.infrastructure.tools.filesystem_output import _safe_bounded_output
from neuro_code.infrastructure.tools.filesystem_security import (
    _display_path,
    _ensure_no_link_components,
    _prepare_local_targets,
    _require_bool,
    _require_bounded_integer,
    _require_string,
    _require_string_sequence,
    _resolve_path,
    _track_primary_workspace_path,
)
from neuro_code.shared.async_utils import run_blocking
from neuro_code.shared.errors import ToolError

MAX_GREP_GLOBS = 32
MAX_GREP_TOTAL_RESULTS = 1000
MAX_GREP_SCANNED_FILES = 20_000
MAX_GREP_CONTEXT_LINES = 20
MAX_GREP_FILE_BYTES = 4 * 1024 * 1024


def _optional_globs(value: object, field_name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    return _require_string_sequence(
        value,
        field_name=field_name,
        minimum_items=0,
        maximum_items=MAX_GREP_GLOBS,
    )


class GrepTool:
    definition = ToolDefinition(
        name="grep",
        description=(
            "Search workspace file contents for a regular expression or fixed string. "
            "Call grep in parallel in one turn for multiple independent queries. "
            "Use glob when searching paths rather than contents."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "path": {"type": "string", "default": "."},
                "include_globs": {"type": "array", "items": {"type": "string"}},
                "exclude_globs": {"type": "array", "items": {"type": "string"}},
                "fixed_strings": {"type": "boolean", "default": False},
                "case_sensitive": {"type": "boolean", "default": True},
                "names_only": {"type": "boolean", "default": False},
                "context": {"type": "integer", "minimum": 0, "maximum": MAX_GREP_CONTEXT_LINES},
                "before": {"type": "integer", "minimum": 0, "maximum": MAX_GREP_CONTEXT_LINES},
                "after": {"type": "integer", "minimum": 0, "maximum": MAX_GREP_CONTEXT_LINES},
                "max_matches_per_file": {"type": "integer", "minimum": 1, "maximum": 100},
                "max_total_results": {"type": "integer", "minimum": 1, "maximum": 1000},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 1000},
            },
            "required": ["query"],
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
        raw_path = arguments.get("path", ".")
        if not isinstance(raw_path, str):
            raise ToolError("path must be a string")
        return _prepare_local_targets(
            "grep",
            context,
            (FilesystemTargetRequest(raw_path, FilesystemAccessOperation.SEARCH, must_exist=True),),
        )

    async def execute(self, arguments: Mapping[str, Any], context: ToolContext) -> ToolResult:
        query = _require_string(arguments, "query")
        raw_path = arguments.get("path", ".")
        if not isinstance(raw_path, str):
            raise ToolError("path must be a string")
        _ensure_no_link_components(context, raw_path)
        include_globs = _optional_globs(arguments.get("include_globs"), "include_globs")
        exclude_globs = _optional_globs(arguments.get("exclude_globs"), "exclude_globs")
        fixed_strings = _require_bool(arguments, "fixed_strings", default=False)
        case_sensitive = _require_bool(arguments, "case_sensitive", default=True)
        names_only = _require_bool(arguments, "names_only", default=False)
        context_lines = _require_bounded_integer(
            arguments.get("context", 0),
            field_name="context",
            minimum=0,
            maximum=MAX_GREP_CONTEXT_LINES,
        )
        before = _require_bounded_integer(
            arguments.get("before", context_lines),
            field_name="before",
            minimum=0,
            maximum=MAX_GREP_CONTEXT_LINES,
        )
        after = _require_bounded_integer(
            arguments.get("after", context_lines),
            field_name="after",
            minimum=0,
            maximum=MAX_GREP_CONTEXT_LINES,
        )
        max_per_file = _require_bounded_integer(
            arguments.get("max_matches_per_file", 100),
            field_name="max_matches_per_file",
            minimum=1,
            maximum=100,
        )
        raw_limit = arguments.get("max_total_results", arguments.get("max_results", 200))
        max_total = _require_bounded_integer(
            raw_limit,
            field_name="max_total_results",
            minimum=1,
            maximum=1000,
        )
        root = _resolve_path(
            context,
            raw_path,
            must_exist=True,
            operation=FilesystemAccessOperation.SEARCH,
        )
        _track_primary_workspace_path(context, root)
        selector = _WorkspaceFileSelector(
            context,
            root,
            include_globs=include_globs,
            exclude_globs=exclude_globs,
        )
        selection = await run_blocking(selector.select_files, max_files=MAX_GREP_SCANNED_FILES)
        flags = 0 if case_sensitive else re.IGNORECASE
        pattern: re.Pattern[str] | None = None
        if not fixed_strings:
            try:
                pattern = re.compile(query, flags)
            except re.error as error:
                raise ToolError(f"invalid regular expression: {error}") from error

        def matches_line(line: str) -> bool:
            if fixed_strings:
                if case_sensitive:
                    return query in line
                return query.casefold() in line.casefold()
            assert pattern is not None
            return pattern.search(line) is not None

        def search() -> tuple[list[str], Path | None, int, bool, int, int]:
            rendered: list[str] = []
            last_matched_path: Path | None = None
            total_matches = 0
            result_limited = selection.scan_limited
            files_matched = 0
            unreadable_files = 0
            for path in selection.files:
                try:
                    if path.stat().st_size > MAX_GREP_FILE_BYTES:
                        continue
                    lines = path.read_text(encoding="utf-8").splitlines()
                except (OSError, UnicodeError):
                    unreadable_files += 1
                    continue
                matching_lines = [
                    line_number
                    for line_number, line in enumerate(lines, start=1)
                    if matches_line(line)
                ][:max_per_file]
                if not matching_lines:
                    continue
                last_matched_path = path
                files_matched += 1
                if names_only:
                    rendered.append(_display_path(context, path))
                    total_matches += 1
                else:
                    for line_number in matching_lines:
                        if total_matches >= max_total:
                            result_limited = True
                            break
                        start = max(1, line_number - before)
                        end = min(len(lines), line_number + after)
                        for current in range(start, end + 1):
                            rendered.append(
                                f"{_display_path(context, path)}:{current}:{lines[current - 1]}"
                            )
                        total_matches += 1
                    if total_matches >= max_total:
                        result_limited = True
                if total_matches >= max_total:
                    break
            return (
                rendered,
                last_matched_path,
                total_matches,
                result_limited,
                files_matched,
                unreadable_files,
            )

        (
            matches,
            last_matched_path,
            total_matches,
            result_limited,
            files_matched,
            unreadable_files,
        ) = await run_blocking(search)
        if last_matched_path is not None:
            _track_primary_workspace_path(context, last_matched_path)
        content, byte_limited = _safe_bounded_output("\n".join(matches), context)
        return ToolResult(
            content,
            metadata={
                "count": total_matches,
                "files_matched": files_matched,
                "scanned_files": len(selection.files),
                "unreadable_files": unreadable_files,
                "scan_limited": selection.scan_limited,
                "result_limited": result_limited,
                "byte_limited": byte_limited,
                "names_only": names_only,
            },
        )


__all__ = ["GrepTool"]
