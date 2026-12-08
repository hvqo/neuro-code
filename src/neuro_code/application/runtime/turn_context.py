"""Context projection, preflight, compaction, and rollover manager for one turn.

统一管理回合内的上下文构建、预算预检、微压缩、完整压缩、溢出恢复与上下文换代.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from time import monotonic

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
    MAX_CONTEXT_GENERATION,
    AdvanceContextRolloverRequest,
    ContextRolloverController,
)
from neuro_code.application.ports.model import ModelProvider
from neuro_code.application.ports.storage import SessionStore
from neuro_code.application.ports.tools import ToolCollection, ToolContext
from neuro_code.application.ports.working_set import (
    ReadWorkingSetRequest,
    WorkingSetController,
)
from neuro_code.application.runtime.cache_continuity import CacheContinuityState
from neuro_code.application.runtime.context_builder import ContextBuilder
from neuro_code.application.runtime.event_recorder import TurnEventRecorder
from neuro_code.application.runtime.request_diagnostics import prompt_trajectory_opted_in
from neuro_code.application.runtime.supervision import ExecutionControlMode
from neuro_code.application.runtime.tool_result_guard import (
    MAX_MODEL_TOOL_RESULT_BYTES,
    MAX_MODEL_TOOL_RESULT_ESTIMATED_TOKENS,
)
from neuro_code.application.runtime.turn_state import (
    TurnState,
    context_rollover_runtime_message,
)
from neuro_code.domain.conversation.context import ModelContext, estimate_context_tokens
from neuro_code.domain.conversation.events import AgentEvent, AgentEventKind
from neuro_code.domain.conversation.messages import (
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
from neuro_code.domain.execution import (
    AgentExecutionStatus,
    SupervisorDecision,
    SupervisorDecisionKind,
    SupervisorReasonCode,
    TurnSource,
)
from neuro_code.domain.tools import ToolDefinition
from neuro_code.shared.async_utils import run_blocking
from neuro_code.shared.errors import ConfigurationError, SessionError

LOGGER = logging.getLogger(__name__)

EmitCallback = Callable[[AgentEventKind, dict[str, object]], Awaitable[AgentEvent]]


@dataclass(frozen=True, slots=True)
class StepContextPreparation:
    """Result of preparing one step's model request context and preflight checks."""

    context: ModelContext
    tool_definitions: tuple[ToolDefinition, ...]
    compaction_attempted: bool
    terminal_decision: SupervisorDecision | None = None
    deterministic_fallback_only: bool = False


class TurnContextManager:
    """Own context building, preflight assessment, compaction, and rollover for one turn."""

    __slots__ = (
        "_cache_continuity",
        "_compaction_runtime_gate",
        "_context_builder",
        "_context_rollover",
        "_emit",
        "_execution_control_mode",
        "_has_sink",
        "_include_working_set_context",
        "_microcompaction_state",
        "_provider",
        "_provider_max_output_tokens",
        "_recorder",
        "_session_store",
        "_state",
        "_tool_context",
        "_tools",
        "_working_set",
    )

    def __init__(
        self,
        *,
        state: TurnState,
        provider: ModelProvider,
        tools: ToolCollection,
        tool_context: ToolContext,
        session_store: SessionStore | None,
        working_set: WorkingSetController | None,
        context_rollover: ContextRolloverController | None,
        context_builder: ContextBuilder,
        compaction_runtime_gate: ContextCompactionRuntimeGate | None,
        microcompaction_state: MicrocompactionRuntimeState,
        cache_continuity: CacheContinuityState,
        execution_control_mode: ExecutionControlMode,
        include_working_set_context: bool,
        provider_max_output_tokens: int | None,
        recorder: TurnEventRecorder,
        emit: EmitCallback,
        has_sink: bool,
    ) -> None:
        self._state = state
        self._provider = provider
        self._tools = tools
        self._tool_context = tool_context
        self._session_store = session_store
        self._working_set = working_set
        self._context_rollover = context_rollover
        self._context_builder = context_builder
        self._compaction_runtime_gate = compaction_runtime_gate
        self._microcompaction_state = microcompaction_state
        self._cache_continuity = cache_continuity
        self._execution_control_mode = execution_control_mode
        self._include_working_set_context = include_working_set_context
        self._provider_max_output_tokens = provider_max_output_tokens
        self._recorder = recorder
        self._emit = emit
        self._has_sink = has_sink

    def assess_preflight(
        self,
        context: ModelContext,
        tool_definitions: Sequence[ToolDefinition],
        *,
        compaction_attempted: bool = False,
    ) -> ContextPreflightAssessment:
        """Assess request fit against the binding-lifetime budget window."""

        return assess_context_preflight(
            context=context,
            tools=tool_definitions,
            provider=self._provider.provider_name,
            model=self._provider.model_name,
            context_affinity=getattr(self._provider, "context_affinity", None),
            reasoning_effort=context.reasoning_effort,
            provider_window=self._state.request_budget_window,
            max_output_tokens=self._provider_max_output_tokens,
            compaction_attempted=compaction_attempted,
        )

    @staticmethod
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

    def annotate_request_context(self, context: ModelContext) -> ModelContext:
        source = self._state.model_request_source or ModelRequestSource.MAIN_TURN
        return replace(
            context,
            request_source=source,
            trajectory_id=self._cache_continuity.trajectory_id,
            context_generation=self._state.context_rollover_generation,
            cache_epoch=self._cache_continuity.cache_epoch,
            cache_boundary_reason=self._cache_continuity.pending_boundary,
            prompt_trajectory_enabled=prompt_trajectory_opted_in(),
        )

    def projected_model_context(self) -> ModelContext:
        state = self._state
        active_items = state.active_model_context_items()
        context = ModelContext(
            active_items,
            state.context_source_provider,
            state.context_source_model,
            state.context_source_affinity,
            self._context_builder.reasoning_effort,
        )
        if state.active_compaction_item is None:
            return context
        durable_context = ModelContext(
            state.active_persistent_context_items(),
            state.context_source_provider,
            state.context_source_model,
            state.context_source_affinity,
            self._context_builder.reasoning_effort,
        )
        rebuilt = (
            CompactionResumeRebuilder()
            .rebuild(
                durable_context,
                (state.active_compaction_item,),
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

    def project_microcompaction_cached(self, context: ModelContext) -> ModelContext:
        state = self._state
        return self._microcompaction_state.project_cached(
            context,
            session_id=state.session_id,
            context_generation=state.context_rollover_generation,
            compaction_id=(
                state.active_compaction_item.compaction_id
                if state.active_compaction_item is not None
                else None
            ),
        ).context

    async def build_request_context(
        self,
        additional_items: Sequence[SessionItem] = (),
        *,
        projected: ModelContext | None = None,
        preview: bool = False,
    ) -> ModelContext:
        state = self._state
        context_started_at = monotonic()
        projected = projected if projected is not None else self.projected_model_context()
        working_set_message = None
        if self._working_set is not None and state.session_id is not None:
            working_set_snapshot = await self._working_set.read_working_set(
                ReadWorkingSetRequest(state.session_id)
            )
            if not preview:
                state.latest_working_set_snapshot = working_set_snapshot
                state.working_set_snapshot_known = True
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
        context = self.annotate_request_context(
            ModelContext(
                model_items,
                projected.source_provider,
                projected.source_model,
                projected.source_context_affinity,
                self._context_builder.reasoning_effort,
            )
        )
        if self._has_sink:
            await self._recorder.emit_diagnostic(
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

    async def refresh_working_set_state(self) -> None:
        state = self._state
        if self._working_set is None or state.session_id is None:
            return
        try:
            state.latest_working_set_snapshot = await self._working_set.read_working_set(
                ReadWorkingSetRequest(state.session_id)
            )
            state.working_set_snapshot_known = True
        except Exception:
            # The phase is advisory: a missing snapshot cannot claim task
            # completion, but it is not evidence that more exploration is
            # required. Keep the completed tool batch successful.
            state.latest_working_set_snapshot = None
            state.working_set_snapshot_known = False

    def append_runtime_plan_notice(self) -> None:
        """Append a plan revision after the latest durable turn item."""

        state = self._state
        notice = self._context_builder.plan_runtime_message()
        if notice is None:
            if state.last_runtime_plan_content is not None:
                state.context_items.append(
                    Message(
                        Role.USER,
                        "Runtime plan update:\nNo structured plan is currently active.",
                        synthetic_reason=SyntheticReason.RUNTIME_PLAN,
                    )
                )
                state.last_runtime_plan_content = None
            return
        if notice.content != state.last_runtime_plan_content:
            state.context_items.append(notice)
            state.last_runtime_plan_content = notice.content

    def append_budget_pressure_notice(self, *, include_model_reserve: bool) -> None:
        """Append only discrete runtime-pressure transitions."""

        state = self._state
        current = state.supervisor
        if (
            current is None
            or self._execution_control_mode is not ExecutionControlMode.FINALIZE_TERMINAL
        ):
            return
        usage = current.budget_usage(include_model_reserve=include_model_reserve)
        if usage.pressure is state.last_budget_pressure:
            return
        state.last_budget_pressure = usage.pressure
        notice = self._context_builder.budget_runtime_message(usage)
        if notice is not None:
            state.context_items.append(notice)

    async def update_runtime_supervision_guidance(
        self,
        decision: SupervisorDecision | None,
    ) -> None:
        state = self._state
        if self._execution_control_mode is not ExecutionControlMode.FINALIZE_TERMINAL:
            return
        if decision is not None and decision.kind is SupervisorDecisionKind.REPLAN:
            if not state.replan_notice_active:
                state.context_items.append(self._context_builder.supervision_runtime_message())
                state.replan_notice_active = True
                await self._recorder.emit_diagnostic(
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
        current = state.supervisor
        if (
            state.replan_notice_active
            and current is not None
            and current.snapshot.consecutive_no_progress_rounds == 0
        ):
            state.context_items.append(
                self._context_builder.supervision_runtime_message(resolved=True)
            )
            state.replan_notice_active = False
            await self._recorder.emit_diagnostic(
                AgentEventKind.RUNTIME_TRACE_REPLAN,
                {"state": "resolved", "resolved": True},
            )

    async def resume_compatible_compaction(self) -> None:
        state = self._state
        if not (
            self._execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL
            and self._compaction_runtime_gate is not None
            and state.active_provider_window is not None
            and self._session_store is not None
            and state.session_id is not None
        ):
            return
        records = await self._session_store.load_compaction_items(state.session_id)
        resumed = rebuild_context_from_latest_compatible_compaction(
            ModelContext(
                state.active_persistent_context_items(),
                state.context_source_provider,
                state.context_source_model,
                state.context_source_affinity,
                self._context_builder.reasoning_effort,
            ),
            records,
        )
        if resumed.applied_compaction_ids:
            selected_id = resumed.applied_compaction_ids[0]
            state.active_compaction_item = next(
                record for record in records if record.compaction_id == selected_id
            )

    def _fresh_context_projection(self, generation: int) -> ModelContext:
        return ModelContext(
            (
                *self._state.fresh_context_seed_items(),
                context_rollover_runtime_message(generation),
            ),
            self._provider.provider_name,
            self._provider.model_name,
            getattr(self._provider, "context_affinity", None),
            self._context_builder.reasoning_effort,
        )

    def start_fresh_context_generation(self, generation: int | None = None) -> None:
        state = self._state
        if self._context_rollover is None:
            raise ConfigurationError("context rollover control is not configured")
        expected_generation = state.context_rollover_generation + 1
        if expected_generation > MAX_CONTEXT_GENERATION:
            raise ConfigurationError("context rollover generation limit reached")
        if generation is None:
            generation = expected_generation
        if generation != expected_generation:
            raise ConfigurationError("context rollover generation changed concurrently")
        state.context_rollover_generation = generation
        self._cache_continuity.advance(
            CacheBoundaryReason.FRESH_CONTEXT_ROLLOVER,
            generation=state.context_rollover_generation,
        )
        self._context_builder.reset_projection_epoch()
        self._microcompaction_state.begin_scope(state.session_id, state.context_rollover_generation)
        state.pending_microcompaction_telemetry = None
        state.active_context_seed = state.fresh_context_seed_items()
        state.active_context_boundary = len(state.context_items)
        state.context_items.append(
            context_rollover_runtime_message(state.context_rollover_generation)
        )
        # The durable generation boundary authorizes a fresh contextual
        # projection, including any Project Memory written during the
        # previous generation.
        self._context_builder.invalidate_project_memory_snapshot()
        state.context_source_provider = self._provider.provider_name
        state.context_source_model = self._provider.model_name
        state.context_source_affinity = getattr(self._provider, "context_affinity", None)
        state.can_adopt_provider_origin = True
        state.active_compaction_item = None

    async def attempt_automatic_context_rollover(
        self,
        *,
        context: ModelContext,
        additional_items: Sequence[SessionItem],
        preflight: ContextPreflightAssessment,
        tool_definitions: Sequence[ToolDefinition],
        automatic_rollover_attempted: bool,
    ) -> tuple[bool, bool, bool, ModelContext]:
        """Try one durable fresh-context transition after compaction."""

        state = self._state
        if (
            self._execution_control_mode is not ExecutionControlMode.FINALIZE_TERMINAL
            or state.turn_source is not TurnSource.USER
            or state.plan_execution_requested
            or self._context_rollover is None
            or self._compaction_runtime_gate is None
            or self._session_store is None
            or state.session_id is None
            or state.turn_id is None
            or state.has_completed_model_step
            or state.context_rollover_generation >= MAX_CONTEXT_GENERATION
            or preflight.status is not ContextPreflightStatus.BLOCKED
            or not preflight.compaction_attempted
            or preflight.capacity_tokens is None
            or preflight.irreducible_tokens is None
            or preflight.irreducible_tokens >= preflight.capacity_tokens
            or preflight.context_tokens is None
            or automatic_rollover_attempted
            or not state.has_discardable_active_history()
        ):
            return False, False, False, context

        next_generation = state.context_rollover_generation + 1
        prospective = await self.build_request_context(
            additional_items,
            projected=self._fresh_context_projection(next_generation),
            preview=True,
        )
        prospective_preflight = self.assess_preflight(
            prospective,
            tool_definitions,
            compaction_attempted=True,
        )
        if (
            prospective_preflight.status is not ContextPreflightStatus.SAFE
            or prospective_preflight.context_tokens is None
            or preflight.context_tokens is None
            or prospective_preflight.context_tokens >= preflight.context_tokens
        ):
            return True, True, False, context
        boundary = len(state.persistent_context_items())
        try:
            rollover_state = await self._context_rollover.advance_context_rollover(
                AdvanceContextRolloverRequest(
                    state.session_id,
                    history_item_boundary=boundary,
                    turn_id=state.turn_id,
                )
            )
        except (SessionError, TypeError, ValueError) as error:
            LOGGER.debug(
                "automatic context rollover could not be committed error_type=%s",
                type(error).__name__,
            )
            return True, True, False, context
        self.start_fresh_context_generation(rollover_state.generation)
        await self._recorder.emit_diagnostic(
            AgentEventKind.RUNTIME_TRACE_CONTEXT_ROLLOVER,
            {"context_generation": state.context_rollover_generation, "reason": "automatic"},
        )
        return True, True, True, await self.build_request_context(additional_items)

    async def maybe_compact_context(
        self,
        safe_point: ContextCompactionSafePoint,
        *,
        step: int,
        usage_context: ModelContext,
        usage_override: CompactionContextUsage | None = None,
        provider_window_override: ProviderContextWindow | None = None,
        allow_reactive_overflow: bool = False,
    ) -> tuple[SupervisorDecision | None, bool]:
        state = self._state
        gate = self._compaction_runtime_gate
        compaction_window = provider_window_override or state.active_provider_window
        if (
            (
                not allow_reactive_overflow
                and self._execution_control_mode is not ExecutionControlMode.FINALIZE_TERMINAL
            )
            or (not state.has_completed_model_step and usage_override is None)
            or gate is None
            or compaction_window is None
            or self._session_store is None
            or state.session_id is None
        ):
            return None, False
        source_context = ModelContext(
            state.active_persistent_context_items(),
            state.context_source_provider,
            state.context_source_model,
            state.context_source_affinity,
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
            session_id=state.session_id,
            compaction_id=f"compact-{uuid.uuid4().hex}",
            created_at=datetime.now(UTC),
            usage_override=usage_override,
        )
        assessment = gate.assess(request)
        if not assessment.will_trigger:
            return None, False
        plan = assessment.trigger.plan
        if (
            state.active_compaction_item is not None
            and state.active_compaction_item.source_item_count == plan.source_item_count
            and state.active_compaction_item.candidate_range == plan.candidate_range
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
            return None, True
        await self._emit(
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
        state.active_compaction_item = persistence.item
        self._cache_continuity.advance(CacheBoundaryReason.FULL_COMPACTION)
        self._context_builder.reset_projection_epoch()
        await self._emit(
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

    def _evaluate_microcompaction(
        self,
        context: ModelContext,
        *,
        tool_definitions: Sequence[ToolDefinition],
        raw_preflight: ContextPreflightAssessment,
        compaction_attempted: bool,
    ) -> tuple[ModelContext, MicrocompactionTelemetry | None, ContextPreflightAssessment, bool]:
        state = self._state
        trigger_reason = (
            MicrocompactionTriggerReason.CONTEXT_PRESSURE
            if raw_preflight.status is ContextPreflightStatus.COMPACTION_REQUIRED
            and state.turn_source is TurnSource.USER
            and not state.plan_execution_requested
            else None
        )
        microcompaction = self._microcompaction_state.evaluate(
            context,
            session_id=state.session_id,
            context_generation=state.context_rollover_generation,
            current_user_message=state.current_user_message,
            compaction_id=(
                state.active_compaction_item.compaction_id
                if state.active_compaction_item is not None
                else None
            ),
            trigger_reason=trigger_reason,
        )
        if microcompaction.telemetry is not None and microcompaction.telemetry.groups_compacted > 0:
            self._cache_continuity.advance(CacheBoundaryReason.MICROCOMPACTION_BATCH)
        projected = microcompaction.context
        if projected is context and raw_preflight.compaction_attempted == compaction_attempted:
            projected_preflight = raw_preflight
        else:
            projected_preflight = self.assess_preflight(
                projected,
                tool_definitions,
                compaction_attempted=compaction_attempted,
            )
        avoids_full_compaction = (
            microcompaction.has_compacted_results
            and projected_preflight.status is ContextPreflightStatus.SAFE
        )
        return projected, microcompaction.telemetry, projected_preflight, avoids_full_compaction

    async def prepare_step_context(
        self,
        *,
        step: int,
        compaction_attempted: bool,
    ) -> StepContextPreparation:
        """Build the request context and run preflight/compaction/rollover guards."""

        state = self._state
        self.append_budget_pressure_notice(include_model_reserve=True)
        context = await self.build_request_context(state.completion_reminders)
        tool_definitions = tuple(self._tools.definitions())
        if self._execution_control_mode is not ExecutionControlMode.FINALIZE_TERMINAL:
            return StepContextPreparation(context, tool_definitions, compaction_attempted)

        initial_preflight = self.assess_preflight(
            context,
            tool_definitions,
            compaction_attempted=False,
        )
        if initial_preflight.status is ContextPreflightStatus.BLOCKED:
            await self._emit(
                AgentEventKind.CONTEXT_PREFLIGHT,
                self.context_preflight_event_data(initial_preflight),
            )
            return StepContextPreparation(
                context,
                tool_definitions,
                compaction_attempted,
                terminal_decision=SupervisorDecision(
                    SupervisorDecisionKind.MARK_BUDGET_LIMITED,
                    "context request has an irreducible cost above its configured budget",
                    AgentExecutionStatus.BUDGET_LIMITED,
                    False,
                    SupervisorReasonCode.CONTEXT_WINDOW_BUDGET,
                ),
                deterministic_fallback_only=True,
            )

        prior_compaction_item = state.active_compaction_item
        (
            context,
            micro_telemetry,
            micro_preflight,
            microcompaction_avoids_full_compaction,
        ) = self._evaluate_microcompaction(
            context,
            tool_definitions=tool_definitions,
            raw_preflight=initial_preflight,
            compaction_attempted=compaction_attempted,
        )
        cycle_microcompaction_telemetry = (
            micro_telemetry
            if micro_telemetry is not None
            else state.pending_microcompaction_telemetry
        )

        pre_compaction_context = context
        pre_compaction_attempted = compaction_attempted
        if not microcompaction_avoids_full_compaction:
            compaction_decision, compaction_consumed = await self.maybe_compact_context(
                ContextCompactionSafePoint.BEFORE_MODEL_REQUEST,
                step=step,
                usage_context=context,
            )
            compaction_attempted = compaction_attempted or compaction_consumed
            if compaction_decision is not None:
                return StepContextPreparation(
                    context,
                    tool_definitions,
                    compaction_attempted,
                    terminal_decision=compaction_decision,
                )
            if state.active_compaction_item is not prior_compaction_item:
                context = await self.build_request_context(state.completion_reminders)
                context = self.project_microcompaction_cached(context)

        if context is pre_compaction_context and compaction_attempted == pre_compaction_attempted:
            preflight = micro_preflight
        else:
            preflight = self.assess_preflight(
                context,
                tool_definitions,
                compaction_attempted=compaction_attempted,
            )
        await self._emit(
            AgentEventKind.CONTEXT_PREFLIGHT,
            self.context_preflight_event_data(
                preflight,
                microcompaction=cycle_microcompaction_telemetry,
            ),
        )
        state.pending_microcompaction_telemetry = None

        if preflight.status is ContextPreflightStatus.COMPACTION_REQUIRED:
            capacity = preflight.capacity_tokens
            if (
                capacity is None
                or state.request_budget_window is None
                or state.active_provider_window is None
            ):
                raise ConfigurationError(
                    "actionable context preflight must have a provider capacity"
                )
            compaction_window = ProviderContextWindow(
                state.active_provider_window.provider_name,
                state.active_provider_window.model_name,
                state.request_budget_window.capacity_tokens,
                state.active_provider_window.context_affinity,
            )
            compaction_decision, _ = await self.maybe_compact_context(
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
            compaction_attempted = True
            if compaction_decision is not None:
                return StepContextPreparation(
                    context,
                    tool_definitions,
                    compaction_attempted,
                    terminal_decision=compaction_decision,
                    deterministic_fallback_only=True,
                )
            if state.active_compaction_item is not prior_compaction_item:
                context = await self.build_request_context(state.completion_reminders)
                context = self.project_microcompaction_cached(context)
            preflight = self.assess_preflight(
                context,
                tool_definitions,
                compaction_attempted=compaction_attempted,
            )
            await self._emit(
                AgentEventKind.CONTEXT_PREFLIGHT,
                self.context_preflight_event_data(
                    preflight,
                    microcompaction=cycle_microcompaction_telemetry,
                ),
            )

        if preflight.status is ContextPreflightStatus.BLOCKED:
            (
                automatic_rollover_eligible,
                automatic_rollover_attempted,
                automatic_rollover_succeeded,
                context,
            ) = await self.attempt_automatic_context_rollover(
                context=context,
                additional_items=state.completion_reminders,
                preflight=preflight,
                tool_definitions=tool_definitions,
                automatic_rollover_attempted=False,
            )
            if automatic_rollover_attempted:
                preflight = self.assess_preflight(
                    context,
                    tool_definitions,
                    compaction_attempted=True,
                )
                await self._emit(
                    AgentEventKind.CONTEXT_PREFLIGHT,
                    self.context_preflight_event_data(
                        preflight,
                        automatic_rollover_eligible=automatic_rollover_eligible,
                        automatic_rollover_attempted=automatic_rollover_attempted,
                        automatic_rollover_succeeded=automatic_rollover_succeeded,
                    ),
                )

        if preflight.status is ContextPreflightStatus.BLOCKED:
            return StepContextPreparation(
                context,
                tool_definitions,
                compaction_attempted,
                terminal_decision=SupervisorDecision(
                    SupervisorDecisionKind.MARK_BUDGET_LIMITED,
                    "context remains above its configured request budget after bounded compaction",
                    AgentExecutionStatus.BUDGET_LIMITED,
                    False,
                    SupervisorReasonCode.CONTEXT_WINDOW_BUDGET,
                ),
                deterministic_fallback_only=True,
            )
        return StepContextPreparation(context, tool_definitions, compaction_attempted)

    async def rebuild_after_reactive_overflow(
        self,
        *,
        step: int,
        context: ModelContext,
    ) -> ModelContext | None:
        """Compact once after a provider CONTEXT_OVERFLOW error and rebuild context."""

        state = self._state
        if (
            self._compaction_runtime_gate is None
            or self._session_store is None
            or state.session_id is None
        ):
            return None
        overflow_window = (
            state.active_provider_window
            or state.request_budget_window
            or ProviderContextWindow(
                self._provider.provider_name,
                self._provider.model_name,
                max(2_048, estimate_context_tokens(context.items) + 1_024),
                getattr(self._provider, "context_affinity", None),
            )
        )
        prior_compaction_item = state.active_compaction_item
        overflow_decision, _ = await self.maybe_compact_context(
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
        if overflow_decision is not None or state.active_compaction_item is prior_compaction_item:
            return None
        rebuilt = await self.build_request_context(state.completion_reminders)
        rebuilt = self.project_microcompaction_cached(rebuilt)
        rebuilt = self.annotate_request_context(rebuilt)
        self._cache_continuity.consume_boundary()
        return rebuilt

    def allocate_model_tool_result_limits(
        self,
        *,
        context: ModelContext,
        assistant_message: Message,
        preserved_context_items: Sequence[PreservedContextItem],
        calls: Sequence[ToolCall],
        tool_definitions: Sequence[ToolDefinition],
    ) -> dict[int, tuple[int, int]]:
        """Allocate one deterministic model-result share per tool call."""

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
        base_preflight = self.assess_preflight(base_context, tool_definitions)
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

    async def compact_after_tool_batch(
        self,
        *,
        step: int,
        tool_definitions: Sequence[ToolDefinition],
        compaction_attempted: bool,
    ) -> SupervisorDecision | None:
        """Run post-tool-batch microcompaction and bounded full compaction."""

        state = self._state
        post_batch_context = await self.build_request_context()
        avoids_full_compaction = False
        if self._execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL:
            post_batch_raw_preflight = self.assess_preflight(
                post_batch_context,
                tool_definitions,
                compaction_attempted=compaction_attempted,
            )
            (
                post_batch_context,
                post_batch_telemetry,
                _,
                avoids_full_compaction,
            ) = self._evaluate_microcompaction(
                post_batch_context,
                tool_definitions=tool_definitions,
                raw_preflight=post_batch_raw_preflight,
                compaction_attempted=compaction_attempted,
            )
            if post_batch_telemetry is not None:
                state.pending_microcompaction_telemetry = post_batch_telemetry

        if avoids_full_compaction:
            return None
        compaction_decision, compaction_consumed = await self.maybe_compact_context(
            ContextCompactionSafePoint.AFTER_TOOL_BATCH,
            step=step,
            usage_context=post_batch_context,
        )
        if compaction_decision is not None:
            return compaction_decision
        if compaction_consumed:
            state.compaction_decision_pending_for_next_cycle = True
        return None


__all__ = ["StepContextPreparation", "TurnContextManager"]
