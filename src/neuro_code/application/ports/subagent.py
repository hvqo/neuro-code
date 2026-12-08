"""Application ports for model-invocable read-only subagent tools.

定义模型可自主调用的只读子代理工具所需的应用端口.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from neuro_code.domain.conversation.events import AgentEvent
from neuro_code.domain.session_tasks import SessionTaskStatus

DEFAULT_SUBAGENT_TOOL_STEPS = 8
MAX_SUBAGENT_TOOL_STEPS = 12
DEFAULT_SUBAGENT_CONCURRENCY = 4
MAX_SUBAGENT_CONCURRENCY = 8
MAX_SUBAGENT_FOCUS_PATHS = 16
MAX_SUBAGENT_FOCUS_PATH_BYTES = 512

SubagentEventSink = Callable[[AgentEvent], Awaitable[None] | None]
ToolProgressSink = Callable[[Mapping[str, object]], Awaitable[None]]
SubagentTraceSink = Callable[[Mapping[str, object]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class SubagentToolRunResult:
    """Bounded, redacted result returned to the built-in ``subagent`` tool.

    返回给内置 ``subagent`` 工具的有界且已脱敏结果.
    """

    parent_session_id: str
    task_id: str
    child_session_id: str
    status: SessionTaskStatus
    response: str
    steps: int
    truncated: bool

    def __post_init__(self) -> None:
        for field_name, value in (
            ("parent_session_id", self.parent_session_id),
            ("task_id", self.task_id),
            ("child_session_id", self.child_session_id),
        ):
            if not isinstance(value, str) or not value.strip() or "\x00" in value:
                raise ValueError(f"{field_name} must be a non-empty identifier")
        if not isinstance(self.status, SessionTaskStatus) or not self.status.terminal:
            raise ValueError("subagent tool result status must be terminal")
        if not isinstance(self.response, str):
            raise TypeError("subagent tool result response must be text")
        if isinstance(self.steps, bool) or not isinstance(self.steps, int) or self.steps < 0:
            raise ValueError("subagent tool result steps must be non-negative")
        if not isinstance(self.truncated, bool):
            raise TypeError("subagent tool result truncated must be bool")


@runtime_checkable
class SubagentToolController(Protocol):
    """Run one isolated read-only subagent on behalf of the ``subagent`` tool.

    代表内置 ``subagent`` 工具运行一次隔离只读子代理.
    """

    async def run_subagent_tool(
        self,
        *,
        parent_session_id: str,
        prompt: str,
        focus_paths: tuple[str, ...] = (),
        max_steps: int = DEFAULT_SUBAGENT_TOOL_STEPS,
        sink: SubagentEventSink | None = None,
    ) -> SubagentToolRunResult: ...


__all__ = [
    "DEFAULT_SUBAGENT_CONCURRENCY",
    "DEFAULT_SUBAGENT_TOOL_STEPS",
    "MAX_SUBAGENT_CONCURRENCY",
    "MAX_SUBAGENT_FOCUS_PATHS",
    "MAX_SUBAGENT_FOCUS_PATH_BYTES",
    "MAX_SUBAGENT_TOOL_STEPS",
    "SubagentEventSink",
    "SubagentToolController",
    "SubagentToolRunResult",
    "SubagentTraceSink",
    "ToolProgressSink",
]
