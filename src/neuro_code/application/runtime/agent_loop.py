"""Agent main loop orchestrator.

Owns the per-turn step loop, supervision checkpoint sequence, tool batch
dispatch, and turn lifecycle orchestration. Context preparation/compaction,
mutable turn state, and finalization live in focused runtime collaborators
(:mod:`turn_state`, :mod:`turn_context`, :mod:`turn_finalizer`).

负责一个 Agent 回合的主循环编排.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from time import monotonic

from neuro_code.application.execution_policy import ExecutionSegmentPolicy
from neuro_code.application.memory.compaction import ProviderContextWindow
from neuro_code.application.memory.compaction_runtime import ContextCompactionRuntimeGate
from neuro_code.application.memory.microcompaction import MicrocompactionRuntimeState
from neuro_code.application.ports.context_rollover import (
    CONTEXT_ROLLOVER_TOOL_NAME,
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
from neuro_code.application.ports.working_set import WorkingSetController
from neuro_code.application.runtime.background_task_reminders import (
    BACKGROUND_TASK_COMPLETION_BATCH_LIMIT,
    format_background_task_completion_reminder,
)
from neuro_code.application.runtime.cache_continuity import CacheContinuityState
from neuro_code.application.runtime.context_builder import ContextBuilder
from neuro_code.application.runtime.event_recorder import TurnEventRecorder
from neuro_code.application.runtime.execution_efficiency import ToolEvidenceFact
from neuro_code.application.runtime.final_response import (
    FinalResponseContract,
    ResponseSource,
)
from neuro_code.application.runtime.finalization import Finalizer
from neuro_code.application.runtime.model_step import ModelStepProcessor, ModelStepResult
from neuro_code.application.runtime.supervision import (
    AgentExecutionSupervisor,
    ExecutionControlMode,
    SupervisionCheckpoint,
    SupervisionObserver,
    SupervisionTraceRecord,
    ToolExecutionObservation,
)
from neuro_code.application.runtime.tool_pipeline import ToolExecutor
from neuro_code.application.runtime.tool_scheduler import (
    ToolBatchExecutionError,
    ToolScheduler,
    resolved_execution_mode,
)
from neuro_code.application.runtime.turn_context import EmitCallback, TurnContextManager
from neuro_code.application.runtime.turn_finalizer import TurnFinalizer, WorkspaceUndoEventSink
from neuro_code.application.runtime.turn_state import (
    MAX_TOOL_INTENT_SOURCE_CHARS,
    AgentRunResult,
    EventSink,
    ScheduledToolOutcome,
    TurnState,
    WorkspaceUndoSealer,
    context_rollover_runtime_message,
    execution_detail_data,
    raw_context_index_after_canonical_boundary,
    redacted_persisted_tool_calls,
)
from neuro_code.application.runtime.verification import (
    VerificationOutcome,
    VerificationTracker,
    validate_explicit_verification_command,
)
from neuro_code.application.sessions.lifecycle import (
    SessionLifecycleService,
    StartSessionRequest,
)
from neuro_code.application.sessions.task_queries import (
    GetSessionTaskRequest,
    SessionTaskQueryService,
)
from neuro_code.domain.background_tasks.models import BackgroundTaskSnapshot
from neuro_code.domain.conversation.context import ModelContext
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
from neuro_code.domain.conversation.prompt_continuity import ModelRequestSource
from neuro_code.domain.conversation.request import ModelRequestSnapshot
from neuro_code.domain.execution import (
    AgentExecutionStatus,
    ExecutionBudget,
    ExecutionSegmentCheckpoint,
    ProgressKind,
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
from neuro_code.domain.plans import PlanStepStatus
from neuro_code.domain.session_tasks import SessionTask, SessionTaskKind, SessionTaskStatus
from neuro_code.domain.tools import ToolDefinition, ToolExecutionMode
from neuro_code.shared.errors import (
    ConfigurationError,
    ProviderError,
    ProviderFailureKind,
)

LOGGER = logging.getLogger(__name__)

_TERMINAL_DECISION_PRIORITY = {
    SupervisorDecisionKind.FINALIZE: 1,
    SupervisorDecisionKind.MARK_BUDGET_LIMITED: 2,
    SupervisorDecisionKind.MARK_STUCK: 3,
}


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
        if compaction_runtime_gate is not None and not isinstance(
            compaction_runtime_gate,
            ContextCompactionRuntimeGate,
        ):
            raise TypeError(
                "compaction_runtime_gate must be a ContextCompactionRuntimeGate or None"
            )
        if provider_max_output_tokens is not None and (
            isinstance(provider_max_output_tokens, bool) or provider_max_output_tokens <= 0
        ):
            raise ValueError("provider_max_output_tokens must be a positive integer or None")
        self._provider = provider
        self._tools = tools
        self._tool_context = tool_context
        self._session_store = session_store
        self._working_set = working_set
        self._context_rollover = context_rollover
        self._system_prompt = system_prompt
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
        self._tool_scheduler: ToolScheduler[ScheduledToolOutcome] = ToolScheduler(tools)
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

    def _validate_run_inputs(
        self,
        *,
        prompt: str,
        prompt_parts: tuple[ContentPart, ...],
        project_id: str | None,
        turn_source: TurnSource,
        plan_execution_requested: bool,
        plan_execution_task_id: str | None,
        verification_workspace_mutation_id: str | None,
    ) -> None:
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

    def _configuration_signature(self) -> tuple[str, str, str, str]:
        return (
            self._system_prompt,
            self._context_builder.reasoning_effort.value,
            self._context_builder.interaction_mode.value,
            self._execution_control_mode.value,
        )

    async def _initialize_session_and_rollover(
        self,
        state: TurnState,
    ) -> int:
        sequence = 0
        if self._session_store is not None and state.session_id is None:
            started_session = await SessionLifecycleService(self._session_store).start_session(
                StartSessionRequest(
                    str(self._tool_context.cwd),
                    self._provider.provider_name,
                    self._provider.model_name,
                    getattr(self._provider, "context_affinity", None),
                    self._tool_context.sandbox_profile,
                    state.project_id,
                )
            )
            state.session_id = started_session.id
        elif self._session_store is not None and state.session_id is not None:
            sequence = await self._session_store.next_event_sequence(state.session_id) - 1

        if self._context_rollover is not None and state.session_id is not None:
            rollover_state = await self._context_rollover.read_context_rollover(
                ReadContextRolloverRequest(state.session_id)
            )
            state.context_rollover_generation = rollover_state.generation
            if state.context_rollover_generation > 0:
                state.active_context_seed = tuple(
                    item
                    for item in state.context_items
                    if isinstance(item, Message) and item.role is Role.SYSTEM
                )
                persisted_boundary = rollover_state.history_item_boundary
                state.active_context_boundary = (
                    len(state.context_items)
                    if persisted_boundary == 0 and state.context_items
                    else raw_context_index_after_canonical_boundary(
                        state.context_items,
                        persisted_boundary,
                    )
                )
                state.context_items.append(
                    context_rollover_runtime_message(state.context_rollover_generation)
                )

        self._microcompaction_state.begin_scope(state.session_id, state.context_rollover_generation)
        if (
            self._cache_continuity.bind(
                state.session_id,
                state.project_id,
                state.context_rollover_generation,
            )
            is not None
        ):
            self._context_builder.reset_projection_epoch()
            self._context_builder.invalidate_project_memory_snapshot()
        if (
            self._cache_continuity.observe_configuration(self._configuration_signature())
            is not None
        ):
            self._context_builder.reset_projection_epoch()
        state.working_set_snapshot_known = self._working_set is None or state.session_id is None
        return sequence

    async def _prepare_turn_attempt(
        self,
        state: TurnState,
        *,
        prompt: str,
        prompt_parts: tuple[ContentPart, ...],
        plan_execution_task_id: str | None,
        verification_workspace_mutation_id: str | None,
        resume_existing_attempt: bool,
    ) -> None:
        if state.plan_execution_requested and (
            self._session_store is None or state.session_id is None
        ):
            raise ConfigurationError("session-backed task storage is unavailable")
        if state.plan_execution_requested and self._context_builder.plan is None:
            raise ConfigurationError("cannot execute a plan that has not been saved")

        session_task: SessionTask | None = None
        queued_plan_task: SessionTask | None = None
        if state.plan_execution_requested:
            assert self._session_store is not None
            assert state.session_id is not None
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
                ).get_session_task(GetSessionTaskRequest(state.session_id, plan_execution_task_id))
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

        if self._session_store is not None and state.session_id is not None:
            state.turn_id = state.turn_id or f"turn-{uuid.uuid4().hex}"
            turn_input = TurnInput(
                prompt,
                prompt_parts,
                state.turn_source,
                state.plan_execution_requested,
                session_task.task_id if session_task is not None else plan_execution_task_id,
                verification_requirements=state.verification_requirements,
                verification_workspace_mutation_id=verification_workspace_mutation_id,
                verification_command=state.verification_command,
            )
            attempts = await self._session_store.load_turn_attempts(state.session_id)
            exact_attempt = next((item for item in attempts if item.turn_id == state.turn_id), None)
            open_attempts = [item for item in attempts if item.resolution is None]
            if resume_existing_attempt and exact_attempt is not None:
                if exact_attempt.input_fingerprint != turn_input.fingerprint:
                    raise ConfigurationError("resumed turn input identity conflicts")
                if exact_attempt.status is not TurnRecoveryStatus.SAFELY_RETRYABLE:
                    raise ConfigurationError("resumed turn attempt is not safely retryable")
                if any(item.turn_id != state.turn_id for item in open_attempts):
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
                    turn_id=state.turn_id,
                    session_id=state.session_id,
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
                if state.plan_execution_requested:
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

        state.session_task = session_task

    def _disable_supervision(
        self,
        state: TurnState,
        failure: str,
        error: Exception | None = None,
    ) -> None:
        LOGGER.debug(
            "supervision disabled failure=%s error_type=%s",
            failure,
            type(error).__name__ if error is not None else "none",
        )
        state.supervisor = None

    def _start_supervisor(
        self,
        state: TurnState,
        *,
        execution_budget_override: ExecutionBudget | None,
    ) -> None:
        try:
            if self._budgeted_supervisor_factory is not None:
                supervisor = self._budgeted_supervisor_factory(state.effective_budget)
            elif self._supervisor_factory is not None:
                supervisor = self._supervisor_factory()
                if execution_budget_override is not None and isinstance(
                    supervisor, AgentExecutionSupervisor
                ):
                    supervisor.apply_budget_override(state.effective_budget)
            else:
                raise TypeError("an execution supervisor factory is required")
            if not isinstance(supervisor, AgentExecutionSupervisor):
                raise TypeError("supervisor_factory must return an AgentExecutionSupervisor")
            supervisor.start_turn()
            state.supervisor = supervisor
        except Exception as error:
            self._disable_supervision(state, "start_turn", error)

    def _record_supervision(
        self,
        state: TurnState,
        checkpoint: SupervisionCheckpoint,
        model_step: int,
        operation: Callable[[AgentExecutionSupervisor], SupervisorDecision],
        *,
        tool_name: str | None = None,
    ) -> SupervisorDecision | None:
        current = state.supervisor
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

    def _controlled_terminal_decision(
        self,
        decision: SupervisorDecision | None,
    ) -> SupervisorDecision | None:
        if self._execution_control_mode is not ExecutionControlMode.FINALIZE_TERMINAL:
            return None
        if decision is None or decision.kind not in _TERMINAL_DECISION_PRIORITY:
            return None
        return decision

    def _select_terminal_decision(
        self,
        current: SupervisorDecision | None,
        candidate: SupervisorDecision | None,
    ) -> SupervisorDecision | None:
        candidate = self._controlled_terminal_decision(candidate)
        if candidate is None:
            return current
        if current is None:
            return candidate
        return (
            candidate
            if _TERMINAL_DECISION_PRIORITY[candidate.kind]
            > _TERMINAL_DECISION_PRIORITY[current.kind]
            else current
        )

    async def _emit_budget_usage(self, state: TurnState, emit: EmitCallback) -> None:
        current = state.supervisor
        if (
            current is None
            or self._execution_control_mode is not ExecutionControlMode.FINALIZE_TERMINAL
        ):
            return
        usage = current.budget_usage()
        await emit(AgentEventKind.EXECUTION_BUDGET_UPDATED, usage.to_event_data())

    async def _collect_background_reminders(
        self,
        state: TurnState,
        emit: EmitCallback,
    ) -> tuple[BackgroundTaskSnapshot, ...]:
        background_tasks = self._tool_context.background_tasks
        if background_tasks is None:
            return ()
        pending_completions = await background_tasks.pending_completions()
        completion_batch = pending_completions[:BACKGROUND_TASK_COMPLETION_BATCH_LIMIT]
        if not completion_batch:
            return ()
        remaining_count = len(pending_completions) - len(completion_batch)
        state.completion_reminders.append(
            Message(
                Role.USER,
                format_background_task_completion_reminder(
                    completion_batch,
                    remaining_count=remaining_count,
                    task_output_tool=(
                        "task_output" if self._tools.get("task_output") is not None else None
                    ),
                    include_output=(state.turn_source is TurnSource.BACKGROUND_TASK_AUTO_WAKE),
                    redaction_values=(
                        self._tool_context.redaction_values
                        if state.turn_source is TurnSource.BACKGROUND_TASK_AUTO_WAKE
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
                "statuses": [snapshot.status.value for snapshot in completion_batch],
                "count": len(completion_batch),
                "remaining_count": remaining_count,
                "model_context_only": True,
            },
        )
        return completion_batch

    async def _emit_model_request_trace(
        self,
        *,
        recorder: TurnEventRecorder,
        state: TurnState,
        context: ModelContext,
        request_id: str,
        step: int,
        started_at: float,
        status: str,
        error_type: str | None = None,
    ) -> None:
        payload: dict[str, object] = {
            "request_id": request_id,
            "step": step,
            "execution_phase": state.execution_efficiency.phase.value,
            "source": context.request_source.value,
            "status": status,
            "duration_ms": max(0.0, (monotonic() - started_at) * 1000),
            "context_generation": context.context_generation,
            "cache_epoch": context.cache_epoch,
            "cache_boundary_reason": (
                context.cache_boundary_reason.value
                if context.cache_boundary_reason is not None
                else "none"
            ),
            "capacity_tokens": (
                state.request_budget_window.capacity_tokens
                if state.request_budget_window is not None
                else None
            ),
        }
        if error_type is not None:
            payload["error_type"] = error_type
        await recorder.emit_diagnostic(AgentEventKind.RUNTIME_TRACE_MODEL_REQUEST, payload)

    async def _stream_model_step(
        self,
        *,
        state: TurnState,
        context_manager: TurnContextManager,
        recorder: TurnEventRecorder,
        emit: EmitCallback,
        has_sink: bool,
        context: ModelContext,
        tool_definitions: tuple[ToolDefinition, ...],
        request_id: str,
        step: int,
        step_started_at: float,
        gate_active: bool,
    ) -> tuple[ModelStepResult, ModelContext]:
        async def record_output_started(output_kind: str) -> None:
            await recorder.record_model_output_started(
                request_id=request_id,
                step=step,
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
                if has_sink:
                    await recorder.emit_diagnostic(
                        kind,
                        {**data, "execution_phase": state.execution_efficiency.phase.value},
                    )

            try:
                step_result = await ModelStepProcessor(session_store=self._session_store).consume(
                    provider_stream,
                    emit=emit,
                    step=step,
                    step_started_at=step_started_at,
                    session_id=state.session_id,
                    can_adopt_provider_origin=state.can_adopt_provider_origin,
                    on_imperfect=lambda: setattr(recorder, "pristine_cancel_eligible", False),
                    request_id=request_id,
                    request_started_at=provider_request_started_at,
                    provider_name=self._provider.provider_name,
                    model_name=self._provider.model_name,
                    context=context,
                    context_capacity_tokens=(
                        state.request_budget_window.capacity_tokens
                        if state.request_budget_window is not None
                        else None
                    ),
                    diagnostic_sink=(emit_step_model_trace if has_sink else None),
                    on_output_started=record_output_started,
                    buffer_text=gate_active,
                )
                return step_result, context
            except asyncio.CancelledError:
                await self._emit_model_request_trace(
                    recorder=recorder,
                    state=state,
                    context=context,
                    request_id=request_id,
                    step=step,
                    started_at=provider_request_started_at,
                    status="cancelled",
                )
                raise
            except ProviderError as error:
                if (
                    overflow_attempt == 0
                    and error.failure.kind is ProviderFailureKind.CONTEXT_OVERFLOW
                ):
                    rebuilt = await context_manager.rebuild_after_reactive_overflow(
                        step=step,
                        context=context,
                    )
                    if rebuilt is not None:
                        context = rebuilt
                        continue
                if not model_trace_emitted:
                    await self._emit_model_request_trace(
                        recorder=recorder,
                        state=state,
                        context=context,
                        request_id=request_id,
                        step=step,
                        started_at=provider_request_started_at,
                        status="failed",
                        error_type=type(error).__name__,
                    )
                raise
            except Exception as error:
                if not model_trace_emitted:
                    await self._emit_model_request_trace(
                        recorder=recorder,
                        state=state,
                        context=context,
                        request_id=request_id,
                        step=step,
                        started_at=provider_request_started_at,
                        status="failed",
                        error_type=type(error).__name__,
                    )
                raise
        raise ProviderError("provider stream exhausted overflow recovery attempts")

    async def _execute_tool_batch(
        self,
        *,
        state: TurnState,
        context_manager: TurnContextManager,
        finalizer: TurnFinalizer,
        recorder: TurnEventRecorder,
        emit: EmitCallback,
        persist_workspace_undo_event: WorkspaceUndoEventSink,
        tool_calls: tuple[ToolCall, ...],
        model_tool_result_limits: dict[int, tuple[int, int]],
        after_model_decision: SupervisorDecision | None,
        after_tool_batch_decision: SupervisorDecision | None,
        step: int,
    ) -> tuple[AgentRunResult | None, bool]:
        """Run one tool batch; return ``(terminal_result, skip_post_batch)``."""

        context_rollover_calls = tuple(
            call for call in tool_calls if call.name == CONTEXT_ROLLOVER_TOOL_NAME
        )
        if context_rollover_calls and len(tool_calls) != 1:
            await self._tool_executor.record_rejected_tool_calls(
                tool_calls,
                state.messages,
                state.context_items,
                emit,
                reason="new_context must be issued as the only tool call in this model step.",
            )
            await context_manager.update_runtime_supervision_guidance(after_tool_batch_decision)
            return None, True

        interaction_calls = tuple(
            call
            for call in tool_calls
            if isinstance(self._tools.get(call.name), InteractionControlTool)
        )
        if interaction_calls and len(tool_calls) != 1:
            await self._tool_executor.record_rejected_tool_calls(
                tool_calls,
                state.messages,
                state.context_items,
                emit,
                reason="ask_user must be issued as the only tool call in this model step.",
            )
            await context_manager.update_runtime_supervision_guidance(after_tool_batch_decision)
            return None, True

        def record_tool_outcome(
            observation: ToolExecutionObservation,
        ) -> SupervisorDecision | None:
            state.verification_tracker.observe(observation)
            return self._record_supervision(
                state,
                SupervisionCheckpoint.AFTER_TOOL,
                step,
                lambda current: current.observe_tool_outcome(observation),
                tool_name=observation.tool_name,
            )

        def record_interrupted_tool_outcome(observation: ToolExecutionObservation) -> None:
            record_tool_outcome(observation)

        intent = state.pending_tool_intent()
        recovery_started_sink = (
            (
                lambda tool_id, tool_name, side_effecting: recorder.record_tool_started(
                    tool_id=tool_id,
                    tool_name=tool_name,
                    side_effecting=side_effecting,
                )
            )
            if self._session_store is not None
            and state.session_id is not None
            and state.turn_id is not None
            else None
        )
        workspace_change_sink = (
            finalizer.record_workspace_evidence
            if self._execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL
            else None
        )

        async def execute_scheduled_tool(
            call: ToolCall,
            isolated: bool,
        ) -> ScheduledToolOutcome:
            base_message_count = len(state.messages)
            base_context_count = len(state.context_items)
            target_messages = list(state.messages) if isolated else state.messages
            target_context_items = list(state.context_items) if isolated else state.context_items
            interaction_tool = isinstance(self._tools.get(call.name), InteractionControlTool)
            if interaction_tool and state.supervisor is not None:
                state.supervisor.pause_wall_clock()
            result_limits = model_tool_result_limits.get(id(call))
            try:
                observation = await self._tool_executor.execute(
                    call,
                    target_messages,
                    target_context_items,
                    emit,
                    state.session_id,
                    turn_id=state.turn_id,
                    workspace_undo_event_sink=persist_workspace_undo_event,
                    interrupted_observation_sink=record_interrupted_tool_outcome,
                    workspace_change_sink=workspace_change_sink,
                    recovery_started_sink=recovery_started_sink,
                    verification_requirements=state.verification_requirements,
                    model_result_byte_limit=(
                        result_limits[0] if result_limits is not None else None
                    ),
                    model_result_estimated_token_limit=(
                        result_limits[1] if result_limits is not None else None
                    ),
                    intent=intent,
                    emit_diagnostic=recorder.emit_diagnostic,
                )
                return ScheduledToolOutcome(
                    observation,
                    tuple(target_messages[base_message_count:]) if isolated else (),
                    tuple(target_context_items[base_context_count:]) if isolated else (),
                )
            finally:
                if interaction_tool and state.supervisor is not None:
                    state.supervisor.resume_wall_clock()

        try:
            scheduled_observations = await self._tool_scheduler.run(
                tool_calls,
                execute_scheduled_tool,
            )
        except ToolBatchExecutionError as batch_error:
            for outcome in batch_error.completed:
                if isinstance(outcome, ScheduledToolOutcome):
                    state.messages.extend(outcome.messages)
                    state.context_items.extend(outcome.context_items)
            recorded_ids = {
                message.tool_call_id
                for message in state.messages
                if message.role is Role.TOOL and message.tool_call_id is not None
            }
            missing_failed = tuple(
                call for call in batch_error.failed_calls if call.id not in recorded_ids
            )
            await self._tool_executor.record_unstarted_tool_calls(
                (*missing_failed, *batch_error.not_started),
                state.messages,
                state.context_items,
                emit,
                cancelled=isinstance(batch_error.cause, asyncio.CancelledError),
            )
            raise batch_error.cause from batch_error

        last_tool_decision: SupervisorDecision | None = None
        for scheduled in scheduled_observations:
            state.messages.extend(scheduled.messages)
            state.context_items.extend(scheduled.context_items)
            observation = scheduled.observation
            if observation is None:
                self._disable_supervision(state, "tool_observation_unavailable")
            else:
                last_tool_decision = record_tool_outcome(observation)
                if (
                    state.supervisor is not None
                    and observation.progress_kind is not ProgressKind.NONE
                ):
                    state.segment_progress_kinds.add(observation.progress_kind)
                state.pending_terminal_decision = self._select_terminal_decision(
                    state.pending_terminal_decision,
                    last_tool_decision,
                )

        efficiency_facts = self._build_efficiency_facts(
            state,
            tool_calls=tool_calls,
            scheduled_observations=scheduled_observations,
        )
        if any(call.name == "session_working_set" for call in tool_calls):
            await context_manager.refresh_working_set_state()
        (
            plan_complete,
            working_set_complete,
            unresolved_work,
            verification_pending,
            _,
        ) = finalizer.execution_efficiency_task_state()
        efficiency_update = state.execution_efficiency.observe_tool_batch(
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
            context_manager.start_fresh_context_generation()
            await recorder.emit_diagnostic(
                AgentEventKind.RUNTIME_TRACE_CONTEXT_ROLLOVER,
                {
                    "context_generation": state.context_rollover_generation,
                    "reason": "explicit_tool",
                },
            )
        if state.pending_terminal_decision is not None:
            return (
                await finalizer.complete_finalized_turn(
                    state.pending_terminal_decision,
                    step=step,
                ),
                True,
            )
        await finalizer.emit_efficiency_update(efficiency_update, model_step=step)
        await context_manager.update_runtime_supervision_guidance(
            last_tool_decision or after_tool_batch_decision or after_model_decision
        )
        return None, False

    def _build_efficiency_facts(
        self,
        state: TurnState,
        *,
        tool_calls: tuple[ToolCall, ...],
        scheduled_observations: Sequence[ScheduledToolOutcome],
    ) -> list[ToolEvidenceFact]:
        if len(scheduled_observations) != len(tool_calls):
            state.execution_efficiency.reset_low_information_streak()
            return []
        facts: list[ToolEvidenceFact] = []
        for call, scheduled in zip(tool_calls, scheduled_observations, strict=True):
            observation = scheduled.observation
            if observation is None:
                state.execution_efficiency.reset_low_information_streak()
                return []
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
            facts.append(
                ToolEvidenceFact(
                    tool_name=observation.tool_name,
                    action_digest=observation.action_digest,
                    observation_digest=observation.observation_digest,
                    is_error=observation.is_error,
                    progress_kind=observation.progress_kind,
                    parallel_safe=(
                        resolved_execution_mode(self._tools, call) is ToolExecutionMode.PARALLEL
                    ),
                    composite_batch=composite_batch,
                    workspace_changed=observation.workspace_changed,
                    verification_succeeded=(
                        observation.verification is not None
                        and observation.verification.outcome is VerificationOutcome.SUCCESS
                    ),
                )
            )
        return facts

    async def _maybe_emit_segment_checkpoint(
        self,
        state: TurnState,
        emit: EmitCallback,
    ) -> None:
        current_supervisor = state.supervisor
        if not (
            self._execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL
            and current_supervisor is not None
            and state.segment_progress_kinds
            and current_supervisor.snapshot.consecutive_no_progress_rounds == 0
            and state.effective_segment_policy.reached(
                current_supervisor.snapshot.counters,
                state.segment_start_counters,
            )
        ):
            return
        usage = current_supervisor.budget_usage()
        if not (
            usage.model_calls_remaining > 0
            and usage.tool_rounds_remaining > 0
            and usage.tool_calls_remaining > 0
        ):
            return
        counters = current_supervisor.snapshot.counters
        plan = self._context_builder.plan
        checkpoint = ExecutionSegmentCheckpoint(
            segment_number=state.segment_number,
            model_calls=counters.model_requests - state.segment_start_counters.model_requests,
            tool_rounds=counters.tool_rounds - state.segment_start_counters.tool_rounds,
            tool_calls=(
                counters.tool_calls_requested - state.segment_start_counters.tool_calls_requested
            ),
            progress_kinds=tuple(state.segment_progress_kinds),
            plan_steps_total=len(plan.steps) if plan is not None else 0,
            plan_steps_completed=(
                sum(step_item.status is PlanStepStatus.COMPLETED for step_item in plan.steps)
                if plan is not None
                else 0
            ),
            created_at=datetime.now(UTC),
        )
        await emit(AgentEventKind.EXECUTION_SEGMENT_CHECKPOINTED, checkpoint.to_event_data())
        state.context_items.append(self._context_builder.segment_runtime_message(checkpoint))
        state.segment_number += 1
        state.segment_start_counters = counters
        state.segment_progress_kinds.clear()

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
        effective_budget = (
            execution_budget_override
            if execution_budget_override is not None
            else self._execution_budget
        )
        prompt_parts = tuple(content_parts)
        verification_command = validate_explicit_verification_command(verification_command)
        self._validate_run_inputs(
            prompt=prompt,
            prompt_parts=prompt_parts,
            project_id=project_id,
            turn_source=turn_source,
            plan_execution_requested=plan_execution_requested,
            plan_execution_task_id=plan_execution_task_id,
            verification_workspace_mutation_id=verification_workspace_mutation_id,
        )

        if self._tool_context.workspace_change_journal is not None:
            self._tool_context.workspace_change_journal.begin_task()
        verification_tracker = VerificationTracker(
            verification_required=verification_required,
            requirements=verification_requirements,
        )
        if verification_workspace_mutation_id is not None:
            verification_tracker.record_workspace_mutation()

        context_items = list(initial_items)
        messages = [item for item in context_items if isinstance(item, Message)]
        can_adopt_provider_origin = not any(
            isinstance(item, PreservedContextItem) for item in context_items
        )
        if not messages:
            system_message = Message(Role.SYSTEM, self._system_prompt)
            context_items.append(system_message)
            messages.append(system_message)

        state = TurnState(
            session_id=session_id,
            project_id=project_id,
            turn_id=turn_id,
            turn_source=turn_source,
            model_request_source=model_request_source,
            persist_turn_context=turn_source is TurnSource.USER,
            plan_execution_requested=plan_execution_requested,
            effective_budget=effective_budget,
            effective_max_steps=effective_budget.max_model_calls,
            effective_segment_policy=ExecutionSegmentPolicy.from_budget(effective_budget),
            verification_requirements=verification_requirements,
            verification_command=verification_command,
            verification_tracker=verification_tracker,
            turn_started_at=monotonic(),
            turn_context_prefix=tuple(context_items),
            context_items=context_items,
            messages=messages,
            events=[],
            context_source_provider=source_provider,
            context_source_model=source_model,
            context_source_affinity=source_context_affinity,
            can_adopt_provider_origin=can_adopt_provider_origin,
            request_budget_window=self._provider_context_window,
            active_provider_window=self._active_provider_window,
            working_set_snapshot_known=self._working_set is None or session_id is None,
        )

        background_tasks = self._tool_context.background_tasks
        if turn_source is TurnSource.BACKGROUND_TASK_AUTO_WAKE:
            if background_tasks is None:
                raise ConfigurationError("background task auto-wake is unavailable")
            if not await background_tasks.pending_completions():
                raise ConfigurationError("no pending background task completion is available")

        sequence = await self._initialize_session_and_rollover(state)
        await self._prepare_turn_attempt(
            state,
            prompt=prompt,
            prompt_parts=prompt_parts,
            plan_execution_task_id=plan_execution_task_id,
            verification_workspace_mutation_id=verification_workspace_mutation_id,
            resume_existing_attempt=resume_existing_attempt,
        )

        recorder = TurnEventRecorder(
            sink=sink,
            session_store=self._session_store,
            session_id=state.session_id,
            turn_source=state.turn_source,
            turn_started_at=state.turn_started_at,
            persist_turn_context=state.persist_turn_context,
            turn_context_prefix=state.turn_context_prefix,
            context_items=state.context_items,
            events=state.events,
            sequence=sequence,
            session_task=state.session_task,
            pristine_cancel_eligible=cancellation_policy is TurnCancellationPolicy.REWIND_PRISTINE,
            turn_id=state.turn_id,
            workspace_undo_sealer=self._workspace_undo_sealer,
        )

        async def emit(kind: AgentEventKind, data: dict[str, object]) -> AgentEvent:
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
                    state.tool_intent_text = (state.tool_intent_text + text)[
                        -MAX_TOOL_INTENT_SOURCE_CHARS:
                    ]
            elif kind is AgentEventKind.MODEL_STEP_STARTED:
                state.tool_intent_text = ""
            return await recorder.emit(kind, data)

        async def persist_workspace_undo_event(
            kind: AgentEventKind,
            data: dict[str, object],
        ) -> None:
            await recorder.persist_internal_event(kind, data)

        context_manager = TurnContextManager(
            state=state,
            provider=self._provider,
            tools=self._tools,
            tool_context=self._tool_context,
            session_store=self._session_store,
            working_set=self._working_set,
            context_rollover=self._context_rollover,
            context_builder=self._context_builder,
            compaction_runtime_gate=self._compaction_runtime_gate,
            microcompaction_state=self._microcompaction_state,
            cache_continuity=self._cache_continuity,
            execution_control_mode=self._execution_control_mode,
            include_working_set_context=self._include_working_set_context,
            provider_max_output_tokens=self._provider_max_output_tokens,
            recorder=recorder,
            emit=emit,
            has_sink=sink is not None,
        )
        finalizer = TurnFinalizer(
            state=state,
            context_manager=context_manager,
            provider=self._provider,
            tool_context=self._tool_context,
            tool_executor=self._tool_executor,
            session_store=self._session_store,
            context_builder=self._context_builder,
            recorder=recorder,
            emit=emit,
            persist_workspace_undo_event=persist_workspace_undo_event,
            execution_control_mode=self._execution_control_mode,
            final_output_gate_enabled=self._final_output_gate_enabled,
            finalizer_factory=self._finalizer_factory,
            finalizer_max_attempts=self._finalizer_max_attempts,
        )

        try:
            self._start_supervisor(state, execution_budget_override=execution_budget_override)
            await emit(
                AgentEventKind.SESSION_STARTED,
                {
                    "session_id": state.session_id or "",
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
            if state.session_task is not None:
                await emit(
                    AgentEventKind.SESSION_TASK_STARTED,
                    {"task": state.session_task.to_dict()},
                )
            if plan_execution_requested:
                assert self._context_builder.plan is not None
                await emit(
                    AgentEventKind.PLAN_EXECUTION_REQUESTED,
                    {"plan": self._context_builder.plan.to_dict()},
                )
            if turn_source is TurnSource.USER:
                user_message = Message(Role.USER, prompt, content_parts=prompt_parts)
                state.current_user_message = user_message
                state.context_items.append(user_message)
                state.messages.append(user_message)
                await emit(AgentEventKind.USER_MESSAGE, {"content": user_message.model_content()})
            context_manager.append_runtime_plan_notice()
            await context_manager.resume_compatible_compaction()

            for step in range(1, state.effective_max_steps + 1):
                if state.pending_terminal_decision is not None:
                    return await finalizer.complete_finalized_turn(
                        state.pending_terminal_decision,
                        step=step - 1,
                    )
                step_started_at = monotonic()
                compaction_attempted = state.compaction_decision_pending_for_next_cycle
                state.compaction_decision_pending_for_next_cycle = False
                await emit(AgentEventKind.MODEL_STEP_STARTED, {"step": step})
                if step == 1:
                    await finalizer.emit_efficiency_update(
                        state.execution_efficiency.start(),
                        model_step=step,
                    )
                completion_batch = await self._collect_background_reminders(state, emit)

                prep = await context_manager.prepare_step_context(
                    step=step,
                    compaction_attempted=compaction_attempted,
                )
                if prep.terminal_decision is not None:
                    return await finalizer.complete_finalized_turn(
                        prep.terminal_decision,
                        step=step - 1,
                        deterministic_fallback_only=prep.deterministic_fallback_only,
                    )
                context = prep.context
                tool_definitions = prep.tool_definitions
                compaction_attempted = prep.compaction_attempted

                before_model_decision = self._record_supervision(
                    state,
                    SupervisionCheckpoint.BEFORE_MODEL,
                    step,
                    lambda current: current.authorize_model_request(),
                )
                terminal_before_model = self._controlled_terminal_decision(before_model_decision)
                if terminal_before_model is not None:
                    return await finalizer.complete_finalized_turn(
                        terminal_before_model,
                        step=step - 1,
                    )
                await self._emit_budget_usage(state, emit)

                self._cache_continuity.observe_provider(
                    self._provider.provider_name,
                    self._provider.model_name,
                )
                self._cache_continuity.observe_tool_schema(
                    [tool.to_dict() for tool in tool_definitions]
                )
                self._cache_continuity.observe_configuration(self._configuration_signature())
                context = context_manager.annotate_request_context(context)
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

                gate_active = (
                    self._final_output_gate_enabled
                    and state.verification_tracker.report().final_output_gate_active
                )
                step_result, context = await self._stream_model_step(
                    state=state,
                    context_manager=context_manager,
                    recorder=recorder,
                    emit=emit,
                    has_sink=sink is not None,
                    context=context,
                    tool_definitions=tool_definitions,
                    request_id=request_snapshot.request_id,
                    step=step,
                    step_started_at=step_started_at,
                    gate_active=gate_active,
                )
                completion = step_result.completion
                if completion is None:
                    raise ProviderError("provider stream ended without a completion event")
                state.has_completed_model_step = True

                if step_result.selected_provider is not None:
                    selected = step_result.selected_provider
                    if (
                        self._cache_continuity.observe_provider(selected.provider, selected.model)
                        is not None
                    ):
                        self._cache_continuity.consume_boundary()
                    state.active_provider_window = (
                        ProviderContextWindow(
                            selected.provider,
                            selected.model,
                            selected.context_window_tokens,
                            selected.context_affinity,
                        )
                        if selected.context_window_tokens is not None
                        else None
                    )
                    self._active_provider_window = state.active_provider_window
                    if state.active_compaction_item is not None and (
                        state.active_compaction_item.provider_name != selected.provider
                        or state.active_compaction_item.model_name != selected.model
                        or (
                            state.active_compaction_item.context_affinity is not None
                            and state.active_compaction_item.context_affinity
                            != selected.context_affinity
                        )
                    ):
                        state.active_compaction_item = None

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

                after_model_decision = self._record_supervision(
                    state,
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
                    await self._emit_budget_usage(state, emit)

                if completion_batch and background_tasks is not None:
                    await background_tasks.mark_completions_reported(
                        tuple(snapshot.task_id for snapshot in completion_batch)
                    )
                    state.completion_reminders.clear()

                if completion.context_items:
                    state.context_items.extend(completion.context_items)
                    if state.can_adopt_provider_origin or state.active_context_boundary is not None:
                        state.context_source_provider = self._provider.provider_name
                        state.context_source_model = self._provider.model_name
                        state.context_source_affinity = getattr(
                            self._provider, "context_affinity", None
                        )
                        state.can_adopt_provider_origin = False

                tool_calls = step_result.tool_calls
                assistant_content = (
                    completion.response_text
                    if completion.response_text is not None
                    else "".join(step_result.text)
                )
                if gate_active and tool_calls:
                    for text in step_result.text:
                        await emit(AgentEventKind.TEXT_DELTA, {"text": text})
                if gate_active and not tool_calls:
                    terminal_candidate = FinalResponseContract.provisional(
                        assistant_content,
                        source=ResponseSource.NORMAL_MODEL,
                        verification=state.verification_tracker.report(),
                    )
                    return await finalizer.complete_gated_terminal_turn(
                        terminal_candidate,
                        step=step,
                    )

                state.response_parts.append(assistant_content)
                assistant_message = Message(
                    Role.ASSISTANT,
                    assistant_content,
                    tool_calls=redacted_persisted_tool_calls(
                        tool_calls,
                        self._tool_context.redaction_values,
                    ),
                    reasoning_content="".join(step_result.reasoning) or None,
                )
                state.messages.append(assistant_message)
                if state.persist_turn_context:
                    state.context_items.append(assistant_message)
                model_tool_result_limits = context_manager.allocate_model_tool_result_limits(
                    context=context,
                    assistant_message=assistant_message,
                    preserved_context_items=completion.context_items,
                    calls=tool_calls,
                    tool_definitions=tool_definitions,
                )

                if not tool_calls:
                    return await finalizer.complete_normal_turn(
                        step=step,
                        completion=completion,
                    )

                tool_batch = tuple(call.name for call in tool_calls)
                state.pending_terminal_decision = self._select_terminal_decision(
                    state.pending_terminal_decision,
                    after_model_decision,
                )

                def assess_tool_batch(
                    current: AgentExecutionSupervisor,
                    batch: tuple[str, ...] = tool_batch,
                ) -> SupervisorDecision:
                    return current.assess_tool_batch(batch)

                after_tool_batch_decision = self._record_supervision(
                    state,
                    SupervisionCheckpoint.AFTER_TOOL_BATCH,
                    step,
                    assess_tool_batch,
                )
                state.pending_terminal_decision = self._select_terminal_decision(
                    state.pending_terminal_decision,
                    after_tool_batch_decision,
                )
                await self._emit_budget_usage(state, emit)
                if (
                    state.pending_terminal_decision is not None
                    and self._execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL
                ):
                    await self._tool_executor.record_rejected_tool_calls(
                        tool_calls,
                        state.messages,
                        state.context_items,
                        emit,
                        reason=f"tool batch skipped: {state.pending_terminal_decision.reason}",
                    )
                    return await finalizer.complete_finalized_turn(
                        state.pending_terminal_decision,
                        step=step,
                    )

                batch_result, skip_post_batch = await self._execute_tool_batch(
                    state=state,
                    context_manager=context_manager,
                    finalizer=finalizer,
                    recorder=recorder,
                    emit=emit,
                    persist_workspace_undo_event=persist_workspace_undo_event,
                    tool_calls=tool_calls,
                    model_tool_result_limits=model_tool_result_limits,
                    after_model_decision=after_model_decision,
                    after_tool_batch_decision=after_tool_batch_decision,
                    step=step,
                )
                if batch_result is not None:
                    return batch_result
                if skip_post_batch:
                    continue

                context_manager.append_runtime_plan_notice()
                context_manager.append_budget_pressure_notice(include_model_reserve=True)
                compaction_decision = await context_manager.compact_after_tool_batch(
                    step=step,
                    tool_definitions=tool_definitions,
                    compaction_attempted=compaction_attempted,
                )
                if compaction_decision is not None:
                    return await finalizer.complete_finalized_turn(
                        compaction_decision,
                        step=step,
                    )
                await self._maybe_emit_segment_checkpoint(state, emit)

            if self._execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL:
                return await finalizer.complete_finalized_turn(
                    SupervisorDecision(
                        SupervisorDecisionKind.MARK_BUDGET_LIMITED,
                        "agent reached its hard model-step limit",
                        AgentExecutionStatus.BUDGET_LIMITED,
                        False,
                        SupervisorReasonCode.MODEL_STEP_LIMIT,
                    ),
                    step=state.effective_max_steps,
                )
            raise ProviderError(
                f"agent exceeded the maximum of {state.effective_max_steps} model steps"
            )
        except BaseException as error:
            await recorder.record_turn_failure(error)
            raise


__all__ = [
    "AgentLoopRunner",
    "AgentRunResult",
    "EventSink",
    "WorkspaceUndoSealer",
    "execution_detail_data",
]
