"""Built-in model-invocable read-only subagent tool.

内置可供主模型自主调用的轻量级只读子代理工具.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from time import monotonic
from typing import Any

from neuro_code.application.ports.subagent import (
    DEFAULT_SUBAGENT_TOOL_STEPS,
    MAX_SUBAGENT_FOCUS_PATH_BYTES,
    MAX_SUBAGENT_FOCUS_PATHS,
    MAX_SUBAGENT_TOOL_STEPS,
    SubagentToolController,
    SubagentToolRunResult,
)
from neuro_code.application.ports.tools import ToolContext
from neuro_code.application.ports.workspace import (
    FilesystemAccessOperation,
    FilesystemAccessPlan,
    FilesystemTargetRequest,
)
from neuro_code.domain.conversation.events import AgentEvent, AgentEventKind
from neuro_code.domain.tools import ToolDefinition, ToolExecutionMode, ToolResult
from neuro_code.infrastructure.tools.filesystem_security import (
    _prepare_local_targets,
    _require_bounded_integer,
)
from neuro_code.shared.errors import (
    ConfigurationError,
    ProviderError,
    SubagentTimeoutError,
    ToolError,
)
from neuro_code.shared.redaction import redact_sensitive_text

MAX_SUBAGENT_TOOL_PROMPT_BYTES = 16 * 1024
MAX_SUBAGENT_TOOL_OUTPUT_BYTES = 32 * 1024
_ALLOWED_TOOL_FIELDS = frozenset({"prompt", "focus_paths", "max_steps"})
_MAX_PROGRESS_TOOL_NAME_CHARS = 64


def _parse_focus_paths(arguments: Mapping[str, Any]) -> tuple[str, ...]:
    raw = arguments.get("focus_paths")
    if raw is None:
        return ()
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray)):
        raise ToolError("focus_paths must be an array of workspace-relative path strings")
    items = tuple(raw)
    if len(items) > MAX_SUBAGENT_FOCUS_PATHS:
        raise ToolError(f"focus_paths must contain at most {MAX_SUBAGENT_FOCUS_PATHS} paths")
    normalized: list[str] = []
    for item in items:
        if (
            not isinstance(item, str)
            or not item.strip()
            or "\x00" in item
            or len(item.encode("utf-8")) > MAX_SUBAGENT_FOCUS_PATH_BYTES
            or any(ord(character) < 32 or ord(character) == 127 for character in item)
        ):
            raise ToolError("focus_paths must contain non-empty safe path strings")
        normalized.append(item.strip())
    return tuple(dict.fromkeys(normalized))


def _parse_prompt(arguments: Mapping[str, Any]) -> str:
    raw = arguments.get("prompt")
    if (
        not isinstance(raw, str)
        or not raw.strip()
        or "\x00" in raw
        or len(raw.encode("utf-8")) > MAX_SUBAGENT_TOOL_PROMPT_BYTES
    ):
        raise ToolError("prompt must be a non-empty bounded string")
    if any(ord(character) < 32 and character not in "\n\t\r" for character in raw):
        raise ToolError("prompt contains an unsafe control character")
    return raw.strip()


def _safe_tool_label(value: object) -> str:
    if not isinstance(value, str):
        return "tool"
    cleaned = "".join(
        character
        for character in value.strip()
        if character.isalnum() or character in {"_", "-", "."}
    )
    return cleaned[:_MAX_PROGRESS_TOOL_NAME_CHARS] or "tool"


def _bounded_utf8(text: str, *, limit: int) -> tuple[str, bool]:
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text, False
    suffix = "\n...[truncated]"
    suffix_bytes = len(suffix.encode("utf-8"))
    if limit <= suffix_bytes:
        return encoded[:limit].decode("utf-8", errors="ignore"), True
    prefix = encoded[: limit - suffix_bytes].decode("utf-8", errors="ignore")
    return f"{prefix}{suffix}", True


def _format_summary(
    run_result: SubagentToolRunResult,
    *,
    focus_paths: tuple[str, ...],
    output_byte_limit: int,
    redaction_values: tuple[str, ...],
) -> tuple[str, bool]:
    header_lines = [
        (
            f"Subagent summary (status={run_result.status.value}, steps={run_result.steps}, "
            f"child_session_id={run_result.child_session_id}, task_id={run_result.task_id})"
        )
    ]
    if focus_paths:
        header_lines.append(f"Focus paths: {', '.join(focus_paths)}")
    if run_result.truncated:
        header_lines.append("Truncated: yes")
    body = redact_sensitive_text(
        run_result.response.strip() or "(no response)",
        explicit_values=redaction_values,
    )
    rendered = "\n".join(header_lines) + "\n\n" + body
    effective_limit = min(MAX_SUBAGENT_TOOL_OUTPUT_BYTES, max(256, output_byte_limit))
    bounded, newly_truncated = _bounded_utf8(rendered, limit=effective_limit)
    return bounded, (run_result.truncated or newly_truncated)


class SubagentTool:
    """Spawn one isolated read-only research subagent (depth 1, parallel-safe)."""

    definition = ToolDefinition(
        name="subagent",
        description=(
            "Delegate a focused, read-only codebase research or inspection task to an isolated "
            "subagent with its own context window. Use for multi-file or multi-module exploration; "
            "multiple independent subagent calls can run in parallel in one step. The subagent "
            "cannot modify files, run shell commands, or spawn nested subagents, and returns a "
            "concise summary."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": (
                        "Clear, self-contained research or inspection question for the isolated "
                        "read-only subagent."
                    ),
                },
                "focus_paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": MAX_SUBAGENT_FOCUS_PATHS,
                    "description": (
                        "Optional workspace-relative files or directories to inspect first."
                    ),
                },
                "max_steps": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_SUBAGENT_TOOL_STEPS,
                    "description": ("Optional step budget for the subagent (1 to 12, default 8)."),
                },
            },
            "required": ["prompt"],
            "additionalProperties": False,
        },
        execution_mode=ToolExecutionMode.PARALLEL,
    )
    side_effecting = False

    def __init__(self, controller: SubagentToolController) -> None:
        if not isinstance(controller, SubagentToolController):
            raise TypeError("subagent tool controller must implement SubagentToolController")
        self._controller = controller

    def prepare_filesystem_targets(
        self,
        arguments: Mapping[str, Any],
        context: ToolContext,
        /,
    ) -> FilesystemAccessPlan | None:
        focus_paths = _parse_focus_paths(arguments)
        if focus_paths:
            requests = tuple(
                FilesystemTargetRequest(path, FilesystemAccessOperation.READ, must_exist=False)
                for path in focus_paths
            )
        else:
            requests = (
                FilesystemTargetRequest(".", FilesystemAccessOperation.LIST, must_exist=True),
            )
        return _prepare_local_targets("subagent", context, requests)

    async def execute(
        self,
        arguments: Mapping[str, Any],
        context: ToolContext,
    ) -> ToolResult:
        unsupported = set(arguments).difference(_ALLOWED_TOOL_FIELDS)
        if unsupported:
            raise ToolError(f"unsupported subagent arguments: {', '.join(sorted(unsupported))}")
        prompt = _parse_prompt(arguments)
        max_steps = _require_bounded_integer(
            arguments.get("max_steps", DEFAULT_SUBAGENT_TOOL_STEPS),
            field_name="max_steps",
            minimum=1,
            maximum=MAX_SUBAGENT_TOOL_STEPS,
        )
        focus_paths = _parse_focus_paths(arguments)
        if focus_paths and context.filesystem_access_plan is not None:
            resolved_focus_paths = tuple(
                dict.fromkeys(
                    target.policy_path for target in context.filesystem_access_plan.targets
                )
            )
        else:
            resolved_focus_paths = focus_paths
        session_id = context.session_id
        if not isinstance(session_id, str) or not session_id.strip():
            raise ToolError("subagent requires an active persisted session")

        started_at = monotonic()
        current_step = 0
        child_tool_calls = 0

        async def emit_progress(payload: Mapping[str, object]) -> None:
            sink = context.tool_progress_sink
            if sink is None:
                return
            try:
                await sink(payload)
            except asyncio.CancelledError:
                raise
            except Exception:
                return

        async def emit_trace(payload: Mapping[str, object]) -> None:
            sink = context.subagent_trace_sink
            if sink is None:
                return
            try:
                await sink(payload)
            except asyncio.CancelledError:
                raise
            except Exception:
                return

        async def handle_child_event(event: AgentEvent) -> None:
            nonlocal current_step, child_tool_calls
            if event.kind is AgentEventKind.MODEL_STEP_STARTED:
                current_step += 1
                await emit_progress(
                    {
                        "step": current_step,
                        "max_steps": max_steps,
                        "detail": f"step {current_step}/{max_steps} · thinking",
                    }
                )
            elif event.kind is AgentEventKind.TOOL_STARTED:
                child_tool_calls += 1
                step_num = max(1, current_step)
                tool_name = _safe_tool_label(event.data.get("name"))
                await emit_progress(
                    {
                        "step": step_num,
                        "max_steps": max_steps,
                        "tool_name": tool_name,
                        "tool_calls": child_tool_calls,
                        "detail": f"step {step_num}/{max_steps} · {tool_name}",
                    }
                )
            elif event.kind in {AgentEventKind.TOOL_COMPLETED, AgentEventKind.TOOL_FAILED}:
                step_num = max(1, current_step)
                await emit_progress(
                    {
                        "step": step_num,
                        "max_steps": max_steps,
                        "tool_calls": child_tool_calls,
                        "detail": f"step {step_num}/{max_steps} · {child_tool_calls} read(s)",
                    }
                )

        try:
            run_result = await self._controller.run_subagent_tool(
                parent_session_id=session_id,
                prompt=prompt,
                focus_paths=resolved_focus_paths,
                max_steps=max_steps,
                sink=handle_child_event if context.tool_progress_sink is not None else None,
            )
        except asyncio.CancelledError:
            await emit_trace(
                {
                    "duration_ms": max(0.0, (monotonic() - started_at) * 1000),
                    "status": "cancelled",
                    "cancelled": True,
                    "steps": current_step,
                }
            )
            raise
        except SubagentTimeoutError as error:
            await emit_trace(
                {
                    "duration_ms": max(0.0, (monotonic() - started_at) * 1000),
                    "status": "failed",
                    "steps": current_step,
                }
            )
            safe_message = redact_sensitive_text(
                str(error),
                explicit_values=context.redaction_values,
            )
            return ToolResult(
                f"subagent timed out: {safe_message}",
                is_error=True,
                metadata={
                    "status": "failed",
                    "timed_out": True,
                    "steps": current_step,
                },
            )
        except (ConfigurationError, ProviderError, ValueError) as error:
            await emit_trace(
                {
                    "duration_ms": max(0.0, (monotonic() - started_at) * 1000),
                    "status": "failed",
                    "steps": current_step,
                }
            )
            safe_message = redact_sensitive_text(
                str(error),
                explicit_values=context.redaction_values,
            )
            return ToolResult(
                f"subagent failed: {safe_message}",
                is_error=True,
                metadata={
                    "status": "failed",
                    "steps": current_step,
                },
            )

        await emit_trace(
            {
                "duration_ms": max(0.0, (monotonic() - started_at) * 1000),
                "status": run_result.status.value,
                "steps": run_result.steps,
                "task_id": run_result.task_id,
                "child_session_id": run_result.child_session_id,
            }
        )
        summary, truncated = _format_summary(
            run_result,
            focus_paths=resolved_focus_paths,
            output_byte_limit=context.output_byte_limit,
            redaction_values=context.redaction_values,
        )
        return ToolResult(
            summary,
            is_error=False,
            metadata={
                "status": run_result.status.value,
                "steps": run_result.steps,
                "child_session_id": run_result.child_session_id,
                "task_id": run_result.task_id,
                "truncated": truncated,
                "focus_paths": list(resolved_focus_paths),
            },
        )


__all__ = [
    "MAX_SUBAGENT_TOOL_OUTPUT_BYTES",
    "MAX_SUBAGENT_TOOL_PROMPT_BYTES",
    "SubagentTool",
]
