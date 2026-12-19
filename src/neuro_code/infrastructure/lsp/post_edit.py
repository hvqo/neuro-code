"""Optional, workspace-bound feedback for successful edits."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import replace
from pathlib import Path

from neuro_code.application.ports.lsp import LspOperationResult
from neuro_code.domain.tools import ToolResult
from neuro_code.shared.redaction import redact_sensitive_text

_MAX_FILES = 5
_MAX_ITEMS = 10
_BUDGET_SECONDS = 1.8
_ABSOLUTE = re.compile(r"(?i)(?:file://|[a-z]:[\\/]|\\\\|(?<!\w)~/|(?<!\w)/)[^\n]*")


class PostEditDiagnosticsCollector:
    """One deadline per mutation, including server startup and all documents."""

    def __init__(
        self,
        root: Path,
        extensions: frozenset[str],
        refresh: Callable[[Path, str | None], Awaitable[LspOperationResult | None]],
        redaction_values: tuple[str, ...],
    ) -> None:
        self._root = root
        self._extensions = extensions
        self._refresh = refresh
        self._secrets = redaction_values
        self._pending: set[asyncio.Task[None]] = set()

    async def close(self) -> None:
        if self._pending:
            await asyncio.gather(*self._pending, return_exceptions=True)

    async def attach(
        self, result: ToolResult, cwd: Path, paths: Iterable[Path], *, content: str | None = None
    ) -> ToolResult:
        if result.is_error or cwd != self._root or not self._extensions:
            return result
        targets: dict[Path, None] = {}
        for path in paths:
            if (
                path.suffix.casefold() in self._extensions
                and path.is_relative_to(cwd)
                and ".." not in path.parts
            ):
                targets[path] = None
                if len(targets) == _MAX_FILES:
                    break
        if not targets:
            return result
        blocks: list[str] = []

        async def collect() -> None:
            for path in targets:
                try:
                    reply = await self._refresh(path, content)
                    if reply and (block := self._format(path, reply)):
                        blocks.append(block)
                except Exception:
                    # Never turn a committed write into a failed tool call.
                    continue

        # wait_for would also wait for cancelled initialization to reap its
        # subprocess. Keep ownership of cleanup until the binding closes.
        task = asyncio.create_task(collect())
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)
        try:
            await asyncio.wait({task}, timeout=_BUDGET_SECONDS)
        finally:
            if not task.done():
                task.cancel()
        if not blocks:
            return result
        return replace(result, content="\n\n".join([result.content, *blocks]))

    def _safe(self, text: str) -> str:
        clean = redact_sensitive_text(text, explicit_values=self._secrets)
        clean = _ABSOLUTE.sub("[path]", clean)
        return " ".join(clean.split())[:300]

    def _format(self, path: Path, reply: LspOperationResult) -> str:
        entries: list[tuple[int, int, int, str]] = []
        diagnostics = reply.payload.get("diagnostics")
        if not isinstance(diagnostics, list):
            return ""
        for item in diagnostics:
            if not isinstance(item, dict) or item.get("severity") not in (1, 2):
                continue
            start = item["range"]["start"]
            entries.append((item["severity"], start["line"], start["column"], item["message"]))
        if not entries:
            return ""
        entries.sort()
        errors = sum(entry[0] == 1 for entry in entries)
        warnings = len(entries) - errors
        relative = path.relative_to(self._root).as_posix()
        label = redact_sensitive_text(relative, explicit_values=self._secrets)
        label = " ".join(label.split())[:300]
        server = self._safe(str(reply.payload["server"]))
        lines = [
            f"[LSP Diagnostics ({errors} error{'s' if errors != 1 else ''}, {warnings} warning{'s' if warnings != 1 else ''})]"
        ]
        for severity, line, column, message in entries[:_MAX_ITEMS]:
            level = "error" if severity == 1 else "warning"
            lines.append(f"- {label}:{line}:{column} [{level}] {self._safe(message)} ({server})")
        if len(entries) > _MAX_ITEMS:
            lines.append(f"... and {len(entries) - _MAX_ITEMS} more")
        return "\n".join(lines)
