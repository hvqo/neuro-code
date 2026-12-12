"""Typing contract shared by the cohesive composition owners.

组合职责 owner 共享的类型契约.

The live state remains on ``ApplicationComposition``.  This type-only base
describes that state to the method-owning mixins without creating a second
runtime object or a generic service locator.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from neuro_code.application.checkpoints import (
        TurnWorkspaceCheckpointCoordinator,
        WorkspaceCheckpointApplicationService,
    )
    from neuro_code.application.git_inspection import GitInspectionService
    from neuro_code.application.memory.project_memory import ProjectMemoryRecallService
    from neuro_code.application.memory.project_memory_extraction import (
        ProjectMemoryExtractionManager,
    )
    from neuro_code.application.permissions.policy import PermissionRule
    from neuro_code.application.ports.approval import PermissionApprover
    from neuro_code.application.ports.background_tasks import (
        BackgroundTaskManager,
        BackgroundTaskSupervisor,
    )
    from neuro_code.application.ports.client_filesystem import ClientFileSystem
    from neuro_code.application.ports.client_terminal import ClientTerminal
    from neuro_code.application.ports.configuration import AppConfig
    from neuro_code.application.ports.instructions import InstructionDiscovery
    from neuro_code.application.ports.project_memory import ProjectMemoryStore
    from neuro_code.application.ports.skills import SkillDiscovery
    from neuro_code.application.ports.storage import SessionStore
    from neuro_code.application.ports.terminal import InteractiveTerminalManager
    from neuro_code.application.ports.tools import Tool
    from neuro_code.application.ports.user_interaction import UserInteractionPort
    from neuro_code.application.sessions import SessionApplicationService
    from neuro_code.application.sessions.binding import (
        ConversationBinding,
        ConversationBindingResourceScope,
    )
    from neuro_code.application.sessions.summary import SessionSummaryQueryService
    from neuro_code.application.settings import ApplicationSettings
    from neuro_code.application.workflows.subagent import (
        IsolatedSubagentExecutionService,
        ReadOnlySubagentApplicationService,
    )
    from neuro_code.application.workflows.subagent_capabilities import SubagentCapabilitySet
    from neuro_code.application.workflows.subagent_runs import SubagentRuns
    from neuro_code.application.worktrees import WorktreeApplicationService
    from neuro_code.bootstrap.factories import (
        LocalProcessSandboxFactory,
        ProviderFactory,
        WorkspaceChangeObserverFactory,
    )
    from neuro_code.domain.agents.profile import AgentCapability, AgentProfile, AgentProfileOverride
    from neuro_code.domain.conversation.reasoning import ReasoningEffort
    from neuro_code.infrastructure.lsp.manager import LanguageServerManager


class CompositionRootMixin:
    """Describe only state assembled by the public composition root."""

    if TYPE_CHECKING:
        settings: ApplicationSettings
        config: AppConfig
        store: SessionStore

        @property
        def subagent_runs(self) -> SubagentRuns: ...

        background_tasks: BackgroundTaskSupervisor
        _provider_factory: ProviderFactory
        _local_process_sandbox_factory: LocalProcessSandboxFactory
        _instruction_discovery: InstructionDiscovery
        _skill_discovery: SkillDiscovery
        _workspace_change_observer_factory: WorkspaceChangeObserverFactory
        _session_service: SessionApplicationService
        _session_summary_queries: SessionSummaryQueryService
        project_memory_store: ProjectMemoryStore
        project_memory_recall: ProjectMemoryRecallService
        project_memory_extractions: ProjectMemoryExtractionManager
        _lsp_services: set[LanguageServerManager]
        _binding_scopes: set[ConversationBindingResourceScope]
        _closed: bool

        @property
        def session_service(self) -> SessionApplicationService: ...

        @property
        def session_summary_queries(self) -> SessionSummaryQueryService: ...

        async def create_binding(
            self,
            *,
            config: AppConfig | None = None,
            approver: PermissionApprover | None = None,
            resume_id: str | None = None,
            reasoning_effort: ReasoningEffort | None = None,
            additional_tools: Sequence[Tool] = (),
            additional_workspace_roots: Sequence[Path] = (),
            client_file_system: ClientFileSystem | None = None,
            client_terminal: ClientTerminal | None = None,
            max_steps: int | None = None,
            allowed_tool_names: Collection[str] | None = None,
            enable_background_tasks: bool | None = None,
            capabilities: SubagentCapabilitySet | None = None,
            agent_profile: AgentProfile | None = None,
            agent_profile_override: AgentProfileOverride | None = None,
            agent_application_capabilities: Collection[AgentCapability] = (),
            user_interaction: UserInteractionPort | None = None,
            final_output_gate_enabled: bool = True,
            normal_requirements_enabled: bool = True,
            enable_local_attached_terminals: bool | None = None,
            enable_configured_mcp: bool = True,
            inherited_permission_rules: Sequence[PermissionRule] = (),
        ) -> ConversationBinding: ...

        def create_worktree_service(self) -> WorktreeApplicationService: ...

        def create_git_inspection_service(
            self,
            *,
            config: AppConfig | None = None,
        ) -> GitInspectionService: ...

        def create_workspace_checkpoint_service(
            self,
            *,
            config: AppConfig | None = None,
        ) -> WorkspaceCheckpointApplicationService: ...

        def create_workspace_undo_coordinator(
            self,
            *,
            config: AppConfig | None = None,
            enabled: bool = True,
            background_tasks: BackgroundTaskManager | None = None,
            interactive_terminals: InteractiveTerminalManager | None = None,
        ) -> TurnWorkspaceCheckpointCoordinator: ...

        def subagent_global_policy(self) -> SubagentCapabilitySet: ...

        def create_read_only_subagent_service(
            self,
            *,
            timeout_seconds: float = 120.0,
            max_concurrent: int = 4,
            inherited_permission_rules: Callable[[], Sequence[PermissionRule]] | None = None,
        ) -> IsolatedSubagentExecutionService: ...

        def create_read_only_subagent_application_service(
            self,
            *,
            timeout_seconds: float = 120.0,
            max_result_bytes: int = 32 * 1024,
            max_concurrent: int = 4,
            inherited_permission_rules: Callable[[], Sequence[PermissionRule]] | None = None,
        ) -> ReadOnlySubagentApplicationService: ...


__all__ = ["CompositionRootMixin"]
