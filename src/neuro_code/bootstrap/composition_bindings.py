"""Conversation binding construction owned by bootstrap.

会话绑定构造的组合根 owner.

This module assembles one binding's provider, tools, process sandbox, LSP
service, permissions, runtime, and conversation. The binding resource scope
remains the cleanup authority for resources opened here.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

from neuro_code.application.agents.binding import tool_capability
from neuro_code.application.agents.composition import bind_agent_profile
from neuro_code.application.agents.profiles import MAIN_AGENT_PROFILE
from neuro_code.application.checkpoints import TurnWorkspaceCheckpointCoordinator
from neuro_code.application.execution_policy import ExecutionBudgetPolicy, ExecutionBudgetSource
from neuro_code.application.memory.compaction import (
    ContextCompactionPlanner,
    ContextCompactionPolicy,
    ProviderContextWindow,
)
from neuro_code.application.memory.compaction_runtime import ContextCompactionRuntimeGate
from neuro_code.application.memory.compaction_service import ContextCompactionApplicationService
from neuro_code.application.memory.compaction_trigger import ContextCompactionTriggerService
from neuro_code.application.memory.instruction_tracker import InstructionTracker
from neuro_code.application.memory.project_memory_extraction import (
    BoundProjectMemoryExtractionScheduler,
)
from neuro_code.application.memory.project_scope import ProjectMemoryScope
from neuro_code.application.memory.skill_tracker import SkillTracker
from neuro_code.application.permissions.policy import (
    PermissionDecisionSource,
    PermissionEffect,
    PermissionManager,
    PermissionRule,
    PermissionRuleStore,
)
from neuro_code.application.permissions.service import ToolApprovalService
from neuro_code.application.ports.approval import PermissionApprover
from neuro_code.application.ports.background_tasks import BackgroundTaskManager
from neuro_code.application.ports.client_filesystem import ClientFileSystem
from neuro_code.application.ports.client_terminal import ClientTerminal
from neuro_code.application.ports.configuration import AppConfig
from neuro_code.application.ports.git_inspection import GitInspectionApplication
from neuro_code.application.ports.model import ModelProvider
from neuro_code.application.ports.sandbox import LocalProcessSandbox
from neuro_code.application.ports.tools import Tool, ToolContext
from neuro_code.application.ports.user_interaction import UserInteractionPort
from neuro_code.application.ports.web_fetch import WebFetchMode
from neuro_code.application.ports.web_search import WebSearchMode
from neuro_code.application.runtime.agent import AgentRuntime
from neuro_code.application.sessions.binding import (
    ConversationBinding,
    ConversationBindingResourceScope,
)
from neuro_code.application.sessions.context_rollover import (
    SessionContextRolloverApplicationService,
)
from neuro_code.application.sessions.conversation import AgentConversation
from neuro_code.application.sessions.item_queries import SessionItemQueryService
from neuro_code.application.sessions.summary import GetSessionSummaryRequest
from neuro_code.application.sessions.terminal_sessions import LocalInteractiveTerminalManager
from neuro_code.application.sessions.working_set import SessionWorkingSetApplicationService
from neuro_code.application.workflows.subagent_capabilities import SubagentCapabilitySet
from neuro_code.bootstrap.composition_contracts import CompositionRootMixin
from neuro_code.bootstrap.subagent import BoundSubagentToolController
from neuro_code.bootstrap.web_capabilities import resolve_web_capabilities
from neuro_code.domain.agents.profile import (
    AgentCapability,
    AgentProfile,
    AgentProfileOverride,
    AgentRole,
)
from neuro_code.domain.conversation.reasoning import ReasoningEffort
from neuro_code.domain.workspace.instructions import InstructionDiscoveryResult
from neuro_code.domain.workspace.skills import SkillDiscoveryResult
from neuro_code.infrastructure.lsp.manager import LanguageServerManager
from neuro_code.infrastructure.mcp.http import (
    McpHttpError,
    McpHttpServerConfig,
    McpHttpToolCollection,
)
from neuro_code.infrastructure.mcp.stdio import (
    McpStdioError,
    McpStdioServerConfig,
    McpStdioToolCollection,
)
from neuro_code.infrastructure.persistence.output_artifacts import FileToolOutputArtifactStore
from neuro_code.infrastructure.tools.filesystem_mutation import (
    ApplyPatchTool,
    SearchReplaceTool,
    WriteFileTool,
)
from neuro_code.infrastructure.tools.lsp import LspTool
from neuro_code.infrastructure.tools.registry import ToolRegistry, default_tool_registry
from neuro_code.infrastructure.tools.workspace_diff import WorkspaceMutationJournal
from neuro_code.infrastructure.workspace.changes import MultiRootWorkspaceChangeObserver
from neuro_code.infrastructure.workspace.paths import (
    FilesystemWorkspaceIdentity,
    FilesystemWorkspacePathResolver,
    workspaces_match,
)
from neuro_code.shared.errors import ConfigurationError, ToolError

_McpCollection = McpStdioToolCollection | McpHttpToolCollection


def _explicit_provider_tool_deny(
    permissions: PermissionManager | None,
    tool_name: str,
) -> bool:
    """Exclude only an unconditional explicit deny; per-request policy stays authoritative."""

    if permissions is None:
        return False
    decision = permissions.decide(tool_name, {}, side_effecting=False)
    return (
        decision.effect is PermissionEffect.DENY
        and decision.source is PermissionDecisionSource.EXPLICIT_RULE
        and any(
            rule.effect is PermissionEffect.DENY
            and rule.path_pattern is None
            and rule.operation is None
            and rule.matches(tool_name, {})
            for rule in permissions.rules
        )
    )


def _restrict_provider_tools_for_profile(
    config: AppConfig,
    profile: AgentProfile,
    override: AgentProfileOverride | None = None,
    permissions: PermissionManager | None = None,
) -> AppConfig:
    """Remove provider-native tool schemas excluded by declarative profile intent."""

    allowed_capabilities = set(profile.capability_policy)
    if override is not None:
        allowed_capabilities.difference_update(override.disabled_capabilities)
    profiles = {}
    for name, provider in config.providers.items():
        enabled = tuple(
            tool_name
            for tool_name in provider.builtin_tools
            if tool_capability(tool_name) in allowed_capabilities
            and not _explicit_provider_tool_deny(permissions, tool_name)
        )
        profiles[name] = (
            provider
            if enabled == provider.builtin_tools
            else replace(provider, builtin_tools=enabled)
        )
    return replace(config, providers=profiles)


def _main_request_budget_metadata(
    config: AppConfig,
    *,
    failover: bool,
) -> tuple[ProviderContextWindow | None, int | None]:
    """Resolve conservative request-budget metadata for the MAIN route."""

    route = config.main_route
    profile_names = tuple(dict.fromkeys((route.provider_profile, *route.fallback_profiles)))
    profiles = tuple(config.providers[name] for name in profile_names)
    if not profiles:
        raise ConfigurationError("MAIN route must contain at least one provider profile")

    context_capacities = [
        profile.context_window_tokens if index != 0 or profile.model == route.model else None
        for index, profile in enumerate(profiles)
    ]
    active_profiles = profiles if failover and len(profiles) > 1 else profiles[:1]
    active_capacities = context_capacities[: len(active_profiles)]
    request_max_output_tokens = max(profile.max_output_tokens for profile in active_profiles)
    if any(capacity is None for capacity in active_capacities):
        return None, request_max_output_tokens

    capacity = min(capacity for capacity in active_capacities if capacity is not None)
    primary = active_profiles[0]
    context_affinity = primary.context_affinity if primary.model == route.model else None
    return (
        ProviderContextWindow(
            route.provider_profile,
            route.model,
            capacity,
            context_affinity,
        ),
        request_max_output_tokens,
    )


@dataclass(frozen=True, slots=True)
class _BindingConstraints:
    effective_profile: AgentProfile
    application_capabilities: frozenset[AgentCapability]
    max_steps: int | None
    allowed_tool_names: Collection[str] | None
    additional_workspace_roots: tuple[Path, ...]
    enable_background_tasks: bool


def _resolve_binding_constraints(
    *,
    selected_config: AppConfig,
    agent_profile: AgentProfile | None,
    agent_application_capabilities: Collection[AgentCapability],
    capabilities: SubagentCapabilitySet | None,
    max_steps: int | None,
    allowed_tool_names: Collection[str] | None,
    additional_workspace_roots: Sequence[Path],
    enable_background_tasks: bool | None,
) -> _BindingConstraints:
    effective_profile = agent_profile or MAIN_AGENT_PROFILE
    if not isinstance(effective_profile, AgentProfile):
        raise ConfigurationError("Agent profile must be canonical")
    if effective_profile.model_policy.selection.value == "role_route":
        raise ConfigurationError("role-specific Agent model routes are not available in V1")
    app_caps = frozenset(agent_application_capabilities)
    if effective_profile.role.value == "main":
        app_caps = frozenset({*app_caps, AgentCapability.EXTENSION_INVOKE})

    resolved_roots = tuple(additional_workspace_roots)
    if capabilities is not None:
        if not isinstance(capabilities, SubagentCapabilitySet):
            raise ConfigurationError("child capabilities must be canonical")
        if selected_config.cwd != capabilities.cwd:
            raise ConfigurationError("child capability cwd does not match child config")
        if selected_config.sandbox_profile is not capabilities.sandbox_profile:
            raise ConfigurationError("child capability sandbox does not match child config")
        if max_steps is not None and max_steps != capabilities.max_steps:
            raise ConfigurationError("child max_steps conflicts with capability budget")
        if (
            allowed_tool_names is not None
            and frozenset(allowed_tool_names) != capabilities.allowed_tool_names
        ):
            raise ConfigurationError("raw tool allowlist conflicts with child capability")
        if (
            enable_background_tasks is not None
            and enable_background_tasks is not capabilities.background_tasks
        ):
            raise ConfigurationError("raw background-task flag conflicts with child capability")
        expected_additional_roots = capabilities.workspace_roots[1:]
        if (
            resolved_roots
            and tuple(path.expanduser().resolve(strict=False) for path in resolved_roots)
            != expected_additional_roots
        ):
            raise ConfigurationError("raw workspace roots conflict with child capability")
        max_steps = capabilities.max_steps
        allowed_tool_names = capabilities.allowed_tool_names
        resolved_roots = expected_additional_roots
        enable_background_tasks = capabilities.background_tasks
    elif enable_background_tasks is None:
        enable_background_tasks = True
    assert enable_background_tasks is not None
    return _BindingConstraints(
        effective_profile=effective_profile,
        application_capabilities=app_caps,
        max_steps=max_steps,
        allowed_tool_names=allowed_tool_names,
        additional_workspace_roots=resolved_roots,
        enable_background_tasks=enable_background_tasks,
    )


def _validate_additional_tools(
    *,
    base_tool_names: Collection[str],
    additional_tools: Sequence[Tool],
    allowed_tool_names: Collection[str] | None,
    has_enabled_lsp: bool,
    web_fetch_mode: WebFetchMode,
    web_search_mode: WebSearchMode,
) -> None:
    existing_names = set(base_tool_names)
    seen_additional: set[str] = set()
    for tool in additional_tools:
        name = tool.definition.name
        if allowed_tool_names is not None and name not in allowed_tool_names:
            raise ConfigurationError(f"tool {name!r} is outside the selected capability set")
        if not name or name in existing_names or name in seen_additional:
            raise ToolError(f"duplicate or empty tool name: {name!r}")
        seen_additional.add(name)
    if has_enabled_lsp and "lsp" in seen_additional:
        raise ConfigurationError("duplicate or reserved tool name: 'lsp'")
    if web_fetch_mode is not WebFetchMode.DISABLED and "web_fetch" in seen_additional:
        raise ConfigurationError("duplicate or reserved tool name: 'web_fetch'")
    if web_search_mode is WebSearchMode.SIDECAR and "web_search" in seen_additional:
        raise ConfigurationError("duplicate or reserved tool name: 'web_search'")


async def _open_configured_mcp_tools(
    *,
    selected_config: AppConfig,
    local_process_sandbox: LocalProcessSandbox,
    allowed_tool_names: Collection[str] | None,
    tools: ToolRegistry,
    permissions: PermissionManager,
) -> tuple[list[_McpCollection], tuple[Tool, ...]]:
    mcp_collections: list[_McpCollection] = []
    discovered_tools: list[Tool] = []
    enabled_profiles = tuple(
        profile for profile in selected_config.mcp_servers.values() if profile.enabled
    )
    stdio_configs = tuple(
        McpStdioServerConfig(
            name=profile.name,
            command=profile.command[0],
            args=profile.command[1:],
            env=tuple(profile.environment.items()),
            namespace_tools=profile.namespace_tools,
        )
        for profile in enabled_profiles
        if profile.transport == "stdio"
    )
    http_configs = tuple(
        McpHttpServerConfig(
            name=profile.name,
            url=profile.url or "",
            headers=tuple(profile.headers.items()),
            transport="sse" if profile.transport == "sse" else "http",
            namespace_tools=profile.namespace_tools,
        )
        for profile in enabled_profiles
        if profile.transport in {"http", "sse"}
    )
    explicit_redactions = selected_config.redaction_values(os.environ)
    try:
        if stdio_configs:
            stdio_collection = await McpStdioToolCollection.open(
                stdio_configs,
                cwd=selected_config.cwd,
                explicit_redactions=explicit_redactions,
                local_process_sandbox=local_process_sandbox,
                sandbox_profile=selected_config.sandbox_profile,
            )
            mcp_collections.append(stdio_collection)
            discovered_tools.extend(stdio_collection.tools)
        if http_configs:
            http_collection = await McpHttpToolCollection.open(
                http_configs,
                explicit_redactions=explicit_redactions,
            )
            mcp_collections.append(http_collection)
            discovered_tools.extend(http_collection.tools)
    except (McpStdioError, McpHttpError) as error:
        if mcp_collections:
            await asyncio.shield(
                asyncio.gather(
                    *(collection.close() for collection in reversed(mcp_collections)),
                    return_exceptions=True,
                )
            )
        raise ConfigurationError(
            f"failed to initialize configured MCP servers: {error.reason}"
        ) from error

    registered: list[Tool] = []
    try:
        for mcp_tool in discovered_tools:
            if (
                allowed_tool_names is not None
                and mcp_tool.definition.name not in allowed_tool_names
            ):
                continue
            tools.register_external(mcp_tool)
            registered.append(mcp_tool)
    except BaseException:
        if mcp_collections:
            await asyncio.shield(
                asyncio.gather(
                    *(collection.close() for collection in reversed(mcp_collections)),
                    return_exceptions=True,
                )
            )
        raise
    if registered:
        permissions.replace_rules(
            (
                *permissions.rules,
                *(
                    PermissionRule(PermissionEffect.ASK, tool.definition.name)
                    for tool in registered
                ),
            )
        )
    return mcp_collections, tuple(registered)


async def _shutdown_binding_resources(
    *,
    interactive_terminals: LocalInteractiveTerminalManager | None,
    mcp_collections: Sequence[_McpCollection],
    lsp_service: LanguageServerManager,
    task_scope: BackgroundTaskManager | None,
    shield: bool,
) -> None:
    terminal_error: BaseException | None = None
    if interactive_terminals is not None:
        try:
            coro = interactive_terminals.shutdown()
            await (asyncio.shield(coro) if shield else coro)
        except BaseException as error:
            terminal_error = error
    try:
        if mcp_collections:
            gather = asyncio.gather(
                *(collection.close() for collection in reversed(mcp_collections)),
                return_exceptions=True,
            )
            await (asyncio.shield(gather) if shield else gather)
    finally:
        try:
            close_lsp = lsp_service.close()
            await (asyncio.shield(close_lsp) if shield else close_lsp)
        finally:
            if task_scope is not None:
                shutdown_tasks = task_scope.shutdown()
                await (asyncio.shield(shutdown_tasks) if shield else shutdown_tasks)
    if terminal_error is not None and not shield:
        raise terminal_error


class CompositionBindingMixin(CompositionRootMixin):
    """Assemble a conversation binding and its per-binding resources."""

    def create_local_process_sandbox(
        self: CompositionRootMixin,
        *,
        config: AppConfig | None = None,
    ) -> LocalProcessSandbox:
        """Create a composition-owned local process launcher for one config."""

        selected_config = config or self.config
        return self._local_process_sandbox_factory(
            selected_config.sandbox_profile,
            selected_config.cwd,
            selected_config.state_dir,
        )

    def _build_permissions(
        self: CompositionRootMixin,
        *,
        approval_service: ToolApprovalService | None,
        additional_tools: Sequence[Tool],
        inherited_permission_rules: Sequence[PermissionRule],
    ) -> PermissionManager:
        persisted_rules: tuple[PermissionRule, ...] = ()
        if self.settings.permission_rules_path is not None:
            try:
                persisted_rules = PermissionRuleStore(self.settings.permission_rules_path).load()
            except ValueError as error:
                raise ConfigurationError(str(error)) from error
        return PermissionManager(
            mode=self.settings.permission_mode,
            rules=tuple(
                dict.fromkeys(
                    (
                        *persisted_rules,
                        *self.settings.permission_rules,
                        *inherited_permission_rules,
                        *(
                            PermissionRule(PermissionEffect.ASK, tool.definition.name)
                            for tool in additional_tools
                        ),
                    )
                )
            ),
            interactive=approval_service is not None,
        )

    def _build_compaction_gate(
        self: CompositionRootMixin,
        *,
        selected_config: AppConfig,
        provider: ModelProvider,
    ) -> ContextCompactionRuntimeGate:
        compaction_persistence = ContextCompactionApplicationService(
            self.store,
            provider,
            redaction_values=selected_config.redaction_values(os.environ),
        )
        compaction_policy = ContextCompactionPolicy()
        preferences = self.settings.interactive_preferences
        if preferences is not None:
            compaction_policy = ContextCompactionPolicy(
                minimum_recent_items=preferences.compaction_recent_items
                or compaction_policy.minimum_recent_items,
                max_summary_tokens=preferences.compaction_summary_tokens
                or compaction_policy.max_summary_tokens,
            )
        return ContextCompactionRuntimeGate(
            ContextCompactionTriggerService(
                compaction_persistence,
                planner=ContextCompactionPlanner(compaction_policy),
            )
        )

    async def create_binding(
        self: CompositionRootMixin,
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
    ) -> ConversationBinding:
        if self._closed:
            raise RuntimeError("application composition is closed")
        selected_config = config or self.config
        constraints = _resolve_binding_constraints(
            selected_config=selected_config,
            agent_profile=agent_profile,
            agent_application_capabilities=agent_application_capabilities,
            capabilities=capabilities,
            max_steps=max_steps,
            allowed_tool_names=allowed_tool_names,
            additional_workspace_roots=additional_workspace_roots,
            enable_background_tasks=enable_background_tasks,
        )
        effective_profile = constraints.effective_profile
        effective_reasoning_effort = reasoning_effort or self.settings.reasoning_effort
        selected_execution_budget = (
            self.settings.execution_budget
            if constraints.max_steps is None
            else ExecutionBudgetPolicy.from_max_steps(constraints.max_steps)
        )

        git_inspection: GitInspectionApplication | None = None
        if (
            client_file_system is None
            and capabilities is None
            and normal_requirements_enabled
            and (
                constraints.allowed_tool_names is None
                or "git_inspect" in constraints.allowed_tool_names
            )
        ):
            git_inspection = self.create_git_inspection_service(config=selected_config)

        approval_service = ToolApprovalService(approver) if approver is not None else None
        permissions = CompositionBindingMixin._build_permissions(
            self,
            approval_service=approval_service,
            additional_tools=additional_tools,
            inherited_permission_rules=inherited_permission_rules,
        )
        selected_config = _restrict_provider_tools_for_profile(
            selected_config,
            effective_profile,
            agent_profile_override,
            permissions,
        )

        precreated_local_process_sandbox: LocalProcessSandbox | None = None
        interactive_terminals: LocalInteractiveTerminalManager | None = None
        use_interactive_terminals = (
            self.settings.enable_interactive_terminals
            if enable_local_attached_terminals is None
            else enable_local_attached_terminals
        )
        if use_interactive_terminals and client_terminal is None:
            precreated_local_process_sandbox = self._local_process_sandbox_factory(
                selected_config.sandbox_profile,
                selected_config.cwd,
                selected_config.state_dir,
            )
            interactive_terminals = LocalInteractiveTerminalManager(
                workspace=selected_config.cwd,
                workspace_path_resolver=FilesystemWorkspacePathResolver(),
                permissions=permissions,
                approver=approver,
                sandbox_profile=selected_config.sandbox_profile,
                local_process_sandbox=precreated_local_process_sandbox,
                protected_environment_variables=selected_config.protected_environment_variables,
            )

        redaction_values = selected_config.redaction_values(os.environ)
        session_item_query = SessionItemQueryService(
            self.store,
            redaction_values=redaction_values,
        )
        session_working_set = SessionWorkingSetApplicationService(
            self.store,
            redaction_values=redaction_values,
        )
        session_context_rollover = (
            SessionContextRolloverApplicationService(self.store) if capabilities is None else None
        )
        project_memory_scope = ProjectMemoryScope() if capabilities is None else None
        project_memory_recall = (
            self.project_memory_recall if project_memory_scope is not None else None
        )
        subagent_tool_controller: BoundSubagentToolController | None = None
        if (
            capabilities is None
            and client_file_system is None
            and effective_profile.subagent_policy.allow_spawn
            and (
                constraints.allowed_tool_names is None
                or "subagent" in constraints.allowed_tool_names
            )
        ):
            subagent_tool_controller = BoundSubagentToolController(
                self.create_read_only_subagent_application_service(
                    inherited_permission_rules=lambda: tuple(
                        rule
                        for rule in permissions.rules
                        if rule.effect is not PermissionEffect.ALLOW
                    ),
                )
            )

        # Build the base tool registry once and validate caller collisions
        # before opening background tasks, LSP, or MCP servers.
        tools = default_tool_registry(
            selected_config.sandbox_profile,
            enable_background_tasks=constraints.enable_background_tasks,
            allowed_tool_names=constraints.allowed_tool_names,
            client_file_system=client_file_system,
            client_terminal=client_terminal,
            interactive_terminals=interactive_terminals,
            user_interaction=user_interaction,
            git_inspection=git_inspection,
            session_item_query=session_item_query,
            session_working_set=session_working_set,
            context_rollover=session_context_rollover,
            project_memory_recall=project_memory_recall,
            project_memory_scope=project_memory_scope,
            subagent_controller=subagent_tool_controller,
        )
        has_enabled_lsp = any(
            profile.enabled for profile in selected_config.language_servers.values()
        )
        _validate_additional_tools(
            base_tool_names=tools.names(),
            additional_tools=additional_tools,
            allowed_tool_names=constraints.allowed_tool_names,
            has_enabled_lsp=has_enabled_lsp,
            web_fetch_mode=selected_config.web_fetch_mode,
            web_search_mode=selected_config.web_search_mode,
        )
        base_plus_additional_names = (
            *tools.names(),
            *(tool.definition.name for tool in additional_tools),
        )

        local_process_sandbox = (
            precreated_local_process_sandbox
            if precreated_local_process_sandbox is not None
            else self._local_process_sandbox_factory(
                selected_config.sandbox_profile,
                selected_config.cwd,
                selected_config.state_dir,
            )
        )
        lsp_service = LanguageServerManager(
            config=selected_config,
            local_process_sandbox=local_process_sandbox,
            workspace_root=selected_config.cwd,
            additional_workspace_roots=constraints.additional_workspace_roots,
            redaction_values=redaction_values,
        )
        task_scope = self.background_tasks.open_scope(
            local_process_sandbox=local_process_sandbox,
        )
        mcp_collections: list[_McpCollection] = []
        configured_mcp_tools: tuple[Tool, ...] = ()

        try:
            web_caps = resolve_web_capabilities(
                selected_config=selected_config,
                provider_factory=self._provider_factory,
                failover=self.settings.failover,
                base_tool_names=base_plus_additional_names,
                allowed_tool_names=constraints.allowed_tool_names,
            )
            provider = web_caps.provider
            web_search_inspection = web_caps.inspection

            if has_enabled_lsp and (
                constraints.allowed_tool_names is None or "lsp" in constraints.allowed_tool_names
            ):
                tools.register(LspTool(lsp_service))
            web_caps.register_tools(tools)
            for tool in additional_tools:
                tools.register_external(tool)

            if enable_configured_mcp and capabilities is None and selected_config.mcp_servers:
                mcp_collections, configured_mcp_tools = await _open_configured_mcp_tools(
                    selected_config=selected_config,
                    local_process_sandbox=local_process_sandbox,
                    allowed_tool_names=constraints.allowed_tool_names,
                    tools=tools,
                    permissions=permissions,
                )

            self._lsp_services.add(lsp_service)

            workspace_undo: TurnWorkspaceCheckpointCoordinator | None = None
            if (
                normal_requirements_enabled
                and client_file_system is None
                and client_terminal is None
            ):
                workspace_undo = self.create_workspace_undo_coordinator(
                    config=selected_config,
                    enabled=True,
                    background_tasks=task_scope,
                    interactive_terminals=interactive_terminals,
                )
                await workspace_undo.initialize()

            compaction_gate = CompositionBindingMixin._build_compaction_gate(
                self,
                selected_config=selected_config,
                provider=provider,
            )
            tracker = InstructionTracker(
                discovery=self._instruction_discovery,
                workspace_root=selected_config.cwd,
                initial_target=selected_config.cwd,
            )

            def instruction_provider() -> InstructionDiscoveryResult | None:
                return tracker.model_context_result()

            skill_tracker = SkillTracker(
                discovery=self._skill_discovery,
                workspace_root=selected_config.cwd,
                initial_target=selected_config.cwd,
            )

            def skill_provider() -> SkillDiscoveryResult | None:
                return skill_tracker.current_result()

            lsp_service.set_visibility_policy(permissions)
            if isinstance(tools.get("lsp"), LspTool):
                for name in ("write_file", "search_replace", "apply_patch"):
                    mutation = tools.get(name)
                    if isinstance(mutation, WriteFileTool | SearchReplaceTool | ApplyPatchTool):
                        mutation.post_edit = lsp_service.post_edit
            workspace_change_observer = self._workspace_change_observer_factory()
            if constraints.additional_workspace_roots:
                workspace_change_observer = MultiRootWorkspaceChangeObserver(
                    workspace_change_observer,
                    constraints.additional_workspace_roots,
                )
            workspace_change_journal = (
                WorkspaceMutationJournal() if client_file_system is None else None
            )
            provider_context_window, provider_max_output_tokens = _main_request_budget_metadata(
                selected_config,
                failover=self.settings.failover,
            )
            profile_binding = bind_agent_profile(
                profile=effective_profile,
                provider=provider,
                tools=tools,
                sandbox_profile=selected_config.sandbox_profile,
                execution_budget=selected_execution_budget,
                reasoning_effort=effective_reasoning_effort,
                active_project_memory=(
                    project_memory_scope is not None and project_memory_recall is not None
                ),
                provider_tool_names=selected_config.provider.builtin_tools,
                permissions=permissions,
                verification_available=(
                    normal_requirements_enabled and self.settings.verification_command is not None
                ),
                application_capabilities=constraints.application_capabilities,
                capability_ceiling_tool_names=(
                    capabilities.allowed_tool_names if capabilities is not None else None
                ),
                managed_workspace=False,
                override=agent_profile_override,
            )
            runtime = AgentRuntime(
                provider=provider,
                tools=tools,
                workspace_change_observer=workspace_change_observer,
                permissions=permissions,
                tool_context=ToolContext(
                    selected_config.cwd,
                    additional_workspace_roots=constraints.additional_workspace_roots,
                    sandbox_profile=selected_config.sandbox_profile,
                    local_process_sandbox=local_process_sandbox,
                    protected_environment_variables=selected_config.protected_environment_variables,
                    redaction_values=redaction_values,
                    background_tasks=task_scope if constraints.enable_background_tasks else None,
                    instruction_tracker=tracker,
                    skill_tracker=skill_tracker,
                    client_file_system=client_file_system,
                    client_terminal=client_terminal,
                    interactive_terminals=interactive_terminals,
                    output_artifact_store=FileToolOutputArtifactStore(
                        selected_config.state_dir / "tool-output",
                        redaction_values=redaction_values,
                    ),
                    workspace_change_journal=workspace_change_journal,
                    user_interaction=user_interaction,
                ),
                approver=approval_service,
                session_store=self.store,
                working_set=session_working_set,
                context_rollover=session_context_rollover,
                execution_budget=selected_execution_budget,
                execution_budget_source=(
                    cast(ExecutionBudgetSource, self.settings.execution_budget_source)
                    if constraints.max_steps is None
                    else ExecutionBudgetSource.EXPLICIT_MAX_STEPS
                ),
                reasoning_effort=effective_reasoning_effort,
                effective_agent_binding=profile_binding,
                execution_control_mode=self.settings.execution_control_mode,
                final_output_gate_enabled=final_output_gate_enabled,
                normal_requirements_enabled=normal_requirements_enabled,
                verification_command=(
                    self.settings.verification_command if normal_requirements_enabled else None
                ),
                compaction_runtime_gate=compaction_gate,
                provider_context_window=provider_context_window,
                provider_max_output_tokens=provider_max_output_tokens,
                instruction_provider=instruction_provider,
                skill_provider=skill_provider,
                project_memory_scope=project_memory_scope,
                project_memory_index_provider=(
                    project_memory_recall.index_text if project_memory_recall is not None else None
                ),
                workspace_undo=workspace_undo,
            )
            conversation = await AgentConversation.open(
                runtime=runtime,
                store=self.store,
                cwd=selected_config.cwd,
                workspace_identity=FilesystemWorkspaceIdentity(),
                resume_id=resume_id,
                project_memory_extraction=(
                    BoundProjectMemoryExtractionScheduler(
                        self.project_memory_extractions,
                        provider,
                    )
                    if project_memory_scope is not None
                    else None
                ),
            )
            binding_capabilities = SubagentCapabilitySet.from_runtime(
                tool_names=profile_binding.bound_tool_names,
                provider_tool_names=tuple(
                    name
                    for name in selected_config.provider.builtin_tools
                    if name in profile_binding.bound_provider_tool_names
                ),
                mcp_tool_names=tuple(
                    tool.definition.name
                    for tool in (*additional_tools, *configured_mcp_tools)
                    if tool.definition.name in profile_binding.bound_tool_names
                ),
                cwd=selected_config.cwd,
                additional_workspace_roots=constraints.additional_workspace_roots,
                sandbox_profile=selected_config.sandbox_profile,
                enable_background_tasks=constraints.enable_background_tasks,
                max_steps=selected_execution_budget.max_model_calls,
            )
            if (
                capabilities is not None
                and binding_capabilities != capabilities
                and (
                    effective_profile.role is not AgentRole.MAIN
                    or not binding_capabilities.is_subset_of(capabilities)
                )
            ):
                raise ConfigurationError(
                    "child binding capabilities exceed their parent capability metadata"
                )
            if subagent_tool_controller is not None:
                subagent_tool_controller.bind_parent_capabilities(binding_capabilities)

            async def close_binding_resources() -> None:
                self._lsp_services.discard(lsp_service)
                self._binding_scopes.discard(resource_scope)
                await _shutdown_binding_resources(
                    interactive_terminals=interactive_terminals,
                    mcp_collections=mcp_collections,
                    lsp_service=lsp_service,
                    task_scope=task_scope,
                    shield=False,
                )

            resource_scope = ConversationBindingResourceScope(close_binding_resources)
            binding = ConversationBinding(
                runner=conversation,
                provider=provider,
                background_tasks=task_scope,
                capabilities=binding_capabilities,
                interactive_terminals=interactive_terminals,
                resource_scope=resource_scope,
                workspace_root=selected_config.cwd,
                runtime_web_capabilities=web_search_inspection,
                effective_agent_binding=profile_binding,
            )
            self._binding_scopes.add(resource_scope)
            return binding
        except BaseException:
            self._lsp_services.discard(lsp_service)
            await _shutdown_binding_resources(
                interactive_terminals=interactive_terminals,
                mcp_collections=mcp_collections,
                lsp_service=lsp_service,
                task_scope=task_scope,
                shield=True,
            )
            raise

    async def config_for_session_resume(
        self: CompositionRootMixin,
        session_id: str,
    ) -> AppConfig:
        """Select a safe application configuration for a persisted session."""

        if self._closed:
            raise RuntimeError("application composition is closed")
        summary = await self.session_summary_queries.get_session_summary(
            GetSessionSummaryRequest(session_id)
        )
        if not workspaces_match(summary.cwd, self.config.cwd):
            raise ConfigurationError("session does not belong to the application workspace")
        if (
            summary.sandbox_profile is not None
            and summary.sandbox_profile is not self.config.sandbox_profile
        ):
            raise ConfigurationError("session sandbox profile does not match the active profile")

        if summary.provider in self.config.providers:
            import neuro_code.application.ports.configuration as configuration_ports

            selected = configuration_ports.override_provider(
                self.config,
                provider=summary.provider,
                model=summary.model,
            )
        elif summary.context_affinity is None:
            selected = self.config
        else:
            raise ConfigurationError("session provider profile is unavailable")

        if (
            summary.context_affinity is not None
            and selected.provider.context_affinity != summary.context_affinity
        ):
            raise ConfigurationError("session provider affinity is unavailable")
        return selected


__all__ = ["CompositionBindingMixin"]
