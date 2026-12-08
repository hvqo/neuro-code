"""Mutable per-turn state container and pure turn helpers for ``AgentLoopRunner``.

封装单个 Agent 回合的可变状态与纯辅助函数,替代主循环中的大量 ``nonlocal`` 闭包变量.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field

from neuro_code.application.execution_policy import ExecutionSegmentPolicy
from neuro_code.application.memory.compaction import ProviderContextWindow
from neuro_code.application.memory.microcompaction import MicrocompactionTelemetry
from neuro_code.application.ports.working_set import WorkingSetSnapshot
from neuro_code.application.runtime.execution_efficiency import ExecutionEfficiencyController
from neuro_code.application.runtime.final_response import (
    FinalResponseContract,
    ResponseSource,
)
from neuro_code.application.runtime.supervision import (
    AgentExecutionSupervisor,
    ToolExecutionObservation,
)
from neuro_code.application.runtime.verification import VerificationReport, VerificationTracker
from neuro_code.domain.conversation.compaction import DurableCompactionItem
from neuro_code.domain.conversation.events import AgentEvent
from neuro_code.domain.conversation.messages import (
    Message,
    Role,
    SessionItem,
    SyntheticReason,
    ToolCall,
)
from neuro_code.domain.conversation.prompt_continuity import ModelRequestSource
from neuro_code.domain.execution import (
    AgentExecutionOutcome,
    BudgetLimitDetail,
    ExecutionBudget,
    ExecutionBudgetPressure,
    ExecutionCounters,
    ProgressKind,
    SupervisorDecision,
    TurnSource,
    VerificationRequirementsSnapshot,
)
from neuro_code.domain.plans import SessionPlan
from neuro_code.domain.session_tasks import SessionTask
from neuro_code.shared.redaction import redact_sensitive_arguments

EventSink = Callable[[AgentEvent], Awaitable[None] | None]
WorkspaceUndoSealer = Callable[[str | None, str | None], Awaitable[None]]

MAX_TOOL_INTENT_SOURCE_CHARS = 2_000
MAX_TOOL_INTENT_CHARS = 400


def redacted_persisted_tool_calls(
    calls: Sequence[ToolCall],
    redaction_values: tuple[str, ...],
) -> tuple[ToolCall, ...]:
    """Keep externally sent web-search queries redacted in persisted context."""

    return tuple(
        ToolCall(
            call.id,
            call.name,
            redact_sensitive_arguments(
                call.arguments,
                explicit_values=redaction_values,
            ),
            call.metadata,
        )
        if call.name == "web_search"
        else call
        for call in calls
    )


def context_rollover_runtime_message(generation: int) -> Message:
    """Build the synthetic runtime marker inserted after a fresh-context rollover."""

    return Message(
        Role.USER,
        "Context rollover completed. Continue the current task in fresh active context "
        f"generation {generation}. Use the bounded session history and Working Set controls "
        "when earlier detail or durable task state is needed.",
        synthetic_reason=SyntheticReason.RUNTIME_CONTEXT_ROLLOVER,
    )


def raw_context_index_after_canonical_boundary(
    items: Sequence[SessionItem],
    boundary: int,
) -> int:
    """Translate a durable-item count into an in-memory context index."""

    if boundary <= 0:
        return 0
    durable_count = 0
    for index, item in enumerate(items):
        if isinstance(item, Message) and item.synthetic_reason is not None:
            continue
        durable_count += 1
        if durable_count >= boundary:
            return index + 1
    return len(items)


def execution_detail_data(detail: BudgetLimitDetail | None) -> dict[str, object] | None:
    """Project one bounded per-tool budget detail into event metadata.

    将一个有界的单工具预算详情投影到事件 metadata."""

    return detail.to_event_data() if detail is not None else None


@dataclass(frozen=True, slots=True)
class AgentRunResult:
    session_id: str | None
    response: str
    messages: tuple[Message, ...]
    items: tuple[SessionItem, ...]
    events: tuple[AgentEvent, ...]
    steps: int
    plan: SessionPlan | None = None
    outcome: AgentExecutionOutcome | None = None
    turn_id: str | None = None
    verification: VerificationReport | None = None
    response_contract: FinalResponseContract | None = None

    def __post_init__(self) -> None:
        contract = self.response_contract
        if contract is None:
            contract = FinalResponseContract.committed(
                self.response,
                source=ResponseSource.NORMAL_MODEL,
                verification=self.verification,
            )
            object.__setattr__(self, "response_contract", contract)
        if not isinstance(contract, FinalResponseContract):
            raise TypeError("response_contract must be a FinalResponseContract or None")
        if not contract.is_committed:
            raise ValueError("AgentRunResult requires a committed final response")
        if contract.response != self.response:
            raise ValueError("response_contract response must match AgentRunResult.response")
        if self.verification is not None and (
            contract.verification_state is not self.verification.state
            or contract.verification_workspace_generation != self.verification.workspace_generation
        ):
            raise ValueError("response_contract verification projection is out of sync")


@dataclass(frozen=True, slots=True)
class ScheduledToolOutcome:
    observation: ToolExecutionObservation | None
    messages: tuple[Message, ...] = ()
    context_items: tuple[SessionItem, ...] = ()


@dataclass(slots=True)
class TurnState:
    """Explicit mutable state for a single ``AgentLoopRunner.run()`` execution."""

    session_id: str | None
    project_id: str | None
    turn_id: str | None
    turn_source: TurnSource
    model_request_source: ModelRequestSource | None
    persist_turn_context: bool
    plan_execution_requested: bool
    effective_budget: ExecutionBudget
    effective_max_steps: int
    effective_segment_policy: ExecutionSegmentPolicy
    verification_requirements: VerificationRequirementsSnapshot | None
    verification_command: str | None
    verification_tracker: VerificationTracker
    turn_started_at: float
    turn_context_prefix: tuple[SessionItem, ...]
    context_items: list[SessionItem]
    messages: list[Message]
    events: list[AgentEvent]
    context_source_provider: str | None
    context_source_model: str | None
    context_source_affinity: str | None
    can_adopt_provider_origin: bool
    request_budget_window: ProviderContextWindow | None
    active_provider_window: ProviderContextWindow | None
    working_set_snapshot_known: bool
    session_task: SessionTask | None = None
    active_context_boundary: int | None = None
    active_context_seed: tuple[SessionItem, ...] = ()
    context_rollover_generation: int = 0
    current_user_message: Message | None = None
    active_compaction_item: DurableCompactionItem | None = None
    compaction_decision_pending_for_next_cycle: bool = False
    pending_microcompaction_telemetry: MicrocompactionTelemetry | None = None
    has_completed_model_step: bool = False
    supervisor: AgentExecutionSupervisor | None = None
    pending_terminal_decision: SupervisorDecision | None = None
    segment_number: int = 1
    segment_start_counters: ExecutionCounters = field(default_factory=ExecutionCounters)
    segment_progress_kinds: set[ProgressKind] = field(default_factory=set)
    last_runtime_plan_content: str | None = None
    last_budget_pressure: ExecutionBudgetPressure | None = None
    replan_notice_active: bool = False
    execution_efficiency: ExecutionEfficiencyController = field(
        default_factory=ExecutionEfficiencyController
    )
    latest_working_set_snapshot: WorkingSetSnapshot | None = None
    workspace_evidence: list[str] = field(default_factory=list)
    verification_acquisition_attempted: bool = False
    tool_intent_text: str = ""
    response_parts: list[str] = field(default_factory=list)
    completion_reminders: list[Message] = field(default_factory=list)

    def persistent_context_items(self) -> tuple[SessionItem, ...]:
        """Exclude all in-memory synthetic context from session writes.

        从会话写入中排除全部仅内存合成上下文。
        """

        return tuple(
            item
            for item in self.context_items
            if not (isinstance(item, Message) and item.synthetic_reason is not None)
        )

    def active_model_context_items(self) -> tuple[SessionItem, ...]:
        if self.active_context_boundary is None:
            return tuple(self.context_items)
        return (*self.active_context_seed, *self.context_items[self.active_context_boundary :])

    def active_persistent_context_items(self) -> tuple[SessionItem, ...]:
        return tuple(
            item
            for item in self.active_model_context_items()
            if not (isinstance(item, Message) and item.synthetic_reason is not None)
        )

    def fresh_context_seed_items(self) -> tuple[SessionItem, ...]:
        return tuple(
            item
            for item in self.context_items
            if isinstance(item, Message) and item.role is Role.SYSTEM
        ) + ((self.current_user_message,) if self.current_user_message is not None else ())

    def has_discardable_active_history(self) -> bool:
        return any(
            item is not self.current_user_message
            and not (isinstance(item, Message) and item.role is Role.SYSTEM)
            for item in self.active_persistent_context_items()
        )

    def pending_tool_intent(self) -> str | None:
        collapsed = " ".join(self.tool_intent_text.split())
        return collapsed[:MAX_TOOL_INTENT_CHARS] or None


__all__ = [
    "MAX_TOOL_INTENT_CHARS",
    "MAX_TOOL_INTENT_SOURCE_CHARS",
    "AgentRunResult",
    "EventSink",
    "ScheduledToolOutcome",
    "TurnState",
    "WorkspaceUndoSealer",
    "context_rollover_runtime_message",
    "execution_detail_data",
    "raw_context_index_after_canonical_boundary",
    "redacted_persisted_tool_calls",
]
