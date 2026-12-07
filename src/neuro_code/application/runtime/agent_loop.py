"""Agent main loop orchestrator.

Stage 3F (final Runtime Kernel slice): this module owns the per-turn step
loop, supervision checkpoint sequence, batch decisions, finalization
orchestration, and the turn result value.  ``AgentRuntime.run()`` becomes a
thin delegate; event ordering, tool result pairing, cancellation, transaction,
and batch boundaries remain unchanged.

The module intentionally does not import :mod:`agent`; it depends only on
ports, domain values, runtime collaborators, and supervision/finalization
primitives.

负责一个 Agent 回合的主循环编排.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from time import monotonic

from neuro_code.application.execution_policy import ExecutionSegmentPolicy
from neuro_code.application.memory.compaction import (
    CompactionContextUsage,
    CompactionResumeRebuilder,
    ContextCompactionDecision,
    ProviderContextWindow,
    rebuild_context_from_latest_compatible_compaction,
)
from neuro_code.application.memory.compaction_runtime import (
    ContextCompactionRuntimeBoundary,
    ContextCompactionRuntimeGate,
    ContextCompactionSafePoint,
    ContextCompactionTimeoutError,
    ContextPreflightAssessment,
    ContextPreflightStatus,
    assess_context_preflight,
)
from neuro_code.application.memory.microcompaction import (
    MicrocompactionRuntimeState,
    MicrocompactionTelemetry,
    MicrocompactionTriggerReason,
)
from neuro_code.application.ports.context_rollover import (
    CONTEXT_ROLLOVER_TOOL_NAME,
    MAX_CONTEXT_GENERATION,
    AdvanceContextRolloverRequest,
    ContextRolloverController,
    ReadContextRolloverRequest,
)
from neuro_code.application.ports.model import ModelProvider
from neuro_code.application.ports.storage import SessionStore
from neuro_code.application.ports.tools import (
    InteractionControlTool,
    ToolCollection,
    ToolContext,
)
from neuro_code.application.ports.working_set import (
    ReadWorkingSetRequest,
    WorkingSetController,
    WorkingSetSection,
    WorkingSetSnapshot,
)
from neuro_code.application.ports.workspace_changes import WorkspaceChangeReport
from neuro_code.application.runtime.background_task_reminders import (
    BACKGROUND_TASK_COMPLETION_BATCH_LIMIT,
    format_background_task_completion_reminder,
)
from neuro_code.application.runtime.cache_continuity import CacheContinuityState
from neuro_code.application.runtime.context_builder import ContextBuilder
from neuro_code.application.runtime.event_recorder import TurnEventRecorder
from neuro_code.application.runtime.execution_efficiency import (
    ExecutionEfficiencyController,
    ExecutionEfficiencyUpdate,
    ToolEvidenceFact,
)
from neuro_code.application.runtime.final_response import (
    FinalResponseContract,
    ResponseSource,
)
from neuro_code.application.runtime.finalization import (
    FinalizationEvidence,
    FinalizationResult,
    FinalizationStatus,
    Finalizer,
    deterministic_fallback_result,
)
from neuro_code.application.runtime.model_step import ModelStepProcessor
from neuro_code.application.runtime.request_diagnostics import prompt_trajectory_opted_in
from neuro_code.application.runtime.supervision import (
    AgentExecutionSupervisor,
    ExecutionControlMode,
    SupervisionCheckpoint,
    SupervisionObserver,
    SupervisionTraceRecord,
    ToolExecutionObservation,
)
from neuro_code.application.runtime.tool_pipeline import ToolExecutor
from neuro_code.application.runtime.tool_result_guard import (
    MAX_MODEL_TOOL_RESULT_BYTES,
    MAX_MODEL_TOOL_RESULT_ESTIMATED_TOKENS,
)
from neuro_code.application.runtime.tool_scheduler import (
    ToolBatchExecutionError,
    ToolScheduler,
    resolved_execution_mode,
)
from neuro_code.application.runtime.verification import (
    RequirementEvaluationState,
    VerificationOutcome,
    VerificationReport,
    VerificationState,
    VerificationTracker,
    validate_explicit_verification_command,
)
from neuro_code.application.sessions.lifecycle import (
    SessionLifecycleService,
    StartSessionRequest,
)
from neuro_code.application.sessions.requirements import DEFAULT_NORMAL_MUTATION_REQUIREMENT_ID
from neuro_code.application.sessions.task_queries import (
    GetSessionTaskRequest,
    SessionTaskQueryService,
)
from neuro_code.domain.background_tasks.models import BackgroundTaskSnapshot
from neuro_code.domain.conversation.compaction import DurableCompactionItem
from neuro_code.domain.conversation.context import ModelContext, estimate_context_tokens
from neuro_code.domain.conversation.events import AgentEvent, AgentEventKind
from neuro_code.domain.conversation.messages import (
    ContentPart,
    Message,
    PreservedContextItem,
    Role,
    SessionItem,
    SyntheticReason,
    ToolCall,
)
from neuro_code.domain.conversation.prompt_continuity import (
    CacheBoundaryReason,
    ModelRequestSource,
)
from neuro_code.domain.conversation.request import ModelRequestSnapshot
from neuro_code.domain.execution import (
    AgentExecutionOutcome,
    AgentExecutionStatus,
    BudgetLimitDetail,
    ExecutionBudget,
    ExecutionBudgetPressure,
    ExecutionCounters,
    ExecutionSegmentCheckpoint,
    ProgressKind,
    RequirementStrength,
    SupervisorDecision,
    SupervisorDecisionKind,
    SupervisorReasonCode,
    TurnCancellationPolicy,
    TurnInput,
    TurnRecoveryAttempt,
    TurnRecoveryStatus,
    TurnSource,
    VerificationRequirementsSnapshot,
)
from neuro_code.domain.plans import PlanStepStatus, SessionPlan
from neuro_code.domain.session_tasks import SessionTask, SessionTaskKind, SessionTaskStatus
from neuro_code.domain.tools import ToolDefinition, ToolExecutionMode
from neuro_code.shared.async_utils import run_blocking
from neuro_code.shared.errors import (
    ConfigurationError,
    ProviderError,
    ProviderFailureKind,
    SessionError,
)
from neuro_code.shared.redaction import redact_sensitive_arguments, redact_sensitive_text

LOGGER = logging.getLogger(__name__)

EventSink = Callable[[AgentEvent], Awaitable[None] | None]
WorkspaceUndoSealer = Callable[[str | None, str | None], Awaitable[None]]

_MAX_TOOL_INTENT_SOURCE_CHARS = 2_000
_MAX_TOOL_INTENT_CHARS = 400


def _redacted_persisted_tool_calls(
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
class _ScheduledToolOutcome:
    observation: ToolExecutionObservation | None
    messages: tuple[Message, ...] = ()
    context_items: tuple[SessionItem, ...] = ()


def _context_rollover_runtime_message(generation: int) -> Message:
    return Message(
        Role.USER,
        "Context rollover completed. Continue the current task in fresh active context "
        f"generation {generation}. Use the bounded session history and Working Set controls "
        "when earlier detail or durable task state is needed.",
        synthetic_reason=SyntheticReason.RUNTIME_CONTEXT_ROLLOVER,
    )


def _raw_context_index_after_canonical_boundary(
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


class AgentLoopRunner:
    """Own one agent turn's step loop and finalization orchestration.

    管理一个 Agent 回合的步骤循环和最终化编排."""

    __slots__ = (
        "_active_provider_window",
        "_budgeted_supervisor_factory",
        "_cache_continuity",
        "_compaction_runtime_gate",
        "_context_builder",
        "_context_rollover",
        "_execution_budget",
        "_execution_control_mode",
        "_final_output_gate_enabled",
        "_finalizer_factory",
        "_finalizer_max_attempts",
        "_include_working_set_context",
        "_max_steps",
        "_microcompaction_state",
        "_profile_trace_metadata",
        "_provider",
        "_provider_context_window",
        "_provider_max_output_tokens",
        "_segment_policy",
        "_session_store",
        "_supervision_observer",
        "_supervisor_factory",
        "_system_prompt",
        "_tool_context",
        "_tool_executor",
        "_tool_scheduler",
        "_tools",
        "_working_set",
        "_workspace_undo_sealer",
    )

    def __init__(
        self,
        *,
        provider: ModelProvider,
        tools: ToolCollection,
        tool_context: ToolContext,
        session_store: SessionStore | None,
        working_set: WorkingSetController | None = None,
        context_rollover: ContextRolloverController | None = None,
        system_prompt: str,
        execution_budget: ExecutionBudget,
        context_builder: ContextBuilder,
        supervisor_factory: Callable[[], AgentExecutionSupervisor] | None,
        budgeted_supervisor_factory: Callable[[ExecutionBudget], AgentExecutionSupervisor]
        | None = None,
        supervision_observer: SupervisionObserver | None,
        execution_control_mode: ExecutionControlMode,
        finalizer_factory: Callable[[ModelProvider, int, tuple[str, ...]], Finalizer],
        finalizer_max_attempts: int,
        tool_executor: ToolExecutor,
        compaction_runtime_gate: ContextCompactionRuntimeGate | None,
        provider_context_window: ProviderContextWindow | None,
        provider_max_output_tokens: int | None = None,
        profile_trace_metadata: Mapping[str, object] | None = None,
        include_working_set_context: bool = True,
        final_output_gate_enabled: bool = True,
        workspace_undo_sealer: WorkspaceUndoSealer | None = None,
    ) -> None:
        self._provider = provider
        self._tools = tools
        self._tool_context = tool_context
        self._session_store = session_store
        self._working_set = working_set
        self._context_rollover = context_rollover
        self._system_prompt = system_prompt
        if not isinstance(execution_budget, ExecutionBudget):
            raise TypeError("execution_budget must be an ExecutionBudget")
        if compaction_runtime_gate is not None and not isinstance(
            compaction_runtime_gate,
            ContextCompactionRuntimeGate,
        ):
            raise TypeError(
                "compaction_runtime_gate must be a ContextCompactionRuntimeGate or None"
            )
        if provider_context_window is not None and not isinstance(
            provider_context_window,
            ProviderContextWindow,
        ):
            raise TypeError("provider_context_window must be a ProviderContextWindow or None")
        if provider_max_output_tokens is not None and (
            isinstance(provider_max_output_tokens, bool)
            or not isinstance(provider_max_output_tokens, int)
            or provider_max_output_tokens <= 0
        ):
            raise ValueError("provider_max_output_tokens must be a positive integer or None")
        if not isinstance(final_output_gate_enabled, bool):
            raise TypeError("final_output_gate_enabled must be a bool")
        if not isinstance(include_working_set_context, bool):
            raise TypeError("include_working_set_context must be a bool")
        self._execution_budget = execution_budget
        self._max_steps = execution_budget.max_model_calls
        self._segment_policy = ExecutionSegmentPolicy.from_budget(execution_budget)
        self._context_builder = context_builder
        self._supervisor_factory = supervisor_factory
        self._budgeted_supervisor_factory = budgeted_supervisor_factory
        self._supervision_observer = supervision_observer
        self._execution_control_mode = execution_control_mode
        self._final_output_gate_enabled = final_output_gate_enabled
        self._include_working_set_context = include_working_set_context
        self._finalizer_factory = finalizer_factory
        self._finalizer_max_attempts = finalizer_max_attempts
        self._tool_executor = tool_executor
        self._tool_scheduler: ToolScheduler[_ScheduledToolOutcome] = ToolScheduler(tools)
        self._compaction_runtime_gate = compaction_runtime_gate
        self._provider_context_window = provider_context_window
        self._active_provider_window = provider_context_window
        self._provider_max_output_tokens = provider_max_output_tokens
        self._profile_trace_metadata = dict(profile_trace_metadata or {})
        self._workspace_undo_sealer = workspace_undo_sealer
        self._microcompaction_state = MicrocompactionRuntimeState()
        self._cache_continuity = CacheContinuityState()

    @property
    def provider_context_window(self) -> ProviderContextWindow | None:
        return self._provider_context_window

    @property
    def provider_max_output_tokens(self) -> int | None:
        return self._provider_max_output_tokens

    async def run(
        self,
        prompt: str,
        *,
        sink: EventSink | None = None,
        content_parts: Sequence[ContentPart] = (),
        plan_execution_requested: bool = False,
        plan_execution_task_id: str | None = None,
        initial_items: Sequence[SessionItem] = (),
        source_provider: str | None = None,
        source_model: str | None = None,
        source_context_affinity: str | None = None,
        session_id: str | None = None,
        project_id: str | None = None,
        turn_id: str | None = None,
        cancellation_policy: TurnCancellationPolicy = TurnCancellationPolicy.RETAIN,
        turn_source: TurnSource = TurnSource.USER,
        model_request_source: ModelRequestSource | None = None,
        verification_required: bool = False,
        verification_requirements: VerificationRequirementsSnapshot | None = None,
        verification_workspace_mutation_id: str | None = None,
        verification_command: str | None = None,
        resume_existing_attempt: bool = False,
        execution_budget_override: ExecutionBudget | None = None,
    ) -> AgentRunResult:
        if execution_budget_override is not None and not isinstance(
            execution_budget_override,
            ExecutionBudget,
        ):
            raise TypeError("execution_budget_override must be an ExecutionBudget or None")
        effective_budget = (
            execution_budget_override
            if execution_budget_override is not None
            else self._execution_budget
        )
        effective_max_steps = effective_budget.max_model_calls
        effective_segment_policy = ExecutionSegmentPolicy.from_budget(effective_budget)
        prompt_parts = tuple(content_parts)
        verification_command = validate_explicit_verification_command(verification_command)
        if not isinstance(turn_source, TurnSource):
            raise TypeError("turn_source must be a TurnSource")
        if model_request_source is not None and not isinstance(
            model_request_source, ModelRequestSource
        ):
            raise TypeError("model_request_source must be a ModelRequestSource or None")
        if project_id is not None and (not isinstance(project_id, str) or not project_id.strip()):
            raise ValueError("project_id must be non-empty when provided")
        if turn_source is TurnSource.USER and not prompt.strip() and not prompt_parts:
            raise ValueError("prompt must not be empty")
        if turn_source is TurnSource.BACKGROUND_TASK_AUTO_WAKE and (prompt.strip() or prompt_parts):
            raise ValueError("background task auto-wake must not include a user prompt")
        if plan_execution_requested and self._context_builder.plan is None:
            raise ConfigurationError("cannot execute a plan that has not been saved")
        if plan_execution_task_id is not None and not plan_execution_requested:
            raise ConfigurationError("a session task requires plan execution")
        if not isinstance(cancellation_policy, TurnCancellationPolicy):
            raise TypeError("cancellation_policy must be a TurnCancellationPolicy")
        if not isinstance(verification_required, bool):
            raise TypeError("verification_required must be a bool")
        if verification_workspace_mutation_id is not None and (
            not isinstance(verification_workspace_mutation_id, str)
            or not verification_workspace_mutation_id.strip()
            or "\x00" in verification_workspace_mutation_id
            or len(verification_workspace_mutation_id.encode("utf-8")) > 512
            or any(
                ord(character) < 32 or ord(character) == 127
                for character in verification_workspace_mutation_id
            )
        ):
            raise ValueError("verification workspace mutation id must be a bounded safe identifier")
        if not isinstance(resume_existing_attempt, bool):
            raise TypeError("resume_existing_attempt must be a bool")
        if verification_requirements is not None and not isinstance(
            verification_requirements,
            VerificationRequirementsSnapshot,
        ):
            raise TypeError(
                "verification_requirements must be a VerificationRequirementsSnapshot or None"
            )
        # Until suspended-task resume exists, one run is exactly one logical
        # user task.  A future task coordinator must move this reset to task
        # creation so resuming another execution segment preserves the first
        # mutation baseline.
        # 在支持挂起任务恢复之前,一次 run 正好对应一个逻辑用户任务. 未来任务协调器
        # 必须把重置移到任务创建处,使恢复新的执行段时保留首次变更基线.
        if self._tool_context.workspace_change_journal is not None:
            self._tool_context.workspace_change_journal.begin_task()
        verification_tracker = VerificationTracker(
            verification_required=verification_required,
            requirements=verification_requirements,
        )
        if verification_workspace_mutation_id is not None:
            # Result Adoption supplies one durable parent-workspace fact.  The
            # tracker remains the sole owner of generation; this seed is only
            # the exact first mutation observation for the new parent run.
            verification_tracker.record_workspace_mutation()
        turn_started_at = monotonic()
        context_items = list(initial_items)
        messages = [item for item in context_items if isinstance(item, Message)]
        context_source_provider = source_provider
        context_source_model = source_model
        context_source_affinity = source_context_affinity
        persist_turn_context = turn_source is TurnSource.USER
        can_adopt_provider_origin = not any(
            isinstance(item, PreservedContextItem) for item in context_items
        )
        if not messages:
            system_message = Message(Role.SYSTEM, self._system_prompt)
            context_items.append(system_message)
            messages.append(system_message)
        turn_context_prefix = tuple(context_items)
        active_context_boundary: int | None = None
        active_context_seed: tuple[SessionItem, ...] = ()
        context_rollover_generation = 0
        current_user_message: Message | None = None
        pending_microcompaction_telemetry: MicrocompactionTelemetry | None = None
        pristine_cancel_eligible = cancellation_policy is TurnCancellationPolicy.REWIND_PRISTINE
        events: list[AgentEvent] = []
        sequence = 0

        background_tasks = self._tool_context.background_tasks
        if turn_source is TurnSource.BACKGROUND_TASK_AUTO_WAKE:
            if background_tasks is None:
                raise ConfigurationError("background task auto-wake is unavailable")
            pending_completions = await background_tasks.pending_completions()
            if not pending_completions:
                raise ConfigurationError("no pending background task completion is available")

        if self._session_store is not None and session_id is None:
            started_session = await SessionLifecycleService(self._session_store).start_session(
                StartSessionRequest(
                    str(self._tool_context.cwd),
                    self._provider.provider_name,
                    self._provider.model_name,
                    getattr(self._provider, "context_affinity", None),
                    self._tool_context.sandbox_profile,
                    project_id,
                )
            )
            session_id = started_session.id
        elif self._session_store is not None and session_id is not None:
            sequence = await self._session_store.next_event_sequence(session_id) - 1
        if self._context_rollover is not None and session_id is not None:
            rollover_state = await self._context_rollover.read_context_rollover(
                ReadContextRolloverRequest(session_id)
            )
            context_rollover_generation = rollover_state.generation
            if context_rollover_generation > 0:
                active_context_seed = tuple(
                    item
                    for item in context_items
                    if isinstance(item, Message) and item.role is Role.SYSTEM
                )
                persisted_boundary = rollover_state.history_item_boundary
                # A boundary written before canonical turn finalization may
                # point past the currently durable prefix after a crash.  A
                # zero boundary with loaded history is invalid for a
                # non-zero generation; fail closed by starting after the
                # loaded prefix rather than re-injecting old history.
                active_context_boundary = (
                    len(context_items)
                    if persisted_boundary == 0 and context_items
                    else _raw_context_index_after_canonical_boundary(
                        context_items,
                        persisted_boundary,
                    )
                )
                context_items.append(_context_rollover_runtime_message(context_rollover_generation))
        self._microcompaction_state.begin_scope(session_id, context_rollover_generation)
        binding_boundary = self._cache_continuity.bind(
            session_id,
            project_id,
            context_rollover_generation,
        )
        if binding_boundary is not None:
            self._context_builder.reset_projection_epoch()
            self._context_builder.invalidate_project_memory_snapshot()
        configuration_boundary = self._cache_continuity.observe_configuration(
            (
                self._system_prompt,
                self._context_builder.reasoning_effort.value,
                self._context_builder.interaction_mode.value,
                self._execution_control_mode.value,
            )
        )
        if configuration_boundary is not None:
            self._context_builder.reset_projection_epoch()
        if plan_execution_requested and (self._session_store is None or session_id is None):
            raise ConfigurationError("session-backed task storage is unavailable")
        if plan_execution_requested and self._context_builder.plan is None:
            raise ConfigurationError("cannot execute a plan that has not been saved")
        session_task: SessionTask | None = None
        queued_plan_task: SessionTask | None = None
        if plan_execution_requested:
            assert self._session_store is not None
            assert session_id is not None
            if plan_execution_task_id is None:
                session_task = SessionTask(
                    f"task-{uuid.uuid4().hex}",
                    SessionTaskKind.PLAN_EXECUTION,
                    SessionTaskStatus.RUNNING,
                    datetime.now(UTC),
                    plan_snapshot=self._context_builder.plan,
                )
            else:
                queued_plan_task = await SessionTaskQueryService(
                    self._session_store
                ).get_session_task(GetSessionTaskRequest(session_id, plan_execution_task_id))
                if queued_plan_task is None:
                    raise ConfigurationError(f"unknown queued plan task: {plan_execution_task_id}")
                if queued_plan_task.kind is not SessionTaskKind.PLAN_EXECUTION:
                    raise ConfigurationError("only plan execution tasks can be started")
                if queued_plan_task.status is not SessionTaskStatus.QUEUED:
                    raise ConfigurationError(f"plan task {plan_execution_task_id} is not queued")
                if queued_plan_task.plan_snapshot != self._context_builder.plan:
                    raise ConfigurationError(
                        f"plan task {plan_execution_task_id} does not match the saved plan"
                    )

        if self._session_store is not None and session_id is not None:
            turn_id = turn_id or f"turn-{uuid.uuid4().hex}"
            turn_input = TurnInput(
                prompt,
                prompt_parts,
                turn_source,
                plan_execution_requested,
                session_task.task_id if session_task is not None else plan_execution_task_id,
                verification_requirements=verification_requirements,
                verification_workspace_mutation_id=verification_workspace_mutation_id,
                verification_command=verification_command,
            )
            attempts = await self._session_store.load_turn_attempts(session_id)
            exact_attempt = next((item for item in attempts if item.turn_id == turn_id), None)
            open_attempts = [item for item in attempts if item.resolution is None]
            if resume_existing_attempt and exact_attempt is not None:
                if exact_attempt.input_fingerprint != turn_input.fingerprint:
                    raise ConfigurationError("resumed turn input identity conflicts")
                if exact_attempt.status is not TurnRecoveryStatus.SAFELY_RETRYABLE:
                    raise ConfigurationError("resumed turn attempt is not safely retryable")
                if any(item.turn_id != turn_id for item in open_attempts):
                    raise ConfigurationError(
                        "session has another unresolved interrupted turn; recovery is disabled"
                    )
            else:
                if open_attempts:
                    raise ConfigurationError(
                        "session has an unresolved interrupted turn; explicitly abandon it "
                        "before starting another turn"
                    )
                attempt = TurnRecoveryAttempt.create(
                    turn_id=turn_id,
                    session_id=session_id,
                    input=turn_input,
                    task_id=(
                        session_task.task_id
                        if session_task is not None
                        else queued_plan_task.task_id
                        if queued_plan_task is not None
                        else None
                    ),
                    accepted_at=datetime.now(UTC),
                )
                if plan_execution_requested:
                    if queued_plan_task is None:
                        assert session_task is not None
                        session_task = await self._session_store.start_plan_turn_attempt(
                            attempt,
                            task=session_task,
                        )
                    else:
                        session_task = await self._session_store.start_plan_turn_attempt(
                            attempt,
                            queued_task_id=queued_plan_task.task_id,
                            started_at=datetime.now(UTC),
                        )
                else:
                    await self._session_store.start_turn_attempt(attempt)

        recorder = TurnEventRecorder(
            sink=sink,
            session_store=self._session_store,
            session_id=session_id,
            turn_source=turn_source,
            turn_started_at=turn_started_at,
            persist_turn_context=persist_turn_context,
            turn_context_prefix=turn_context_prefix,
            context_items=context_items,
            events=events,
            sequence=sequence,
            session_task=session_task,
            pristine_cancel_eligible=pristine_cancel_eligible,
            turn_id=turn_id,
            workspace_undo_sealer=self._workspace_undo_sealer,
        )
        recorder_emit = recorder.emit
        record_turn_failure = recorder.record_turn_failure
        finalize_turn_completion = recorder.finalize_turn_completion

        # The model's own narration directly before a tool call explains the
        # intent of that call. Keep a bounded tail so the approval dialog can
        # show it instead of the raw policy line.
        tool_intent_text = ""

        def _pending_tool_intent() -> str | None:
            collapsed = " ".join(tool_intent_text.split())
            return collapsed[:_MAX_TOOL_INTENT_CHARS] or None

        async def emit(
            kind: AgentEventKind,
            data: dict[str, object],
        ) -> AgentEvent:
            nonlocal tool_intent_text
            if kind in {AgentEventKind.TOOL_COMPLETED, AgentEventKind.TOOL_FAILED}:
                call_id = data.get("id")
                if isinstance(call_id, str):
                    self._microcompaction_state.record_tool_result_status(
                        call_id,
                        is_error=kind is AgentEventKind.TOOL_FAILED,
                    )
            if kind is AgentEventKind.TEXT_DELTA:
                text = data.get("text")
                if isinstance(text, str) and text:
                    tool_intent_text = (tool_intent_text + text)[-_MAX_TOOL_INTENT_SOURCE_CHARS:]
            elif kind is AgentEventKind.MODEL_STEP_STARTED:
                tool_intent_text = ""
            return await recorder_emit(kind, data)

        async def persist_workspace_undo_event(
            kind: AgentEventKind,
            data: dict[str, object],
        ) -> None:
            await recorder.persist_internal_event(kind, data)

        supervisor: AgentExecutionSupervisor | None = None
        # Keep the binding-lifetime request budget separate from the currently
        # selected provider identity.  A failover selection may expose a larger
        # capacity, but a later request can still fall back to a smaller or
        # unknown candidate.
        request_budget_window = self._provider_context_window
        active_provider_window = self._active_provider_window
        active_compaction_item: DurableCompactionItem | None = None
        compaction_decision_pending_for_next_cycle = False
        has_completed_model_step = False
        segment_number = 1
        segment_start_counters = ExecutionCounters()
        segment_progress_kinds: set[ProgressKind] = set()
        last_runtime_plan_content: str | None = None
        last_budget_pressure: ExecutionBudgetPressure | None = None
        replan_notice_active = False
        execution_efficiency = ExecutionEfficiencyController()
        latest_working_set_snapshot: WorkingSetSnapshot | None = None
        working_set_snapshot_known = self._working_set is None or session_id is None

        async def emit_efficiency_update(
            update: ExecutionEfficiencyUpdate | None,
            *,
            model_step: int,
        ) -> None:
            if update is None:
                return
            notice = self._context_builder.execution_efficiency_message(update)
            if notice is not None:
                context_items.append(notice)
            await recorder.emit_diagnostic(
                AgentEventKind.RUNTIME_TRACE_EFFICIENCY,
                update.to_event_data(step=model_step),
            )

        def verification_ready_for_finalize(report: VerificationReport) -> bool:
            if not report.final_output_gate_active or report.state is VerificationState.PASS:
                return True
            required = tuple(
                item
                for item in report.requirement_evaluations
                if item.strength is RequirementStrength.REQUIRED
            )
            return bool(required) and all(
                item.state
                in {RequirementEvaluationState.SATISFIED, RequirementEvaluationState.BLOCKED}
                for item in required
            )

        def execution_efficiency_task_state() -> tuple[bool | None, bool, bool, bool, bool]:
            plan = self._context_builder.plan
            plan_complete = (
                None
                if plan is None
                else all(step.status is PlanStepStatus.COMPLETED for step in plan.steps)
            )
            section_counts = (
                {
                    state.section: len(state.entries)
                    for state in latest_working_set_snapshot.sections
                }
                if latest_working_set_snapshot is not None
                else {}
            )
            # NEXT_STEPS is advisory task context; only the explicit
            # UNRESOLVED_WORK section is a known evidence blocker. An absent or
            # unreadable snapshot makes sufficiency unknown, not insufficient.
            unresolved_work = section_counts.get(WorkingSetSection.UNRESOLVED_WORK, 0) > 0
            working_set_complete = (
                latest_working_set_snapshot is not None
                and working_set_snapshot_known
                and latest_working_set_snapshot.revision > 0
                and section_counts.get(WorkingSetSection.GOAL, 0) > 0
                and section_counts.get(WorkingSetSection.PROGRESS, 0) > 0
                and not unresolved_work
                and section_counts.get(WorkingSetSection.NEXT_STEPS, 0) == 0
            )
            verification = verification_tracker.report()
            verification_ready = verification_ready_for_finalize(verification)
            return (
                plan_complete,
                working_set_complete,
                unresolved_work,
                verification.final_output_gate_active and not verification_ready,
                verification_ready,
            )

        async def refresh_working_set_state() -> None:
            nonlocal latest_working_set_snapshot, working_set_snapshot_known
            if self._working_set is None or session_id is None:
                return
            try:
                latest_working_set_snapshot = await self._working_set.read_working_set(
                    ReadWorkingSetRequest(session_id)
                )
                working_set_snapshot_known = True
            except Exception:
                # The phase is advisory: a missing snapshot cannot claim task
                # completion, but it is not evidence that more exploration is
                # required. Keep the completed tool batch successful.
                latest_working_set_snapshot = None
                working_set_snapshot_known = False

        async def emit_model_trace(
            kind: AgentEventKind,
            data: dict[str, object],
        ) -> None:
            if sink is None:
                return
            await recorder.emit_diagnostic(
                kind,
                {**data, "execution_phase": execution_efficiency.phase.value},
            )

        def disable_supervision(failure: str, error: Exception | None = None) -> None:
            nonlocal supervisor
            LOGGER.debug(
                "supervision disabled failure=%s error_type=%s",
                failure,
                type(error).__name__ if error is not None else "none",
            )
            supervisor = None

        def record_supervision(
            checkpoint: SupervisionCheckpoint,
            model_step: int,
            operation: Callable[[AgentExecutionSupervisor], SupervisorDecision],
            *,
            tool_name: str | None = None,
        ) -> SupervisorDecision | None:
            current = supervisor
            if current is None:
                return None
            try:
                decision = operation(current)
                record = SupervisionTraceRecord(
                    checkpoint,
                    model_step,
                    tool_name,
                    current.snapshot,
                    decision,
                )
                LOGGER.debug(
                    "supervision checkpoint=%s step=%s tool=%s decision=%s reason_code=%s "
                    "counters=%s status=%s replan_attempted=%s replan_count=%s "
                    "cycle_period=%s progress_since_replan=%s",
                    record.checkpoint.value,
                    record.model_step,
                    record.tool_name,
                    record.decision.kind.value,
                    record.decision.reason_code.value,
                    record.snapshot.counters,
                    record.snapshot.status.value,
                    record.decision.replan_attempted,
                    record.decision.replan_count,
                    record.decision.cycle_period,
                    record.decision.progress_since_replan,
                )
                if self._supervision_observer is not None:
                    try:
                        self._supervision_observer(record)
                    except Exception as observer_error:
                        LOGGER.warning(
                            "supervision observer failed checkpoint=%s error_type=%s",
                            checkpoint.value,
                            type(observer_error).__name__,
                        )
                return decision
            except Exception as error:
                LOGGER.warning(
                    "supervision checkpoint error checkpoint=%s error_type=%s",
                    checkpoint.value,
                    type(error).__name__,
                )
                return None

        def controlled_terminal_decision(
            decision: SupervisorDecision | None,
        ) -> SupervisorDecision | None:
            if self._execution_control_mode is not ExecutionControlMode.FINALIZE_TERMINAL:
                return None
            if decision is None:
                return None
            if decision.kind not in {
                SupervisorDecisionKind.FINALIZE,
                SupervisorDecisionKind.MARK_STUCK,
                SupervisorDecisionKind.MARK_BUDGET_LIMITED,
            }:
                return None
            return decision

        def select_terminal_decision(
            current: SupervisorDecision | None,
            candidate: SupervisorDecision | None,
        ) -> SupervisorDecision | None:
            candidate = controlled_terminal_decision(candidate)
            if candidate is None:
                return current
            if current is None:
                return candidate
            priority = {
                SupervisorDecisionKind.FINALIZE: 1,
                SupervisorDecisionKind.MARK_BUDGET_LIMITED: 2,
                SupervisorDecisionKind.MARK_STUCK: 3,
            }
            return candidate if priority[candidate.kind] > priority[current.kind] else current

        def append_runtime_plan_notice() -> None:
            """Append a plan revision after the latest durable turn item.

            Runtime plan notices are transient, but keeping each revision in
            the in-memory sequence makes the next request an append-only
            extension rather than a rewrite of its stable system prefix.

            在最新持久回合条目之后追加计划修订。运行时计划通知是临时的,但将每个修订
            保留在内存序列中,可使下一请求仅追加而不改写稳定 system 前缀。
            """

            nonlocal last_runtime_plan_content
            notice = self._context_builder.plan_runtime_message()
            if notice is None:
                if last_runtime_plan_content is not None:
                    context_items.append(
                        Message(
                            Role.USER,
                            "Runtime plan update:\nNo structured plan is currently active.",
                            synthetic_reason=SyntheticReason.RUNTIME_PLAN,
                        )
                    )
                    last_runtime_plan_content = None
                return
            if notice.content != last_runtime_plan_content:
                context_items.append(notice)
                last_runtime_plan_content = notice.content

        def append_budget_pressure_notice(*, include_model_reserve: bool) -> None:
            """Append only discrete runtime-pressure transitions.

            仅追加离散的运行时压力转换通知。
            """

            nonlocal last_budget_pressure
            current = supervisor
            if (
                current is None
                or self._execution_control_mode is not ExecutionControlMode.FINALIZE_TERMINAL
            ):
                return
            usage = current.budget_usage(include_model_reserve=include_model_reserve)
            if usage.pressure is last_budget_pressure:
                return
            last_budget_pressure = usage.pressure
            notice = self._context_builder.budget_runtime_message(usage)
            if notice is not None:
                context_items.append(notice)

        async def update_runtime_supervision_guidance(
            decision: SupervisorDecision | None,
        ) -> None:
            nonlocal replan_notice_active
            if self._execution_control_mode is not ExecutionControlMode.FINALIZE_TERMINAL:
                return
            if decision is not None and decision.kind is SupervisorDecisionKind.REPLAN:
                if not replan_notice_active:
                    context_items.append(self._context_builder.supervision_runtime_message())
                    replan_notice_active = True
                    await recorder.emit_diagnostic(
                        AgentEventKind.RUNTIME_TRACE_REPLAN,
                        {
                            "state": "started",
                            "reason_code": decision.reason_code.value,
                            "replan_count": decision.replan_count,
                            "cycle_period": decision.cycle_period,
                            "progress_since_replan": decision.progress_since_replan,
                        },
                    )
                return
            current = supervisor
            if (
                replan_notice_active
                and current is not None
                and current.snapshot.consecutive_no_progress_rounds == 0
            ):
                context_items.append(
                    self._context_builder.supervision_runtime_message(resolved=True)
                )
                replan_notice_active = False
                await recorder.emit_diagnostic(
                    AgentEventKind.RUNTIME_TRACE_REPLAN,
                    {"state": "resolved", "resolved": True},
                )

        def persistent_context_items() -> tuple[SessionItem, ...]:
            """Exclude all in-memory synthetic context from session writes.

            从会话写入中排除全部仅内存合成上下文。
            """

            return tuple(
                item
                for item in context_items
                if not (isinstance(item, Message) and item.synthetic_reason is not None)
            )

        def active_model_context_items() -> tuple[SessionItem, ...]:
            if active_context_boundary is None:
                return tuple(context_items)
            return (*active_context_seed, *context_items[active_context_boundary:])

        def active_persistent_context_items() -> tuple[SessionItem, ...]:
            return tuple(
                item
                for item in active_model_context_items()
                if not (isinstance(item, Message) and item.synthetic_reason is not None)
            )

        def annotate_request_context(context: ModelContext) -> ModelContext:
            source = model_request_source or ModelRequestSource.MAIN_TURN
            return replace(
                context,
                request_source=source,
                trajectory_id=self._cache_continuity.trajectory_id,
                context_generation=context_rollover_generation,
                cache_epoch=self._cache_continuity.cache_epoch,
                cache_boundary_reason=self._cache_continuity.pending_boundary,
                prompt_trajectory_enabled=prompt_trajectory_opted_in(),
            )

        def canonical_model_context() -> ModelContext:
            return ModelContext(
                tuple(context_items),
                context_source_provider,
                context_source_model,
                context_source_affinity,
                self._context_builder.reasoning_effort,
            )

        def projected_model_context() -> ModelContext:
            active_items = active_model_context_items()
            context = ModelContext(
                active_items,
                context_source_provider,
                context_source_model,
                context_source_affinity,
                self._context_builder.reasoning_effort,
            )
            if active_compaction_item is None:
                return context
            durable_context = ModelContext(
                active_persistent_context_items(),
                context_source_provider,
                context_source_model,
                context_source_affinity,
                self._context_builder.reasoning_effort,
            )
            rebuilt = (
                CompactionResumeRebuilder()
                .rebuild(
                    durable_context,
                    (active_compaction_item,),
                )
                .context
            )
            runtime_notices = tuple(
                item
                for item in active_items
                if isinstance(item, Message) and item.synthetic_reason is not None
            )
            return ModelContext(
                (*rebuilt.items, *runtime_notices),
                rebuilt.source_provider,
                rebuilt.source_model,
                rebuilt.source_context_affinity,
                rebuilt.reasoning_effort,
            )

        async def build_request_context(
            additional_items: Sequence[SessionItem] = (),
            *,
            projected: ModelContext | None = None,
            preview: bool = False,
        ) -> ModelContext:
            nonlocal latest_working_set_snapshot, working_set_snapshot_known
            context_started_at = monotonic()
            projected = projected if projected is not None else projected_model_context()
            working_set_message = None
            if self._working_set is not None and session_id is not None:
                working_set_snapshot = await self._working_set.read_working_set(
                    ReadWorkingSetRequest(session_id)
                )
                if not preview:
                    latest_working_set_snapshot = working_set_snapshot
                    working_set_snapshot_known = True
                if self._include_working_set_context:
                    working_set_message = working_set_snapshot.context_message(
                        self._tool_context.redaction_values
                    )
            model_items = await run_blocking(
                self._context_builder.build,
                (*projected.items, *additional_items),
                working_set_message=working_set_message,
                preview=preview,
            )
            context = annotate_request_context(
                ModelContext(
                    model_items,
                    projected.source_provider,
                    projected.source_model,
                    projected.source_context_affinity,
                    self._context_builder.reasoning_effort,
                )
            )
            if sink is not None:
                await recorder.emit_diagnostic(
                    AgentEventKind.RUNTIME_TRACE_CONTEXT_BUILD,
                    {
                        "duration_ms": max(0.0, (monotonic() - context_started_at) * 1000),
                        "item_count": len(context.items),
                        "estimated_tokens": estimate_context_tokens(context.items),
                        "context_generation": context.context_generation,
                        "cache_epoch": context.cache_epoch,
                        "request_source": context.request_source.value,
                    },
                )
            return context

        def fresh_context_seed_items() -> tuple[SessionItem, ...]:
            return tuple(
                item
                for item in context_items
                if isinstance(item, Message) and item.role is Role.SYSTEM
            ) + ((current_user_message,) if current_user_message is not None else ())

        def fresh_context_projection(generation: int) -> ModelContext:
            return ModelContext(
                (*fresh_context_seed_items(), _context_rollover_runtime_message(generation)),
                self._provider.provider_name,
                self._provider.model_name,
                getattr(self._provider, "context_affinity", None),
                self._context_builder.reasoning_effort,
            )

        def start_fresh_context_generation(generation: int | None = None) -> None:
            nonlocal pending_microcompaction_telemetry
            nonlocal active_compaction_item
            nonlocal active_context_boundary
            nonlocal active_context_seed
            nonlocal context_source_affinity
            nonlocal context_source_model
            nonlocal context_source_provider
            nonlocal context_rollover_generation
            nonlocal can_adopt_provider_origin
            if self._context_rollover is None:
                raise ConfigurationError("context rollover control is not configured")
            expected_generation = context_rollover_generation + 1
            if expected_generation > MAX_CONTEXT_GENERATION:
                raise ConfigurationError("context rollover generation limit reached")
            if generation is None:
                generation = expected_generation
            if generation != expected_generation:
                raise ConfigurationError("context rollover generation changed concurrently")
            context_rollover_generation = generation
            self._cache_continuity.advance(
                CacheBoundaryReason.FRESH_CONTEXT_ROLLOVER,
                generation=context_rollover_generation,
            )
            self._context_builder.reset_projection_epoch()
            self._microcompaction_state.begin_scope(session_id, context_rollover_generation)
            pending_microcompaction_telemetry = None
            active_context_seed = fresh_context_seed_items()
            active_context_boundary = len(context_items)
            context_items.append(_context_rollover_runtime_message(context_rollover_generation))
            # The durable generation boundary authorizes a fresh contextual
            # projection, including any Project Memory written during the
            # previous generation.
            self._context_builder.invalidate_project_memory_snapshot()
            # The new generation deliberately excludes all prior preserved
            # provider state.  Bind any native state produced after this
            # boundary to the provider that actually owns the fresh request,
            # including a pre-output failover candidate.
            context_source_provider = self._provider.provider_name
            context_source_model = self._provider.model_name
            context_source_affinity = getattr(self._provider, "context_affinity", None)
            # The new active projection contains no prior preserved state, so
            # a provider selected after this boundary may safely become the
            # durable origin for native state produced in this generation.
            can_adopt_provider_origin = True
            # A compaction record belongs to the previous active projection;
            # the next request starts from the new generation directly.
            active_compaction_item = None

        def has_discardable_active_history() -> bool:
            return any(
                item is not current_user_message
                and not (isinstance(item, Message) and item.role is Role.SYSTEM)
                for item in active_persistent_context_items()
            )

        async def attempt_automatic_context_rollover(
            *,
            context: ModelContext,
            additional_items: Sequence[SessionItem],
            preflight: ContextPreflightAssessment,
            tool_definitions: Sequence[ToolDefinition],
            request_budget_window: ProviderContextWindow | None,
        ) -> tuple[bool, bool, bool, ModelContext]:
            """Try one durable fresh-context transition after compaction.

            The loop owns the bounded decision, but the session controller owns
            the durable marker and pending turn anchor.  A prospective fresh
            projection is built before the write so a rollover is attempted
            only when dropping the active history changes the actual request
            accounting.  The returned booleans are respectively eligibility,
            attempted, and committed in-memory success.
            """

            if (
                self._execution_control_mode is not ExecutionControlMode.FINALIZE_TERMINAL
                or turn_source is not TurnSource.USER
                or plan_execution_requested
                or self._context_rollover is None
                or self._compaction_runtime_gate is None
                or self._session_store is None
                or session_id is None
                or turn_id is None
                or has_completed_model_step
                or context_rollover_generation >= MAX_CONTEXT_GENERATION
                or preflight.status is not ContextPreflightStatus.BLOCKED
                or not preflight.compaction_attempted
                or preflight.capacity_tokens is None
                or preflight.irreducible_tokens is None
                or preflight.irreducible_tokens >= preflight.capacity_tokens
                or preflight.context_tokens is None
                or automatic_rollover_attempted
                or not has_discardable_active_history()
            ):
                return False, False, False, context

            next_generation = context_rollover_generation + 1
            prospective = await build_request_context(
                additional_items,
                projected=fresh_context_projection(next_generation),
                preview=True,
            )
            prospective_preflight = assess_context_preflight(
                context=prospective,
                tools=tool_definitions,
                provider=self._provider.provider_name,
                model=self._provider.model_name,
                context_affinity=getattr(self._provider, "context_affinity", None),
                reasoning_effort=prospective.reasoning_effort,
                provider_window=request_budget_window,
                max_output_tokens=self._provider_max_output_tokens,
                compaction_attempted=True,
            )
            if (
                prospective_preflight.status is not ContextPreflightStatus.SAFE
                or prospective_preflight.context_tokens is None
                or preflight.context_tokens is None
                or prospective_preflight.context_tokens >= preflight.context_tokens
            ):
                # Previewing a fresh projection is not a durable rollover. A
                # blocked or unknown preview must leave the existing marker
                # and pending-boundary state untouched.
                return True, True, False, context
            boundary = len(persistent_context_items())
            try:
                state = await self._context_rollover.advance_context_rollover(
                    AdvanceContextRolloverRequest(
                        session_id,
                        history_item_boundary=boundary,
                        turn_id=turn_id,
                    )
                )
            except (SessionError, TypeError, ValueError) as error:
                # A failed durable transition must not be replaced with an
                # in-memory fresh projection.  The caller will take the
                # existing deterministic context-budget finalization path.
                LOGGER.debug(
                    "automatic context rollover could not be committed error_type=%s",
                    type(error).__name__,
                )
                return True, True, False, context
            start_fresh_context_generation(state.generation)
            await recorder.emit_diagnostic(
                AgentEventKind.RUNTIME_TRACE_CONTEXT_ROLLOVER,
                {"context_generation": context_rollover_generation, "reason": "automatic"},
            )
            return True, True, True, await build_request_context(additional_items)

        def context_preflight_event_data(
            assessment: ContextPreflightAssessment,
            *,
            microcompaction: MicrocompactionTelemetry | None = None,
            automatic_rollover_eligible: bool = False,
            automatic_rollover_attempted: bool = False,
            automatic_rollover_succeeded: bool = False,
        ) -> dict[str, object]:
            data = assessment.to_event_data()
            data.update(
                {
                    "automatic_rollover_eligible": automatic_rollover_eligible,
                    "automatic_rollover_attempted": automatic_rollover_attempted,
                    "automatic_rollover_succeeded": automatic_rollover_succeeded,
                }
            )
            if microcompaction is not None:
                data["microcompaction"] = microcompaction.to_event_data()
            return data

        def allocate_model_tool_result_limits(
            *,
            context: ModelContext,
            assistant_message: Message,
            preserved_context_items: Sequence[PreservedContextItem],
            calls: Sequence[ToolCall],
            tool_definitions: Sequence[ToolDefinition],
        ) -> dict[int, tuple[int, int]]:
            """Allocate one deterministic model-result share per tool call.

            The executor still owns each complete canonical result.  This
            helper only supplies the ordered batch boundary with a bounded
            model-facing share after reserving the current request, tool
            schemas, output reserve, and preflight margin.
            """

            if len(calls) < 2:
                return {}

            empty_results = tuple(
                Message(Role.TOOL, name=call.name, tool_call_id=call.id) for call in calls
            )
            base_context = ModelContext(
                (
                    *context.items,
                    *preserved_context_items,
                    assistant_message,
                    *empty_results,
                ),
                context.source_provider,
                context.source_model,
                context.source_context_affinity,
                context.reasoning_effort,
            )
            base_preflight = assess_context_preflight(
                context=base_context,
                tools=tool_definitions,
                provider=self._provider.provider_name,
                model=self._provider.model_name,
                context_affinity=getattr(self._provider, "context_affinity", None),
                reasoning_effort=base_context.reasoning_effort,
                provider_window=request_budget_window,
                max_output_tokens=self._provider_max_output_tokens,
            )
            aggregate_token_limit = MAX_MODEL_TOOL_RESULT_ESTIMATED_TOKENS
            if (
                base_preflight.capacity_tokens is not None
                and base_preflight.estimated_total_tokens is not None
            ):
                aggregate_token_limit = min(
                    aggregate_token_limit,
                    max(
                        0,
                        base_preflight.capacity_tokens - base_preflight.estimated_total_tokens,
                    ),
                )
            output_byte_limit = max(0, self._tool_context.output_byte_limit)
            aggregate_byte_limit = min(
                MAX_MODEL_TOOL_RESULT_BYTES,
                output_byte_limit * len(calls),
            )

            def split_budget(total: int) -> tuple[int, ...]:
                share, remainder = divmod(total, len(calls))
                return tuple(share + (index < remainder) for index in range(len(calls)))

            token_shares = split_budget(aggregate_token_limit)
            byte_shares = split_budget(aggregate_byte_limit)
            return {
                id(call): (byte_limit, token_limit)
                for call, byte_limit, token_limit in zip(
                    calls,
                    byte_shares,
                    token_shares,
                    strict=True,
                )
            }

        async def emit_budget_usage() -> None:
            current = supervisor
            if (
                current is None
                or self._execution_control_mode is not ExecutionControlMode.FINALIZE_TERMINAL
            ):
                return
            usage = current.budget_usage()
            await emit(AgentEventKind.EXECUTION_BUDGET_UPDATED, usage.to_event_data())

        async def maybe_compact_context(
            safe_point: ContextCompactionSafePoint,
            *,
            step: int,
            usage_context: ModelContext,
            usage_override: CompactionContextUsage | None = None,
            provider_window_override: ProviderContextWindow | None = None,
            allow_reactive_overflow: bool = False,
        ) -> tuple[SupervisorDecision | None, bool]:
            nonlocal active_compaction_item
            gate = self._compaction_runtime_gate
            compaction_window = provider_window_override or active_provider_window
            if (
                (
                    not allow_reactive_overflow
                    and self._execution_control_mode is not ExecutionControlMode.FINALIZE_TERMINAL
                )
                or (not has_completed_model_step and usage_override is None)
                or gate is None
                or compaction_window is None
                or self._session_store is None
                or session_id is None
            ):
                return None, False
            source_context = ModelContext(
                active_persistent_context_items(),
                context_source_provider,
                context_source_model,
                context_source_affinity,
                self._context_builder.reasoning_effort,
            )
            request = gate.build_automatic_request(
                source_context=source_context,
                usage_context=usage_context,
                boundary=ContextCompactionRuntimeBoundary(safe_point, step),
                provider_window=compaction_window,
                protected_item_count=(
                    1
                    if source_context.items
                    and isinstance(source_context.items[0], Message)
                    and source_context.items[0].role is Role.SYSTEM
                    else 0
                ),
                session_id=session_id,
                compaction_id=f"compact-{uuid.uuid4().hex}",
                created_at=datetime.now(UTC),
                usage_override=usage_override,
            )
            assessment = gate.assess(request)
            if not assessment.will_trigger:
                return None, False
            plan = assessment.trigger.plan
            if (
                active_compaction_item is not None
                and active_compaction_item.source_item_count == plan.source_item_count
                and active_compaction_item.candidate_range == plan.candidate_range
            ):
                if (
                    self._context_rollover is None
                    and plan.decision is ContextCompactionDecision.REQUIRED
                ):
                    return (
                        SupervisorDecision(
                            SupervisorDecisionKind.MARK_BUDGET_LIMITED,
                            "context remains above its hard limit after bounded compaction",
                            AgentExecutionStatus.BUDGET_LIMITED,
                            False,
                            SupervisorReasonCode.CONTEXT_WINDOW_BUDGET,
                        ),
                        True,
                    )
                # The existing projection already represents this source
                # range.  Do not invoke a second summarizer, but consume this
                # cycle's bounded compaction decision so preflight can decide
                # whether the request is safe or should cross the automatic
                # fresh-context boundary.
                return None, True
            await emit(
                AgentEventKind.CONTEXT_COMPACTION_STARTED,
                {
                    "safe_point": safe_point.value,
                    "decision": plan.decision.value,
                    "source_item_count": plan.source_item_count,
                    "candidate_item_count": plan.candidate_item_count,
                },
            )
            try:
                result = await gate.trigger(request)
            except ContextCompactionTimeoutError:
                return (
                    SupervisorDecision(
                        SupervisorDecisionKind.MARK_BUDGET_LIMITED,
                        "automatic context compaction exceeded its wall-clock budget",
                        AgentExecutionStatus.BUDGET_LIMITED,
                        False,
                        SupervisorReasonCode.WALL_TIME_BUDGET,
                    ),
                    True,
                )
            persistence = result.trigger_result.persistence
            if persistence is None:
                return None, True
            active_compaction_item = persistence.item
            self._cache_continuity.advance(CacheBoundaryReason.FULL_COMPACTION)
            self._context_builder.reset_projection_epoch()
            await emit(
                AgentEventKind.CONTEXT_COMPACTION_COMPLETED,
                {
                    "safe_point": safe_point.value,
                    "source_item_count": persistence.item.source_item_count,
                    "candidate_item_count": (
                        persistence.item.candidate_range[1] - persistence.item.candidate_range[0]
                    ),
                    "summary_tokens": persistence.item.summary_tokens,
                    "summary_truncated": persistence.item.summary_truncated,
                },
            )
            return None, True

        def outcome_for_terminal_decision(
            decision: SupervisorDecision,
        ) -> AgentExecutionOutcome:
            status = (
                AgentExecutionStatus.STUCK
                if decision.kind is SupervisorDecisionKind.MARK_STUCK
                else AgentExecutionStatus.BUDGET_LIMITED
            )
            return AgentExecutionOutcome(
                status,
                decision.reason_code,
                finalized=True,
                recoverable=True,
                detail=decision.detail,
            )

        workspace_evidence: list[str] = []
        verification_acquisition_attempted = False

        def record_workspace_evidence(report: WorkspaceChangeReport) -> None:
            for change in report.files:
                path = redact_sensitive_text(
                    change.path,
                    explicit_values=self._tool_context.redaction_values,
                )
                workspace_evidence.append(
                    f"{change.status} {path} (+{change.additions}/-{change.deletions})"
                )

        async def maybe_acquire_explicit_verification(*, model_step: int) -> None:
            """Run the configured verification command once at the final gate.

            The command is intentionally represented as an ordinary Bash tool
            call.  That keeps permission, sandbox, cancellation, recovery,
            observation, and workspace-generation ownership in their existing
            collaborators.
            """

            nonlocal verification_acquisition_attempted
            if verification_acquisition_attempted or verification_command is None:
                return
            if (
                not self._final_output_gate_enabled
                or turn_source is not TurnSource.USER
                or plan_execution_requested
                or verification_requirements is None
                or DEFAULT_NORMAL_MUTATION_REQUIREMENT_ID
                not in verification_requirements.requirement_ids
                or verification_tracker.workspace_generation <= 0
            ):
                return
            report = verification_tracker.report()
            evaluation = next(
                (
                    item
                    for item in report.requirement_evaluations
                    if item.requirement_id == DEFAULT_NORMAL_MUTATION_REQUIREMENT_ID
                ),
                None,
            )
            if evaluation is None or evaluation.state not in {
                RequirementEvaluationState.NO_EVIDENCE,
                RequirementEvaluationState.STALE,
            }:
                return

            verification_acquisition_attempted = True
            call = ToolCall(
                f"verification-{uuid.uuid4().hex}",
                "bash",
                {"command": verification_command},
            )
            assistant_message = Message(Role.ASSISTANT, tool_calls=(call,))
            messages.append(assistant_message)
            if persist_turn_context:
                context_items.append(assistant_message)
            verification_started_at = monotonic()
            observation = await self._tool_executor.execute(
                call,
                messages,
                context_items,
                emit,
                session_id,
                interrupted_observation_sink=verification_tracker.observe,
                turn_id=turn_id,
                workspace_undo_event_sink=persist_workspace_undo_event,
                workspace_change_sink=(
                    record_workspace_evidence
                    if self._execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL
                    else None
                ),
                recovery_started_sink=(
                    (
                        lambda tool_id, tool_name, side_effecting: recorder.record_tool_started(
                            tool_id=tool_id,
                            tool_name=tool_name,
                            side_effecting=side_effecting,
                        )
                    )
                    if self._session_store is not None
                    and session_id is not None
                    and turn_id is not None
                    else None
                ),
                verification_requirements=verification_requirements,
                emit_diagnostic=recorder.emit_diagnostic,
            )
            await recorder.emit_diagnostic(
                AgentEventKind.RUNTIME_TRACE_VERIFICATION,
                {
                    "status": "failed"
                    if observation is not None and observation.is_error
                    else "succeeded",
                    "duration_ms": max(0.0, (monotonic() - verification_started_at) * 1000),
                },
            )
            if observation is not None:
                verification_tracker.observe(observation)
            await emit_efficiency_update(
                execution_efficiency.verification_completed(
                    successful=(
                        observation is not None
                        and observation.verification is not None
                        and observation.verification.outcome is VerificationOutcome.SUCCESS
                    )
                ),
                model_step=model_step,
            )

        def finalization_evidence(
            decision: SupervisorDecision | None,
        ) -> FinalizationEvidence:
            verification = verification_tracker.report()
            reason_code = (
                decision.reason_code if decision is not None else SupervisorReasonCode.NONE
            )
            return FinalizationEvidence(
                reason_code,
                workspace_changes=tuple(workspace_evidence),
                verification=verification.confirmed_items,
                unverified_items=(
                    *verification.unverified_items,
                    "No additional verification should be claimed without recorded evidence.",
                ),
                verification_state=verification.state,
                verification_evidence=verification.evidence,
                verification_workspace_generation=verification.workspace_generation,
                requirement_evaluations=verification.requirement_evaluations,
                blocker=(
                    f"Execution stopped because {decision.reason_code.value.replace('_', ' ')}."
                    if decision is not None
                    else None
                ),
                uncertainty=(
                    "The final response is limited to evidence already recorded in the conversation.",
                ),
            )

        async def complete_finalized_turn(
            decision: SupervisorDecision,
            *,
            step: int,
            deterministic_fallback_only: bool = False,
        ) -> AgentRunResult:
            # A repeated context-budget decision means that the durable
            # compaction projection already covers this source range but the
            # request still cannot fit.  Do not issue an oversized finalizer
            # request; the deterministic fallback is the only bounded path.
            deterministic_fallback_only = deterministic_fallback_only or (
                decision.reason_code is SupervisorReasonCode.CONTEXT_WINDOW_BUDGET
            )
            should_acquire_verification = decision.kind not in {
                SupervisorDecisionKind.MARK_BUDGET_LIMITED,
                SupervisorDecisionKind.MARK_STUCK,
            }
            try:
                if should_acquire_verification:
                    await maybe_acquire_explicit_verification(model_step=step)
            finally:
                (
                    plan_complete,
                    _,
                    unresolved_work,
                    _,
                    verification_ready,
                ) = execution_efficiency_task_state()
                await emit_efficiency_update(
                    execution_efficiency.finalize(
                        model_has_no_tool_calls=False,
                        plan_complete=plan_complete,
                        unresolved_work=unresolved_work,
                        verification_ready=verification_ready,
                    ),
                    model_step=step,
                )
            if (
                decision.reason_code is SupervisorReasonCode.MODEL_CALL_BUDGET
                and step >= effective_max_steps
            ):
                decision = SupervisorDecision(
                    SupervisorDecisionKind.MARK_BUDGET_LIMITED,
                    "agent reached its hard model-step limit",
                    AgentExecutionStatus.BUDGET_LIMITED,
                    False,
                    SupervisorReasonCode.MODEL_STEP_LIMIT,
                )
            outcome = outcome_for_terminal_decision(decision)
            await emit(
                AgentEventKind.FINALIZING_STARTED,
                {
                    "execution_status": outcome.status.value,
                    "execution_reason": outcome.reason_code.value
                    if outcome.reason_code is not None
                    else None,
                    "recoverable": outcome.recoverable,
                    "execution_detail": execution_detail_data(outcome.detail),
                },
            )
            evidence = finalization_evidence(decision)
            if deterministic_fallback_only:
                finalization = deterministic_fallback_result(evidence)
            else:
                finalizer = self._finalizer_factory(
                    self._provider,
                    self._finalizer_max_attempts,
                    self._tool_context.redaction_values,
                )
                finalizer_context = self._microcompaction_state.project_cached(
                    projected_model_context(),
                    session_id=session_id,
                    context_generation=context_rollover_generation,
                    compaction_id=(
                        active_compaction_item.compaction_id
                        if active_compaction_item is not None
                        else None
                    ),
                ).context
                finalizer_started_at = monotonic()
                finalizer_error_type: str | None = None
                finalizer_provider_request_count = 0
                try:
                    finalization = await finalizer.finalize(
                        finalizer_context,
                        evidence,
                    )
                    if isinstance(finalization, FinalizationResult):
                        finalizer_provider_request_count = len(finalization.attempts)
                    if (
                        not isinstance(finalization, FinalizationResult)
                        or not finalization.response.strip()
                    ):
                        raise ValueError("finalizer returned an invalid response")
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    finalizer_error_type = type(error).__name__
                    LOGGER.warning(
                        "execution finalizer failed; using deterministic fallback error_type=%s",
                        finalizer_error_type,
                    )
                    finalization = deterministic_fallback_result(evidence)
                await recorder.emit_diagnostic(
                    AgentEventKind.RUNTIME_TRACE_FINALIZER,
                    {
                        "status": finalization.status.value,
                        "attempts": len(finalization.attempts),
                        "input_tokens": finalization.total_input_tokens,
                        "output_tokens": finalization.total_output_tokens,
                        "duration_ms": max(0.0, (monotonic() - finalizer_started_at) * 1000),
                        "source": "execution_finalizer",
                        "provider_request_count": finalizer_provider_request_count,
                        "error_type": finalizer_error_type or "",
                        "execution_phase": execution_efficiency.phase.value,
                    },
                )
            return await complete_finalization_result(finalization, decision, step=step)

        async def complete_gated_terminal_turn(
            candidate: FinalResponseContract,
            *,
            step: int,
        ) -> AgentRunResult:
            """Replace a gated model candidate before any public/durable commit."""

            if candidate.is_committed:
                raise ConfigurationError("gated terminal candidate must remain provisional")
            try:
                await maybe_acquire_explicit_verification(model_step=step)
            finally:
                (
                    plan_complete,
                    _,
                    unresolved_work,
                    _,
                    verification_ready,
                ) = execution_efficiency_task_state()
                await emit_efficiency_update(
                    execution_efficiency.finalize(
                        model_has_no_tool_calls=True,
                        plan_complete=plan_complete,
                        unresolved_work=unresolved_work,
                        verification_ready=verification_ready,
                    ),
                    model_step=step,
                )
            await emit(
                AgentEventKind.FINALIZING_STARTED,
                {
                    "execution_status": AgentExecutionStatus.FINALIZING.value,
                    "execution_reason": SupervisorReasonCode.NONE.value,
                    "recoverable": False,
                },
            )
            evidence = finalization_evidence(None)
            finalizer_started_at = monotonic()
            finalizer_error_type: str | None = None
            finalizer_provider_request_count = 0
            try:
                finalizer = self._finalizer_factory(
                    self._provider,
                    self._finalizer_max_attempts,
                    self._tool_context.redaction_values,
                )
                finalizer_context = self._microcompaction_state.project_cached(
                    projected_model_context(),
                    session_id=session_id,
                    context_generation=context_rollover_generation,
                    compaction_id=(
                        active_compaction_item.compaction_id
                        if active_compaction_item is not None
                        else None
                    ),
                ).context
                finalization = await finalizer.finalize(
                    finalizer_context,
                    evidence,
                )
                if isinstance(finalization, FinalizationResult):
                    finalizer_provider_request_count = len(finalization.attempts)
                if (
                    not isinstance(finalization, FinalizationResult)
                    or not finalization.response.strip()
                ):
                    raise ValueError("finalizer returned an invalid response")
                if finalization.status is not FinalizationStatus.COMPLETED:
                    finalization = deterministic_fallback_result(evidence)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                finalizer_error_type = type(error).__name__
                LOGGER.debug(
                    "verification-gated finalizer failed; using deterministic fallback "
                    "error_type=%s",
                    type(error).__name__,
                )
                finalization = deterministic_fallback_result(evidence)
            await recorder.emit_diagnostic(
                AgentEventKind.RUNTIME_TRACE_FINALIZER,
                {
                    "status": finalization.status.value,
                    "attempts": len(finalization.attempts),
                    "input_tokens": finalization.total_input_tokens,
                    "output_tokens": finalization.total_output_tokens,
                    "duration_ms": max(0.0, (monotonic() - finalizer_started_at) * 1000),
                    "source": "gated_finalizer",
                    "provider_request_count": finalizer_provider_request_count,
                    "error_type": finalizer_error_type or "",
                    "execution_phase": execution_efficiency.phase.value,
                },
            )
            return await complete_finalization_result(finalization, None, step=step)

        async def complete_finalization_result(
            finalization: FinalizationResult,
            decision: SupervisorDecision | None,
            *,
            step: int,
        ) -> AgentRunResult:
            result_outcome = (
                outcome_for_terminal_decision(decision) if decision is not None else None
            )
            completion_outcome = result_outcome or AgentExecutionOutcome(
                AgentExecutionStatus.COMPLETED,
                None,
                finalized=False,
                recoverable=False,
            )
            verification = verification_tracker.report()
            response_source = (
                ResponseSource.EVIDENCE_AWARE_FINALIZER
                if finalization.status is FinalizationStatus.COMPLETED
                else ResponseSource.DETERMINISTIC_FALLBACK
            )
            response_contract = FinalResponseContract.committed(
                finalization.response,
                source=response_source,
                verification=verification,
            )
            final_message = Message(Role.ASSISTANT, finalization.response)
            # Every finalizer/fallback response crosses the same atomic
            # completion boundary.  Keep it out of the shared transcript and
            # public event sink until the response event and TURN_COMPLETED
            # have been committed together.
            defer_final_message_commit = True
            result_items = (
                (*persistent_context_items(), final_message)
                if persist_turn_context and defer_final_message_commit
                else persistent_context_items()
                if persist_turn_context
                else turn_context_prefix
            )
            completion_data: dict[str, object] = {
                "step": step,
                "stop_reason": finalization.stop_reason,
                "input_tokens": finalization.total_input_tokens,
                "output_tokens": finalization.total_output_tokens,
                "duration_seconds": monotonic() - turn_started_at,
                "execution_status": completion_outcome.status.value,
                "execution_reason": (
                    completion_outcome.reason_code.value
                    if completion_outcome.reason_code is not None
                    else None
                ),
                "finalized": completion_outcome.finalized,
                "recoverable": completion_outcome.recoverable,
                "execution_detail": execution_detail_data(completion_outcome.detail),
                "finalization_status": finalization.status.value,
                "finalization_attempts": len(finalization.attempts),
                "illegal_tool_calls": finalization.illegal_tool_calls,
            }
            if decision is not None:
                completion_data.update(
                    {
                        "replan_attempted": decision.replan_attempted,
                        "replan_count": decision.replan_count,
                        "cycle_period": decision.cycle_period,
                        "progress_since_replan": decision.progress_since_replan,
                    }
                )
            await finalize_turn_completion(
                completion_outcome,
                completion_data,
                result_items,
                response_contract=response_contract,
                committed_response=finalization.response,
            )
            if defer_final_message_commit:
                messages.append(final_message)
                if persist_turn_context:
                    context_items.append(final_message)
            return AgentRunResult(
                session_id,
                finalization.response,
                tuple(messages),
                result_items,
                tuple(events),
                step,
                self._context_builder.plan,
                completion_outcome,
                turn_id,
                verification=verification,
                response_contract=response_contract,
            )

        response_parts: list[str] = []
        # A completion reminder is intentionally a one-request tail item.  It
        # is acknowledged only after a completed provider response, after
        # which it must not be shown again.  Keeping it outside
        # ``context_items`` preserves that lifecycle while the durable
        # conversation prefix remains append-only.
        #
        # 完成提醒有意作为仅一次请求的尾部条目。仅在 Provider 完成响应后确认,此后不得
        # 再展示。将其放在 ``context_items`` 之外可保持该生命周期,同时持久化对话前缀仍
        # 仅追加。
        completion_reminders: list[Message] = []
        pending_terminal_decision: SupervisorDecision | None = None
        try:
            try:
                if self._budgeted_supervisor_factory is not None:
                    supervisor = self._budgeted_supervisor_factory(effective_budget)
                elif self._supervisor_factory is not None:
                    supervisor = self._supervisor_factory()
                    if execution_budget_override is not None and isinstance(
                        supervisor, AgentExecutionSupervisor
                    ):
                        supervisor.apply_budget_override(effective_budget)
                else:
                    raise TypeError("an execution supervisor factory is required")
                if not isinstance(supervisor, AgentExecutionSupervisor):
                    raise TypeError("supervisor_factory must return an AgentExecutionSupervisor")
                supervisor.start_turn()
            except Exception as error:
                disable_supervision("start_turn", error)
            await emit(
                AgentEventKind.SESSION_STARTED,
                {
                    "session_id": session_id or "",
                    "provider": self._provider.provider_name,
                    "model": self._provider.model_name,
                },
            )
            if turn_source is TurnSource.BACKGROUND_TASK_AUTO_WAKE:
                assert background_tasks is not None
                pending_completions = await background_tasks.pending_completions()
                await emit(
                    AgentEventKind.BACKGROUND_TASK_AUTO_WAKE_STARTED,
                    {
                        "count": min(
                            len(pending_completions),
                            BACKGROUND_TASK_COMPLETION_BATCH_LIMIT,
                        ),
                        "remaining_count": max(
                            0,
                            len(pending_completions) - BACKGROUND_TASK_COMPLETION_BATCH_LIMIT,
                        ),
                        "model_context_only": True,
                    },
                )
            if session_task is not None:
                await emit(AgentEventKind.SESSION_TASK_STARTED, {"task": session_task.to_dict()})
            if plan_execution_requested:
                assert self._context_builder.plan is not None
                await emit(
                    AgentEventKind.PLAN_EXECUTION_REQUESTED,
                    {"plan": self._context_builder.plan.to_dict()},
                )
            if turn_source is TurnSource.USER:
                user_message = Message(Role.USER, prompt, content_parts=prompt_parts)
                current_user_message = user_message
                context_items.append(user_message)
                messages.append(user_message)
                await emit(AgentEventKind.USER_MESSAGE, {"content": user_message.model_content()})
            append_runtime_plan_notice()

            if (
                self._execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL
                and self._compaction_runtime_gate is not None
                and active_provider_window is not None
                and self._session_store is not None
                and session_id is not None
            ):
                records = await self._session_store.load_compaction_items(session_id)
                resumed = rebuild_context_from_latest_compatible_compaction(
                    ModelContext(
                        active_persistent_context_items(),
                        context_source_provider,
                        context_source_model,
                        context_source_affinity,
                        self._context_builder.reasoning_effort,
                    ),
                    records,
                )
                if resumed.applied_compaction_ids:
                    selected_id = resumed.applied_compaction_ids[0]
                    active_compaction_item = next(
                        record for record in records if record.compaction_id == selected_id
                    )

            for step in range(1, effective_max_steps + 1):
                if pending_terminal_decision is not None:
                    return await complete_finalized_turn(pending_terminal_decision, step=step - 1)
                step_started_at = monotonic()
                automatic_rollover_eligible = False
                automatic_rollover_attempted = False
                automatic_rollover_succeeded = False
                compaction_attempted_this_cycle = compaction_decision_pending_for_next_cycle
                compaction_decision_pending_for_next_cycle = False
                await emit(AgentEventKind.MODEL_STEP_STARTED, {"step": step})
                if step == 1:
                    await emit_efficiency_update(
                        execution_efficiency.start(),
                        model_step=step,
                    )
                completion_batch: tuple[BackgroundTaskSnapshot, ...] = ()
                if background_tasks is not None:
                    pending_completions = await background_tasks.pending_completions()
                    completion_batch = pending_completions[:BACKGROUND_TASK_COMPLETION_BATCH_LIMIT]
                    if completion_batch:
                        remaining_count = len(pending_completions) - len(completion_batch)
                        completion_reminders.append(
                            Message(
                                Role.USER,
                                format_background_task_completion_reminder(
                                    completion_batch,
                                    remaining_count=remaining_count,
                                    task_output_tool=(
                                        "task_output"
                                        if self._tools.get("task_output") is not None
                                        else None
                                    ),
                                    include_output=(
                                        turn_source is TurnSource.BACKGROUND_TASK_AUTO_WAKE
                                    ),
                                    redaction_values=(
                                        self._tool_context.redaction_values
                                        if turn_source is TurnSource.BACKGROUND_TASK_AUTO_WAKE
                                        else ()
                                    ),
                                ),
                                synthetic_reason=SyntheticReason.RUNTIME_BACKGROUND_TASK,
                            )
                        )
                        await emit(
                            AgentEventKind.BACKGROUND_TASK_COMPLETION_REMINDER,
                            {
                                "task_ids": [snapshot.task_id for snapshot in completion_batch],
                                "statuses": [
                                    snapshot.status.value for snapshot in completion_batch
                                ],
                                "count": len(completion_batch),
                                "remaining_count": remaining_count,
                                "model_context_only": True,
                            },
                        )
                append_budget_pressure_notice(include_model_reserve=True)
                context = await build_request_context(completion_reminders)
                tool_definitions = tuple(self._tools.definitions())
                if self._execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL:
                    # Reject requests whose immutable request cost alone
                    # cannot fit before consulting the automatic compaction
                    # boundary.  Conversation history is the only reducible
                    # component and is handled by the bounded path below.
                    initial_preflight = assess_context_preflight(
                        context=context,
                        tools=tool_definitions,
                        provider=self._provider.provider_name,
                        model=self._provider.model_name,
                        context_affinity=getattr(self._provider, "context_affinity", None),
                        reasoning_effort=context.reasoning_effort,
                        provider_window=request_budget_window,
                        max_output_tokens=self._provider_max_output_tokens,
                        compaction_attempted=False,
                    )
                    if initial_preflight.status is ContextPreflightStatus.BLOCKED:
                        await emit(
                            AgentEventKind.CONTEXT_PREFLIGHT,
                            context_preflight_event_data(initial_preflight),
                        )
                        preflight_decision = SupervisorDecision(
                            SupervisorDecisionKind.MARK_BUDGET_LIMITED,
                            "context request has an irreducible cost above its configured budget",
                            AgentExecutionStatus.BUDGET_LIMITED,
                            False,
                            SupervisorReasonCode.CONTEXT_WINDOW_BUDGET,
                        )
                        return await complete_finalized_turn(
                            preflight_decision,
                            step=step - 1,
                            deterministic_fallback_only=True,
                        )
                prior_compaction_item = active_compaction_item
                microcompaction = None
                microcompaction_avoids_full_compaction = False
                if self._execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL:
                    trigger_reason = (
                        MicrocompactionTriggerReason.CONTEXT_PRESSURE
                        if initial_preflight.status is ContextPreflightStatus.COMPACTION_REQUIRED
                        and turn_source is TurnSource.USER
                        and not plan_execution_requested
                        else None
                    )
                    microcompaction = self._microcompaction_state.evaluate(
                        context,
                        session_id=session_id,
                        context_generation=context_rollover_generation,
                        current_user_message=current_user_message,
                        compaction_id=(
                            active_compaction_item.compaction_id
                            if active_compaction_item is not None
                            else None
                        ),
                        trigger_reason=trigger_reason,
                    )
                    if (
                        microcompaction.telemetry is not None
                        and microcompaction.telemetry.groups_compacted > 0
                    ):
                        self._cache_continuity.advance(CacheBoundaryReason.MICROCOMPACTION_BATCH)
                    context = microcompaction.context
                    micro_preflight = assess_context_preflight(
                        context=context,
                        tools=tool_definitions,
                        provider=self._provider.provider_name,
                        model=self._provider.model_name,
                        context_affinity=getattr(self._provider, "context_affinity", None),
                        reasoning_effort=context.reasoning_effort,
                        provider_window=request_budget_window,
                        max_output_tokens=self._provider_max_output_tokens,
                        compaction_attempted=compaction_attempted_this_cycle,
                    )
                    microcompaction_avoids_full_compaction = (
                        microcompaction.has_compacted_results
                        and micro_preflight.status is ContextPreflightStatus.SAFE
                    )
                cycle_microcompaction_telemetry = (
                    microcompaction.telemetry
                    if microcompaction is not None and microcompaction.telemetry is not None
                    else pending_microcompaction_telemetry
                )

                if not microcompaction_avoids_full_compaction:
                    compaction_decision, compaction_decision_consumed = await maybe_compact_context(
                        ContextCompactionSafePoint.BEFORE_MODEL_REQUEST,
                        step=step,
                        usage_context=context,
                    )
                    compaction_attempted_this_cycle = (
                        compaction_attempted_this_cycle or compaction_decision_consumed
                    )
                    if compaction_decision is not None:
                        return await complete_finalized_turn(compaction_decision, step=step - 1)
                    if active_compaction_item is not prior_compaction_item:
                        context = await build_request_context(completion_reminders)
                        context = self._microcompaction_state.project_cached(
                            context,
                            session_id=session_id,
                            context_generation=context_rollover_generation,
                            compaction_id=(
                                active_compaction_item.compaction_id
                                if active_compaction_item is not None
                                else None
                            ),
                        ).context

                if self._execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL:
                    preflight = assess_context_preflight(
                        context=context,
                        tools=tool_definitions,
                        provider=self._provider.provider_name,
                        model=self._provider.model_name,
                        context_affinity=getattr(self._provider, "context_affinity", None),
                        reasoning_effort=context.reasoning_effort,
                        provider_window=request_budget_window,
                        max_output_tokens=self._provider_max_output_tokens,
                        compaction_attempted=compaction_attempted_this_cycle,
                    )
                    await emit(
                        AgentEventKind.CONTEXT_PREFLIGHT,
                        context_preflight_event_data(
                            preflight,
                            microcompaction=(cycle_microcompaction_telemetry),
                        ),
                    )
                    pending_microcompaction_telemetry = None
                    if preflight.status is ContextPreflightStatus.COMPACTION_REQUIRED:
                        capacity = preflight.capacity_tokens
                        if (
                            capacity is None
                            or request_budget_window is None
                            or active_provider_window is None
                        ):
                            raise ConfigurationError(
                                "actionable context preflight must have a provider capacity"
                            )
                        compaction_window = ProviderContextWindow(
                            active_provider_window.provider_name,
                            active_provider_window.model_name,
                            request_budget_window.capacity_tokens,
                            active_provider_window.context_affinity,
                        )
                        compaction_decision, _ = await maybe_compact_context(
                            ContextCompactionSafePoint.BEFORE_MODEL_REQUEST,
                            step=step,
                            usage_context=context,
                            usage_override=CompactionContextUsage.from_provider_window(
                                max(preflight.estimated_input_tokens, capacity),
                                compaction_window,
                                estimated=True,
                            ),
                            provider_window_override=compaction_window,
                        )
                        compaction_attempted_this_cycle = True
                        if compaction_decision is not None:
                            return await complete_finalized_turn(
                                compaction_decision,
                                step=step - 1,
                                deterministic_fallback_only=True,
                            )
                        if active_compaction_item is not prior_compaction_item:
                            context = await build_request_context(completion_reminders)
                            context = self._microcompaction_state.project_cached(
                                context,
                                session_id=session_id,
                                context_generation=context_rollover_generation,
                                compaction_id=(
                                    active_compaction_item.compaction_id
                                    if active_compaction_item is not None
                                    else None
                                ),
                            ).context
                        preflight = assess_context_preflight(
                            context=context,
                            tools=tool_definitions,
                            provider=self._provider.provider_name,
                            model=self._provider.model_name,
                            context_affinity=getattr(self._provider, "context_affinity", None),
                            reasoning_effort=context.reasoning_effort,
                            provider_window=request_budget_window,
                            max_output_tokens=self._provider_max_output_tokens,
                            compaction_attempted=compaction_attempted_this_cycle,
                        )
                        await emit(
                            AgentEventKind.CONTEXT_PREFLIGHT,
                            context_preflight_event_data(
                                preflight,
                                microcompaction=(cycle_microcompaction_telemetry),
                            ),
                        )
                    if preflight.status is ContextPreflightStatus.BLOCKED:
                        (
                            automatic_rollover_eligible,
                            automatic_rollover_attempted,
                            automatic_rollover_succeeded,
                            context,
                        ) = await attempt_automatic_context_rollover(
                            context=context,
                            additional_items=completion_reminders,
                            preflight=preflight,
                            tool_definitions=tool_definitions,
                            request_budget_window=request_budget_window,
                        )
                        if automatic_rollover_attempted:
                            preflight = assess_context_preflight(
                                context=context,
                                tools=tool_definitions,
                                provider=self._provider.provider_name,
                                model=self._provider.model_name,
                                context_affinity=getattr(self._provider, "context_affinity", None),
                                reasoning_effort=context.reasoning_effort,
                                provider_window=request_budget_window,
                                max_output_tokens=self._provider_max_output_tokens,
                                compaction_attempted=True,
                            )
                            await emit(
                                AgentEventKind.CONTEXT_PREFLIGHT,
                                context_preflight_event_data(
                                    preflight,
                                    automatic_rollover_eligible=automatic_rollover_eligible,
                                    automatic_rollover_attempted=automatic_rollover_attempted,
                                    automatic_rollover_succeeded=automatic_rollover_succeeded,
                                ),
                            )
                    if preflight.status is ContextPreflightStatus.BLOCKED:
                        preflight_decision = SupervisorDecision(
                            SupervisorDecisionKind.MARK_BUDGET_LIMITED,
                            "context remains above its configured request budget after bounded compaction",
                            AgentExecutionStatus.BUDGET_LIMITED,
                            False,
                            SupervisorReasonCode.CONTEXT_WINDOW_BUDGET,
                        )
                        return await complete_finalized_turn(
                            preflight_decision,
                            step=step - 1,
                            deterministic_fallback_only=True,
                        )
                before_model_decision = record_supervision(
                    SupervisionCheckpoint.BEFORE_MODEL,
                    step,
                    lambda current: current.authorize_model_request(),
                )
                terminal_before_model = controlled_terminal_decision(before_model_decision)
                if terminal_before_model is not None:
                    return await complete_finalized_turn(terminal_before_model, step=step - 1)
                await emit_budget_usage()
                self._cache_continuity.observe_provider(
                    self._provider.provider_name,
                    self._provider.model_name,
                )
                self._cache_continuity.observe_tool_schema(
                    [tool.to_dict() for tool in tool_definitions]
                )
                self._cache_continuity.observe_configuration(
                    (
                        self._system_prompt,
                        self._context_builder.reasoning_effort.value,
                        self._context_builder.interaction_mode.value,
                        self._execution_control_mode.value,
                    )
                )
                context = annotate_request_context(context)
                request_snapshot = ModelRequestSnapshot.build(
                    context=context,
                    tools=tool_definitions,
                    provider=self._provider.provider_name,
                    model=self._provider.model_name,
                    context_affinity=getattr(self._provider, "context_affinity", None),
                    step=step,
                    reasoning_effort=context.reasoning_effort,
                )
                request_snapshot_data = request_snapshot.to_event_data()
                if self._profile_trace_metadata:
                    request_snapshot_data.update(self._profile_trace_metadata)
                await emit(AgentEventKind.MODEL_REQUEST_SNAPSHOT, request_snapshot_data)
                await recorder.record_model_request_started(
                    request_id=request_snapshot.request_id,
                    step=step,
                    provider=self._provider.provider_name,
                    model=self._provider.model_name,
                )
                self._cache_continuity.consume_boundary()

                request_id = request_snapshot.request_id
                current_step = step
                gate_active = (
                    self._final_output_gate_enabled
                    and verification_tracker.report().final_output_gate_active
                )

                async def record_output_started(
                    output_kind: str,
                    bound_request_id: str = request_id,
                    bound_step: int = current_step,
                ) -> None:
                    await recorder.record_model_output_started(
                        request_id=bound_request_id,
                        step=bound_step,
                        output_kind=output_kind,
                    )

                for overflow_attempt in range(2):
                    provider_stream = self._provider.stream(context, tool_definitions)
                    provider_request_started_at = monotonic()
                    model_trace_emitted = False

                    async def emit_step_model_trace(
                        kind: AgentEventKind,
                        data: dict[str, object],
                    ) -> None:
                        nonlocal model_trace_emitted
                        if kind is AgentEventKind.RUNTIME_TRACE_MODEL_REQUEST:
                            model_trace_emitted = True
                        await emit_model_trace(kind, data)

                    try:
                        step_result = await ModelStepProcessor(
                            session_store=self._session_store
                        ).consume(
                            provider_stream,
                            emit=emit,
                            step=step,
                            step_started_at=step_started_at,
                            session_id=session_id,
                            can_adopt_provider_origin=can_adopt_provider_origin,
                            on_imperfect=lambda: setattr(
                                recorder, "pristine_cancel_eligible", False
                            ),
                            request_id=request_id,
                            request_started_at=provider_request_started_at,
                            provider_name=self._provider.provider_name,
                            model_name=self._provider.model_name,
                            context=context,
                            context_capacity_tokens=(
                                request_budget_window.capacity_tokens
                                if request_budget_window is not None
                                else None
                            ),
                            diagnostic_sink=(emit_step_model_trace if sink is not None else None),
                            on_output_started=record_output_started,
                            buffer_text=gate_active,
                        )
                        break
                    except asyncio.CancelledError:
                        await recorder.emit_diagnostic(
                            AgentEventKind.RUNTIME_TRACE_MODEL_REQUEST,
                            {
                                "request_id": request_id,
                                "step": step,
                                "execution_phase": execution_efficiency.phase.value,
                                "source": context.request_source.value,
                                "status": "cancelled",
                                "duration_ms": max(
                                    0.0, (monotonic() - provider_request_started_at) * 1000
                                ),
                                "context_generation": context.context_generation,
                                "cache_epoch": context.cache_epoch,
                                "cache_boundary_reason": (
                                    context.cache_boundary_reason.value
                                    if context.cache_boundary_reason is not None
                                    else "none"
                                ),
                                "capacity_tokens": (
                                    request_budget_window.capacity_tokens
                                    if request_budget_window is not None
                                    else None
                                ),
                            },
                        )
                        raise
                    except ProviderError as error:
                        if (
                            overflow_attempt == 0
                            and error.failure.kind is ProviderFailureKind.CONTEXT_OVERFLOW
                            and self._compaction_runtime_gate is not None
                            and self._session_store is not None
                            and session_id is not None
                        ):
                            overflow_window = (
                                active_provider_window
                                or request_budget_window
                                or ProviderContextWindow(
                                    self._provider.provider_name,
                                    self._provider.model_name,
                                    max(2_048, estimate_context_tokens(context.items) + 1_024),
                                    getattr(self._provider, "context_affinity", None),
                                )
                            )
                            prior_compaction_item = active_compaction_item
                            overflow_decision, _ = await maybe_compact_context(
                                ContextCompactionSafePoint.BEFORE_MODEL_REQUEST,
                                step=step,
                                usage_context=context,
                                usage_override=CompactionContextUsage.from_provider_window(
                                    overflow_window.capacity_tokens,
                                    overflow_window,
                                    estimated=True,
                                ),
                                provider_window_override=overflow_window,
                                allow_reactive_overflow=True,
                            )
                            if (
                                overflow_decision is None
                                and active_compaction_item is not prior_compaction_item
                            ):
                                context = await build_request_context(completion_reminders)
                                context = self._microcompaction_state.project_cached(
                                    context,
                                    session_id=session_id,
                                    context_generation=context_rollover_generation,
                                    compaction_id=(
                                        active_compaction_item.compaction_id
                                        if active_compaction_item is not None
                                        else None
                                    ),
                                ).context
                                context = annotate_request_context(context)
                                self._cache_continuity.consume_boundary()
                                continue
                        if not model_trace_emitted:
                            await recorder.emit_diagnostic(
                                AgentEventKind.RUNTIME_TRACE_MODEL_REQUEST,
                                {
                                    "request_id": request_id,
                                    "step": step,
                                    "execution_phase": execution_efficiency.phase.value,
                                    "source": context.request_source.value,
                                    "status": "failed",
                                    "error_type": type(error).__name__,
                                    "duration_ms": max(
                                        0.0, (monotonic() - provider_request_started_at) * 1000
                                    ),
                                    "context_generation": context.context_generation,
                                    "cache_epoch": context.cache_epoch,
                                    "cache_boundary_reason": (
                                        context.cache_boundary_reason.value
                                        if context.cache_boundary_reason is not None
                                        else "none"
                                    ),
                                    "capacity_tokens": (
                                        request_budget_window.capacity_tokens
                                        if request_budget_window is not None
                                        else None
                                    ),
                                },
                            )
                        raise
                    except Exception as error:
                        if not model_trace_emitted:
                            await recorder.emit_diagnostic(
                                AgentEventKind.RUNTIME_TRACE_MODEL_REQUEST,
                                {
                                    "request_id": request_id,
                                    "step": step,
                                    "execution_phase": execution_efficiency.phase.value,
                                    "source": context.request_source.value,
                                    "status": "failed",
                                    "error_type": type(error).__name__,
                                    "duration_ms": max(
                                        0.0, (monotonic() - provider_request_started_at) * 1000
                                    ),
                                    "context_generation": context.context_generation,
                                    "cache_epoch": context.cache_epoch,
                                    "cache_boundary_reason": (
                                        context.cache_boundary_reason.value
                                        if context.cache_boundary_reason is not None
                                        else "none"
                                    ),
                                    "capacity_tokens": (
                                        request_budget_window.capacity_tokens
                                        if request_budget_window is not None
                                        else None
                                    ),
                                },
                            )
                        raise
                step_text = step_result.text
                step_reasoning = step_result.reasoning
                tool_calls = step_result.tool_calls
                completion = step_result.completion

                if completion is None:
                    raise ProviderError("provider stream ended without a completion event")
                has_completed_model_step = True
                if step_result.selected_provider is not None:
                    selected = step_result.selected_provider
                    selected_boundary = self._cache_continuity.observe_provider(
                        selected.provider,
                        selected.model,
                    )
                    if selected_boundary is not None:
                        # FailoverModelProvider marks the selected fallback
                        # request with the same epoch boundary before dispatch.
                        self._cache_continuity.consume_boundary()
                    active_provider_window = (
                        ProviderContextWindow(
                            selected.provider,
                            selected.model,
                            selected.context_window_tokens,
                            selected.context_affinity,
                        )
                        if selected.context_window_tokens is not None
                        else None
                    )
                    # A failover provider can keep its selected candidate across
                    # turns without announcing it again. Retain the last explicit
                    # selection for compaction identity, while the separate
                    # request budget remains the binding-lifetime failover-safe
                    # capacity supplied at composition time.
                    self._active_provider_window = active_provider_window
                    if active_compaction_item is not None and (
                        active_compaction_item.provider_name != selected.provider
                        or active_compaction_item.model_name != selected.model
                        or (
                            active_compaction_item.context_affinity is not None
                            and active_compaction_item.context_affinity != selected.context_affinity
                        )
                    ):
                        active_compaction_item = None
                if completion.usage is not None:
                    processed_input_tokens = completion.usage.processed_input_tokens
                    used_tokens = (
                        processed_input_tokens + completion.output_tokens
                        if processed_input_tokens is not None
                        and completion.output_tokens is not None
                        else None
                    )
                    await emit(
                        AgentEventKind.CONTEXT_USAGE_UPDATED,
                        {
                            **completion.usage.to_event_data(),
                            "used_tokens": used_tokens,
                            "estimated": used_tokens is None,
                            "request_source": context.request_source.value,
                            "cache_epoch": context.cache_epoch,
                            "cache_boundary_reason": (
                                context.cache_boundary_reason.value
                                if context.cache_boundary_reason is not None
                                else None
                            ),
                        },
                    )

                def observe_model_completion(
                    current: AgentExecutionSupervisor,
                    input_tokens: int | None = completion.input_tokens,
                    output_tokens: int | None = completion.output_tokens,
                ) -> SupervisorDecision:
                    return current.observe_model_completion(
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                    )

                after_model_decision = record_supervision(
                    SupervisionCheckpoint.AFTER_MODEL,
                    step,
                    observe_model_completion,
                )
                if any(
                    limit is not None
                    for limit in (
                        effective_budget.max_input_tokens,
                        effective_budget.max_output_tokens,
                        effective_budget.max_total_tokens,
                    )
                ):
                    await emit_budget_usage()
                if completion_batch and background_tasks is not None:
                    await background_tasks.mark_completions_reported(
                        tuple(snapshot.task_id for snapshot in completion_batch)
                    )
                    completion_reminders.clear()
                if completion.context_items:
                    context_items.extend(completion.context_items)
                    if can_adopt_provider_origin or active_context_boundary is not None:
                        context_source_provider = self._provider.provider_name
                        context_source_model = self._provider.model_name
                        context_source_affinity = getattr(self._provider, "context_affinity", None)
                        can_adopt_provider_origin = False
                assistant_content = (
                    completion.response_text
                    if completion.response_text is not None
                    else "".join(step_text)
                )
                if gate_active and tool_calls:
                    for text in step_text:
                        await emit(AgentEventKind.TEXT_DELTA, {"text": text})
                if gate_active and not tool_calls:
                    terminal_candidate = FinalResponseContract.provisional(
                        assistant_content,
                        source=ResponseSource.NORMAL_MODEL,
                        verification=verification_tracker.report(),
                    )
                    return await complete_gated_terminal_turn(terminal_candidate, step=step)
                response_parts.append(assistant_content)
                assistant_message = Message(
                    Role.ASSISTANT,
                    assistant_content,
                    tool_calls=_redacted_persisted_tool_calls(
                        tool_calls,
                        self._tool_context.redaction_values,
                    ),
                    reasoning_content="".join(step_reasoning) or None,
                )
                messages.append(assistant_message)
                if persist_turn_context:
                    context_items.append(assistant_message)
                model_tool_result_limits = allocate_model_tool_result_limits(
                    context=context,
                    assistant_message=assistant_message,
                    preserved_context_items=completion.context_items,
                    calls=tool_calls,
                    tool_definitions=tool_definitions,
                )

                if not tool_calls:
                    (
                        plan_complete,
                        _,
                        unresolved_work,
                        _,
                        verification_ready,
                    ) = execution_efficiency_task_state()
                    await emit_efficiency_update(
                        execution_efficiency.finalize(
                            model_has_no_tool_calls=True,
                            plan_complete=plan_complete,
                            unresolved_work=unresolved_work,
                            verification_ready=verification_ready,
                        ),
                        model_step=step,
                    )
                    result_items = (
                        persistent_context_items() if persist_turn_context else turn_context_prefix
                    )
                    response = "".join(response_parts)
                    verification = verification_tracker.report()
                    response_contract = FinalResponseContract.committed(
                        response,
                        source=ResponseSource.NORMAL_MODEL,
                        verification=verification,
                    )
                    completion_data = {
                        "step": step,
                        "stop_reason": completion.stop_reason,
                        "input_tokens": completion.input_tokens,
                        "output_tokens": completion.output_tokens,
                        "duration_seconds": monotonic() - turn_started_at,
                    }
                    completion_outcome = AgentExecutionOutcome(
                        AgentExecutionStatus.COMPLETED,
                        None,
                        finalized=False,
                        recoverable=False,
                    )
                    await finalize_turn_completion(
                        completion_outcome,
                        completion_data,
                        result_items,
                        response_contract=response_contract,
                    )
                    return AgentRunResult(
                        session_id,
                        response,
                        tuple(messages),
                        result_items,
                        tuple(events),
                        step,
                        self._context_builder.plan,
                        completion_outcome,
                        turn_id=turn_id,
                        verification=verification,
                        response_contract=response_contract,
                    )

                tool_batch = tuple(call.name for call in tool_calls)
                pending_terminal_decision = select_terminal_decision(
                    pending_terminal_decision,
                    after_model_decision,
                )

                def assess_tool_batch(
                    current: AgentExecutionSupervisor,
                    tool_batch: tuple[str, ...] = tool_batch,
                ) -> SupervisorDecision:
                    return current.assess_tool_batch(tool_batch)

                after_tool_batch_decision = record_supervision(
                    SupervisionCheckpoint.AFTER_TOOL_BATCH,
                    step,
                    assess_tool_batch,
                )
                pending_terminal_decision = select_terminal_decision(
                    pending_terminal_decision,
                    after_tool_batch_decision,
                )
                await emit_budget_usage()
                if (
                    pending_terminal_decision is not None
                    and self._execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL
                ):
                    await self._tool_executor.record_rejected_tool_calls(
                        tool_calls,
                        messages,
                        context_items,
                        emit,
                        reason=f"tool batch skipped: {pending_terminal_decision.reason}",
                    )
                    return await complete_finalized_turn(pending_terminal_decision, step=step)

                def record_tool_outcome(
                    observation: ToolExecutionObservation,
                    *,
                    model_step: int = step,
                ) -> SupervisorDecision | None:
                    verification_tracker.observe(observation)

                    def observe_tool(
                        current: AgentExecutionSupervisor,
                    ) -> SupervisorDecision:
                        return current.observe_tool_outcome(observation)

                    return record_supervision(
                        SupervisionCheckpoint.AFTER_TOOL,
                        model_step,
                        observe_tool,
                        tool_name=observation.tool_name,
                    )

                def record_interrupted_tool_outcome(
                    observation: ToolExecutionObservation,
                ) -> None:
                    record_tool_outcome(observation)

                last_tool_decision: SupervisorDecision | None = None
                context_rollover_calls = tuple(
                    call for call in tool_calls if call.name == CONTEXT_ROLLOVER_TOOL_NAME
                )
                if context_rollover_calls and len(tool_calls) != 1:
                    await self._tool_executor.record_rejected_tool_calls(
                        tool_calls,
                        messages,
                        context_items,
                        emit,
                        reason="new_context must be issued as the only tool call in this model step.",
                    )
                    await update_runtime_supervision_guidance(after_tool_batch_decision)
                    continue
                interaction_calls = tuple(
                    call
                    for call in tool_calls
                    if isinstance(self._tools.get(call.name), InteractionControlTool)
                )
                if interaction_calls and len(tool_calls) != 1:
                    await self._tool_executor.record_rejected_tool_calls(
                        tool_calls,
                        messages,
                        context_items,
                        emit,
                        reason="ask_user must be issued as the only tool call in this model step.",
                    )
                    await update_runtime_supervision_guidance(after_tool_batch_decision)
                    continue

                async def execute_scheduled_tool(
                    call: ToolCall,
                    isolated: bool,
                    *,
                    batch_limits: dict[int, tuple[int, int]] = model_tool_result_limits,
                    intent: str | None = _pending_tool_intent(),
                ) -> _ScheduledToolOutcome:
                    # Parallel calls get private append-only projections.  The
                    # executor still owns every permission, approval, sandbox,
                    # redaction, and event boundary; only transcript merging
                    # is deferred until model order is restored.
                    base_message_count = len(messages)
                    base_context_count = len(context_items)
                    target_messages = list(messages) if isolated else messages
                    target_context_items = list(context_items) if isolated else context_items
                    interaction_tool = isinstance(
                        self._tools.get(call.name), InteractionControlTool
                    )
                    if interaction_tool and supervisor is not None:
                        supervisor.pause_wall_clock()
                    result_limits = batch_limits.get(id(call))
                    try:
                        observation = await self._tool_executor.execute(
                            call,
                            target_messages,
                            target_context_items,
                            emit,
                            session_id,
                            turn_id=turn_id,
                            workspace_undo_event_sink=persist_workspace_undo_event,
                            interrupted_observation_sink=record_interrupted_tool_outcome,
                            workspace_change_sink=(
                                record_workspace_evidence
                                if self._execution_control_mode
                                is ExecutionControlMode.FINALIZE_TERMINAL
                                else None
                            ),
                            recovery_started_sink=(
                                (
                                    lambda tool_id, tool_name, side_effecting: (
                                        recorder.record_tool_started(
                                            tool_id=tool_id,
                                            tool_name=tool_name,
                                            side_effecting=side_effecting,
                                        )
                                    )
                                )
                                if self._session_store is not None
                                and session_id is not None
                                and turn_id is not None
                                else None
                            ),
                            verification_requirements=verification_requirements,
                            model_result_byte_limit=(
                                result_limits[0] if result_limits is not None else None
                            ),
                            model_result_estimated_token_limit=(
                                result_limits[1] if result_limits is not None else None
                            ),
                            intent=intent,
                            emit_diagnostic=recorder.emit_diagnostic,
                        )
                        return _ScheduledToolOutcome(
                            observation,
                            tuple(target_messages[base_message_count:]) if isolated else (),
                            tuple(target_context_items[base_context_count:]) if isolated else (),
                        )
                    finally:
                        if interaction_tool and supervisor is not None:
                            supervisor.resume_wall_clock()

                try:
                    scheduled_observations = await self._tool_scheduler.run(
                        tool_calls,
                        execute_scheduled_tool,
                    )
                except ToolBatchExecutionError as batch_error:
                    for outcome in batch_error.completed:
                        if isinstance(outcome, _ScheduledToolOutcome):
                            messages.extend(outcome.messages)
                            context_items.extend(outcome.context_items)
                    recorded_ids = {
                        message.tool_call_id
                        for message in messages
                        if message.role is Role.TOOL and message.tool_call_id is not None
                    }
                    missing_failed = tuple(
                        call for call in batch_error.failed_calls if call.id not in recorded_ids
                    )
                    await self._tool_executor.record_unstarted_tool_calls(
                        (*missing_failed, *batch_error.not_started),
                        messages,
                        context_items,
                        emit,
                        cancelled=isinstance(batch_error.cause, asyncio.CancelledError),
                    )
                    raise batch_error.cause from batch_error
                for scheduled in scheduled_observations:
                    messages.extend(scheduled.messages)
                    context_items.extend(scheduled.context_items)
                    observation = scheduled.observation
                    if observation is None:
                        disable_supervision("tool_observation_unavailable")
                    else:
                        last_tool_decision = record_tool_outcome(observation)
                        if (
                            supervisor is not None
                            and observation.progress_kind is not ProgressKind.NONE
                        ):
                            segment_progress_kinds.add(observation.progress_kind)
                        pending_terminal_decision = select_terminal_decision(
                            pending_terminal_decision,
                            last_tool_decision,
                        )
                efficiency_facts: list[ToolEvidenceFact] = []
                if len(scheduled_observations) != len(tool_calls):
                    execution_efficiency.reset_low_information_streak()
                else:
                    for call, scheduled in zip(
                        tool_calls,
                        scheduled_observations,
                        strict=True,
                    ):
                        observation = scheduled.observation
                        if observation is None:
                            efficiency_facts.clear()
                            execution_efficiency.reset_low_information_streak()
                            break
                        arguments = call.arguments
                        composite_batch = (
                            call.name == "read_files"
                            and isinstance(arguments.get("files"), (list, tuple))
                            and len(arguments["files"]) > 1
                        ) or (
                            call.name == "grep_many"
                            and isinstance(arguments.get("queries"), (list, tuple))
                            and len(arguments["queries"]) > 1
                        )
                        efficiency_facts.append(
                            ToolEvidenceFact(
                                tool_name=observation.tool_name,
                                action_digest=observation.action_digest,
                                observation_digest=observation.observation_digest,
                                is_error=observation.is_error,
                                progress_kind=observation.progress_kind,
                                parallel_safe=(
                                    resolved_execution_mode(self._tools, call)
                                    is ToolExecutionMode.PARALLEL
                                ),
                                composite_batch=composite_batch,
                                workspace_changed=observation.workspace_changed,
                                verification_succeeded=(
                                    observation.verification is not None
                                    and observation.verification.outcome
                                    is VerificationOutcome.SUCCESS
                                ),
                            )
                        )
                if any(call.name == "session_working_set" for call in tool_calls):
                    await refresh_working_set_state()
                (
                    plan_complete,
                    working_set_complete,
                    unresolved_work,
                    verification_pending,
                    _,
                ) = execution_efficiency_task_state()
                efficiency_update = execution_efficiency.observe_tool_batch(
                    efficiency_facts if len(efficiency_facts) == len(tool_calls) else (),
                    plan_complete=plan_complete,
                    working_set_complete=working_set_complete,
                    unresolved_work=unresolved_work,
                    verification_pending=verification_pending,
                    model_requested_tools=bool(tool_calls),
                )
                if (
                    context_rollover_calls
                    and scheduled_observations
                    and scheduled_observations[0].observation is not None
                    and not scheduled_observations[0].observation.is_error
                ):
                    start_fresh_context_generation()
                    await recorder.emit_diagnostic(
                        AgentEventKind.RUNTIME_TRACE_CONTEXT_ROLLOVER,
                        {
                            "context_generation": context_rollover_generation,
                            "reason": "explicit_tool",
                        },
                    )
                if pending_terminal_decision is not None:
                    return await complete_finalized_turn(pending_terminal_decision, step=step)
                await emit_efficiency_update(efficiency_update, model_step=step)
                await update_runtime_supervision_guidance(
                    last_tool_decision or after_tool_batch_decision or after_model_decision
                )
                append_runtime_plan_notice()
                append_budget_pressure_notice(include_model_reserve=True)
                post_batch_context = await build_request_context()
                post_batch_microcompaction_avoids_full_compaction = False
                if self._execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL:
                    post_batch_raw_preflight = assess_context_preflight(
                        context=post_batch_context,
                        tools=tool_definitions,
                        provider=self._provider.provider_name,
                        model=self._provider.model_name,
                        context_affinity=getattr(self._provider, "context_affinity", None),
                        reasoning_effort=post_batch_context.reasoning_effort,
                        provider_window=request_budget_window,
                        max_output_tokens=self._provider_max_output_tokens,
                        compaction_attempted=compaction_attempted_this_cycle,
                    )
                    post_batch_microcompaction = self._microcompaction_state.evaluate(
                        post_batch_context,
                        session_id=session_id,
                        context_generation=context_rollover_generation,
                        current_user_message=current_user_message,
                        compaction_id=(
                            active_compaction_item.compaction_id
                            if active_compaction_item is not None
                            else None
                        ),
                        trigger_reason=(
                            MicrocompactionTriggerReason.CONTEXT_PRESSURE
                            if post_batch_raw_preflight.status
                            is ContextPreflightStatus.COMPACTION_REQUIRED
                            and turn_source is TurnSource.USER
                            and not plan_execution_requested
                            else None
                        ),
                    )
                    if (
                        post_batch_microcompaction.telemetry is not None
                        and post_batch_microcompaction.telemetry.groups_compacted > 0
                    ):
                        self._cache_continuity.advance(CacheBoundaryReason.MICROCOMPACTION_BATCH)
                    post_batch_context = post_batch_microcompaction.context
                    if post_batch_microcompaction.telemetry is not None:
                        pending_microcompaction_telemetry = post_batch_microcompaction.telemetry
                    post_batch_projected_preflight = assess_context_preflight(
                        context=post_batch_context,
                        tools=tool_definitions,
                        provider=self._provider.provider_name,
                        model=self._provider.model_name,
                        context_affinity=getattr(self._provider, "context_affinity", None),
                        reasoning_effort=post_batch_context.reasoning_effort,
                        provider_window=request_budget_window,
                        max_output_tokens=self._provider_max_output_tokens,
                        compaction_attempted=compaction_attempted_this_cycle,
                    )
                    post_batch_microcompaction_avoids_full_compaction = (
                        post_batch_microcompaction.has_compacted_results
                        and post_batch_projected_preflight.status is ContextPreflightStatus.SAFE
                    )
                if post_batch_microcompaction_avoids_full_compaction:
                    compaction_decision, compaction_decision_consumed = None, False
                else:
                    compaction_decision, compaction_decision_consumed = await maybe_compact_context(
                        ContextCompactionSafePoint.AFTER_TOOL_BATCH,
                        step=step,
                        usage_context=post_batch_context,
                    )
                if compaction_decision is not None:
                    return await complete_finalized_turn(compaction_decision, step=step)
                if compaction_decision_consumed:
                    compaction_decision_pending_for_next_cycle = True

                current_supervisor = supervisor
                if (
                    self._execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL
                    and current_supervisor is not None
                    and segment_progress_kinds
                    and current_supervisor.snapshot.consecutive_no_progress_rounds == 0
                    and effective_segment_policy.reached(
                        current_supervisor.snapshot.counters,
                        segment_start_counters,
                    )
                ):
                    usage = current_supervisor.budget_usage()
                    if (
                        usage.model_calls_remaining > 0
                        and usage.tool_rounds_remaining > 0
                        and usage.tool_calls_remaining > 0
                    ):
                        counters = current_supervisor.snapshot.counters
                        plan = self._context_builder.plan
                        checkpoint = ExecutionSegmentCheckpoint(
                            segment_number=segment_number,
                            model_calls=(
                                counters.model_requests - segment_start_counters.model_requests
                            ),
                            tool_rounds=(counters.tool_rounds - segment_start_counters.tool_rounds),
                            tool_calls=(
                                counters.tool_calls_requested
                                - segment_start_counters.tool_calls_requested
                            ),
                            progress_kinds=tuple(segment_progress_kinds),
                            plan_steps_total=len(plan.steps) if plan is not None else 0,
                            plan_steps_completed=(
                                sum(
                                    step_item.status is PlanStepStatus.COMPLETED
                                    for step_item in plan.steps
                                )
                                if plan is not None
                                else 0
                            ),
                            created_at=datetime.now(UTC),
                        )
                        await emit(
                            AgentEventKind.EXECUTION_SEGMENT_CHECKPOINTED,
                            checkpoint.to_event_data(),
                        )
                        context_items.append(
                            self._context_builder.segment_runtime_message(checkpoint)
                        )
                        segment_number += 1
                        segment_start_counters = counters
                        segment_progress_kinds.clear()
            if self._execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL:
                return await complete_finalized_turn(
                    SupervisorDecision(
                        SupervisorDecisionKind.MARK_BUDGET_LIMITED,
                        "agent reached its hard model-step limit",
                        AgentExecutionStatus.BUDGET_LIMITED,
                        False,
                        SupervisorReasonCode.MODEL_STEP_LIMIT,
                    ),
                    step=effective_max_steps,
                )
            raise ProviderError(f"agent exceeded the maximum of {effective_max_steps} model steps")
        except BaseException as error:
            # Preserve cancellation semantics while still making the session auditable.
            await record_turn_failure(error)
            raise


__all__ = ["AgentLoopRunner", "AgentRunResult"]
