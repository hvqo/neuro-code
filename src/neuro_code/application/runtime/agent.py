from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Sequence
from datetime import datetime
from pathlib import Path

from neuro_code.application.agents.binding import (
    apply_reasoning_policy,
    intersect_execution_budgets,
)
from neuro_code.application.checkpoints.turn_undo import TurnWorkspaceCheckpointCoordinator
from neuro_code.application.execution_policy import ExecutionBudgetPolicy, ExecutionBudgetSource
from neuro_code.application.memory.compaction import ProviderContextWindow
from neuro_code.application.memory.compaction_runtime import (
    ContextCompactionRuntimeBoundary,
    ContextCompactionRuntimeGate,
    ContextCompactionRuntimeRequest,
    ContextCompactionRuntimeResult,
)
from neuro_code.application.memory.project_scope import ProjectMemoryScope
from neuro_code.application.permissions.policy import PermissionManager, PermissionMode
from neuro_code.application.ports.agent_profiles import EffectiveAgentBinding
from neuro_code.application.ports.approval import PermissionApprover
from neuro_code.application.ports.context_rollover import ContextRolloverController
from neuro_code.application.ports.model import ModelProvider
from neuro_code.application.ports.storage import SessionStore
from neuro_code.application.ports.tool_pipeline import ToolPipelineHook
from neuro_code.application.ports.tools import Tool, ToolCollection, ToolContext
from neuro_code.application.ports.working_set import WorkingSetController
from neuro_code.application.ports.workspace_changes import WorkspaceChangeObserver
from neuro_code.application.runtime.agent_loop import (
    AgentLoopRunner,
    AgentRunResult,
    EventSink,
)
from neuro_code.application.runtime.context_builder import ContextBuilder
from neuro_code.application.runtime.finalization import (
    AgentFinalizer,
    Finalizer,
)
from neuro_code.application.runtime.profile_tools import ProfileBoundToolCollection
from neuro_code.application.runtime.supervision import (
    AgentExecutionSupervisor,
    ExecutionControlMode,
    SupervisionMode,
    SupervisionObserver,
    create_observing_supervisor,
)
from neuro_code.application.runtime.tool_pipeline import ToolExecutor
from neuro_code.application.runtime.verification import validate_explicit_verification_command
from neuro_code.application.sessions.requirements import NormalTurnRequirementsPolicy
from neuro_code.domain.agents.profile import AgentCapability
from neuro_code.domain.conversation.context import ModelContext, estimate_context_tokens
from neuro_code.domain.conversation.interaction_mode import InteractionMode
from neuro_code.domain.conversation.messages import (
    ContentPart,
    SessionItem,
)
from neuro_code.domain.conversation.prompt_continuity import ModelRequestSource
from neuro_code.domain.conversation.reasoning import ReasoningEffort
from neuro_code.domain.execution import (
    ExecutionBudget,
    TurnCancellationPolicy,
    TurnSource,
    VerificationRequirementsSnapshot,
)
from neuro_code.domain.plans import PlanComment, SessionPlan
from neuro_code.domain.sandbox.models import SandboxProfile
from neuro_code.domain.workspace.instructions import InstructionDiscoveryResult
from neuro_code.domain.workspace.skills import SkillDiscoveryResult
from neuro_code.shared.errors import ConfigurationError

__all__ = ["AgentRunResult", "AgentRuntime", "EventSink"]

LOGGER = logging.getLogger(__name__)
FinalizerFactory = Callable[[ModelProvider, int, tuple[str, ...]], Finalizer]
_USE_CONFIGURED_VERIFICATION_COMMAND = object()


def _create_finalizer(
    provider: ModelProvider,
    max_attempts: int,
    redaction_values: tuple[str, ...],
) -> AgentFinalizer:
    return AgentFinalizer(
        provider,
        max_attempts=max_attempts,
        redaction_values=redaction_values,
    )


DEFAULT_SYSTEM_PROMPT = """You are Neuro Code, an autonomous coding agent operating in a local workspace.

Core operating principles:
- Evidence first: read relevant files and inspect the codebase before proposing or making edits.
- Parallel exploration: batch independent read-only calls (`read_file`, `grep`, `glob`, `list_dir`, `lsp`) in the same turn instead of fetching one item per round.
- Semantic navigation: when `lsp` is available, prefer it over text search for symbol definitions, references, hover types, and diagnostics.
- Scoped research: for broad multi-module read-only investigation, delegate bounded tasks to `subagent` (in parallel when independent) to keep the main context focused.

Editing discipline:
- Choose the right edit tool for the scope:
  - `search_replace` for small, targeted edits in a single existing file;
  - `apply_patch` for multi-hunk, multi-file, or add/delete/move edits;
  - `write_file` for creating new files or replacing an entire file.
- Never use `bash` shell redirection or ad-hoc shell scripts (`>`, `>>`, `tee`, `sed -i`, heredocs) to modify workspace files; always use the workspace edit tools so changes remain permission-checked, auditable, and reversible.
- Keep edits minimal, idiomatic, and aligned with existing project conventions and boundaries.

Verification and honesty:
- After modifying code, review changes with `workspace_diff` and proactively run the relevant tests, linters, or type checks to verify behavior.
- Never claim a tool action, edit, or check succeeded unless its returned output confirms success; do not fabricate test results or file contents.
- If blocked by permissions, sandbox limits, failing tools, or unavailable external information, report the exact blocker factually rather than guessing or working around boundaries.
- Keep final responses concise, stating what changed, which files were touched, and which checks were run with their actual outcomes."""


class AgentRuntime:
    def __init__(
        self,
        *,
        provider: ModelProvider,
        tools: ToolCollection,
        workspace_change_observer: WorkspaceChangeObserver,
        permissions: PermissionManager,
        tool_context: ToolContext,
        approver: PermissionApprover | None = None,
        session_store: SessionStore | None = None,
        working_set: WorkingSetController | None = None,
        context_rollover: ContextRolloverController | None = None,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        max_steps: int | None = None,
        execution_budget: ExecutionBudget | None = None,
        execution_budget_source: ExecutionBudgetSource = ExecutionBudgetSource.EXPLICIT_PROFILE,
        reasoning_effort: ReasoningEffort = ReasoningEffort.HIGH,
        interaction_mode: InteractionMode | None = None,
        instruction_provider: Callable[[], InstructionDiscoveryResult | None] | None = None,
        skill_provider: Callable[[], SkillDiscoveryResult | None] | None = None,
        project_memory_scope: ProjectMemoryScope | None = None,
        project_memory_index_provider: Callable[[str], str | None] | None = None,
        plan: SessionPlan | None = None,
        plan_comments: Sequence[PlanComment] = (),
        supervisor_factory: Callable[[], AgentExecutionSupervisor] | None = None,
        supervision_observer: SupervisionObserver | None = None,
        execution_control_mode: ExecutionControlMode = ExecutionControlMode.OBSERVE_ONLY,
        finalizer_factory: FinalizerFactory | None = None,
        finalizer_max_attempts: int = 2,
        # Internal orchestration bindings may explicitly defer this gate until
        # their verification integration is implemented.
        final_output_gate_enabled: bool = True,
        # Only the user-facing normal binding produces the default structured
        # requirement.  Internal orchestration bindings opt out explicitly.
        normal_requirements_enabled: bool = True,
        verification_command: str | None = None,
        compaction_runtime_gate: ContextCompactionRuntimeGate | None = None,
        provider_context_window: ProviderContextWindow | None = None,
        provider_max_output_tokens: int | None = None,
        tool_hooks: Sequence[ToolPipelineHook] = (),
        workspace_undo: TurnWorkspaceCheckpointCoordinator | None = None,
        effective_agent_binding: EffectiveAgentBinding | None = None,
    ) -> None:
        if effective_agent_binding is not None and not isinstance(
            effective_agent_binding,
            EffectiveAgentBinding,
        ):
            raise TypeError("effective_agent_binding must be canonical or None")
        if effective_agent_binding is not None:
            actual_tool_names = {definition.name for definition in tools.definitions()}
            if (
                effective_agent_binding.provider_name != provider.provider_name
                or effective_agent_binding.model_name != provider.model_name
                or not set(effective_agent_binding.bound_tool_names).issubset(actual_tool_names)
            ):
                raise ConfigurationError("effective Agent binding does not match runtime inputs")
        if execution_budget is not None and not isinstance(execution_budget, ExecutionBudget):
            raise TypeError("execution_budget must be an ExecutionBudget or None")
        if execution_budget is None:
            execution_budget = ExecutionBudgetPolicy.from_max_steps(
                24 if max_steps is None else max_steps
            )
        elif (
            max_steps is not None
            and max_steps != execution_budget.max_model_calls
            and effective_agent_binding is None
        ):
            raise ValueError("max_steps must match execution_budget.max_model_calls")
        if effective_agent_binding is not None:
            if (
                execution_budget.max_model_calls
                < effective_agent_binding.execution_budget.max_model_calls
            ):
                raise ConfigurationError("effective Agent binding widened the execution budget")
            execution_budget = effective_agent_binding.execution_budget
            reasoning_effort = effective_agent_binding.reasoning_effort
            if max_steps is not None and max_steps < execution_budget.max_model_calls:
                raise ConfigurationError("effective Agent binding exceeds the requested max_steps")
            if effective_agent_binding.profile.system_guidance:
                system_prompt = (
                    f"{system_prompt.rstrip()}\n\n"
                    f"Agent profile guidance:\n{effective_agent_binding.profile.system_guidance}"
                )
        if not isinstance(execution_budget_source, ExecutionBudgetSource):
            raise TypeError("execution_budget_source must be an ExecutionBudgetSource")
        if not isinstance(execution_control_mode, ExecutionControlMode):
            raise TypeError("execution_control_mode must be an ExecutionControlMode")
        if (
            not isinstance(finalizer_max_attempts, int)
            or isinstance(finalizer_max_attempts, bool)
            or finalizer_max_attempts < 1
        ):
            raise ValueError("finalizer_max_attempts must be a positive integer")
        if not isinstance(final_output_gate_enabled, bool):
            raise TypeError("final_output_gate_enabled must be a bool")
        if not isinstance(normal_requirements_enabled, bool):
            raise TypeError("normal_requirements_enabled must be a bool")
        try:
            verification_command = validate_explicit_verification_command(verification_command)
        except (TypeError, ValueError) as error:
            raise ConfigurationError(f"invalid verification command: {error}") from error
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
        self._provider = provider
        self._base_tools = tools
        self._effective_agent_binding = effective_agent_binding
        self._tools = (
            ProfileBoundToolCollection(
                tools,
                effective_agent_binding.bound_tool_names,
                effective_capabilities=effective_agent_binding.effective_capabilities,
            )
            if effective_agent_binding is not None
            else tools
        )
        self._workspace_change_observer = workspace_change_observer
        self._permissions = permissions
        self._tool_context = tool_context
        self._workspace_undo = workspace_undo
        self._approver = approver
        self._session_store = session_store
        self._system_prompt = system_prompt
        self._execution_budget = execution_budget
        self._execution_budget_source = execution_budget_source
        self._max_steps = execution_budget.max_model_calls
        self._budgeted_supervisor_factory: (
            Callable[[ExecutionBudget], AgentExecutionSupervisor] | None
        )
        if supervisor_factory is None:
            if execution_control_mode is ExecutionControlMode.FINALIZE_TERMINAL:
                self._supervisor_factory = lambda: AgentExecutionSupervisor(
                    self._execution_budget,
                    mode=SupervisionMode.ENFORCE,
                )
                self._budgeted_supervisor_factory = lambda budget: AgentExecutionSupervisor(
                    budget,
                    mode=SupervisionMode.ENFORCE,
                )
            else:
                self._supervisor_factory = lambda: create_observing_supervisor(
                    budget=self._execution_budget
                )
                self._budgeted_supervisor_factory = lambda budget: create_observing_supervisor(
                    budget=budget
                )
        else:
            self._supervisor_factory = supervisor_factory
            self._budgeted_supervisor_factory = None
        self._supervision_observer = supervision_observer
        self._execution_control_mode = execution_control_mode
        self._finalizer_factory = finalizer_factory or _create_finalizer
        self._finalizer_max_attempts = finalizer_max_attempts
        self._normal_requirements_enabled = normal_requirements_enabled
        self._verification_command = verification_command if normal_requirements_enabled else None
        self._compaction_runtime_gate = compaction_runtime_gate
        self._project_memory_scope = project_memory_scope
        self._auto_permission_mode = (
            PermissionMode.BYPASS
            if permissions.mode is PermissionMode.BYPASS
            else PermissionMode.ACCEPT_EDITS
        )
        inferred_mode = {
            PermissionMode.DEFAULT: InteractionMode.NORMAL,
            PermissionMode.ACCEPT_EDITS: InteractionMode.ACCEPT_EDITS,
            PermissionMode.DONT_ASK: InteractionMode.PLAN,
            PermissionMode.BYPASS: InteractionMode.AUTO,
        }[permissions.mode]
        self._context_builder = ContextBuilder(
            reasoning_effort=reasoning_effort,
            interaction_mode=interaction_mode or inferred_mode,
            plan=plan,
            instruction_provider=instruction_provider,
            skill_provider=skill_provider,
            project_memory_provider=(
                lambda: (
                    (
                        self._project_memory_text(project_memory_index_provider)
                        if project_memory_index_provider is not None
                        else None
                    )
                    if effective_agent_binding is None
                    or (
                        effective_agent_binding.profile.memory_policy.read_project_memory
                        and effective_agent_binding.profile.context_policy.include_project_memory_snapshot
                        and AgentCapability.PROJECT_MEMORY_READ
                        in effective_agent_binding.effective_capabilities
                    )
                    else None
                )
            ),
        )
        self._context_builder.set_plan_comments(plan_comments)
        self._tool_executor = ToolExecutor(
            tools=self._tools,
            permissions=self._permissions,
            approver=self._approver,
            tool_context=self._tool_context,
            session_store=self._session_store,
            workspace_change_observer=self._workspace_change_observer,
            context_builder=self._context_builder,
            hooks=tool_hooks,
            workspace_undo=workspace_undo,
        )
        self._loop_runner = AgentLoopRunner(
            provider=self._provider,
            tools=self._tools,
            tool_context=self._tool_context,
            session_store=self._session_store,
            working_set=working_set,
            context_rollover=context_rollover,
            system_prompt=self._system_prompt,
            execution_budget=self._execution_budget,
            context_builder=self._context_builder,
            supervisor_factory=self._supervisor_factory,
            budgeted_supervisor_factory=self._budgeted_supervisor_factory,
            supervision_observer=self._supervision_observer,
            execution_control_mode=self._execution_control_mode,
            finalizer_factory=self._finalizer_factory,
            finalizer_max_attempts=self._finalizer_max_attempts,
            tool_executor=self._tool_executor,
            final_output_gate_enabled=final_output_gate_enabled,
            compaction_runtime_gate=self._compaction_runtime_gate,
            provider_context_window=provider_context_window,
            provider_max_output_tokens=provider_max_output_tokens,
            workspace_undo_sealer=(
                workspace_undo.seal_turn if workspace_undo is not None else None
            ),
            profile_trace_metadata=(
                dict(effective_agent_binding.to_trace_mapping())
                if effective_agent_binding is not None
                else None
            ),
            include_working_set_context=(
                effective_agent_binding is None
                or effective_agent_binding.profile.context_policy.include_working_set
            ),
        )
        self._apply_interaction_mode_permissions()

    @property
    def sandbox_profile(self) -> SandboxProfile:
        return self._tool_context.sandbox_profile

    @property
    def provider_name(self) -> str:
        return self._provider.provider_name

    @property
    def model_name(self) -> str:
        return self._provider.model_name

    @property
    def execution_budget(self) -> ExecutionBudget:
        """Return the immutable base budget for ordinary turns."""

        return self._execution_budget

    @property
    def execution_budget_source(self) -> ExecutionBudgetSource:
        """Return how the base ordinary-turn budget was selected."""

        return self._execution_budget_source

    @property
    def context_affinity(self) -> str | None:
        return getattr(self._provider, "context_affinity", None)

    @property
    def cwd(self) -> Path:
        return self._tool_context.cwd

    @property
    def workspace_undo(self) -> TurnWorkspaceCheckpointCoordinator | None:
        """Return the normal-turn workspace undo coordinator, if enabled."""

        return self._workspace_undo

    @property
    def system_prompt(self) -> str:
        return self._system_prompt

    @property
    def reasoning_effort(self) -> ReasoningEffort:
        return self._context_builder.reasoning_effort

    @property
    def provider_context_window(self) -> ProviderContextWindow | None:
        return self._loop_runner.provider_context_window

    @property
    def provider_max_output_tokens(self) -> int | None:
        return self._loop_runner.provider_max_output_tokens

    def set_reasoning_effort(self, effort: ReasoningEffort) -> None:
        if self._effective_agent_binding is not None:
            effort = apply_reasoning_policy(effort, self._effective_agent_binding.profile)
        self._context_builder.set_reasoning_effort(effort)

    @property
    def project_memory_scope(self) -> ProjectMemoryScope | None:
        return self._project_memory_scope

    def set_project_id(self, project_id: str | None) -> None:
        if self._project_memory_scope is not None:
            previous_project_id = self._project_memory_scope.project_id
            self._project_memory_scope.set_project_id(project_id)
            if previous_project_id != project_id:
                self._context_builder.invalidate_project_memory_snapshot()

    @property
    def project_id(self) -> str | None:
        """Return the Project Memory owner bound to this runtime, if enabled."""

        return (
            self._project_memory_scope.project_id
            if self._project_memory_scope is not None
            else None
        )

    def _project_memory_text(
        self,
        provider: Callable[[str], str | None] | None,
    ) -> str | None:
        scope = self._project_memory_scope
        if provider is None or scope is None or scope.project_id is None:
            return None
        try:
            return provider(scope.project_id)
        except Exception as error:
            LOGGER.info("project_memory_index unavailable error_type=%s", type(error).__name__)
            return None

    @property
    def interaction_mode(self) -> InteractionMode:
        return self._context_builder.interaction_mode

    @property
    def auto_mode_unrestricted(self) -> bool:
        return self._auto_permission_mode is PermissionMode.BYPASS

    @property
    def plan(self) -> SessionPlan | None:
        return self._context_builder.plan

    @property
    def plan_comments(self) -> tuple[PlanComment, ...]:
        return self._context_builder.plan_comments

    def set_plan(self, plan: SessionPlan | None) -> None:
        self._context_builder.set_plan(plan)

    def set_plan_comments(self, comments: Sequence[PlanComment]) -> None:
        self._context_builder.set_plan_comments(comments)

    def set_interaction_mode(
        self,
        mode: InteractionMode,
        *,
        unrestricted_auto: bool = False,
    ) -> None:
        self._context_builder.set_interaction_mode(mode)
        if unrestricted_auto and mode is InteractionMode.AUTO:
            self._auto_permission_mode = PermissionMode.BYPASS
        self._apply_interaction_mode_permissions()

    def replace_external_tools(
        self,
        tools: Sequence[Tool],
        previous_names: Collection[str],
    ) -> None:
        """Replace a bounded extension set while preserving built-in tools.

        替换有界扩展工具集合,同时保留内置工具.
        """

        replace_external = getattr(self._tools, "replace_external", None)
        if not callable(replace_external):
            raise ConfigurationError("runtime tool collection cannot refresh external tools")
        replace_external(tools, previous_names)

    @property
    def effective_agent_binding(self) -> EffectiveAgentBinding | None:
        """Return the immutable profile/capability projection, if composed."""

        return self._effective_agent_binding

    def _apply_interaction_mode_permissions(self) -> None:
        permission_mode = {
            InteractionMode.NORMAL: PermissionMode.DEFAULT,
            InteractionMode.ACCEPT_EDITS: PermissionMode.ACCEPT_EDITS,
            InteractionMode.PLAN: PermissionMode.DONT_ASK,
            InteractionMode.AUTO: self._auto_permission_mode,
        }[self._context_builder.interaction_mode]
        self._permissions.set_mode(permission_mode)

    @property
    def normal_requirements_enabled(self) -> bool:
        """Return whether fresh normal turns receive the default requirement."""

        return self._normal_requirements_enabled

    @property
    def verification_command(self) -> str | None:
        """Return the explicit command configured for normal user turns."""

        return self._verification_command

    def _model_items_with_reasoning_guidance(
        self,
        items: Sequence[SessionItem],
    ) -> tuple[SessionItem, ...]:
        """Apply the selected policy to a request without persisting control text.

        Reasoning effort and interaction mode guidance are appended to the
        system message.  Repository AGENTS.md instructions are injected as a
        separate synthetic ``User`` message tagged with
        ``SyntheticReason.PROJECT_INSTRUCTIONS``, placed after the system
        message and before the first genuine user message.  This follows the
        Rust baseline's ``ProjectInstructions`` synthetic user item pattern:
        the instruction content never masquerades as a system or genuine user
        message.

        将选定策略应用到请求,但不持久化控制文本. 仓库指令作为标记为合成原因的独立 User 消息注入.
        """

        return self._context_builder.build(items)

    @property
    def instruction_result(self) -> InstructionDiscoveryResult | None:
        """Return the most recent instruction discovery result, if any.

        返回最近一次指令发现结果,如果存在."""
        return self._context_builder.instruction_result

    @property
    def skill_result(self) -> SkillDiscoveryResult | None:
        """Return the most recent skill discovery result, if any.

        返回最近一次技能发现结果,如果存在."""
        return self._context_builder.skill_result

    async def run(
        self,
        prompt: str,
        *,
        sink: EventSink | None = None,
        worktree_notice: str | None = None,
        content_parts: Sequence[ContentPart] = (),
        plan_execution_requested: bool = False,
        plan_execution_task_id: str | None = None,
        initial_items: Sequence[SessionItem] = (),
        source_provider: str | None = None,
        source_model: str | None = None,
        source_context_affinity: str | None = None,
        session_id: str | None = None,
        turn_id: str | None = None,
        cancellation_policy: TurnCancellationPolicy = TurnCancellationPolicy.RETAIN,
        turn_source: TurnSource = TurnSource.USER,
        model_request_source: ModelRequestSource | None = None,
        verification_required: bool = False,
        verification_requirements: VerificationRequirementsSnapshot | None = None,
        verification_workspace_mutation_id: str | None = None,
        verification_command: str | None | object = _USE_CONFIGURED_VERIFICATION_COMMAND,
        resume_existing_attempt: bool = False,
        execution_budget_override: ExecutionBudget | None = None,
    ) -> AgentRunResult:
        """Run one agent turn through the canonical main loop.

        通过规范主循环运行一个 Agent 回合."""

        effective_verification_command = (
            self._verification_command
            if verification_command is _USE_CONFIGURED_VERIFICATION_COMMAND
            else validate_explicit_verification_command(verification_command)
        )
        if execution_budget_override is not None and not isinstance(
            execution_budget_override,
            ExecutionBudget,
        ):
            raise TypeError("execution_budget_override must be an ExecutionBudget or None")
        if execution_budget_override is not None and self._effective_agent_binding is not None:
            execution_budget_override = intersect_execution_budgets(
                execution_budget_override,
                self._effective_agent_binding.execution_budget,
            )
        effective_requirements = verification_requirements
        if (
            effective_verification_command is not None
            and effective_requirements is None
            and self._normal_requirements_enabled
            and turn_source is TurnSource.USER
            and not plan_execution_requested
        ):
            effective_requirements = NormalTurnRequirementsPolicy.resolve(None)
        return await self._loop_runner.run(
            prompt,
            worktree_notice=worktree_notice,
            sink=sink,
            content_parts=content_parts,
            plan_execution_requested=plan_execution_requested,
            plan_execution_task_id=plan_execution_task_id,
            initial_items=initial_items,
            source_provider=source_provider,
            source_model=source_model,
            source_context_affinity=source_context_affinity,
            session_id=session_id,
            project_id=(
                self._project_memory_scope.project_id
                if self._project_memory_scope is not None
                else None
            ),
            turn_id=turn_id,
            cancellation_policy=cancellation_policy,
            turn_source=turn_source,
            model_request_source=model_request_source,
            verification_required=verification_required,
            verification_requirements=effective_requirements,
            verification_workspace_mutation_id=verification_workspace_mutation_id,
            verification_command=effective_verification_command,
            resume_existing_attempt=resume_existing_attempt,
            execution_budget_override=execution_budget_override,
        )

    async def trigger_context_compaction(
        self,
        request: ContextCompactionRuntimeRequest,
    ) -> ContextCompactionRuntimeResult:
        """Run one explicitly supplied compaction request at the injected gate.

        The gate is absent by default for directly constructed runtimes. The
        caller must supply a complete safe-boundary request;
        this method does not derive thresholds, mutate the current context,
        emit events, or persist an execution record.

        在注入的门控处运行一次调用方显式提供的压缩请求。

        对于直接构造的 Runtime,默认不注入门控。调用方必须提供完整的安全边界请求;本方法不会推导阈值、修改当前上下文、发出事件或持久化执行记录。
        """

        if not isinstance(request, ContextCompactionRuntimeRequest):
            raise TypeError("request must be a ContextCompactionRuntimeRequest")
        if self._compaction_runtime_gate is None:
            raise ConfigurationError("runtime context compaction is not configured")
        return await self._compaction_runtime_gate.trigger(request)

    def build_context_snapshot(
        self,
        items: Sequence[SessionItem],
        *,
        source_provider: str | None = None,
        source_model: str | None = None,
        source_context_affinity: str | None = None,
    ) -> ModelContext:
        """Build a request-scoped context snapshot without persisting it.

        The same guidance and instruction/skill injection used by model steps
        is applied, but the returned immutable context is owned by the caller.
        This remains an explicit inspection seam; normal ``run`` builds its
        own request snapshot through the same context builder.

        构建一次请求范围的上下文快照但不持久化。
        使用与模型步骤相同的指引及指令/技能注入,但返回的不可变上下文由调用方持有。
        这仍是显式检查接缝;普通 ``run`` 会通过同一上下文构建器创建自己的请求快照。
        """

        if not isinstance(items, Sequence):
            raise TypeError("items must be a sequence of SessionItem values")
        model_items = self._model_items_with_reasoning_guidance(tuple(items))
        return ModelContext(
            tuple(model_items),
            source_provider=source_provider,
            source_model=source_model,
            source_context_affinity=source_context_affinity,
            reasoning_effort=self.reasoning_effort,
        )

    def build_explicit_context_compaction_request(
        self,
        *,
        context: ModelContext,
        boundary: ContextCompactionRuntimeBoundary,
        provider_window: ProviderContextWindow | None,
        protected_item_count: int = 0,
        reported_input_tokens: int | None = None,
        reported_output_tokens: int | None = None,
        session_id: str | None = None,
        compaction_id: str | None = None,
        created_at: datetime | None = None,
        force: bool = False,
        token_estimator: Callable[[Sequence[SessionItem]], int] = estimate_context_tokens,
    ) -> ContextCompactionRuntimeRequest:
        """Build an explicit compaction request through the configured gate.

        Request construction is deterministic and side-effect free. A missing
        gate fails closed rather than falling back to a normal model request.

        通过已配置的门控构建显式压缩请求。
        请求构建是确定性的且无副作用。缺少门控时会安全失败,不会退回普通模型请求。
        """

        if self._compaction_runtime_gate is None:
            raise ConfigurationError("runtime context compaction is not configured")
        return self._compaction_runtime_gate.build_explicit_request(
            context=context,
            boundary=boundary,
            provider_window=provider_window,
            protected_item_count=protected_item_count,
            reported_input_tokens=reported_input_tokens,
            reported_output_tokens=reported_output_tokens,
            session_id=session_id,
            compaction_id=compaction_id,
            created_at=created_at,
            force=force,
            token_estimator=token_estimator,
        )
