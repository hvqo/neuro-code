"""Conversation binding construction owned by bootstrap.

会话绑定构造的组合根 owner.

This module assembles one binding's provider, tools, process sandbox, LSP
service, permissions, runtime, and conversation.  The binding resource scope
remains the cleanup authority for resources opened here.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Collection, Sequence
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import cast

from neuro_code.application.agents.binding import tool_capability
from neuro_code.application.agents.composition import bind_agent_profile
from neuro_code.application.agents.profiles import (
    MAIN_AGENT_PROFILE,
)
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
from neuro_code.application.ports.background_tasks import (
    BackgroundTaskManager,
)
from neuro_code.application.ports.client_filesystem import ClientFileSystem
from neuro_code.application.ports.client_terminal import ClientTerminal
from neuro_code.application.ports.configuration import AppConfig, ProviderProfile
from neuro_code.application.ports.git_inspection import GitInspectionApplication
from neuro_code.application.ports.model import (
    CapabilityStatus,
    ModelCapability,
    ModelCapabilitySet,
    ModelProvider,
)
from neuro_code.application.ports.routing import ModelRoute, RuntimeRole
from neuro_code.application.ports.runtime_capabilities import (
    RuntimeSearchProviderOption,
    RuntimeWebCapabilityInspection,
    WebSearchAvailability,
    WebSearchUnavailableReason,
)
from neuro_code.application.ports.sandbox import LocalProcessSandbox
from neuro_code.application.ports.tools import Tool, ToolContext
from neuro_code.application.ports.user_interaction import UserInteractionPort
from neuro_code.application.ports.web_fetch import (
    WebFetchExecutionPath,
    WebFetchMode,
    resolve_web_fetch_path,
)
from neuro_code.application.ports.web_search import (
    WebSearchExecutionPath,
    WebSearchMode,
    WebSearchRouteKind,
    resolve_web_search_path,
)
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
from neuro_code.application.sessions.summary import (
    GetSessionSummaryRequest,
)
from neuro_code.application.sessions.terminal_sessions import LocalInteractiveTerminalManager
from neuro_code.application.sessions.working_set import SessionWorkingSetApplicationService
from neuro_code.application.web_fetch.service import WebFetchService
from neuro_code.application.web_search.service import WebSearchService
from neuro_code.application.workflows.subagent_capabilities import SubagentCapabilitySet
from neuro_code.bootstrap.composition_contracts import CompositionRootMixin
from neuro_code.bootstrap.subagent import BoundSubagentToolController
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
from neuro_code.infrastructure.providers.hosted_web_search import (
    RoutedHostedWebSearchBackend,
    RoutedWebSearchBackendResolver,
)
from neuro_code.infrastructure.tools.registry import ToolRegistry, default_tool_registry
from neuro_code.infrastructure.tools.web_fetch import WebFetchTool
from neuro_code.infrastructure.tools.web_search import WebSearchTool
from neuro_code.infrastructure.tools.workspace_diff import WorkspaceMutationJournal
from neuro_code.infrastructure.web_fetch.local import LocalWebFetcher
from neuro_code.infrastructure.web_search.brave import BraveWebSearchBackend
from neuro_code.infrastructure.workspace.changes import MultiRootWorkspaceChangeObserver
from neuro_code.infrastructure.workspace.paths import (
    FilesystemWorkspaceIdentity,
    FilesystemWorkspacePathResolver,
    workspaces_match,
)
from neuro_code.shared.errors import ConfigurationError


def _without_main_inline_web_search(config: AppConfig) -> AppConfig:
    """Disable only MAIN hosted search for explicit sidecar/disabled modes."""

    route = config.main_route
    names = {route.provider_profile, *route.fallback_profiles}
    profiles = dict(config.providers)
    for name in names:
        profile = profiles.get(name)
        if profile is None or not ({"web_search", "google_search"} & set(profile.builtin_tools)):
            continue
        profiles[name] = replace(
            profile,
            builtin_tools=tuple(
                tool_name
                for tool_name in profile.builtin_tools
                if tool_name not in {"web_search", "google_search"}
            ),
        )
    return replace(config, providers=profiles)


def _without_main_inline_web_fetch(config: AppConfig) -> AppConfig:
    """Disable only MAIN hosted fetch tools for local/disabled modes."""

    route = config.main_route
    names = {route.provider_profile, *route.fallback_profiles}
    profiles = dict(config.providers)
    for name in names:
        profile = profiles.get(name)
        if profile is None or not ({"web_fetch", "url_context"} & set(profile.builtin_tools)):
            continue
        profiles[name] = replace(
            profile,
            builtin_tools=tuple(
                tool_name
                for tool_name in profile.builtin_tools
                if tool_name not in {"web_fetch", "url_context"}
            ),
        )
    return replace(config, providers=profiles)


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
    profiles: dict[str, ProviderProfile] = {}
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
            else replace(
                provider,
                builtin_tools=enabled,
            )
        )
    return replace(config, providers=profiles)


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


def _profile_has_search_credentials(profile: ProviderProfile) -> bool:
    """Check an already configured profile without exposing credential data."""

    if not profile.available:
        return False
    try:
        profile.api_key(os.environ)
    except ConfigurationError:
        return False
    return True


def _automatic_search_route(config: AppConfig) -> ModelRoute | None:
    """Pick the first executable, trusted hosted-search profile deterministically."""

    resolver = RoutedWebSearchBackendResolver(config)
    main_profiles = {config.main_route.provider_profile, *config.main_route.fallback_profiles}
    candidates = tuple(
        sorted(
            config.providers.values(), key=lambda profile: (profile.name.casefold(), profile.name)
        )
    )
    for profile in candidates:
        if profile.name in main_profiles:
            continue
        if not _profile_has_search_credentials(profile):
            continue
        route = ModelRoute(RuntimeRole.WEB_SEARCH, profile.name, profile.model)
        if resolver.resolve(route) is not None:
            return route
    return None


def _available_search_provider_options(
    config: AppConfig,
    *,
    allowed: bool,
) -> tuple[RuntimeSearchProviderOption, ...]:
    """Project only credentialed profiles with a trusted executable Search backend."""

    if not allowed:
        return ()
    resolver = RoutedWebSearchBackendResolver(config)
    options: list[RuntimeSearchProviderOption] = []
    for profile in sorted(
        config.providers.values(), key=lambda item: (item.name.casefold(), item.name)
    ):
        if not _profile_has_search_credentials(profile):
            continue
        route = ModelRoute(RuntimeRole.WEB_SEARCH, profile.name, profile.model)
        if resolver.resolve(route) is None:
            continue
        options.append(RuntimeSearchProviderOption(profile.name, profile.model))
        if len(options) >= 64:
            break
    return tuple(options)


def _credentialed_search_route(config: AppConfig, route: ModelRoute) -> ModelRoute | None:
    """Keep configured route order while excluding profiles without usable credentials."""

    candidates = tuple(
        name
        for name in (route.provider_profile, *route.fallback_profiles)
        if (profile := config.providers.get(name)) is not None
        and _profile_has_search_credentials(profile)
    )
    if not candidates:
        return None
    primary = candidates[0]
    model = route.model if primary == route.provider_profile else config.providers[primary].model
    return ModelRoute(
        role=RuntimeRole.WEB_SEARCH,
        provider_profile=primary,
        model=model,
        fallback_profiles=candidates[1:],
    )


def _main_request_budget_metadata(
    config: AppConfig,
    *,
    failover: bool,
) -> tuple[ProviderContextWindow | None, int | None]:
    """Resolve conservative request-budget metadata for the MAIN route.

    A failover chain is represented as known only when every eligible candidate
    has a configured context window.  Its capacity is the minimum candidate
    capacity, while the output reserve is the maximum configured reserve.  A
    route-level model override invalidates the primary profile's context
    metadata because that value belongs to the profile's original model.

    为 MAIN 路由解析保守的请求预算元数据。

    只有所有可用故障转移候选都配置了上下文窗口时, 故障转移链才会被视为已知; 容量取候选中的最小值, 输出保留取配置中的最大值。
    路由级模型覆盖会使主 Profile 原有的上下文元数据失效, 因为该元数据属于 Profile 的原模型。
    """

    route = config.main_route
    profile_names = tuple(dict.fromkeys((route.provider_profile, *route.fallback_profiles)))
    profiles = tuple(config.providers[name] for name in profile_names)
    if not profiles:
        raise ConfigurationError("MAIN route must contain at least one provider profile")

    context_capacities: list[int | None] = []
    for index, profile in enumerate(profiles):
        context_capacities.append(
            profile.context_window_tokens if index != 0 or profile.model == route.model else None
        )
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


class CompositionBindingMixin(CompositionRootMixin):
    """Assemble a conversation binding and its per-binding resources."""

    def create_local_process_sandbox(
        self: CompositionRootMixin,
        *,
        config: AppConfig | None = None,
    ) -> LocalProcessSandbox:
        """Create a composition-owned local process launcher for one config.

        Bootstrap adapters use this narrow factory when a session-scoped
        process, such as an ACP stdio MCP server, starts outside a conversation
        binding.  The launcher is still selected by the same composition path
        as Bash and background tasks.

        为一个配置创建由组合根拥有的本地进程启动器. Bootstrap 适配器在会话范围进程
        (例如 ACP stdio MCP server) 不属于 conversation binding 时使用该工厂.
        启动器仍由与 Bash 和后台任务相同的组合路径选择.
        """

        selected_config = config or self.config
        return self._local_process_sandbox_factory(
            selected_config.sandbox_profile,
            selected_config.cwd,
            selected_config.state_dir,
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
        enable_local_attached_terminals: bool = False,
        enable_configured_mcp: bool = True,
        inherited_permission_rules: Sequence[PermissionRule] = (),
    ) -> ConversationBinding:
        if self._closed:
            raise RuntimeError("application composition is closed")
        selected_config = config or self.config
        # A capability manifest is an upper bound, not a reliable role label:
        # callers also use it to describe constrained Main bindings. Explicit
        # subagent factories select Explorer/Worker profiles at their boundary.
        effective_profile = agent_profile or MAIN_AGENT_PROFILE
        if not isinstance(effective_profile, AgentProfile):
            raise ConfigurationError("Agent profile must be canonical")
        if effective_profile.model_policy.selection.value == "role_route":
            raise ConfigurationError("role-specific Agent model routes are not available in V1")
        if effective_profile.role.value == "main":
            agent_application_capabilities = frozenset(
                {*agent_application_capabilities, AgentCapability.EXTENSION_INVOKE}
            )
        selected_config = _restrict_provider_tools_for_profile(
            selected_config,
            effective_profile,
            agent_profile_override,
        )
        effective_reasoning_effort = reasoning_effort or self.settings.reasoning_effort
        if capabilities is not None:
            if not isinstance(capabilities, SubagentCapabilitySet):
                raise ConfigurationError("child capabilities must be canonical")
            if selected_config.cwd != capabilities.cwd:
                raise ConfigurationError("child capability cwd does not match child config")
            if selected_config.sandbox_profile is not capabilities.sandbox_profile:
                raise ConfigurationError("child capability sandbox does not match child config")
            if max_steps is not None and max_steps != capabilities.max_steps:
                raise ConfigurationError("child max_steps conflicts with capability budget")
            if allowed_tool_names is not None and frozenset(allowed_tool_names) != (
                capabilities.allowed_tool_names
            ):
                raise ConfigurationError("raw tool allowlist conflicts with child capability")
            if enable_background_tasks is not None and (
                enable_background_tasks is not capabilities.background_tasks
            ):
                raise ConfigurationError("raw background-task flag conflicts with child capability")
            expected_additional_roots = capabilities.workspace_roots[1:]
            if (
                additional_workspace_roots
                and tuple(
                    path.expanduser().resolve(strict=False) for path in additional_workspace_roots
                )
                != expected_additional_roots
            ):
                raise ConfigurationError("raw workspace roots conflict with child capability")
            max_steps = capabilities.max_steps
            allowed_tool_names = capabilities.allowed_tool_names
            additional_workspace_roots = expected_additional_roots
            enable_background_tasks = capabilities.background_tasks
        elif enable_background_tasks is None:
            enable_background_tasks = True
        assert enable_background_tasks is not None
        selected_execution_budget = (
            self.settings.execution_budget
            if max_steps is None
            else ExecutionBudgetPolicy.from_max_steps(max_steps)
        )
        git_inspection: GitInspectionApplication | None = None
        if (
            client_file_system is None
            and capabilities is None
            and normal_requirements_enabled
            and (allowed_tool_names is None or "git_inspect" in allowed_tool_names)
        ):
            git_inspection = self.create_git_inspection_service(config=selected_config)

        approval_service = ToolApprovalService(approver) if approver is not None else None
        persisted_rules: tuple[PermissionRule, ...] = ()
        if self.settings.permission_rules_path is not None:
            try:
                persisted_rules = PermissionRuleStore(self.settings.permission_rules_path).load()
            except ValueError as error:
                raise ConfigurationError(str(error)) from error
        permissions = PermissionManager(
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
        selected_config = _restrict_provider_tools_for_profile(
            selected_config,
            effective_profile,
            agent_profile_override,
            permissions,
        )

        precreated_local_process_sandbox: LocalProcessSandbox | None = None
        interactive_terminals: LocalInteractiveTerminalManager | None = None
        if enable_local_attached_terminals and client_terminal is None:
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
                protected_environment_variables=(selected_config.protected_environment_variables),
            )

        # Validate collisions before opening the binding-owned background scope.
        # Tool construction is pure wiring, so this preserves the existing
        # cleanup guarantee when an additional tool conflicts with a built-in.
        session_item_query = SessionItemQueryService(
            self.store,
            redaction_values=selected_config.redaction_values(os.environ),
        )
        session_working_set = SessionWorkingSetApplicationService(
            self.store,
            redaction_values=selected_config.redaction_values(os.environ),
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
            and (allowed_tool_names is None or "subagent" in allowed_tool_names)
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
        preview_tools = default_tool_registry(
            selected_config.sandbox_profile,
            enable_background_tasks=enable_background_tasks,
            allowed_tool_names=allowed_tool_names,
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
        for tool in additional_tools:
            if allowed_tool_names is not None and tool.definition.name not in allowed_tool_names:
                raise ConfigurationError(
                    f"tool {tool.definition.name!r} is outside the selected capability set"
                )
            preview_tools.register_external(tool)
        has_enabled_lsp = any(
            profile.enabled for profile in selected_config.language_servers.values()
        )
        if has_enabled_lsp and any(tool.definition.name == "lsp" for tool in additional_tools):
            raise ConfigurationError("duplicate or reserved tool name: 'lsp'")
        if selected_config.web_fetch_mode is not WebFetchMode.DISABLED and any(
            tool.definition.name == "web_fetch" for tool in additional_tools
        ):
            raise ConfigurationError("duplicate or reserved tool name: 'web_fetch'")
        if selected_config.web_search_mode is WebSearchMode.SIDECAR and any(
            tool.definition.name == "web_search" for tool in additional_tools
        ):
            raise ConfigurationError("duplicate or reserved tool name: 'web_search'")

        async def prepare_provider_and_tools() -> tuple[
            BackgroundTaskManager,
            ModelProvider,
            ToolRegistry,
            LocalProcessSandbox,
            LanguageServerManager,
            RuntimeWebCapabilityInspection,
            tuple[McpStdioToolCollection | McpHttpToolCollection, ...],
            tuple[Tool, ...],
        ]:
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
                additional_workspace_roots=tuple(additional_workspace_roots),
                redaction_values=selected_config.redaction_values(os.environ),
            )
            task_scope = self.background_tasks.open_scope(
                local_process_sandbox=local_process_sandbox,
            )
            mcp_collections: list[McpStdioToolCollection | McpHttpToolCollection] = []
            configured_mcp_tools: list[Tool] = []
            try:
                provider_config = selected_config
                if selected_config.web_search_mode in {
                    WebSearchMode.DISABLED,
                    WebSearchMode.SIDECAR,
                }:
                    provider_config = _without_main_inline_web_search(selected_config)
                if selected_config.web_fetch_mode in {
                    WebFetchMode.DISABLED,
                    WebFetchMode.LOCAL,
                }:
                    provider_config = _without_main_inline_web_fetch(provider_config)
                provider = self._provider_factory(provider_config, self.settings.failover)
                provider_capabilities = getattr(
                    provider,
                    "capabilities",
                    ModelCapabilitySet.all_unknown(),
                )
                inline_fetch_supported = (
                    isinstance(provider_capabilities, ModelCapabilitySet)
                    and provider_capabilities.status(ModelCapability.HOSTED_WEB_FETCH)
                    is CapabilityStatus.SUPPORTED
                )
                fetch_path = resolve_web_fetch_path(
                    selected_config.web_fetch_mode,
                    inline_supported=inline_fetch_supported,
                )
                if fetch_path is WebFetchExecutionPath.UNAVAILABLE:
                    raise ConfigurationError(
                        "inline web fetch was explicitly requested but MAIN does not have "
                        "an explicitly supported hosted-fetch capability"
                    )
                if (
                    fetch_path is WebFetchExecutionPath.LOCAL
                    and selected_config.web_fetch_mode is WebFetchMode.AUTO
                ):
                    provider_config = _without_main_inline_web_fetch(provider_config)
                    provider = self._provider_factory(provider_config, self.settings.failover)
                    provider_capabilities = getattr(
                        provider,
                        "capabilities",
                        ModelCapabilitySet.all_unknown(),
                    )
                client_tool_names = tuple(
                    name
                    for name in preview_tools.names()
                    if name not in {"web_search", "google_search", "url_context"}
                )
                if fetch_path is WebFetchExecutionPath.LOCAL and (
                    allowed_tool_names is None or "web_fetch" in allowed_tool_names
                ):
                    client_tool_names += ("web_fetch",)
                search_allowed = allowed_tool_names is None or "web_search" in allowed_tool_names
                inline_supported = (
                    provider_capabilities.supports(ModelCapability.HOSTED_WEB_SEARCH)
                    and search_allowed
                    and (
                        not client_tool_names
                        or provider_capabilities.supports(
                            ModelCapability.MIXED_HOSTED_AND_CLIENT_TOOLS
                        )
                    )
                    if isinstance(provider_capabilities, ModelCapabilitySet)
                    else False
                )
                search_config = selected_config
                explicit_search_route = selected_config.web_search_route
                search_route = explicit_search_route
                if (
                    selected_config.web_search_mode is WebSearchMode.AUTO
                    and not inline_supported
                    and search_allowed
                    and search_route is None
                ):
                    search_route = _automatic_search_route(selected_config)
                    if search_route is not None:
                        search_config = replace(
                            selected_config,
                            routes={
                                **selected_config.routes,
                                RuntimeRole.WEB_SEARCH: search_route,
                            },
                        )
                search_resolver = RoutedWebSearchBackendResolver(search_config)
                search_providers = _available_search_provider_options(
                    selected_config,
                    allowed=search_allowed,
                )
                search_api_backend: BraveWebSearchBackend | None = None
                if selected_config.search_api_key is not None:
                    with suppress(ValueError):
                        search_api_backend = BraveWebSearchBackend(selected_config.search_api_key)
                sidecar_candidates = []
                main_route = selected_config.main_route
                search_route_names = (
                    set()
                    if search_route is None
                    else {search_route.provider_profile, *search_route.fallback_profiles}
                )
                if (
                    search_allowed
                    and selected_config.web_search_mode
                    not in {WebSearchMode.DISABLED, WebSearchMode.INLINE}
                    and not inline_supported
                    and main_route.provider_profile not in search_route_names
                    and _profile_has_search_credentials(
                        selected_config.providers[main_route.provider_profile]
                    )
                ):
                    main_search_backend = search_resolver.resolve_provider_adapter(
                        main_route.provider_profile,
                        model=main_route.model,
                    )
                    if main_search_backend is not None:
                        sidecar_candidates.append(main_search_backend)
                credentialed_search_route = (
                    _credentialed_search_route(search_config, search_route)
                    if search_route is not None
                    else None
                )
                if credentialed_search_route is not None:
                    configured_search_backend = search_resolver.resolve(credentialed_search_route)
                    if configured_search_backend is not None:
                        sidecar_candidates.append(configured_search_backend)
                sidecar_available = bool(sidecar_candidates)
                use_brave_fallback = (
                    search_api_backend is not None
                    and search_allowed
                    and selected_config.web_search_mode
                    not in {WebSearchMode.DISABLED, WebSearchMode.INLINE}
                )
                execution_path = resolve_web_search_path(
                    selected_config.web_search_mode,
                    inline_supported=inline_supported,
                    sidecar_available=sidecar_available and search_allowed,
                    search_api_available=use_brave_fallback,
                )
                if (
                    selected_config.web_search_mode is WebSearchMode.INLINE
                    and execution_path is WebSearchExecutionPath.UNAVAILABLE
                ):
                    raise ConfigurationError(
                        "inline web search was explicitly requested but MAIN does not have "
                        "an explicitly supported hosted-search capability"
                    )
                search_backend = None
                if execution_path in {
                    WebSearchExecutionPath.SIDECAR_HOSTED,
                    WebSearchExecutionPath.SEARCH_API,
                }:
                    search_candidates = list(sidecar_candidates)
                    if use_brave_fallback and search_api_backend is not None:
                        search_candidates.append(search_api_backend)
                    if search_candidates:
                        search_backend = RoutedHostedWebSearchBackend(search_candidates)
                if (
                    selected_config.web_search_mode is WebSearchMode.AUTO
                    and execution_path is not WebSearchExecutionPath.INLINE_HOSTED
                    and any(
                        tool_name in {"web_search", "google_search"}
                        for profile_name in {
                            selected_config.main_route.provider_profile,
                            *selected_config.main_route.fallback_profiles,
                        }
                        for tool_name in selected_config.providers[profile_name].builtin_tools
                    )
                ):
                    # AUTO may discover too late that the MAIN model cannot
                    # combine its hosted tool with the local client tools. In
                    # that case the route has already resolved to a sidecar
                    # (or unavailable), so rebuild the provider without the
                    # inline hosted tool instead of exposing both paths.
                    provider_config = _without_main_inline_web_search(search_config)
                    if fetch_path is not WebFetchExecutionPath.INLINE_HOSTED:
                        provider_config = _without_main_inline_web_fetch(provider_config)
                    provider = self._provider_factory(provider_config, self.settings.failover)
                    provider_capabilities = getattr(
                        provider,
                        "capabilities",
                        ModelCapabilitySet.all_unknown(),
                    )
                tools = default_tool_registry(
                    selected_config.sandbox_profile,
                    enable_background_tasks=enable_background_tasks,
                    allowed_tool_names=allowed_tool_names,
                    client_file_system=client_file_system,
                    client_terminal=client_terminal,
                    interactive_terminals=interactive_terminals,
                    user_interaction=user_interaction,
                    lsp_service=lsp_service if has_enabled_lsp else None,
                    git_inspection=git_inspection,
                    session_item_query=session_item_query,
                    session_working_set=session_working_set,
                    context_rollover=session_context_rollover,
                    project_memory_recall=project_memory_recall,
                    project_memory_scope=project_memory_scope,
                    subagent_controller=subagent_tool_controller,
                )
                if fetch_path is WebFetchExecutionPath.LOCAL and (
                    allowed_tool_names is None or "web_fetch" in allowed_tool_names
                ):
                    tools.register(
                        WebFetchTool(
                            WebFetchService(
                                LocalWebFetcher(
                                    redaction_values=selected_config.redaction_values(os.environ),
                                ),
                                redaction_values=selected_config.redaction_values(os.environ),
                            )
                        )
                    )
                if (
                    execution_path
                    in {
                        WebSearchExecutionPath.SIDECAR_HOSTED,
                        WebSearchExecutionPath.SEARCH_API,
                    }
                    and search_allowed
                ):
                    if search_backend is None:
                        raise RuntimeError("resolved Web Search path has no executable backend")
                    tools.register(
                        WebSearchTool(
                            WebSearchService(
                                search_config,
                                search_resolver,
                                direct_backend=search_backend,
                                redaction_values=search_config.redaction_values(os.environ),
                            )
                        )
                    )
                if execution_path is WebSearchExecutionPath.DISABLED:
                    web_search_inspection = RuntimeWebCapabilityInspection(
                        WebSearchAvailability.DISABLED,
                        WebSearchExecutionPath.DISABLED,
                        fetch_path=fetch_path,
                        search_providers=search_providers,
                    )
                elif execution_path is WebSearchExecutionPath.UNAVAILABLE:
                    reason = (
                        WebSearchUnavailableReason.TOOL_NOT_ALLOWED
                        if not search_allowed
                        else WebSearchUnavailableReason.MAIN_CAPABILITY_UNSUPPORTED
                        if selected_config.web_search_mode is WebSearchMode.INLINE
                        else WebSearchUnavailableReason.CONFIGURED_ROUTE_UNAVAILABLE
                        if explicit_search_route is not None
                        else WebSearchUnavailableReason.NO_COMPATIBLE_PROVIDER
                    )
                    web_search_inspection = RuntimeWebCapabilityInspection(
                        WebSearchAvailability.UNAVAILABLE,
                        WebSearchExecutionPath.UNAVAILABLE,
                        reason,
                        fetch_path=fetch_path,
                        search_providers=search_providers,
                    )
                else:
                    search_profile_name: str | None
                    route_kind = WebSearchRouteKind.NATIVE
                    search_fallback = None
                    if execution_path is WebSearchExecutionPath.SEARCH_API:
                        if sidecar_candidates:
                            if search_backend is None:
                                raise RuntimeError(
                                    "resolved Search Router path has no executable backend"
                                )
                            search_profile_name = search_backend.provider_profile
                            search_model_name = search_backend.model
                            route_kind = getattr(
                                search_backend,
                                "route_kind",
                                WebSearchRouteKind.NATIVE,
                            )
                            search_fallback = "Brave Search"
                        else:
                            search_profile_name = "Brave Search"
                            search_model_name = BraveWebSearchBackend.model
                            route_kind = WebSearchRouteKind.EXTERNAL_FALLBACK
                    elif execution_path is WebSearchExecutionPath.SIDECAR_HOSTED:
                        if search_backend is None:
                            raise RuntimeError("resolved sidecar path has no executable backend")
                        search_profile_name = search_backend.provider_profile
                        search_model_name = search_backend.model
                        route_kind = getattr(
                            search_backend,
                            "route_kind",
                            WebSearchRouteKind.NATIVE,
                        )
                        if use_brave_fallback:
                            search_fallback = "Brave Search"
                    else:
                        active_search_route = search_config.main_route
                        search_profile_name = active_search_route.provider_profile
                        search_model_name = active_search_route.model
                        route_kind = WebSearchRouteKind.NATIVE
                    web_search_inspection = RuntimeWebCapabilityInspection(
                        WebSearchAvailability.AVAILABLE,
                        execution_path,
                        search_profile=search_profile_name,
                        search_model=search_model_name,
                        search_route_kind=route_kind,
                        search_fallback=search_fallback,
                        fetch_path=fetch_path,
                        search_providers=search_providers,
                    )
                for tool in additional_tools:
                    if (
                        allowed_tool_names is not None
                        and tool.definition.name not in allowed_tool_names
                    ):
                        raise ConfigurationError(
                            f"tool {tool.definition.name!r} is outside the selected capability set"
                        )
                    tools.register_external(tool)
                if enable_configured_mcp and capabilities is None and selected_config.mcp_servers:
                    enabled_mcp_profiles = tuple(
                        profile
                        for profile in selected_config.mcp_servers.values()
                        if profile.enabled
                    )
                    stdio_configs = tuple(
                        McpStdioServerConfig(
                            name=profile.name,
                            command=profile.command[0],
                            args=profile.command[1:],
                            env=tuple(profile.environment.items()),
                            namespace_tools=profile.namespace_tools,
                        )
                        for profile in enabled_mcp_profiles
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
                        for profile in enabled_mcp_profiles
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
                            configured_mcp_tools.extend(stdio_collection.tools)
                        if http_configs:
                            http_collection = await McpHttpToolCollection.open(
                                http_configs,
                                explicit_redactions=explicit_redactions,
                            )
                            mcp_collections.append(http_collection)
                            configured_mcp_tools.extend(http_collection.tools)
                    except (McpStdioError, McpHttpError) as error:
                        raise ConfigurationError(
                            f"failed to initialize configured MCP servers: {error.reason}"
                        ) from error
                    registered_mcp_tools: list[Tool] = []
                    for mcp_tool in configured_mcp_tools:
                        if (
                            allowed_tool_names is not None
                            and mcp_tool.definition.name not in allowed_tool_names
                        ):
                            continue
                        tools.register_external(mcp_tool)
                        registered_mcp_tools.append(mcp_tool)
                    configured_mcp_tools = registered_mcp_tools
                    if configured_mcp_tools:
                        permissions.replace_rules(
                            (
                                *permissions.rules,
                                *(
                                    PermissionRule(PermissionEffect.ASK, tool.definition.name)
                                    for tool in configured_mcp_tools
                                ),
                            )
                        )
                return (
                    task_scope,
                    provider,
                    tools,
                    local_process_sandbox,
                    lsp_service,
                    web_search_inspection,
                    tuple(mcp_collections),
                    tuple(configured_mcp_tools),
                )
            except BaseException:
                if mcp_collections:
                    await asyncio.shield(
                        asyncio.gather(
                            *(collection.close() for collection in reversed(mcp_collections)),
                            return_exceptions=True,
                        )
                    )
                await asyncio.shield(lsp_service.close())
                await asyncio.shield(task_scope.shutdown())
                raise

        (
            task_scope,
            provider,
            tools,
            local_process_sandbox,
            lsp_service,
            web_search_inspection,
            mcp_collections,
            configured_mcp_tools,
        ) = await prepare_provider_and_tools()
        self._lsp_services.add(lsp_service)
        try:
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
            compaction_gate = ContextCompactionRuntimeGate(
                ContextCompactionTriggerService(
                    compaction_persistence, planner=ContextCompactionPlanner(compaction_policy)
                )
            )
            # Build a per-binding instruction tracker that re-discovers
            # AGENTS.md files from the workspace root toward the current
            # focus directory.  File-access tools call ``check_path()`` to
            # move the target deeper, enabling deep-directory AGENTS.md
            # discovery.  The ``instruction_provider`` closure reads the
            # tracker's current result before each model step, so file
            # content changes take effect on the next turn without a restart.
            tracker = InstructionTracker(
                discovery=self._instruction_discovery,
                workspace_root=selected_config.cwd,
                initial_target=selected_config.cwd,
            )

            def instruction_provider() -> InstructionDiscoveryResult | None:
                return tracker.model_context_result()

            # Build a per-binding skill tracker that re-discovers SKILL.md
            # files from the workspace's skills directories.  Like the
            # instruction tracker, the skill tracker maintains a moving
            # target that shifts as tools access different paths.  Discovery
            # walks upward from the target to the workspace root (inclusive),
            # finding skills at any depth.  The ``skill_provider`` closure
            # reads the tracker's current result before each model step, so
            # skill file changes take effect on the next turn without a
            # restart.
            skill_tracker = SkillTracker(
                discovery=self._skill_discovery,
                workspace_root=selected_config.cwd,
                initial_target=selected_config.cwd,
            )

            def skill_provider() -> SkillDiscoveryResult | None:
                return skill_tracker.current_result()

            lsp_service.set_visibility_policy(permissions)
            workspace_change_observer = self._workspace_change_observer_factory()
            if additional_workspace_roots:
                workspace_change_observer = MultiRootWorkspaceChangeObserver(
                    workspace_change_observer,
                    additional_workspace_roots,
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
                application_capabilities=agent_application_capabilities,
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
                    additional_workspace_roots=tuple(additional_workspace_roots),
                    sandbox_profile=selected_config.sandbox_profile,
                    local_process_sandbox=local_process_sandbox,
                    protected_environment_variables=(
                        selected_config.protected_environment_variables
                    ),
                    redaction_values=selected_config.redaction_values(os.environ),
                    background_tasks=task_scope if enable_background_tasks else None,
                    instruction_tracker=tracker,
                    skill_tracker=skill_tracker,
                    client_file_system=client_file_system,
                    client_terminal=client_terminal,
                    interactive_terminals=interactive_terminals,
                    output_artifact_store=FileToolOutputArtifactStore(
                        selected_config.state_dir / "tool-output",
                        redaction_values=selected_config.redaction_values(os.environ),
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
                    if max_steps is None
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
                additional_workspace_roots=additional_workspace_roots,
                sandbox_profile=selected_config.sandbox_profile,
                enable_background_tasks=enable_background_tasks,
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
                terminal_error: BaseException | None = None
                if interactive_terminals is not None:
                    try:
                        await interactive_terminals.shutdown()
                    except BaseException as error:
                        terminal_error = error
                try:
                    if mcp_collections:
                        await asyncio.gather(
                            *(collection.close() for collection in reversed(mcp_collections)),
                            return_exceptions=True,
                        )
                finally:
                    try:
                        await lsp_service.close()
                    finally:
                        await task_scope.shutdown()
                if terminal_error is not None:
                    raise terminal_error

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
            try:
                if interactive_terminals is not None:
                    await asyncio.shield(interactive_terminals.shutdown())
            finally:
                try:
                    if mcp_collections:
                        await asyncio.shield(
                            asyncio.gather(
                                *(collection.close() for collection in reversed(mcp_collections)),
                                return_exceptions=True,
                            )
                        )
                finally:
                    try:
                        await asyncio.shield(lsp_service.close())
                    finally:
                        if task_scope is not None:
                            await asyncio.shield(task_scope.shutdown())
            raise

    async def config_for_session_resume(
        self: CompositionRootMixin,
        session_id: str,
    ) -> AppConfig:
        """Select a safe application configuration for a persisted session.

        为持久化会话选择安全的应用配置.
        """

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
