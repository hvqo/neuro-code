"""Workspace mutation tool adapters.

This module owns structured patch parsing/application, exact result-adoption
writes, and search/replace mutation. Every operation uses the shared
filesystem-security target policy; there is no second write boundary here.

工作区修改工具适配器. 本模块拥有结构化补丁解析/应用、精确结果采纳写入
以及 search/replace 修改; 所有操作都使用统一文件系统安全边界.
"""

from __future__ import annotations

import difflib
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from neuro_code.application.ports.client_filesystem import ClientFileSystem
from neuro_code.application.ports.tools import ToolContext
from neuro_code.application.ports.workspace import (
    FilesystemAccessOperation,
    FilesystemAccessPlan,
    FilesystemTargetRequest,
)
from neuro_code.domain.sandbox.models import SandboxProfile
from neuro_code.domain.tools import ToolDefinition, ToolResult
from neuro_code.infrastructure.lsp.post_edit import PostEditDiagnosticsCollector
from neuro_code.infrastructure.tools.filesystem_security import (
    _display_path,
    _ensure_no_link_components,
    _is_primary_workspace_path,
    _prepare_local_targets,
    _require_bool,
    _require_string,
    _resolve_path,
)
from neuro_code.shared.async_utils import run_blocking
from neuro_code.shared.errors import ToolError
from neuro_code.shared.redaction import redact_sensitive_text

MAX_APPLY_PATCH_BYTES = 2 * 1024 * 1024
MAX_APPLY_PATCH_FILE_BYTES = 8 * 1024 * 1024

MatchMode = Literal["exact", "trimmed_eol", "indented"]
_MATCH_MODE_RANK: dict[MatchMode, int] = {
    "exact": 0,
    "trimmed_eol": 1,
    "indented": 2,
}
_MAX_AMBIGUOUS_LINES = 5
_DIAGNOSTIC_CONTEXT_RADIUS = 5
_DIAGNOSTIC_MAX_LINES = 20
_DIAGNOSTIC_MAX_LINE_CHARS = 200
_DIAGNOSTIC_MAX_BYTES = 2048
_DIAGNOSTIC_SCAN_LINE_LIMIT = 4000

_PATCH_HEADER_PREFIXES = (
    "*** Add File: ",
    "*** Update File: ",
    "*** Delete File: ",
)
_PATCH_HUNK_HEADER = re.compile(r"^(?:@@|@@(?: -(\d+)(?:,\d+)?)?(?: \+\d+(?:,\d+)?)? @@(?:.*))$")


@dataclass(frozen=True, slots=True)
class _PatchHunk:
    old_start: int | None
    lines: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _PatchOperation:
    kind: str
    path: str
    move_to: str | None = None
    add_lines: tuple[str, ...] = ()
    hunks: tuple[_PatchHunk, ...] = ()


def _patch_path(header: str, prefix: str) -> str:
    path = header[len(prefix) :].strip()
    if not path or "\x00" in path:
        raise ToolError("patch file path must be a non-empty text path")
    return path


def _parse_patch_hunk_header(header: str) -> int | None:
    match = _PATCH_HUNK_HEADER.match(header)
    if match is None:
        raise ToolError("malformed patch hunk header")
    raw_start = match.group(1)
    return int(raw_start) if raw_start is not None else None


def _parse_patch(patch: str) -> tuple[_PatchOperation, ...]:
    if len(patch.encode("utf-8")) > MAX_APPLY_PATCH_BYTES:
        raise ToolError(f"patch must be at most {MAX_APPLY_PATCH_BYTES} bytes")
    lines = patch.splitlines()
    if len(lines) < 2 or lines[0].strip() != "*** Begin Patch":
        raise ToolError("patch must start with *** Begin Patch")
    if "*** End Patch" not in lines:
        raise ToolError("patch must end with *** End Patch")
    operations: list[_PatchOperation] = []
    index = 1
    while index < len(lines):
        header = lines[index]
        if header == "*** End Patch":
            if any(line.strip() for line in lines[index + 1 :]):
                raise ToolError("unexpected content after *** End Patch")
            break
        prefix = next((value for value in _PATCH_HEADER_PREFIXES if header.startswith(value)), None)
        if prefix is None:
            raise ToolError(f"unexpected patch line {index + 1}")
        path = _patch_path(header, prefix)
        kind = prefix.removeprefix("*** ").removesuffix(" File: ").lower()
        index += 1
        if kind == "add":
            added: list[str] = []
            while index < len(lines) and not lines[index].startswith("*** "):
                line = lines[index]
                if not line.startswith("+"):
                    raise ToolError(f"add-file content line {index + 1} must start with +")
                added.append(line[1:])
                index += 1
            operations.append(_PatchOperation("add", path, add_lines=tuple(added)))
            continue
        if kind == "delete":
            if index < len(lines) and not lines[index].startswith("*** "):
                raise ToolError(f"delete-file operation at line {index + 1} has unexpected content")
            operations.append(_PatchOperation("delete", path))
            continue

        move_to: str | None = None
        if index < len(lines) and lines[index].startswith("*** Move to: "):
            move_to = _patch_path(lines[index], "*** Move to: ")
            index += 1
        hunks: list[_PatchHunk] = []
        while index < len(lines) and not lines[index].startswith("*** "):
            header_line = lines[index]
            if not header_line.startswith("@@"):
                raise ToolError(f"update-file content at line {index + 1} must start with @@")
            old_start = _parse_patch_hunk_header(header_line)
            index += 1
            hunk_lines: list[str] = []
            while (
                index < len(lines)
                and not lines[index].startswith("@@")
                and not lines[index].startswith("*** ")
            ):
                hunk_line = lines[index]
                if hunk_line == "\\ No newline at end of file":
                    index += 1
                    continue
                if not hunk_line or hunk_line[0] not in " +-":
                    raise ToolError(f"malformed patch hunk line {index + 1}")
                hunk_lines.append(hunk_line)
                index += 1
            if not hunk_lines:
                raise ToolError(f"patch hunk at line {index + 1} must not be empty")
            hunks.append(_PatchHunk(old_start, tuple(hunk_lines)))
        if not hunks and move_to is None:
            raise ToolError(f"update operation for {path!r} has no hunks")
        operations.append(_PatchOperation("update", path, move_to=move_to, hunks=tuple(hunks)))
    if not operations:
        raise ToolError("patch must contain at least one file operation")
    return tuple(operations)


def _strip_trailing_ws(line: str) -> str:
    return line.rstrip(" \t")


def _common_indent(lines: Sequence[str]) -> str | None:
    indents: list[str] = []
    for line in lines:
        stripped = line.lstrip(" \t")
        if stripped:
            indents.append(line[: len(line) - len(stripped)])
    if not indents:
        return None
    return os.path.commonprefix(indents)


def _dedent_trimmed(lines: Sequence[str], indent: str) -> tuple[str, ...]:
    prefix_len = len(indent)
    return tuple(
        _strip_trailing_ws(line[prefix_len:]) if line.lstrip(" \t") else "" for line in lines
    )


def _reindent_lines(
    lines: Sequence[str],
    *,
    old_indent: str,
    target_indent: str,
) -> tuple[str, ...]:
    if all(not line.lstrip(" \t") or line.startswith(old_indent) for line in lines):
        base_indent = old_indent
    else:
        base_indent = _common_indent(lines) or ""
    prefix_len = len(base_indent)
    return tuple(
        f"{target_indent}{line[prefix_len:]}" if line.lstrip(" \t") else "" for line in lines
    )


def _merge_match_mode(current: MatchMode, candidate: MatchMode) -> MatchMode:
    return candidate if _MATCH_MODE_RANK[candidate] > _MATCH_MODE_RANK[current] else current


def _format_line_list(lines: Sequence[int], *, total_count: int) -> str:
    shown = lines[:_MAX_AMBIGUOUS_LINES]
    rendered = ", ".join(str(line_number) for line_number in shown)
    if total_count > len(shown):
        return f"lines {rendered} (and {total_count - len(shown)} more)"
    return f"lines {rendered}"


def _exact_match_line_numbers(
    text: str, needle: str, *, limit: int = _MAX_AMBIGUOUS_LINES
) -> list[int]:
    lines: list[int] = []
    start = 0
    while len(lines) < limit:
        position = text.find(needle, start)
        if position == -1:
            break
        lines.append(text.count("\n", 0, position) + 1)
        start = position + len(needle)
    return lines


def _closest_candidate_line(
    file_lines: Sequence[str],
    needle_lines: Sequence[str],
    *,
    preferred_offset: int | None = None,
) -> int:
    if not file_lines:
        return 0
    default_offset = (
        min(max(preferred_offset, 0), len(file_lines) - 1) if preferred_offset is not None else 0
    )
    needle_norm = [line.strip() for line in needle_lines]
    non_blank_indices = [index for index, text in enumerate(needle_norm) if text]
    if not non_blank_indices:
        return default_offset

    file_norm = [line.strip() for line in file_lines]
    needle_positions: dict[str, list[int]] = {}
    for index in non_blank_indices:
        needle_positions.setdefault(needle_norm[index], []).append(index)

    first_anchor_idx = non_blank_indices[0]
    last_anchor_idx = non_blank_indices[-1]
    first_anchor = needle_norm[first_anchor_idx]
    last_anchor = needle_norm[last_anchor_idx]

    candidate_starts: set[int] = set()
    for file_index, text in enumerate(file_norm):
        if text in needle_positions:
            for needle_index in needle_positions[text]:
                candidate_starts.add(max(0, file_index - needle_index))

    if candidate_starts:
        window_len = max(1, len(needle_norm))
        best_start = default_offset
        best_score: tuple[int, int, int, int] = (-1, -1, -1, -1)
        for start in sorted(candidate_starts):
            matched_count = 0
            longest_run = 0
            current_run = 0
            anchor_hits = 0
            for offset in range(window_len):
                file_index = start + offset
                if file_index >= len(file_norm):
                    break
                if needle_norm[offset] and file_norm[file_index] == needle_norm[offset]:
                    matched_count += 1
                    current_run += 1
                    longest_run = max(longest_run, current_run)
                    if offset in (first_anchor_idx, last_anchor_idx):
                        anchor_hits += 1
                else:
                    current_run = 0
            distance_penalty = -abs(start - default_offset)
            score = (longest_run, matched_count, anchor_hits, distance_penalty)
            if score > best_score:
                best_score = score
                best_start = start
        return best_start

    # Fall back to fuzzy similarity against the first/last non-blank anchor line.
    best_ratio = 0.0
    best_index = default_offset
    scan_limit = min(len(file_norm), _DIAGNOSTIC_SCAN_LINE_LIMIT)
    for file_index in range(scan_limit):
        candidate_text = file_norm[file_index]
        if not candidate_text:
            continue
        ratio = difflib.SequenceMatcher(None, first_anchor, candidate_text).ratio()
        if last_anchor != first_anchor:
            last_ratio = difflib.SequenceMatcher(None, last_anchor, candidate_text).ratio()
            if last_ratio > ratio:
                ratio = last_ratio
        if ratio > best_ratio:
            best_ratio = ratio
            best_index = file_index
    return best_index if best_ratio >= 0.45 else default_offset


def _format_no_match_diagnostic(
    file_lines: Sequence[str],
    needle_lines: Sequence[str],
    *,
    preferred_offset: int | None = None,
    redaction_values: tuple[str, ...] = (),
) -> str:
    if not file_lines:
        return "(target file is empty)"
    best = _closest_candidate_line(file_lines, needle_lines, preferred_offset=preferred_offset)
    start = max(0, best - _DIAGNOSTIC_CONTEXT_RADIUS)
    span = max(1, min(len(needle_lines), _DIAGNOSTIC_MAX_LINES - 2 * _DIAGNOSTIC_CONTEXT_RADIUS))
    end = min(len(file_lines), best + span + _DIAGNOSTIC_CONTEXT_RADIUS)
    end = min(end, start + _DIAGNOSTIC_MAX_LINES)
    rendered_lines = [f"Closest candidate near line {best + 1}:"]
    for index in range(start, end):
        line_text = file_lines[index]
        if len(line_text) > _DIAGNOSTIC_MAX_LINE_CHARS:
            line_text = f"{line_text[: _DIAGNOSTIC_MAX_LINE_CHARS - 1]}…"
        rendered_lines.append(f"{index + 1:>4} | {line_text}")
    snippet = redact_sensitive_text("\n".join(rendered_lines), explicit_values=redaction_values)
    encoded = snippet.encode("utf-8")
    if len(encoded) > _DIAGNOSTIC_MAX_BYTES:
        clipped = encoded[:_DIAGNOSTIC_MAX_BYTES].decode("utf-8", errors="ignore").rstrip()
        return f"{clipped}\n... [diagnostic truncated]"
    return snippet


def _find_tiered_line_match(
    current: Sequence[str],
    old_lines: tuple[str, ...],
    new_lines: tuple[str, ...],
    *,
    check_exact: bool,
    expected_offset: int | None,
    ambiguous_prefix: str,
    not_found_prefix: str,
    redaction_values: tuple[str, ...],
) -> tuple[int, tuple[str, ...], MatchMode]:
    window_len = len(old_lines)
    max_start = len(current) - window_len + 1

    if check_exact and max_start > 0:
        if (
            expected_offset is not None
            and 0 <= expected_offset < max_start
            and tuple(current[expected_offset : expected_offset + window_len]) == old_lines
        ):
            return expected_offset, new_lines, "exact"
        exact_matches = [
            offset
            for offset in range(max_start)
            if tuple(current[offset : offset + window_len]) == old_lines
        ]
        if len(exact_matches) == 1:
            return exact_matches[0], new_lines, "exact"
        if len(exact_matches) > 1:
            lines_summary = _format_line_list(
                [offset + 1 for offset in exact_matches],
                total_count=len(exact_matches),
            )
            raise ToolError(
                f"{ambiguous_prefix} ({len(exact_matches)} exact matches at {lines_summary}); "
                "include more surrounding context"
            )

    if max_start > 0 and any(line.strip() for line in old_lines):
        trimmed_old = tuple(_strip_trailing_ws(line) for line in old_lines)
        trimmed_matches = [
            offset
            for offset in range(max_start)
            if tuple(_strip_trailing_ws(line) for line in current[offset : offset + window_len])
            == trimmed_old
        ]
        if len(trimmed_matches) == 1:
            return trimmed_matches[0], new_lines, "trimmed_eol"
        if len(trimmed_matches) > 1:
            lines_summary = _format_line_list(
                [offset + 1 for offset in trimmed_matches],
                total_count=len(trimmed_matches),
            )
            raise ToolError(
                f"{ambiguous_prefix} ({len(trimmed_matches)} matches after trimming trailing "
                f"whitespace at {lines_summary}); include more surrounding context"
            )

        old_indent = _common_indent(old_lines)
        if old_indent is not None:
            dedented_old = _dedent_trimmed(old_lines, old_indent)
            indented_matches: list[tuple[int, str]] = []
            for offset in range(max_start):
                window = current[offset : offset + window_len]
                target_indent = _common_indent(window)
                if (
                    target_indent is not None
                    and _dedent_trimmed(window, target_indent) == dedented_old
                ):
                    indented_matches.append((offset, target_indent))
            if len(indented_matches) == 1:
                matched_offset, target_indent = indented_matches[0]
                reindented = _reindent_lines(
                    new_lines,
                    old_indent=old_indent,
                    target_indent=target_indent,
                )
                return matched_offset, reindented, "indented"
            if len(indented_matches) > 1:
                lines_summary = _format_line_list(
                    [offset + 1 for offset, _ in indented_matches],
                    total_count=len(indented_matches),
                )
                raise ToolError(
                    f"{ambiguous_prefix} ({len(indented_matches)} matches after indentation "
                    f"normalization at {lines_summary}); include more surrounding context"
                )

    diagnostic = _format_no_match_diagnostic(
        current,
        old_lines,
        preferred_offset=expected_offset,
        redaction_values=redaction_values,
    )
    raise ToolError(f"{not_found_prefix}\n{diagnostic}")


def _split_replacement_lines(old: str, new: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    old_norm = old.replace("\r\n", "\n")
    new_norm = new.replace("\r\n", "\n")
    if old_norm.endswith("\n"):
        old_lines = tuple(old_norm[:-1].split("\n"))
        if new_norm == "":
            new_lines: tuple[str, ...] = ()
        elif new_norm.endswith("\n"):
            new_lines = tuple(new_norm[:-1].split("\n"))
        else:
            new_lines = tuple(new_norm.split("\n"))
    else:
        old_lines = tuple(old_norm.split("\n"))
        new_lines = tuple(new_norm.split("\n"))
    return old_lines, new_lines


def _search_replace_text(
    original: str,
    old: str,
    new: str,
    *,
    replace_all: bool,
    redaction_values: tuple[str, ...] = (),
) -> tuple[str, int, MatchMode]:
    count = original.count(old)
    if count >= 1:
        if count > 1 and not replace_all:
            match_lines = _exact_match_line_numbers(original, old)
            lines_summary = _format_line_list(match_lines, total_count=count)
            raise ToolError(
                f"old text is ambiguous: found {count} occurrences at {lines_summary}; "
                "include more surrounding context or set replace_all=true"
            )
        effective_new = (
            new.replace("\n", "\r\n")
            if "\r\n" in original and "\r\n" not in new and "\n" in new
            else new
        )
        updated = (
            original.replace(old, effective_new)
            if replace_all
            else original.replace(old, effective_new, 1)
        )
        return updated, (count if replace_all else 1), "exact"

    newline = "\r\n" if "\r\n" in original else "\n"
    original_lines = original.splitlines()
    had_final_newline = original.endswith(("\n", "\r"))
    old_lines, new_lines = _split_replacement_lines(old, new)
    offset, replacement_lines, match_mode = _find_tiered_line_match(
        original_lines,
        old_lines,
        new_lines,
        check_exact=False,
        expected_offset=None,
        ambiguous_prefix="old text is ambiguous",
        not_found_prefix="old text was not found",
        redaction_values=redaction_values,
    )
    updated_lines = [
        *original_lines[:offset],
        *replacement_lines,
        *original_lines[offset + len(old_lines) :],
    ]
    rendered = newline.join(updated_lines)
    if had_final_newline and (rendered or updated_lines):
        rendered += newline
    return rendered, 1, match_mode


def _apply_patch_hunks(
    original: str,
    hunks: tuple[_PatchHunk, ...],
    *,
    redaction_values: tuple[str, ...] = (),
) -> tuple[str, MatchMode]:
    if len(original.encode("utf-8")) > MAX_APPLY_PATCH_FILE_BYTES:
        raise ToolError(f"target file exceeds {MAX_APPLY_PATCH_FILE_BYTES} bytes")
    newline = "\r\n" if "\r\n" in original else "\n"
    original_lines = original.splitlines()
    had_final_newline = original.endswith(("\n", "\r"))
    current = list(original_lines)
    overall_mode: MatchMode = "exact"
    for hunk in hunks:
        old_lines = tuple(line[1:] for line in hunk.lines if line[0] in " -")
        new_lines = tuple(line[1:] for line in hunk.lines if line[0] in " +")
        if not old_lines:
            # A hunk containing only ``+`` lines is a valid insertion.  When an
            # explicit line index is supplied, validate it strictly against the
            # current file length instead of silently clamping out-of-range
            # offsets.
            expected = 0 if hunk.old_start is None else hunk.old_start
            if expected < 0 or expected > len(current):
                raise ToolError("patch hunk insertion point is outside the current file")
            current[expected:expected] = new_lines
            continue
        expected_offset = (
            min(max(hunk.old_start - 1, 0), len(current)) if hunk.old_start is not None else None
        )
        offset, replacement_lines, hunk_mode = _find_tiered_line_match(
            current,
            old_lines,
            new_lines,
            check_exact=True,
            expected_offset=expected_offset,
            ambiguous_prefix="patch hunk does not match uniquely (ambiguous)",
            not_found_prefix="patch hunk does not match the current file",
            redaction_values=redaction_values,
        )
        overall_mode = _merge_match_mode(overall_mode, hunk_mode)
        current[offset : offset + len(old_lines)] = replacement_lines
    rendered = newline.join(current)
    return rendered + (newline if had_final_newline else ""), overall_mode


def _add_file_content(lines: tuple[str, ...]) -> str:
    return "\n".join(lines) + ("\n" if lines else "")


class ApplyPatchTool:
    """Apply a validated multi-file patch as one local filesystem mutation."""

    post_edit: PostEditDiagnosticsCollector | None = None

    definition = ToolDefinition(
        name="apply_patch",
        description=(
            "Apply a structured workspace patch that may add, update, delete, or move files. "
            "Use it for structural, multi-hunk, or multi-file edits; use search_replace only "
            "for one known exact replacement. Patch content is validated before any write and "
            "missing parent directories are created automatically for added or moved files.\n"
            "Required patch format:\n"
            "*** Begin Patch\n"
            "*** Add File: path/to/new.py\n"
            "+line 1\n"
            "*** Update File: path/to/existing.py\n"
            "*** Move to: path/to/renamed.py\n"
            "@@\n"
            " unchanged context line\n"
            "-removed line\n"
            "+added line\n"
            "*** Delete File: path/to/old.py\n"
            "*** End Patch"
        ),
        input_schema={
            "type": "object",
            "properties": {"patch": {"type": "string"}},
            "required": ["patch"],
            "additionalProperties": False,
        },
    )
    side_effecting = True

    def prepare_filesystem_targets(
        self,
        arguments: Mapping[str, Any],
        context: ToolContext,
        /,
    ) -> FilesystemAccessPlan | None:
        patch = _require_string(arguments, "patch")
        operations = _parse_patch(patch)
        requests: list[FilesystemTargetRequest] = []
        for operation in operations:
            if operation.kind == "add":
                access_operation = FilesystemAccessOperation.CREATE
                must_exist = False
            elif operation.kind == "delete":
                access_operation = FilesystemAccessOperation.DELETE
                must_exist = True
            elif operation.move_to is not None:
                access_operation = FilesystemAccessOperation.MOVE
                must_exist = True
            else:
                access_operation = FilesystemAccessOperation.UPDATE
                must_exist = True
            requests.append(
                FilesystemTargetRequest(
                    operation.path,
                    access_operation,
                    must_exist=must_exist,
                )
            )
            if operation.move_to is not None:
                requests.append(
                    FilesystemTargetRequest(
                        operation.move_to,
                        FilesystemAccessOperation.MOVE,
                        must_exist=False,
                    )
                )
        return _prepare_local_targets("apply_patch", context, tuple(requests))

    def workspace_target_paths(self, arguments: Mapping[str, Any]) -> tuple[str, ...]:
        """Return patch source and destination paths without touching the workspace."""

        patch = arguments.get("patch")
        if not isinstance(patch, str):
            return ()
        try:
            operations = _parse_patch(patch)
        except ToolError:
            return ()
        paths: list[str] = []
        for operation in operations:
            paths.append(operation.path)
            if operation.move_to is not None:
                paths.append(operation.move_to)
        return tuple(dict.fromkeys(paths))

    async def execute(self, arguments: Mapping[str, Any], context: ToolContext) -> ToolResult:
        patch = _require_string(arguments, "patch")
        operations = _parse_patch(patch)
        if not context.sandbox_profile.workspace_writable:
            raise ToolError(
                f"sandbox profile {context.sandbox_profile.value!r} prohibits workspace edits"
            )
        resolved = self._resolve_operations(operations, context)
        preflight = self._instruction_preflight(resolved, context)
        if preflight is not None:
            path, instructions_text = preflight
            return ToolResult(
                "I discovered project instructions in the target directory "
                f"that you haven't seen yet ({_display_path(context, path)}). "
                "Please review them before proceeding with the write. "
                "Re-issue the command if you wish to proceed.\n\n" + instructions_text,
                is_error=True,
                metadata={"preflight": "new_instructions", "path": str(path)},
            )
        client = context.client_file_system
        if client is not None:
            return await self._execute_client(resolved, client, context)
        result = await run_blocking(self._execute_local, resolved, context)
        if self.post_edit is None:
            return result
        paths = (
            destination or source for op, source, destination in resolved if op.kind != "delete"
        )
        return await self.post_edit.attach(result, context.cwd, paths)

    def _resolve_operations(
        self,
        operations: tuple[_PatchOperation, ...],
        context: ToolContext,
    ) -> tuple[tuple[_PatchOperation, Path, Path | None], ...]:
        resolved: list[tuple[_PatchOperation, Path, Path | None]] = []
        occupied: set[Path] = set()
        target_index = 0
        for operation in operations:
            _ensure_no_link_components(context, operation.path)
            if operation.kind == "add":
                access_operation = FilesystemAccessOperation.CREATE
                must_exist = False
            elif operation.kind == "delete":
                access_operation = FilesystemAccessOperation.DELETE
                must_exist = True
            elif operation.move_to is not None:
                access_operation = FilesystemAccessOperation.MOVE
                must_exist = True
            else:
                access_operation = FilesystemAccessOperation.UPDATE
                must_exist = True
            source = _resolve_path(
                context,
                operation.path,
                must_exist=must_exist and context.client_file_system is None,
                operation=access_operation,
                target_index=target_index,
            )
            target_index += 1
            destination: Path | None = None
            if operation.move_to is not None:
                _ensure_no_link_components(context, operation.move_to)
                destination = _resolve_path(
                    context,
                    operation.move_to,
                    must_exist=False,
                    operation=FilesystemAccessOperation.MOVE,
                    target_index=target_index,
                )
                target_index += 1
            targets = (source, destination) if destination is not None else (source,)
            for target in targets:
                if target is None or target in occupied:
                    raise ToolError("patch contains duplicate or overlapping file targets")
                occupied.add(target)
                if (
                    not _is_primary_workspace_path(context, target)
                    and context.sandbox_profile is not SandboxProfile.OFF
                ):
                    raise ToolError(
                        "sandboxed sessions permit only read access to additional workspace directories"
                    )
                if context.client_file_system is None:
                    allow_missing_parent = operation.kind == "add" or (
                        destination is not None and target == destination
                    )
                    if target.parent.exists():
                        if not target.parent.is_dir():
                            raise ToolError(
                                f"patch target parent is not a directory: {target.parent}"
                            )
                    elif not allow_missing_parent:
                        raise ToolError(f"patch target parent is not a directory: {target.parent}")
                    else:
                        ancestor = target.parent
                        while not ancestor.exists() and ancestor != ancestor.parent:
                            ancestor = ancestor.parent
                        if ancestor.exists() and not ancestor.is_dir():
                            raise ToolError(f"patch target parent is not a directory: {ancestor}")
            if operation.kind == "add":
                if context.client_file_system is None and source.exists():
                    raise ToolError(f"cannot add existing file: {_display_path(context, source)}")
            elif context.client_file_system is None and not source.is_file():
                raise ToolError(f"patch source is not a file: {_display_path(context, source)}")
            if (
                destination is not None
                and context.client_file_system is None
                and destination.exists()
            ):
                raise ToolError(
                    f"move destination already exists: {_display_path(context, destination)}"
                )
            resolved.append((operation, source, destination))
        return tuple(resolved)

    @staticmethod
    def _instruction_preflight(
        operations: tuple[tuple[_PatchOperation, Path, Path | None], ...],
        context: ToolContext,
    ) -> tuple[Path, str] | None:
        if context.instruction_tracker is None:
            return None
        checked: set[Path] = set()
        for _operation, source, destination in operations:
            for path in (source, destination):
                if path is None or path in checked or not _is_primary_workspace_path(context, path):
                    continue
                checked.add(path)
                discovered = context.instruction_tracker.check_path_for_write(path)
                if discovered is not None:
                    return path, discovered.model_context_text()
        return None

    async def _execute_client(
        self,
        operations: tuple[tuple[_PatchOperation, Path, Path | None], ...],
        client: ClientFileSystem,
        context: ToolContext,
    ) -> ToolResult:
        if not (client.supports_read and client.supports_write):
            raise ToolError("ACP client does not support patch text-file reads and writes")
        if (
            len(operations) != 1
            or operations[0][0].kind != "update"
            or operations[0][2] is not None
        ):
            raise ToolError(
                "ACP delegated filesystem supports only one-file update patches; "
                "add/delete/move and multi-file transactions are unavailable"
            )
        operation, path, _destination = operations[0]
        try:
            original = await client.read_text_file(path)
        except Exception as error:
            raise ToolError("ACP client could not read the patch target") from error
        updated, match_mode = _apply_patch_hunks(
            original,
            operation.hunks,
            redaction_values=context.redaction_values,
        )
        try:
            await client.write_text_file(path, updated)
        except Exception as error:
            raise ToolError("ACP client could not write the patch target") from error
        result = ToolResult(
            f"updated {_display_path(context, path)} (match_mode={match_mode})",
            metadata={
                "changed_files": [_display_path(context, path)],
                "added_files": [],
                "deleted_files": [],
                "moved_files": [],
                "hunks_applied": len(operation.hunks),
                "match_mode": match_mode,
                "client_delegated": True,
                "truncated": False,
            },
        )
        if self.post_edit is None:
            return result
        return await self.post_edit.attach(result, context.cwd, (path,), content=updated)

    @staticmethod
    def _execute_local(
        operations: tuple[tuple[_PatchOperation, Path, Path | None], ...],
        context: ToolContext,
    ) -> ToolResult:
        originals: dict[Path, bytes | None] = {}
        modes: dict[Path, int] = {}
        prepared: dict[Path, tuple[bytes, int]] = {}
        changed: list[str] = []
        added: list[str] = []
        deleted: list[str] = []
        moved: list[dict[str, str]] = []
        hunks_applied = 0
        overall_match_mode: MatchMode = "exact"
        affected: set[Path] = set()
        for operation, source, destination in operations:
            affected.add(source)
            if destination is not None:
                affected.add(destination)
            if source.exists():
                originals[source] = source.read_bytes()
                modes[source] = source.stat().st_mode
            else:
                originals[source] = None
            if destination is not None:
                originals.setdefault(destination, None)
            if operation.kind == "add":
                added_content = _add_file_content(operation.add_lines)
                prepared[source] = (added_content.encode("utf-8"), 0o100644)
                added.append(_display_path(context, source))
                changed.append(_display_path(context, source))
                continue
            original_bytes = originals[source]
            if original_bytes is None:
                raise ToolError(f"patch source disappeared: {_display_path(context, source)}")
            try:
                original = original_bytes.decode("utf-8")
            except UnicodeDecodeError as error:
                raise ToolError(
                    f"patch source is not UTF-8 text: {_display_path(context, source)}"
                ) from error
            if operation.kind == "delete":
                deleted.append(_display_path(context, source))
                changed.append(_display_path(context, source))
                continue
            updated, file_match_mode = _apply_patch_hunks(
                original,
                operation.hunks,
                redaction_values=context.redaction_values,
            )
            overall_match_mode = _merge_match_mode(overall_match_mode, file_match_mode)
            hunks_applied += len(operation.hunks)
            target = destination or source
            prepared[target] = (updated.encode("utf-8"), modes[source])
            if destination is None:
                changed.append(_display_path(context, source))
            else:
                moved.append(
                    {
                        "from": _display_path(context, source),
                        "to": _display_path(context, destination),
                    }
                )
                deleted.append(_display_path(context, source))
                changed.extend(
                    (_display_path(context, source), _display_path(context, destination))
                )

        temporary_paths: list[Path] = []

        def stage(path: Path, content: bytes, mode: int) -> Path:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=path.parent,
                prefix=f".{path.name}.",
                suffix=".patch.tmp",
                delete=False,
            ) as temporary:
                temporary.write(content)
                temporary.flush()
                os.fsync(temporary.fileno())
                temporary_path = Path(temporary.name)
            os.chmod(temporary_path, mode)
            temporary_paths.append(temporary_path)
            return temporary_path

        staged: dict[Path, Path] = {}
        created_dirs: list[Path] = []
        try:
            for path in prepared:
                missing_parents: list[Path] = []
                parent = path.parent
                while not parent.exists() and parent != parent.parent:
                    missing_parents.append(parent)
                    parent = parent.parent
                for missing_dir in reversed(missing_parents):
                    missing_dir.mkdir(exist_ok=True)
                    created_dirs.append(missing_dir)
            for path, (content, mode) in prepared.items():
                staged[path] = stage(path, content, mode)
            for path, temporary in staged.items():
                os.replace(temporary, path)
            for operation, source, destination in operations:
                if operation.kind == "delete" or destination is not None:
                    source.unlink()
        except BaseException as error:
            rollback_failed: list[str] = []
            for path in affected:
                original_bytes_for_restore = originals.get(path)
                try:
                    if original_bytes_for_restore is None:
                        if path.exists():
                            path.unlink()
                    else:
                        restore = stage(
                            path,
                            original_bytes_for_restore,
                            modes.get(path, 0o100644),
                        )
                        os.replace(restore, path)
                except OSError:
                    rollback_failed.append(_display_path(context, path))
            for created_dir in reversed(created_dirs):
                with suppress(OSError):
                    created_dir.rmdir()
            if rollback_failed:
                failed_list = ", ".join(sorted(set(rollback_failed)))
                raise ToolError(
                    f"patch transaction failed and rollback was incomplete for: {failed_list}"
                ) from error
            raise ToolError("patch transaction failed and was rolled back") from error
        finally:
            for temporary in temporary_paths:
                with suppress(OSError):
                    temporary.unlink()
        return ToolResult(
            f"applied patch to {len(changed)} file change(s) (match_mode={overall_match_mode})",
            metadata={
                "changed_files": list(dict.fromkeys(changed)),
                "added_files": added,
                "deleted_files": deleted,
                "moved_files": moved,
                "hunks_applied": hunks_applied,
                "match_mode": overall_match_mode,
                "truncated": False,
                "client_delegated": False,
            },
        )


class SearchReplaceTool:
    post_edit: PostEditDiagnosticsCollector | None = None

    definition = ToolDefinition(
        name="search_replace",
        description=(
            "Replace a known exact text occurrence in one UTF-8 workspace file atomically. "
            "Use apply_patch for structural, multi-hunk, multi-file, add, delete, or move edits."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old": {"type": "string"},
                "new": {"type": "string"},
                "replace_all": {"type": "boolean", "default": False},
            },
            "required": ["path", "old", "new"],
            "additionalProperties": False,
        },
    )
    side_effecting = True

    def prepare_filesystem_targets(
        self,
        arguments: Mapping[str, Any],
        context: ToolContext,
        /,
    ) -> FilesystemAccessPlan | None:
        requested = _require_string(arguments, "path")
        return _prepare_local_targets(
            "search_replace",
            context,
            (
                FilesystemTargetRequest(
                    requested, FilesystemAccessOperation.UPDATE, must_exist=True
                ),
            ),
        )

    def workspace_target_paths(self, arguments: Mapping[str, Any]) -> tuple[str, ...]:
        path = arguments.get("path")
        return (path,) if isinstance(path, str) and path else ()

    async def execute(self, arguments: Mapping[str, Any], context: ToolContext) -> ToolResult:
        if not context.sandbox_profile.workspace_writable:
            raise ToolError(
                f"sandbox profile {context.sandbox_profile.value!r} prohibits workspace edits"
            )
        client_file_system = context.client_file_system
        requested_path = _require_string(arguments, "path")
        _ensure_no_link_components(context, requested_path)
        path = _resolve_path(
            context,
            requested_path,
            must_exist=client_file_system is None,
            operation=FilesystemAccessOperation.UPDATE,
        )
        old = _require_string(arguments, "old")
        new = arguments.get("new")
        replace_all = arguments.get("replace_all", False)
        if not isinstance(new, str):
            raise ToolError("new must be a string")
        if not isinstance(replace_all, bool):
            raise ToolError("replace_all must be a boolean")
        if client_file_system is None and not path.is_file():
            raise ToolError(f"not a file: {path}")
        if (
            _is_primary_workspace_path(context, path) is False
            and context.sandbox_profile is not SandboxProfile.OFF
        ):
            raise ToolError(
                "sandboxed sessions permit only read access to additional workspace directories"
            )
        if context.instruction_tracker is not None and _is_primary_workspace_path(context, path):
            new_instructions = context.instruction_tracker.check_path_for_write(path)
            if new_instructions is not None:
                instructions_text = new_instructions.model_context_text()
                rel = _display_path(context, path)
                return ToolResult(
                    "I discovered project instructions in the target directory "
                    f"that you haven't seen yet ({rel}). "
                    "Please review them before proceeding with the write. "
                    "Re-issue the command if you wish to proceed.\n\n" + instructions_text,
                    is_error=True,
                    metadata={"path": str(path), "preflight": "new_instructions"},
                )

        async def replace_client_text(file_system: ClientFileSystem) -> tuple[int, MatchMode, str]:
            if not (file_system.supports_read and file_system.supports_write):
                raise ToolError("ACP client does not support text-file replacement")
            original = await file_system.read_text_file(path)
            updated, replaced_count, match_mode = _search_replace_text(
                original,
                old,
                new,
                replace_all=replace_all,
                redaction_values=context.redaction_values,
            )
            await file_system.write_text_file(path, updated)
            return replaced_count, match_mode, updated

        def replace_text() -> tuple[int, MatchMode]:
            raw_bytes = path.read_bytes()
            if len(raw_bytes) > MAX_APPLY_PATCH_FILE_BYTES:
                raise ToolError(f"target file exceeds {MAX_APPLY_PATCH_FILE_BYTES} bytes")
            try:
                original = raw_bytes.decode("utf-8")
            except UnicodeDecodeError as error:
                raise ToolError(f"target file is not UTF-8 text: {path}") from error
            updated, replaced_count, match_mode = _search_replace_text(
                original,
                old,
                new,
                replace_all=replace_all,
                redaction_values=context.redaction_values,
            )
            mode = path.stat().st_mode
            temporary_name: str | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=path.parent,
                    prefix=f".{path.name}.",
                    suffix=".tmp",
                    delete=False,
                ) as temporary:
                    temporary.write(updated.encode("utf-8"))
                    temporary.flush()
                    os.fsync(temporary.fileno())
                    temporary_name = temporary.name
                os.chmod(temporary_name, mode)
                os.replace(temporary_name, path)
            finally:
                if temporary_name is not None and os.path.exists(temporary_name):
                    with suppress(OSError):
                        os.unlink(temporary_name)
            return replaced_count, match_mode

        delegated_content = None
        if client_file_system is None:
            replaced, match_mode = await run_blocking(replace_text)
        else:
            replaced, match_mode, delegated_content = await replace_client_text(client_file_system)
        result = ToolResult(
            f"replaced {replaced} occurrence(s) in {_display_path(context, path)} "
            f"(match_mode={match_mode})",
            metadata={
                "path": str(path),
                "replacements": replaced,
                "match_mode": match_mode,
                "client_delegated": client_file_system is not None,
            },
        )
        if self.post_edit is None:
            return result
        return await self.post_edit.attach(result, context.cwd, (path,), content=delegated_content)


class WriteFileTool:
    """Create a new workspace file or overwrite an existing file atomically."""

    post_edit: PostEditDiagnosticsCollector | None = None

    definition = ToolDefinition(
        name="write_file",
        description=(
            "Create a new UTF-8 workspace file or completely overwrite an existing file "
            "atomically. Missing parent directories are created automatically when "
            "create_parents is true. Use search_replace for targeted local edits and "
            "apply_patch for structural, multi-hunk, multi-file, delete, or move edits."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
                "create_parents": {"type": "boolean", "default": True},
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
    )
    side_effecting = True

    def prepare_filesystem_targets(
        self,
        arguments: Mapping[str, Any],
        context: ToolContext,
        /,
    ) -> FilesystemAccessPlan | None:
        requested = _require_string(arguments, "path")
        plan = _prepare_local_targets(
            "write_file",
            context,
            (
                FilesystemTargetRequest(
                    requested,
                    FilesystemAccessOperation.CREATE,
                    must_exist=False,
                ),
            ),
        )
        if plan is None:
            return None
        if plan.target_at(0).exists:
            return _prepare_local_targets(
                "write_file",
                context,
                (
                    FilesystemTargetRequest(
                        requested,
                        FilesystemAccessOperation.UPDATE,
                        must_exist=True,
                    ),
                ),
            )
        return plan

    def workspace_target_paths(self, arguments: Mapping[str, Any]) -> tuple[str, ...]:
        path = arguments.get("path")
        return (path,) if isinstance(path, str) and path else ()

    async def execute(self, arguments: Mapping[str, Any], context: ToolContext) -> ToolResult:
        if not context.sandbox_profile.workspace_writable:
            raise ToolError(
                f"sandbox profile {context.sandbox_profile.value!r} prohibits workspace edits"
            )
        requested_path = _require_string(arguments, "path")
        content = arguments.get("content")
        if not isinstance(content, str):
            raise ToolError("content must be a string")
        create_parents = _require_bool(arguments, "create_parents", default=True)
        encoded = content.encode("utf-8")
        if len(encoded) > MAX_APPLY_PATCH_FILE_BYTES:
            raise ToolError(f"content exceeds {MAX_APPLY_PATCH_FILE_BYTES} bytes")

        client_file_system = context.client_file_system
        _ensure_no_link_components(
            context,
            requested_path,
            traversal_error_message="write paths must not traverse symlinks or junctions",
            target_error_message="write paths must not target symlinks or junctions",
        )
        planned_operation: FilesystemAccessOperation | None = None
        if client_file_system is None and context.filesystem_access_plan is not None:
            candidate_operation = context.filesystem_access_plan.target_at(0).operation
            if candidate_operation not in {
                FilesystemAccessOperation.CREATE,
                FilesystemAccessOperation.UPDATE,
            }:
                raise ToolError("filesystem execution target plan does not match write_file")
            planned_operation = candidate_operation
        path = _resolve_path(
            context,
            requested_path,
            must_exist=False,
            operation=planned_operation,
        )
        if (
            not _is_primary_workspace_path(context, path)
            and context.sandbox_profile is not SandboxProfile.OFF
        ):
            raise ToolError(
                "sandboxed sessions permit only read access to additional workspace directories"
            )
        if context.instruction_tracker is not None and _is_primary_workspace_path(context, path):
            new_instructions = context.instruction_tracker.check_path_for_write(path)
            if new_instructions is not None:
                instructions_text = new_instructions.model_context_text()
                rel = _display_path(context, path)
                return ToolResult(
                    "I discovered project instructions in the target directory "
                    f"that you haven't seen yet ({rel}). "
                    "Please review them before proceeding with the write. "
                    "Re-issue the command if you wish to proceed.\n\n" + instructions_text,
                    is_error=True,
                    metadata={"path": str(path), "preflight": "new_instructions"},
                )

        display = _display_path(context, path)
        if client_file_system is not None:
            if not client_file_system.supports_write:
                raise ToolError("ACP client does not support text-file writes")
            await client_file_system.write_text_file(path, content)
            result = ToolResult(
                f"wrote {display} ({len(encoded)} bytes)",
                metadata={
                    "path": str(path),
                    "changed_files": [display],
                    "bytes_written": len(encoded),
                    "client_delegated": True,
                },
            )
            if self.post_edit is None:
                return result
            return await self.post_edit.attach(result, context.cwd, (path,), content=content)

        def write_local() -> bool:
            if path.exists() and path.is_dir():
                raise ToolError(f"target is a directory: {path}")
            if path.parent.exists():
                if not path.parent.is_dir():
                    raise ToolError(f"parent path is not a directory: {path.parent}")
            else:
                if not create_parents:
                    raise ToolError(f"parent directory does not exist: {path.parent}")
                ancestor = path.parent
                while not ancestor.exists() and ancestor != ancestor.parent:
                    ancestor = ancestor.parent
                if ancestor.exists() and not ancestor.is_dir():
                    raise ToolError(f"parent path is not a directory: {ancestor}")
                path.parent.mkdir(parents=True, exist_ok=True)
            existed = path.exists()
            mode = path.stat().st_mode if existed else 0o100644
            temporary_name: str | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=path.parent,
                    prefix=f".{path.name}.",
                    suffix=".tmp",
                    delete=False,
                ) as temporary:
                    temporary.write(encoded)
                    temporary.flush()
                    os.fsync(temporary.fileno())
                    temporary_name = temporary.name
                os.chmod(temporary_name, mode)
                os.replace(temporary_name, path)
            finally:
                if temporary_name is not None and os.path.exists(temporary_name):
                    with suppress(OSError):
                        os.unlink(temporary_name)
            return not existed

        created = await run_blocking(write_local)
        action = "created" if created else "wrote"
        result = ToolResult(
            f"{action} {display} ({len(encoded)} bytes)",
            metadata={
                "path": str(path),
                "changed_files": [display],
                "created": created,
                "bytes_written": len(encoded),
                "client_delegated": False,
            },
        )
        if self.post_edit is None:
            return result
        return await self.post_edit.attach(result, context.cwd, (path,))


__all__ = [
    "ApplyPatchTool",
    "SearchReplaceTool",
    "WriteFileTool",
]
