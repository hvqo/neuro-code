"""Turn finalization, explicit verification acquisition, and completion commits.

统一管理回合的最终化、显式验证采样、证据兜底与原子完成提交,合并终态与门控两套重复流程.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from time import monotonic

from neuro_code.application.ports.model import ModelProvider
from neuro_code.application.ports.storage import SessionStore
from neuro_code.application.ports.tools import ToolContext
from neuro_code.application.ports.working_set import WorkingSetSection
from neuro_code.application.ports.workspace_changes import WorkspaceChangeReport
from neuro_code.application.runtime.context_builder import ContextBuilder
from neuro_code.application.runtime.event_recorder import TurnEventRecorder
from neuro_code.application.runtime.execution_efficiency import ExecutionEfficiencyUpdate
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
from neuro_code.application.runtime.supervision import ExecutionControlMode
from neuro_code.application.runtime.tool_pipeline import ToolExecutor
from neuro_code.application.runtime.turn_context import EmitCallback, TurnContextManager
from neuro_code.application.runtime.turn_state import (
    AgentRunResult,
    TurnState,
    execution_detail_data,
)
from neuro_code.application.runtime.verification import (
    RequirementEvaluationState,
    VerificationOutcome,
    VerificationReport,
    VerificationState,
)
from neuro_code.application.sessions.requirements import DEFAULT_NORMAL_MUTATION_REQUIREMENT_ID
from neuro_code.domain.conversation.events import AgentEventKind, ModelCompleted
from neuro_code.domain.conversation.messages import Message, Role, ToolCall
from neuro_code.domain.execution import (
    AgentExecutionOutcome,
    AgentExecutionStatus,
    RequirementStrength,
    SupervisorDecision,
    SupervisorDecisionKind,
    SupervisorReasonCode,
    TurnSource,
)
from neuro_code.domain.plans import PlanStepStatus
from neuro_code.shared.errors import ConfigurationError
from neuro_code.shared.redaction import redact_sensitive_text

LOGGER = logging.getLogger(__name__)

WorkspaceUndoEventSink = Callable[[AgentEventKind, dict[str, object]], Awaitable[None]]


def _verification_ready_for_finalize(report: VerificationReport) -> bool:
    if not report.final_output_gate_active or report.state is VerificationState.PASS:
        return True
    required = tuple(
        item
        for item in report.requirement_evaluations
        if item.strength is RequirementStrength.REQUIRED
    )
    return bool(required) and all(
        item.state in {RequirementEvaluationState.SATISFIED, RequirementEvaluationState.BLOCKED}
        for item in required
    )


class TurnFinalizer:
    """Own explicit verification acquisition, finalizer invocation, and turn commit."""

    __slots__ = (
        "_context_builder",
        "_context_manager",
        "_emit",
        "_execution_control_mode",
        "_final_output_gate_enabled",
        "_finalizer_factory",
        "_finalizer_max_attempts",
        "_persist_workspace_undo_event",
        "_provider",
        "_recorder",
        "_session_store",
        "_state",
        "_tool_context",
        "_tool_executor",
    )

    def __init__(
        self,
        *,
        state: TurnState,
        context_manager: TurnContextManager,
        provider: ModelProvider,
        tool_context: ToolContext,
        tool_executor: ToolExecutor,
        session_store: SessionStore | None,
        context_builder: ContextBuilder,
        recorder: TurnEventRecorder,
        emit: EmitCallback,
        persist_workspace_undo_event: WorkspaceUndoEventSink,
        execution_control_mode: ExecutionControlMode,
        final_output_gate_enabled: bool,
        finalizer_factory: Callable[[ModelProvider, int, tuple[str, ...]], Finalizer],
        finalizer_max_attempts: int,
    ) -> None:
        self._state = state
        self._context_manager = context_manager
        self._provider = provider
        self._tool_context = tool_context
        self._tool_executor = tool_executor
        self._session_store = session_store
        self._context_builder = context_builder
        self._recorder = recorder
        self._emit = emit
        self._persist_workspace_undo_event = persist_workspace_undo_event
        self._execution_control_mode = execution_control_mode
        self._final_output_gate_enabled = final_output_gate_enabled
        self._finalizer_factory = finalizer_factory
        self._finalizer_max_attempts = finalizer_max_attempts

    @staticmethod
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

    def record_workspace_evidence(self, report: WorkspaceChangeReport) -> None:
        for change in report.files:
            path = redact_sensitive_text(
                change.path,
                explicit_values=self._tool_context.redaction_values,
            )
            self._state.workspace_evidence.append(
                f"{change.status} {path} (+{change.additions}/-{change.deletions})"
            )

    def execution_efficiency_task_state(self) -> tuple[bool | None, bool, bool, bool, bool]:
        state = self._state
        plan = self._context_builder.plan
        plan_complete = (
            None
            if plan is None
            else all(step.status is PlanStepStatus.COMPLETED for step in plan.steps)
        )
        snapshot = state.latest_working_set_snapshot
        section_counts = (
            {
                section_state.section: len(section_state.entries)
                for section_state in snapshot.sections
            }
            if snapshot is not None
            else {}
        )
        unresolved_work = section_counts.get(WorkingSetSection.UNRESOLVED_WORK, 0) > 0
        working_set_complete = (
            snapshot is not None
            and state.working_set_snapshot_known
            and snapshot.revision > 0
            and section_counts.get(WorkingSetSection.GOAL, 0) > 0
            and section_counts.get(WorkingSetSection.PROGRESS, 0) > 0
            and not unresolved_work
            and section_counts.get(WorkingSetSection.NEXT_STEPS, 0) == 0
        )
        verification = state.verification_tracker.report()
        verification_ready = _verification_ready_for_finalize(verification)
        return (
            plan_complete,
            working_set_complete,
            unresolved_work,
            verification.final_output_gate_active and not verification_ready,
            verification_ready,
        )

    async def emit_efficiency_update(
        self,
        update: ExecutionEfficiencyUpdate | None,
        *,
        model_step: int,
    ) -> None:
        if update is None:
            return
        notice = self._context_builder.execution_efficiency_message(update)
        if notice is not None:
            self._state.context_items.append(notice)
        await self._recorder.emit_diagnostic(
            AgentEventKind.RUNTIME_TRACE_EFFICIENCY,
            update.to_event_data(step=model_step),
        )

    async def maybe_acquire_explicit_verification(self, *, model_step: int) -> None:
        """Run the configured verification command once at the final gate."""

        state = self._state
        if state.verification_acquisition_attempted or state.verification_command is None:
            return
        if (
            not self._final_output_gate_enabled
            or state.turn_source is not TurnSource.USER
            or state.plan_execution_requested
            or state.verification_requirements is None
            or DEFAULT_NORMAL_MUTATION_REQUIREMENT_ID
            not in state.verification_requirements.requirement_ids
            or state.verification_tracker.workspace_generation <= 0
        ):
            return
        report = state.verification_tracker.report()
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

        state.verification_acquisition_attempted = True
        call = ToolCall(
            f"verification-{uuid.uuid4().hex}",
            "bash",
            {"command": state.verification_command},
        )
        assistant_message = Message(Role.ASSISTANT, tool_calls=(call,))
        state.messages.append(assistant_message)
        if state.persist_turn_context:
            state.context_items.append(assistant_message)
        verification_started_at = monotonic()
        observation = await self._tool_executor.execute(
            call,
            state.messages,
            state.context_items,
            self._emit,
            state.session_id,
            interrupted_observation_sink=state.verification_tracker.observe,
            turn_id=state.turn_id,
            workspace_undo_event_sink=self._persist_workspace_undo_event,
            workspace_change_sink=(
                self.record_workspace_evidence
                if self._execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL
                else None
            ),
            recovery_started_sink=(
                (
                    lambda tool_id, tool_name, side_effecting: self._recorder.record_tool_started(
                        tool_id=tool_id,
                        tool_name=tool_name,
                        side_effecting=side_effecting,
                    )
                )
                if self._session_store is not None
                and state.session_id is not None
                and state.turn_id is not None
                else None
            ),
            verification_requirements=state.verification_requirements,
            emit_diagnostic=self._recorder.emit_diagnostic,
        )
        await self._recorder.emit_diagnostic(
            AgentEventKind.RUNTIME_TRACE_VERIFICATION,
            {
                "status": (
                    "failed" if observation is not None and observation.is_error else "succeeded"
                ),
                "duration_ms": max(0.0, (monotonic() - verification_started_at) * 1000),
            },
        )
        if observation is not None:
            state.verification_tracker.observe(observation)
        await self.emit_efficiency_update(
            state.execution_efficiency.verification_completed(
                successful=(
                    observation is not None
                    and observation.verification is not None
                    and observation.verification.outcome is VerificationOutcome.SUCCESS
                )
            ),
            model_step=model_step,
        )

    def finalization_evidence(
        self,
        decision: SupervisorDecision | None,
    ) -> FinalizationEvidence:
        state = self._state
        verification = state.verification_tracker.report()
        reason_code = decision.reason_code if decision is not None else SupervisorReasonCode.NONE
        return FinalizationEvidence(
            reason_code,
            workspace_changes=tuple(state.workspace_evidence),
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

    async def _run_evidence_finalizer(
        self,
        evidence: FinalizationEvidence,
        *,
        source: str,
        require_completed_status: bool,
        log_at_debug: bool,
        catch_factory_errors: bool,
    ) -> FinalizationResult:
        state = self._state
        finalizer: Finalizer | None = None
        finalizer_context = None
        if not catch_factory_errors:
            finalizer = self._finalizer_factory(
                self._provider,
                self._finalizer_max_attempts,
                self._tool_context.redaction_values,
            )
            finalizer_context = self._context_manager.project_microcompaction_cached(
                self._context_manager.projected_model_context()
            )
        finalizer_started_at = monotonic()
        finalizer_error_type: str | None = None
        finalizer_provider_request_count = 0
        try:
            if finalizer is None or finalizer_context is None:
                finalizer = self._finalizer_factory(
                    self._provider,
                    self._finalizer_max_attempts,
                    self._tool_context.redaction_values,
                )
                finalizer_context = self._context_manager.project_microcompaction_cached(
                    self._context_manager.projected_model_context()
                )
            finalization = await finalizer.finalize(finalizer_context, evidence)
            if isinstance(finalization, FinalizationResult):
                finalizer_provider_request_count = len(finalization.attempts)
            if (
                not isinstance(finalization, FinalizationResult)
                or not finalization.response.strip()
            ):
                raise ValueError("finalizer returned an invalid response")
            if require_completed_status and finalization.status is not FinalizationStatus.COMPLETED:
                finalization = deterministic_fallback_result(evidence)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            finalizer_error_type = type(error).__name__
            if log_at_debug:
                LOGGER.debug(
                    "verification-gated finalizer failed; using deterministic fallback "
                    "error_type=%s",
                    finalizer_error_type,
                )
            else:
                LOGGER.warning(
                    "execution finalizer failed; using deterministic fallback error_type=%s",
                    finalizer_error_type,
                )
            finalization = deterministic_fallback_result(evidence)
        await self._recorder.emit_diagnostic(
            AgentEventKind.RUNTIME_TRACE_FINALIZER,
            {
                "status": finalization.status.value,
                "attempts": len(finalization.attempts),
                "input_tokens": finalization.total_input_tokens,
                "output_tokens": finalization.total_output_tokens,
                "duration_ms": max(0.0, (monotonic() - finalizer_started_at) * 1000),
                "source": source,
                "provider_request_count": finalizer_provider_request_count,
                "error_type": finalizer_error_type or "",
                "execution_phase": state.execution_efficiency.phase.value,
            },
        )
        return finalization

    async def complete_finalized_turn(
        self,
        decision: SupervisorDecision,
        *,
        step: int,
        deterministic_fallback_only: bool = False,
    ) -> AgentRunResult:
        state = self._state
        deterministic_fallback_only = deterministic_fallback_only or (
            decision.reason_code is SupervisorReasonCode.CONTEXT_WINDOW_BUDGET
        )
        should_acquire_verification = decision.kind not in {
            SupervisorDecisionKind.MARK_BUDGET_LIMITED,
            SupervisorDecisionKind.MARK_STUCK,
        }
        try:
            if should_acquire_verification:
                await self.maybe_acquire_explicit_verification(model_step=step)
        finally:
            (
                plan_complete,
                _,
                unresolved_work,
                _,
                verification_ready,
            ) = self.execution_efficiency_task_state()
            await self.emit_efficiency_update(
                state.execution_efficiency.finalize(
                    model_has_no_tool_calls=False,
                    plan_complete=plan_complete,
                    unresolved_work=unresolved_work,
                    verification_ready=verification_ready,
                ),
                model_step=step,
            )
        if (
            decision.reason_code is SupervisorReasonCode.MODEL_CALL_BUDGET
            and step >= state.effective_max_steps
        ):
            decision = SupervisorDecision(
                SupervisorDecisionKind.MARK_BUDGET_LIMITED,
                "agent reached its hard model-step limit",
                AgentExecutionStatus.BUDGET_LIMITED,
                False,
                SupervisorReasonCode.MODEL_STEP_LIMIT,
            )
        outcome = self.outcome_for_terminal_decision(decision)
        await self._emit(
            AgentEventKind.FINALIZING_STARTED,
            {
                "execution_status": outcome.status.value,
                "execution_reason": (
                    outcome.reason_code.value if outcome.reason_code is not None else None
                ),
                "recoverable": outcome.recoverable,
                "execution_detail": execution_detail_data(outcome.detail),
            },
        )
        evidence = self.finalization_evidence(decision)
        if deterministic_fallback_only:
            finalization = deterministic_fallback_result(evidence)
        else:
            finalization = await self._run_evidence_finalizer(
                evidence,
                source="execution_finalizer",
                require_completed_status=False,
                log_at_debug=False,
                catch_factory_errors=False,
            )
        return await self._complete_finalization_result(finalization, decision, step=step)

    async def complete_gated_terminal_turn(
        self,
        candidate: FinalResponseContract,
        *,
        step: int,
    ) -> AgentRunResult:
        """Replace a gated model candidate before any public/durable commit."""

        state = self._state
        if candidate.is_committed:
            raise ConfigurationError("gated terminal candidate must remain provisional")
        try:
            await self.maybe_acquire_explicit_verification(model_step=step)
        finally:
            (
                plan_complete,
                _,
                unresolved_work,
                _,
                verification_ready,
            ) = self.execution_efficiency_task_state()
            await self.emit_efficiency_update(
                state.execution_efficiency.finalize(
                    model_has_no_tool_calls=True,
                    plan_complete=plan_complete,
                    unresolved_work=unresolved_work,
                    verification_ready=verification_ready,
                ),
                model_step=step,
            )
        await self._emit(
            AgentEventKind.FINALIZING_STARTED,
            {
                "execution_status": AgentExecutionStatus.FINALIZING.value,
                "execution_reason": SupervisorReasonCode.NONE.value,
                "recoverable": False,
            },
        )
        evidence = self.finalization_evidence(None)
        finalization = await self._run_evidence_finalizer(
            evidence,
            source="gated_finalizer",
            require_completed_status=True,
            log_at_debug=True,
            catch_factory_errors=True,
        )
        return await self._complete_finalization_result(finalization, None, step=step)

    async def complete_normal_turn(
        self,
        *,
        step: int,
        completion: ModelCompleted,
    ) -> AgentRunResult:
        """Commit an ordinary model completion that produced no tool calls."""

        state = self._state
        (
            plan_complete,
            _,
            unresolved_work,
            _,
            verification_ready,
        ) = self.execution_efficiency_task_state()
        await self.emit_efficiency_update(
            state.execution_efficiency.finalize(
                model_has_no_tool_calls=True,
                plan_complete=plan_complete,
                unresolved_work=unresolved_work,
                verification_ready=verification_ready,
            ),
            model_step=step,
        )
        result_items = (
            state.persistent_context_items()
            if state.persist_turn_context
            else state.turn_context_prefix
        )
        response = "".join(state.response_parts)
        verification = state.verification_tracker.report()
        response_contract = FinalResponseContract.committed(
            response,
            source=ResponseSource.NORMAL_MODEL,
            verification=verification,
        )
        completion_data: dict[str, object] = {
            "step": step,
            "stop_reason": completion.stop_reason,
            "input_tokens": completion.input_tokens,
            "output_tokens": completion.output_tokens,
            "duration_seconds": monotonic() - state.turn_started_at,
        }
        completion_outcome = AgentExecutionOutcome(
            AgentExecutionStatus.COMPLETED,
            None,
            finalized=False,
            recoverable=False,
        )
        await self._recorder.finalize_turn_completion(
            completion_outcome,
            completion_data,
            result_items,
            response_contract=response_contract,
        )
        return AgentRunResult(
            state.session_id,
            response,
            tuple(state.messages),
            result_items,
            tuple(state.events),
            step,
            self._context_builder.plan,
            completion_outcome,
            turn_id=state.turn_id,
            verification=verification,
            response_contract=response_contract,
        )

    async def _complete_finalization_result(
        self,
        finalization: FinalizationResult,
        decision: SupervisorDecision | None,
        *,
        step: int,
    ) -> AgentRunResult:
        state = self._state
        result_outcome = (
            self.outcome_for_terminal_decision(decision) if decision is not None else None
        )
        completion_outcome = result_outcome or AgentExecutionOutcome(
            AgentExecutionStatus.COMPLETED,
            None,
            finalized=False,
            recoverable=False,
        )
        verification = state.verification_tracker.report()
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
        result_items = (
            (*state.persistent_context_items(), final_message)
            if state.persist_turn_context
            else state.turn_context_prefix
        )
        completion_data: dict[str, object] = {
            "step": step,
            "stop_reason": finalization.stop_reason,
            "input_tokens": finalization.total_input_tokens,
            "output_tokens": finalization.total_output_tokens,
            "duration_seconds": monotonic() - state.turn_started_at,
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
        await self._recorder.finalize_turn_completion(
            completion_outcome,
            completion_data,
            result_items,
            response_contract=response_contract,
            committed_response=finalization.response,
        )
        state.messages.append(final_message)
        if state.persist_turn_context:
            state.context_items.append(final_message)
        return AgentRunResult(
            state.session_id,
            finalization.response,
            tuple(state.messages),
            result_items,
            tuple(state.events),
            step,
            self._context_builder.plan,
            completion_outcome,
            turn_id=state.turn_id,
            verification=verification,
            response_contract=response_contract,
        )


__all__ = ["TurnFinalizer"]
