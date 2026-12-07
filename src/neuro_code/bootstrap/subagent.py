"""Composition-root assembly for the explicit read-only subagent runtime.

组合根负责组装显式只读子代理运行时.

The application workflow owns lifecycle and durable parent/child linkage.  This
module owns only concrete dependency assembly: a fresh provider, a fresh child
conversation, and a fixed read-only tool capability set.
应用工作流负责生命周期和持久父子链接. 本模块只负责具体依赖组装:全新 Provider、全新子会话和固定只读工具能力集合.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import replace
from typing import TYPE_CHECKING

from neuro_code.application.agents.profiles import (
    EXPLORER_AGENT_PROFILE,
)
from neuro_code.application.permissions.policy import PermissionRule
from neuro_code.application.ports.subagent import (
    DEFAULT_SUBAGENT_TOOL_STEPS,
    SubagentEventSink,
    SubagentToolRunResult,
)
from neuro_code.application.runtime.agent import AgentRunResult, EventSink
from neuro_code.application.sessions.binding import ConversationBinding
from neuro_code.application.workflows.subagent import (
    IsolatedSubagentRuntime,
    IsolatedSubagentRuntimeFactory,
    ReadOnlySubagentApplicationService,
    RunSubagentRequest,
)
from neuro_code.application.workflows.subagent_capabilities import (
    NetworkAccess,
    SubagentCapabilitySet,
)
from neuro_code.domain.conversation.prompt_continuity import ModelRequestSource
from neuro_code.shared.errors import ConfigurationError

if TYPE_CHECKING:
    from neuro_code.application.ports.configuration import AppConfig
    from neuro_code.bootstrap.composition_contracts import CompositionRootMixin


READ_ONLY_SUBAGENT_TOOL_NAMES = (
    "read_file",
    "read_files",
    "list_dir",
    "list_tree",
    "glob",
    "grep",
    "grep_many",
    "skill",
)


class _CompositionReadOnlySubagentRuntime:
    __slots__ = ("_binding", "_capability_fingerprint", "_child_session_id", "_closed")

    def __init__(
        self,
        binding: ConversationBinding,
        child_session_id: str,
        capabilities: SubagentCapabilitySet,
    ) -> None:
        if binding.capabilities != capabilities:
            raise ConfigurationError("child binding capability metadata is inconsistent")
        self._binding = binding
        self._capability_fingerprint = capabilities.fingerprint
        self._child_session_id = child_session_id
        self._closed = False

    @property
    def child_session_id(self) -> str:
        return self._child_session_id

    @property
    def capability_fingerprint(self) -> str:
        return self._capability_fingerprint

    async def run(
        self,
        prompt: str,
        *,
        sink: EventSink | None = None,
    ) -> AgentRunResult:
        if self._closed:
            raise ConfigurationError("read-only subagent runtime is closed")
        result = await self._binding.runner.run(
            prompt,
            sink=sink,
            model_request_source=ModelRequestSource.SUBAGENT,
        )
        if result.session_id != self._child_session_id:
            raise ConfigurationError("subagent runtime returned a different child session")
        return result

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._binding.close()


class CompositionReadOnlySubagentRuntimeFactory(IsolatedSubagentRuntimeFactory):
    """Create fresh child conversations with no write-capable tools."""

    __slots__ = ("_composition", "_inherited_permission_rules")

    def __init__(
        self,
        composition: CompositionRootMixin,
        *,
        inherited_permission_rules: Callable[[], Sequence[PermissionRule]] | None = None,
    ) -> None:
        self._composition = composition
        self._inherited_permission_rules = inherited_permission_rules

    def requested_capabilities(
        self,
        request: RunSubagentRequest,
        *,
        parent_capabilities: SubagentCapabilitySet,
    ) -> SubagentCapabilitySet:
        """Build a read-only request bounded by the actual parent manifest.

        ``READ_ONLY_SUBAGENT_TOOL_NAMES`` is only a request policy.  The
        workflow resolves it against the parent and global manifests before
        this factory is allowed to construct a binding.
        """

        if not isinstance(parent_capabilities, SubagentCapabilitySet):
            raise ConfigurationError("parent subagent capability metadata is required")
        tool_names = tuple(
            name
            for name in READ_ONLY_SUBAGENT_TOOL_NAMES
            if name in parent_capabilities.allowed_tool_names
        )
        return SubagentCapabilitySet.from_runtime(
            tool_names=tool_names,
            cwd=parent_capabilities.cwd,
            additional_workspace_roots=parent_capabilities.workspace_roots[1:],
            sandbox_profile=parent_capabilities.sandbox_profile,
            enable_background_tasks=False,
            max_steps=min(request.max_steps, parent_capabilities.max_steps),
        )

    async def create(
        self,
        request: RunSubagentRequest,
        *,
        parent_task_id: str,
        capabilities: SubagentCapabilitySet,
    ) -> IsolatedSubagentRuntime:
        if not parent_task_id:
            raise ValueError("parent task id must not be empty")
        if not isinstance(capabilities, SubagentCapabilitySet):
            raise ConfigurationError("child capabilities must be canonical")
        if (
            not capabilities.allowed_tool_names.issubset(READ_ONLY_SUBAGENT_TOOL_NAMES)
            or capabilities.filesystem_write
            or capabilities.bash
            or capabilities.terminal
            or capabilities.background_tasks
            or capabilities.mcp_tool_names
            or capabilities.mcp_server_names
            or capabilities.network_access is not NetworkAccess.NONE
        ):
            raise ConfigurationError("read-only subagent factory received an unsafe capability")
        selected_config = replace(
            _without_provider_builtin_tools(self._composition.config),
            cwd=capabilities.cwd,
            sandbox_profile=capabilities.sandbox_profile,
        )
        provider = selected_config.provider
        child_session_id = await self._composition.store.create_session(
            str(selected_config.cwd),
            provider.name,
            provider.model,
            provider.context_affinity,
            selected_config.sandbox_profile,
        )
        try:
            inherited_rules = (
                tuple(self._inherited_permission_rules())
                if self._inherited_permission_rules is not None
                else ()
            )
            if inherited_rules:
                binding = await self._composition.create_binding(
                    config=selected_config,
                    resume_id=child_session_id,
                    additional_workspace_roots=capabilities.workspace_roots[1:],
                    capabilities=capabilities,
                    agent_profile=EXPLORER_AGENT_PROFILE,
                    normal_requirements_enabled=False,
                    inherited_permission_rules=inherited_rules,
                )
            else:
                binding = await self._composition.create_binding(
                    config=selected_config,
                    resume_id=child_session_id,
                    additional_workspace_roots=capabilities.workspace_roots[1:],
                    capabilities=capabilities,
                    agent_profile=EXPLORER_AGENT_PROFILE,
                    normal_requirements_enabled=False,
                )
        except BaseException:
            with suppress(BaseException):
                await asyncio.shield(self._composition.store.delete_session(child_session_id))
            raise
        return _CompositionReadOnlySubagentRuntime(binding, child_session_id, capabilities)


class BoundSubagentToolController:
    """Adapt ``ReadOnlySubagentApplicationService`` to the built-in ``subagent`` tool.

    Captures the parent binding's immutable ``SubagentCapabilitySet`` once
    composition completes and fails closed if called before binding.
    """

    __slots__ = ("_parent_capabilities", "_service")

    def __init__(self, service: ReadOnlySubagentApplicationService) -> None:
        self._service = service
        self._parent_capabilities: SubagentCapabilitySet | None = None

    def bind_parent_capabilities(self, capabilities: SubagentCapabilitySet) -> None:
        if not isinstance(capabilities, SubagentCapabilitySet):
            raise ConfigurationError("parent subagent capability metadata must be canonical")
        if self._parent_capabilities is not None:
            raise ConfigurationError("parent subagent capabilities are already bound")
        self._parent_capabilities = capabilities

    async def run_subagent_tool(
        self,
        *,
        parent_session_id: str,
        prompt: str,
        focus_paths: tuple[str, ...] = (),
        max_steps: int = DEFAULT_SUBAGENT_TOOL_STEPS,
        sink: SubagentEventSink | None = None,
    ) -> SubagentToolRunResult:
        parent_capabilities = self._parent_capabilities
        if parent_capabilities is None:
            raise ConfigurationError("parent subagent capability metadata is unavailable")
        projection = await self._service.run_subagent(
            RunSubagentRequest(
                parent_session_id,
                prompt,
                max_steps=max_steps,
                focus_paths=focus_paths,
            ),
            parent_capabilities=parent_capabilities,
            sink=sink,
        )
        return SubagentToolRunResult(
            parent_session_id=projection.parent_session_id,
            task_id=projection.task_id,
            child_session_id=projection.child_session_id,
            status=projection.status,
            response=projection.response,
            steps=projection.steps,
            truncated=projection.truncated,
        )


def _without_provider_builtin_tools(config: AppConfig) -> AppConfig:
    providers = {
        name: replace(profile, builtin_tools=()) for name, profile in config.providers.items()
    }
    return replace(config, providers=providers)


__all__ = [
    "READ_ONLY_SUBAGENT_TOOL_NAMES",
    "BoundSubagentToolController",
    "CompositionReadOnlySubagentRuntimeFactory",
]
