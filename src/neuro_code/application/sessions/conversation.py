"""Application-owned multi-turn session controller.

提供由应用层拥有的多回合会话控制器."""

from __future__ import annotations

import asyncio
import inspect
import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

from neuro_code.application.checkpoints.turn_undo import TurnWorkspaceCheckpointCoordinator
from neuro_code.application.execution_policy import ExecutionBudgetSource
from neuro_code.application.memory.compaction import ProviderContextWindow
from neuro_code.application.memory.compaction_runtime import (
    ContextCompactionCommandResult,
    ContextCompactionRuntimeBoundary,
    ContextCompactionRuntimeRequest,
    ContextCompactionRuntimeResult,
    ContextCompactionSafePoint,
    ContextCompactionTurnProjection,
    project_context_compaction_command_result,
    project_context_compaction_failure,
    project_context_compaction_result,
)
from neuro_code.application.memory.compaction_trigger import ContextCompactionTriggerMode
from neuro_code.application.ports.project_memory import ProjectMemoryExtractionScheduler
from neuro_code.application.ports.storage import SessionStore
from neuro_code.application.ports.tools import Tool
from neuro_code.application.ports.workspace import WorkspaceIdentity
from neuro_code.application.runtime.agent import AgentRunResult, AgentRuntime, EventSink
from neuro_code.application.sessions.execution_queries import (
    LoadExecutionRecordRequest,
    SessionExecutionQueryService,
)
from neuro_code.application.sessions.item_queries import (
    LoadSessionItemsRequest,
    SessionItemQueryService,
)
from neuro_code.application.sessions.lifecycle import SessionLifecycleService, StartSessionRequest
from neuro_code.application.sessions.recovery import (
    TurnRecoveryInspection,
    TurnRecoveryService,
)
from neuro_code.application.sessions.requirements import NormalTurnRequirementsPolicy
from neuro_code.application.sessions.service import (
    ListPlanCommentsRequest,
    LoadSessionPlanRequest,
    SessionApplicationService,
)
from neuro_code.application.sessions.summary import (
    GetSessionSummaryRequest,
    SessionSummaryQueryService,
)
from neuro_code.application.sessions.task_queries import (
    GetSessionTaskRequest,
    ListSessionTasksRequest,
    SessionTaskQueryService,
)
from neuro_code.domain.background_tasks.models import BackgroundWakeState
from neuro_code.domain.conversation.events import AgentEvent, AgentEventKind
from neuro_code.domain.conversation.interaction_mode import InteractionMode
from neuro_code.domain.conversation.messages import ContentPart, SessionItem
from neuro_code.domain.conversation.prompt_continuity import ModelRequestSource
from neuro_code.domain.conversation.reasoning import ReasoningEffort
from neuro_code.domain.execution import (
    AgentExecutionStatus,
    ExecutionBudget,
    SessionExecutionRecord,
    TurnCancellationPolicy,
    TurnSource,
    VerificationRequirementsSnapshot,
)
from neuro_code.domain.plans import PlanComment, SessionPlan
from neuro_code.domain.session_tasks import (
    MAX_QUEUED_SESSION_TASKS,
    SessionTask,
    SessionTaskKind,
    SessionTaskStatus,
)
from neuro_code.domain.workspace_undo import (
    WorkspaceUndoReason,
    WorkspaceUndoResult,
    WorkspaceUndoState,
)
from neuro_code.shared.errors import ConfigurationError

LOGGER = logging.getLogger(__name__)

_T = TypeVar("_T")

PLAN_EXECUTION_PROMPT = (
    "The user has approved the current structured plan for execution. "
    "Continue from the in-progress step, or the first pending step. "
    "Keep the plan current with update_plan as work changes. "
    "Use tools only as needed and obey all permission, workspace, and sandbox boundaries."
)


class AgentConversation:
    """Own the durable context needed to run multiple turns in one session.

    管理一个会话运行多个回合所需的持久化上下文."""

    def __init__(
        self,
        *,
        runtime: AgentRuntime,
        store: SessionStore,
        items: Sequence[SessionItem] = (),
        session_id: str | None = None,
        source_provider: str | None = None,
        source_model: str | None = None,
        source_context_affinity: str | None = None,
        execution_record: SessionExecutionRecord | None = None,
        workspace_undo: TurnWorkspaceCheckpointCoordinator | None = None,
        project_memory_extraction: ProjectMemoryExtractionScheduler | None = None,
    ) -> None:
        self._runtime = runtime
        self._store = store
        self._items = tuple(items)
        self._session_id = session_id
        self._source_provider = source_provider
        self._source_model = source_model
        self._source_context_affinity = source_context_affinity
        self._execution_record = execution_record
        self._project_memory_extraction = project_memory_extraction
        self._workspace_undo = (
            workspace_undo
            if workspace_undo is not None
            else getattr(runtime, "workspace_undo", None)
        )
        self._turn_lock = asyncio.Lock()

    @classmethod
    async def open(
        cls,
        *,
        runtime: AgentRuntime,
        store: SessionStore,
        cwd: Path,
        workspace_identity: WorkspaceIdentity,
        resume_id: str | None = None,
        project_memory_extraction: ProjectMemoryExtractionScheduler | None = None,
    ) -> AgentConversation:
        if resume_id is None:
            return cls(
                runtime=runtime,
                store=store,
                project_memory_extraction=project_memory_extraction,
            )

        session_service = SessionApplicationService(store)
        summary = await SessionSummaryQueryService(store).get_session_summary(
            GetSessionSummaryRequest(resume_id)
        )
        if not workspace_identity.matches(summary.cwd, cwd):
            raise ConfigurationError(
                f"session workspace is {summary.cwd}, not the requested cwd {cwd}"
            )
        if (
            summary.sandbox_profile is not None
            and summary.sandbox_profile is not runtime.sandbox_profile
        ):
            raise ConfigurationError(
                f"session sandbox profile is {summary.sandbox_profile.value!r}, "
                f"not the active profile {runtime.sandbox_profile.value!r}"
            )
        runtime.set_project_id(summary.project_id)
        plan = await session_service.load_session_plan(LoadSessionPlanRequest(resume_id))
        runtime.set_plan(plan)
        if plan is not None:
            runtime.set_plan_comments(
                await session_service.list_plan_comments(ListPlanCommentsRequest(resume_id, plan))
            )
        return cls(
            runtime=runtime,
            store=store,
            items=await SessionItemQueryService(store).load_session_items(
                LoadSessionItemsRequest(resume_id)
            ),
            session_id=resume_id,
            source_provider=summary.provider,
            source_model=summary.model,
            source_context_affinity=summary.context_affinity,
            execution_record=await SessionExecutionQueryService(store).load_execution_record(
                LoadExecutionRecordRequest(resume_id)
            ),
            project_memory_extraction=project_memory_extraction,
        )

    @property
    def session_id(self) -> str | None:
        return self._session_id

    @property
    def project_id(self) -> str | None:
        return getattr(self._runtime, "project_id", None)

    def set_project_id(self, project_id: str | None) -> None:
        """Change the active project's memory owner at a lifecycle boundary."""

        self._runtime.set_project_id(project_id)

    def _schedule_project_memory_extraction(
        self,
        result: AgentRunResult,
        *,
        turn_source: TurnSource,
    ) -> None:
        scheduler = self._project_memory_extraction
        project_id = self.project_id
        if (
            scheduler is None
            or project_id is None
            or result.session_id is None
            or turn_source is not TurnSource.USER
            or result.outcome is None
            or result.outcome.status is not AgentExecutionStatus.COMPLETED
        ):
            return
        try:
            scheduler.schedule(result.session_id, project_id)
        except Exception as error:
            # Extraction is best effort and must not change an already committed
            # user turn into a failed turn.
            LOGGER.info(
                "project_memory_extraction_schedule_failed error_type=%s", type(error).__name__
            )

    @property
    def items(self) -> tuple[SessionItem, ...]:
        return self._items

    @property
    def plan(self) -> SessionPlan | None:
        return self._runtime.plan

    @property
    def plan_comments(self) -> tuple[PlanComment, ...]:
        return self._runtime.plan_comments

    @property
    def execution_record(self) -> SessionExecutionRecord | None:
        """Return the latest safe terminal execution state restored for this session.

        返回当前会话恢复的最新安全终端执行状态."""

        return self._execution_record

    async def add_plan_comment(self, step_index: int, content: str) -> PlanComment:
        """Persist user feedback for one current-plan step without starting a turn.

        持久化当前计划步骤的一条用户反馈,但不启动模型回合."""

        if self.plan is None or self._session_id is None:
            raise ConfigurationError("cannot comment on a plan that has not been saved")
        async with self._turn_lock:
            plan = self.plan
            if plan is None or self._session_id is None:
                raise ConfigurationError("cannot comment on a plan that has not been saved")
            comment = PlanComment(
                f"plan-comment-{uuid.uuid4().hex}",
                step_index,
                content,
                datetime.now(UTC),
            )
            if comment.step_index > len(plan.steps):
                raise ConfigurationError("plan comment refers to an unknown step")
            await self._store.add_plan_comment(self._session_id, plan, comment)
            self._runtime.set_plan_comments((*self.plan_comments, comment))
            return comment

    async def list_plan_comments(self) -> tuple[PlanComment, ...]:
        if self.plan is None or self._session_id is None:
            return ()
        return await SessionApplicationService(self._store).list_plan_comments(
            ListPlanCommentsRequest(self._session_id, self.plan)
        )

    async def list_session_tasks(self) -> tuple[SessionTask, ...]:
        if self._session_id is None:
            return ()
        return await SessionTaskQueryService(self._store).list_session_tasks(
            ListSessionTasksRequest(self._session_id)
        )

    async def get_session_task(self, task_id: str) -> SessionTask | None:
        """Read one durable task from this conversation without starting a turn.

        从当前会话读取一个持久化任务,但不启动模型回合."""

        if self._session_id is None:
            return None
        return await SessionTaskQueryService(self._store).get_session_task(
            GetSessionTaskRequest(self._session_id, task_id)
        )

    async def schedule_plan(self) -> SessionTask:
        """Persist a bounded plan task without starting a model turn.

        持久化一个有界计划任务,但不启动模型回合."""

        if self.plan is None:
            raise ConfigurationError("cannot schedule a plan that has not been saved")
        if self._session_id is None:
            raise ConfigurationError("a session is required before scheduling a plan")
        async with self._turn_lock:
            plan = self.plan
            if plan is None or self._session_id is None:
                raise ConfigurationError("cannot schedule a plan that has not been saved")
            tasks = await SessionTaskQueryService(self._store).list_session_tasks(
                ListSessionTasksRequest(self._session_id)
            )
            queued_count = sum(
                task.status is SessionTaskStatus.QUEUED
                for task in tasks
                if task.kind is SessionTaskKind.PLAN_EXECUTION
            )
            if queued_count >= MAX_QUEUED_SESSION_TASKS:
                raise ConfigurationError(
                    f"at most {MAX_QUEUED_SESSION_TASKS} plan tasks may be queued"
                )
            task = SessionTask(
                f"task-{uuid.uuid4().hex}",
                SessionTaskKind.PLAN_EXECUTION,
                SessionTaskStatus.QUEUED,
                datetime.now(UTC),
                plan_snapshot=plan,
            )
            await self._store.create_session_task(self._session_id, task)
            return task

    @property
    def reasoning_effort(self) -> ReasoningEffort:
        return self._runtime.reasoning_effort

    @property
    def execution_budget(self) -> ExecutionBudget:
        return self._runtime.execution_budget

    @property
    def execution_budget_source(self) -> ExecutionBudgetSource:
        return self._runtime.execution_budget_source

    def set_reasoning_effort(self, effort: ReasoningEffort) -> None:
        self._runtime.set_reasoning_effort(effort)

    @property
    def interaction_mode(self) -> InteractionMode:
        return self._runtime.interaction_mode

    @property
    def auto_mode_unrestricted(self) -> bool:
        return self._runtime.auto_mode_unrestricted

    def set_interaction_mode(
        self,
        mode: InteractionMode,
        *,
        unrestricted_auto: bool = False,
    ) -> None:
        self._runtime.set_interaction_mode(mode, unrestricted_auto=unrestricted_auto)

    @property
    def normal_requirements_enabled(self) -> bool:
        return self._runtime.normal_requirements_enabled

    def _resolve_new_normal_turn_requirements(
        self,
        requirements: VerificationRequirementsSnapshot | None,
        *,
        turn_source: TurnSource,
    ) -> VerificationRequirementsSnapshot | None:
        """Produce requirements only for fresh, user-facing normal turns.

        SessionTurnService normally resolves this before reaching the
        conversation.  The conversation keeps the same policy at the lower
        application seam for direct plan/session callers, while recovery
        paths remain explicit pass-throughs.
        """

        if (
            requirements is None
            and self._runtime.normal_requirements_enabled
            and turn_source is TurnSource.USER
        ):
            return NormalTurnRequirementsPolicy.resolve(None)
        return requirements

    async def run(
        self,
        prompt: str,
        *,
        sink: EventSink | None = None,
        content_parts: Sequence[ContentPart] = (),
        cancellation_policy: TurnCancellationPolicy = TurnCancellationPolicy.RETAIN,
        turn_source: TurnSource = TurnSource.USER,
        model_request_source: ModelRequestSource | None = None,
        turn_id: str | None = None,
        verification_requirements: VerificationRequirementsSnapshot | None = None,
        verification_workspace_mutation_id: str | None = None,
        resume_existing_attempt: bool = False,
        execution_budget_override: ExecutionBudget | None = None,
    ) -> AgentRunResult:
        verification_requirements = self._resolve_new_normal_turn_requirements(
            verification_requirements,
            turn_source=turn_source,
        )
        async with self._turn_lock:
            verification_handoff = None
            if (
                verification_workspace_mutation_id is None
                and turn_source is TurnSource.USER
                and self._workspace_undo is not None
            ):
                verification_handoff = await self._workspace_undo.prepare_verification_handoff(
                    self._session_id
                )
                if verification_handoff is not None:
                    verification_workspace_mutation_id = verification_handoff.mutation_id

            async def capture_session(event: AgentEvent) -> None:
                if event.kind is AgentEventKind.SESSION_STARTED:
                    session_id = event.data.get("session_id")
                    if isinstance(session_id, str) and session_id:
                        self._session_id = session_id
                if sink is not None:
                    outcome = sink(event)
                    if inspect.isawaitable(outcome):
                        await outcome

            try:
                runtime_kwargs: dict[str, Any] = {
                    "sink": capture_session,
                    "content_parts": content_parts,
                    "initial_items": self._items,
                    "source_provider": self._source_provider,
                    "source_model": self._source_model,
                    "source_context_affinity": self._source_context_affinity,
                    "session_id": self._session_id,
                    "turn_id": turn_id,
                    "cancellation_policy": cancellation_policy,
                    "turn_source": turn_source,
                    "model_request_source": model_request_source,
                }
                if verification_requirements is not None:
                    runtime_kwargs["verification_requirements"] = verification_requirements
                if verification_workspace_mutation_id is not None:
                    runtime_kwargs["verification_workspace_mutation_id"] = (
                        verification_workspace_mutation_id
                    )
                if resume_existing_attempt:
                    runtime_kwargs["resume_existing_attempt"] = True
                if execution_budget_override is not None:
                    runtime_kwargs["execution_budget_override"] = execution_budget_override
                result = await self._runtime.run(prompt, **runtime_kwargs)
            except asyncio.CancelledError:
                await self._reload_persisted_state()
                raise
            except Exception:
                await self._reload_persisted_state()
                raise
            self._items = result.items
            self._session_id = result.session_id
            if verification_handoff is not None:
                await verification_handoff.commit()
            await self._reload_plan_state()
            await self._reload_provider_origin()
            await self._reload_execution_record()
            self._schedule_project_memory_extraction(result, turn_source=turn_source)
            return result

    async def undo_workspace(
        self,
        *,
        live_terminal: bool = False,
        live_background: bool = False,
    ) -> WorkspaceUndoResult:
        """Restore the latest safe source-checkout checkpoint without an LLM turn."""

        if self._workspace_undo is None:
            return WorkspaceUndoResult(
                WorkspaceUndoState.UNAVAILABLE,
                WorkspaceUndoReason.CAPABILITY_UNAVAILABLE,
            )
        async with self._turn_lock:
            return await self._workspace_undo.undo(
                self._session_id,
                live_terminal=live_terminal,
                live_background=live_background,
            )

    async def ensure_persisted_session(self) -> str:
        """Create the parent session before an application-owned delegation."""

        async with self._turn_lock:
            if self._session_id is not None:
                return self._session_id
            summary = await SessionLifecycleService(self._store).start_session(
                StartSessionRequest(
                    str(self._runtime.cwd),
                    self._runtime.provider_name,
                    self._runtime.model_name,
                    self._runtime.context_affinity,
                    self._runtime.sandbox_profile,
                    self.project_id,
                )
            )
            self._session_id = summary.id
            self._source_provider = summary.provider
            self._source_model = summary.model
            self._source_context_affinity = summary.context_affinity
            return summary.id

    async def inspect_recovery(self) -> tuple[TurnRecoveryInspection, ...]:
        """Return bounded durable recovery state without taking action."""

        if self._session_id is None:
            return ()
        async with self._turn_lock:
            return await TurnRecoveryService(self._store).inspect(self._session_id)

    async def abandon_recovery(
        self,
        turn_id: str,
        *,
        reason: str = "explicit_user_resolution",
    ) -> TurnRecoveryInspection:
        """Explicitly resolve one interrupted attempt as abandoned."""

        if self._session_id is None:
            raise ConfigurationError(
                "recovery requires a persisted session",
                code="recovery_retry_unavailable",
            )
        async with self._turn_lock:
            return await TurnRecoveryService(self._store).abandon(
                self._session_id,
                turn_id,
                reason=reason,
            )

    async def retry_recovery(
        self,
        turn_id: str,
        *,
        sink: EventSink | None = None,
    ) -> AgentRunResult:
        """Explicitly retry an exact, pre-output user turn with a new identity."""

        if self._session_id is None:
            raise ConfigurationError(
                "recovery requires a persisted session",
                code="recovery_retry_unavailable",
            )
        async with self._turn_lock:
            service = TurnRecoveryService(self._store)
            handoff = await service.require_safe_retry(self._session_id, turn_id)
            if handoff.input.plan_execution_requested:
                raise ConfigurationError(
                    "explicit retry is unavailable for plan execution",
                    code="recovery_retry_unavailable",
                )
            await service.abandon(
                self._session_id,
                turn_id,
                reason="retry_requested",
            )

            async def capture_session(event: AgentEvent) -> None:
                if event.kind is AgentEventKind.SESSION_STARTED:
                    session_id = event.data.get("session_id")
                    if isinstance(session_id, str) and session_id:
                        self._session_id = session_id
                if sink is not None:
                    outcome = sink(event)
                    if inspect.isawaitable(outcome):
                        await outcome

            try:
                runtime_kwargs: dict[str, Any] = {
                    "sink": capture_session,
                    "content_parts": handoff.input.content_parts,
                    "initial_items": self._items,
                    "source_provider": self._source_provider,
                    "source_model": self._source_model,
                    "source_context_affinity": self._source_context_affinity,
                    "session_id": self._session_id,
                    # Pass the persisted value even when it is None so a
                    # current launch setting cannot alter an exact retry.
                    "verification_command": handoff.input.verification_command,
                }
                if handoff.input.verification_requirements is not None:
                    runtime_kwargs["verification_requirements"] = (
                        handoff.input.verification_requirements
                    )
                if handoff.input.verification_workspace_mutation_id is not None:
                    runtime_kwargs["verification_workspace_mutation_id"] = (
                        handoff.input.verification_workspace_mutation_id
                    )
                result = await self._runtime.run(handoff.input.prompt, **runtime_kwargs)
            except asyncio.CancelledError:
                await self._reload_persisted_state()
                raise
            except Exception:
                await self._reload_persisted_state()
                raise
            self._items = result.items
            self._session_id = result.session_id
            await self._reload_plan_state()
            await self._reload_provider_origin()
            await self._reload_execution_record()
            self._schedule_project_memory_extraction(result, turn_source=handoff.input.source)
            return result

    async def trigger_context_compaction(
        self,
        request: ContextCompactionRuntimeRequest,
    ) -> ContextCompactionRuntimeResult:
        """Run one explicit compaction request under the session turn lock.

        The immutable request is the caller-owned context snapshot.  A normal
        turn and an explicit compaction cannot overlap on this conversation;
        the trigger's source fingerprint remains the stale-snapshot guard.
        Compaction rows are separate from canonical session items, so a
        successful call does not mutate this conversation's transcript.

        在会话回合锁下运行一次显式压缩请求。

        不可变请求是调用方拥有的上下文快照。普通回合与显式压缩不能在当前会话上重叠;
        触发请求的源指纹继续负责过期快照防护。压缩记录独立于规范会话条目,因此成功调用不会修改当前会话 transcript。
        """

        async with self._turn_lock:
            self._validate_context_compaction_request(request)
            return await self._runtime.trigger_context_compaction(request)

    async def compact_now(
        self,
        *,
        boundary: ContextCompactionRuntimeBoundary | None = None,
        provider_window: ProviderContextWindow | None = None,
        protected_item_count: int = 0,
    ) -> ContextCompactionCommandResult:
        """Expose one safe, user-invoked compaction command.

        The command owns the live-context snapshot and returns only the bounded
        public projection. It never starts an ordinary model turn.
        """

        effective_boundary = boundary or ContextCompactionRuntimeBoundary(
            ContextCompactionSafePoint.BEFORE_MODEL_REQUEST,
            0,
        )
        effective_window = (
            provider_window
            if provider_window is not None
            else self._runtime.provider_context_window
        )

        async def owner(
            projection: ContextCompactionTurnProjection,
        ) -> ContextCompactionCommandResult:
            return project_context_compaction_command_result(projection)

        return await self.run_explicit_context_compaction_with_owner(
            boundary=effective_boundary,
            provider_window=effective_window,
            owner=owner,
            protected_item_count=protected_item_count,
        )

    def replace_external_tools(
        self,
        tools: Sequence[Tool],
        previous_names: Sequence[str],
    ) -> None:
        """Refresh session-owned extension tools without changing the transcript."""

        self._runtime.replace_external_tools(tools, previous_names)

    async def run_context_compaction_with_owner(
        self,
        request: ContextCompactionRuntimeRequest,
        owner: Callable[[ContextCompactionTurnProjection], Awaitable[_T]],
    ) -> _T:
        """Run compaction and its explicit owner under one session lock.

        Successful gate results are projected before the owner is called. A
        timeout is offered to the owner as its bounded terminal projection;
        cancellation, Provider, storage, and unknown failures are re-raised.
        The owner callback must perform any turn finalization itself, and this
        method never enters the normal Agent loop.

        在同一个会话锁下运行压缩及其显式所有者。

        门控成功结果会在调用所有者前先完成投影。超时会以自身的有界终态投影交给所有者;取消、Provider、存储和未知失败会重新抛出。
        所有者回调必须自行完成回合最终化,本方法不会进入普通 Agent loop。
        """

        if not callable(owner):
            raise TypeError("owner must be callable")
        async with self._turn_lock:
            return await self._run_context_compaction_with_owner_locked(request, owner)

    async def run_explicit_context_compaction_with_owner(
        self,
        *,
        boundary: ContextCompactionRuntimeBoundary,
        provider_window: ProviderContextWindow | None,
        owner: Callable[[ContextCompactionTurnProjection], Awaitable[_T]],
        protected_item_count: int = 0,
        reported_input_tokens: int | None = None,
        reported_output_tokens: int | None = None,
        compaction_id: str | None = None,
        created_at: datetime | None = None,
    ) -> _T:
        """Build and run one explicit compaction command under the turn lock.

        The live context is built inside the existing lock, then the current
        trigger service computes the plan and stale-source guard from that
        exact snapshot.  The owner receives only the same bounded projection
        used by the lower-level request API; no normal Agent turn is started.

        在现有回合锁下构建并运行一次显式压缩命令。

        实时上下文会在现有锁内构建,随后由当前触发服务根据这份精确快照计算计划和过期源保护值。
        所有者只会收到与底层请求 API 相同的有界投影;不会启动普通 Agent 回合。
        """

        if not callable(owner):
            raise TypeError("owner must be callable")
        if self._session_id is None:
            raise ConfigurationError("explicit compaction requires a persisted session")
        async with self._turn_lock:
            context = self._runtime.build_context_snapshot(
                self._items,
                source_provider=self._source_provider,
                source_model=self._source_model,
                source_context_affinity=self._source_context_affinity,
            )
            request = self._runtime.build_explicit_context_compaction_request(
                context=context,
                boundary=boundary,
                provider_window=provider_window,
                protected_item_count=protected_item_count,
                reported_input_tokens=reported_input_tokens,
                reported_output_tokens=reported_output_tokens,
                session_id=self._session_id,
                compaction_id=compaction_id or f"compaction-{uuid.uuid4().hex}",
                created_at=created_at or datetime.now(UTC),
            )
            return await self._run_context_compaction_with_owner_locked(request, owner)

    async def _run_context_compaction_with_owner_locked(
        self,
        request: ContextCompactionRuntimeRequest,
        owner: Callable[[ContextCompactionTurnProjection], Awaitable[_T]],
    ) -> _T:
        self._validate_context_compaction_request(request)
        try:
            result = await self._runtime.trigger_context_compaction(request)
        except BaseException as error:
            projection = project_context_compaction_failure(error)
            if projection is None or projection.must_propagate:
                raise
        else:
            projection = project_context_compaction_result(result)
        if not projection.ready_for_turn_finalization:
            raise ConfigurationError(
                "compaction owner requires a triggered or controlled terminal projection"
            )
        return await owner(projection)

    async def run_background_wake(self, *, sink: EventSink | None = None) -> AgentRunResult:
        """Run one model turn for pending background completions without a user prompt.

        针对待处理的后台完成事件运行一个没有用户提示的模型回合."""

        return await self.run(
            "",
            sink=sink,
            turn_source=TurnSource.BACKGROUND_TASK_AUTO_WAKE,
        )

    async def load_background_wake_state(self) -> BackgroundWakeState:
        """Load the bounded wake ledger for the current durable session.

        加载当前持久化会话的有界唤醒账本."""

        if self._session_id is None:
            return BackgroundWakeState()
        return await self._store.load_background_wake_state(self._session_id)

    async def save_background_wake_state(self, state: BackgroundWakeState) -> None:
        """Persist the bounded wake ledger without retaining task output.

        持久化有界唤醒账本,不保留任务输出."""

        if self._session_id is None:
            return
        await self._store.save_background_wake_state(self._session_id, state)

    async def execute_plan(
        self,
        *,
        sink: EventSink | None = None,
        task_id: str | None = None,
    ) -> AgentRunResult:
        """Record an explicit user handoff from a saved plan to one agent turn.

        记录用户将已保存计划明确交给一个 Agent 回合执行."""

        if self.plan is None:
            raise ConfigurationError("cannot execute a plan that has not been saved")
        async with self._turn_lock:
            if task_id is not None:
                if self._session_id is None:
                    raise ConfigurationError("a session is required before running a plan task")
                task = await SessionTaskQueryService(self._store).get_session_task(
                    GetSessionTaskRequest(self._session_id, task_id)
                )
                if task is None:
                    raise ConfigurationError(f"unknown queued plan task: {task_id}")
                if task.kind is not SessionTaskKind.PLAN_EXECUTION:
                    raise ConfigurationError("only plan execution tasks can be started")
                if task.status is not SessionTaskStatus.QUEUED:
                    raise ConfigurationError(f"plan task {task_id} is not queued")
                if task.plan_snapshot is None:
                    raise ConfigurationError(f"plan task {task_id} has no saved plan snapshot")
                self._runtime.set_plan(task.plan_snapshot)

            async def capture_session(event: AgentEvent) -> None:
                if event.kind is AgentEventKind.SESSION_STARTED:
                    session_id = event.data.get("session_id")
                    if isinstance(session_id, str) and session_id:
                        self._session_id = session_id
                if sink is not None:
                    outcome = sink(event)
                    if inspect.isawaitable(outcome):
                        await outcome

            try:
                verification_requirements = self._resolve_new_normal_turn_requirements(
                    None,
                    turn_source=TurnSource.USER,
                )
                result = await self._runtime.run(
                    PLAN_EXECUTION_PROMPT,
                    sink=capture_session,
                    plan_execution_requested=True,
                    plan_execution_task_id=task_id,
                    initial_items=self._items,
                    source_provider=self._source_provider,
                    source_model=self._source_model,
                    source_context_affinity=self._source_context_affinity,
                    session_id=self._session_id,
                    verification_requirements=verification_requirements,
                )
            except asyncio.CancelledError:
                await self._reload_persisted_state()
                raise
            except Exception:
                await self._reload_persisted_state()
                raise
            self._items = result.items
            self._session_id = result.session_id
            await self._reload_plan_state()
            await self._reload_provider_origin()
            await self._reload_execution_record()
            self._schedule_project_memory_extraction(result, turn_source=TurnSource.USER)
            return result

    async def run_session_task(
        self,
        task_id: str,
        *,
        sink: EventSink | None = None,
    ) -> AgentRunResult:
        """Start one queued plan task after explicit user selection.

        在用户明确选择后启动一个排队中的计划任务."""

        return await self.execute_plan(sink=sink, task_id=task_id)

    async def _reload_persisted_state(self) -> None:
        if self._session_id is None:
            return
        self._items = await SessionItemQueryService(self._store).load_session_items(
            LoadSessionItemsRequest(self._session_id)
        )
        await self._reload_plan_state()
        await self._reload_provider_origin()
        await self._reload_execution_record()

    def _validate_context_compaction_request(
        self,
        request: ContextCompactionRuntimeRequest,
    ) -> None:
        if not isinstance(request, ContextCompactionRuntimeRequest):
            raise TypeError("request must be a ContextCompactionRuntimeRequest")
        if request.trigger.mode is ContextCompactionTriggerMode.EXPLICIT:
            if self._session_id is None:
                raise ConfigurationError("explicit compaction requires a persisted session")
            if request.trigger.session_id != self._session_id:
                raise ConfigurationError("compaction request is bound to a different session")

    async def _reload_plan_state(self) -> None:
        if self._session_id is None:
            self._runtime.set_plan(None)
            return
        plan = await SessionApplicationService(self._store).load_session_plan(
            LoadSessionPlanRequest(self._session_id)
        )
        self._runtime.set_plan(plan)
        if plan is not None:
            self._runtime.set_plan_comments(
                await SessionApplicationService(self._store).list_plan_comments(
                    ListPlanCommentsRequest(self._session_id, plan)
                )
            )

    async def _reload_provider_origin(self) -> None:
        if self._session_id is None:
            return
        summary = await SessionSummaryQueryService(self._store).get_session_summary(
            GetSessionSummaryRequest(self._session_id)
        )
        self._source_provider = summary.provider
        self._source_model = summary.model
        self._source_context_affinity = summary.context_affinity

    async def _reload_execution_record(self) -> None:
        if self._session_id is None:
            self._execution_record = None
            return
        self._execution_record = await SessionExecutionQueryService(
            self._store
        ).load_execution_record(LoadExecutionRecordRequest(self._session_id))


__all__ = ["PLAN_EXECUTION_PROMPT", "AgentConversation"]
