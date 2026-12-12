"""Subagent capability and relationship composition owners.

子代理能力与关系的组合根 owner.

The application workflows own subagent execution and lifecycle policy.  This
module only constructs the concrete child runtime factories and bounded
application facades from the active composition.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence

from neuro_code.application.permissions.policy import PermissionRule
from neuro_code.application.ports.subagent import DEFAULT_SUBAGENT_CONCURRENCY
from neuro_code.application.sessions.subagent_lifecycle import (
    SubagentRelationshipLifecycleService,
)
from neuro_code.application.sessions.subagent_queries import SubagentRelationshipQueryService
from neuro_code.application.workflows.subagent import (
    MAX_SUBAGENT_RESULT_BYTES,
    IsolatedSubagentExecutionService,
    ReadOnlySubagentApplicationService,
    SubagentExecutionService,
    SubagentExecutorFactory,
)
from neuro_code.application.workflows.subagent_capabilities import (
    MAX_SUBAGENT_CAPABILITY_STEPS,
    SubagentCapabilitySet,
)
from neuro_code.bootstrap.composition_contracts import CompositionRootMixin
from neuro_code.bootstrap.subagent import CompositionReadOnlySubagentRuntimeFactory
from neuro_code.infrastructure.tools.registry import default_tool_registry
from neuro_code.shared.errors import ConfigurationError


class CompositionSubagentMixin(CompositionRootMixin):
    """Assemble bounded subagent runtimes and relationship facades."""

    def subagent_global_policy(
        self: CompositionRootMixin,
    ) -> SubagentCapabilitySet:
        """Return the one composition-owned child capability ceiling.

        The parent binding remains the primary authority.  This manifest is
        only the process-wide ceiling used by both the canonical scheduler and
        the explicit read-only workflow.
        """

        config = self.config
        tools = default_tool_registry(
            config.sandbox_profile,
            enable_background_tasks=True,
        )
        return SubagentCapabilitySet.from_runtime(
            tool_names=tools.names(),
            provider_tool_names=config.provider.builtin_tools,
            cwd=config.cwd,
            sandbox_profile=config.sandbox_profile,
            enable_background_tasks=True,
            max_steps=MAX_SUBAGENT_CAPABILITY_STEPS,
        )

    def create_read_only_subagent_service(
        self: CompositionRootMixin,
        *,
        timeout_seconds: float = 120.0,
        max_concurrent: int = DEFAULT_SUBAGENT_CONCURRENCY,
        inherited_permission_rules: Callable[[], Sequence[PermissionRule]] | None = None,
    ) -> IsolatedSubagentExecutionService:
        """Create the explicit read-only subagent application workflow.

        The concrete child runtime is assembled by the canonical composition
        factory.  No caller is automatically scheduled and the returned
        service is not used by normal sessions.

        创建一个显式的只读子代理应用工作流.具体子运行时由规范组合根工厂组装,不会自动调度调用方.
        """

        factory = CompositionReadOnlySubagentRuntimeFactory(
            self,
            inherited_permission_rules=inherited_permission_rules,
        )
        return IsolatedSubagentExecutionService(
            self.store,
            factory,
            runs=self.subagent_runs,
            global_policy=self.subagent_global_policy(),
            requested_capability_factory=factory.requested_capabilities,
            timeout_seconds=timeout_seconds,
            max_concurrent=max_concurrent,
        )

    def create_read_only_subagent_application_service(
        self: CompositionRootMixin,
        *,
        timeout_seconds: float = 120.0,
        max_result_bytes: int = MAX_SUBAGENT_RESULT_BYTES,
        max_concurrent: int = DEFAULT_SUBAGENT_CONCURRENCY,
        inherited_permission_rules: Callable[[], Sequence[PermissionRule]] | None = None,
    ) -> ReadOnlySubagentApplicationService:
        """Create the safe, explicit read-only subagent result boundary."""

        return ReadOnlySubagentApplicationService(
            self.create_read_only_subagent_service(
                timeout_seconds=timeout_seconds,
                max_concurrent=max_concurrent,
                inherited_permission_rules=inherited_permission_rules,
            ),
            redaction_values=self.config.redaction_values(os.environ),
            max_result_bytes=max_result_bytes,
        )

    def create_subagent_relationship_query_service(
        self: CompositionRootMixin,
    ) -> SubagentRelationshipQueryService:
        """Create the read-only parent/child relationship projection service."""

        return SubagentRelationshipQueryService(self.store)

    def create_subagent_relationship_lifecycle_service(
        self: CompositionRootMixin,
    ) -> SubagentRelationshipLifecycleService:
        """Create the explicit parent-owned child lifecycle boundary."""

        return SubagentRelationshipLifecycleService(self.store, self.session_service)

    def bind_subagent_executor(
        self: CompositionRootMixin,
        executor_factory: SubagentExecutorFactory,
        *,
        _test_only: bool = False,
    ) -> SubagentExecutionService:
        """Bind the legacy executor seam for tests/internal compatibility only."""

        if _test_only is not True:
            raise ConfigurationError("legacy subagent executor binding is test-only")
        return SubagentExecutionService(self.store, executor_factory)


__all__ = ["CompositionSubagentMixin"]
