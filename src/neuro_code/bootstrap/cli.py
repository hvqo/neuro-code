"""Concrete CLI-side bootstrap services.

This module owns the concrete services selected for inbound CLI commands
(headless turns, local desktop server, and ACP). Process entrypoints remain in
``bootstrap.entrypoints`` and ACP composition adapters live in
``bootstrap.acp``.
"""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
from typing import TYPE_CHECKING

from neuro_code.application.acp.contracts import AcpSessionMetadata
from neuro_code.application.acp.service import AcpApplicationService
from neuro_code.application.memory.compaction import ContextCompactionPolicy
from neuro_code.application.ports.agent_preferences import AgentPreferences
from neuro_code.application.ports.configuration import AppConfig
from neuro_code.application.ports.git_inspection import GitInspectionApplication
from neuro_code.application.ports.sandbox import SandboxAdminAction, SandboxAdminReport
from neuro_code.application.ports.storage import SessionStore
from neuro_code.application.ports.web_search import WebSearchMode
from neuro_code.application.settings import ApplicationSettings
from neuro_code.application.tools.service import SessionToolOutputArtifactApplicationService
from neuro_code.bootstrap.acp import (
    _BootstrapMcpToolFactory,
    _BootstrapWorkspaceValidator,
    _CompositionAcpBindingFactory,
)
from neuro_code.bootstrap.composition import ApplicationComposition
from neuro_code.bootstrap.composition_services import build_git_inspection_service
from neuro_code.bootstrap.configuration import load_config
from neuro_code.domain.background_tasks.models import BackgroundWakeLimits
from neuro_code.infrastructure.persistence.output_artifacts import FileToolOutputArtifactStore
from neuro_code.infrastructure.persistence.sqlite_session import SqliteSessionStore
from neuro_code.infrastructure.workspace.paths import workspaces_match

if TYPE_CHECKING:
    from neuro_code.domain.workspace.instructions import InstructionDiscoveryResult
    from neuro_code.domain.workspace.skills import SkillDiscoveryResult


class BootstrapCliServices:
    """Concrete infrastructure choices used by the CLI command dispatcher.

    表示 CLI 命令分发器使用的具体基础设施选择."""

    async def open_application(self, settings: ApplicationSettings) -> ApplicationComposition:
        return await ApplicationComposition.open(settings)

    def load_config(self, cwd: Path | None) -> AppConfig:
        return load_config(cwd)

    def create_git_inspection_service(self, config: AppConfig) -> GitInspectionApplication:
        """Build the same application Git inspection service used by bindings."""

        return build_git_inspection_service(config)

    def discover_instructions(self, cwd: Path) -> InstructionDiscoveryResult:
        return ApplicationComposition.default_instruction_discovery().discover(cwd)

    def discover_skills(self, cwd: Path) -> SkillDiscoveryResult:
        return ApplicationComposition.default_skill_discovery().discover(cwd)

    def run_sandbox_admin(
        self,
        config: AppConfig,
        *,
        action: SandboxAdminAction,
        read_only: bool = False,
    ) -> SandboxAdminReport:
        from neuro_code.infrastructure.sandbox.admin import run_sandbox_admin

        return run_sandbox_admin(
            action=action,
            workspace=config.cwd,
            state_dir=config.state_dir,
            read_only=read_only,
        )

    async def create_session_store(self, config: AppConfig) -> SessionStore:
        store = SqliteSessionStore(config.state_dir / "sessions.db")
        await store.initialize()
        return store

    def create_tool_output_artifact_service(
        self,
        config: AppConfig,
        store: SessionStore,
    ) -> SessionToolOutputArtifactApplicationService:
        """Build the CLI's session-scoped bounded artifact read boundary.

        构建 CLI 使用的会话作用域有界 artifact 读取边界.

        The CLI receives only the application service; the state directory and
        filesystem reader remain bootstrap-owned infrastructure details.

        CLI 只接收应用服务;状态目录和文件读取器仍属于 bootstrap 基础设施细节.
        """

        reader = FileToolOutputArtifactStore(
            config.state_dir / "tool-output",
            redaction_values=config.redaction_values(os.environ),
        )
        return SessionToolOutputArtifactApplicationService(
            store,
            reader,
            garbage_collector=reader,
        )

    def workspaces_match(self, left: str | Path, right: str | Path) -> bool:
        return workspaces_match(left, right)

    def create_acp_service(self, application: ApplicationComposition) -> AcpApplicationService:
        """Assemble ACP's narrow application service for one open process.

        为一个已打开的进程组装 ACP 精简应用服务."""
        config = application.config
        return AcpApplicationService(
            metadata=AcpSessionMetadata(
                workspace=config.cwd,
                protected_environment_variables=config.protected_environment_variables,
                context_window_tokens=config.provider.context_window_tokens,
            ),
            store=application.store,
            bindings=_CompositionAcpBindingFactory(application),
            mcp_tools=_BootstrapMcpToolFactory(
                local_process_sandbox_factory=lambda: application.create_local_process_sandbox(
                    config=config,
                ),
                sandbox_profile=config.sandbox_profile,
            ),
            workspace=_BootstrapWorkspaceValidator(config.cwd, config.sandbox_profile),
            sessions=application.session_service,
            summary_queries=application.session_summary_queries,
            artifacts=application.create_tool_output_artifact_service(config=config),
            subagents=application.create_read_only_subagent_application_service(),
            subagent_lifecycle=application.create_subagent_relationship_lifecycle_service(),
        )

    async def run_acp(
        self,
        args: argparse.Namespace,
        settings: ApplicationSettings,
    ) -> int:
        """Open the process composition and serve ACP with injected dependencies.

        打开进程组合,使用注入的依赖提供 ACP 服务."""
        from neuro_code.interfaces.acp.agent import serve_acp, serve_acp_websocket

        application = await self.open_application(settings)
        try:
            service = self.create_acp_service(application)
            if getattr(args, "transport", "stdio") == "websocket":

                def _announce_listening(bound_host: str, bound_port: int) -> None:
                    formatted_host = (
                        f"[{bound_host}]"
                        if ":" in bound_host and not bound_host.startswith("[")
                        else bound_host
                    )
                    print(
                        f"ACP WebSocket server listening on ws://{formatted_host}:{bound_port}",
                        flush=True,
                    )

                await serve_acp_websocket(
                    service,
                    host=getattr(args, "host", "127.0.0.1"),
                    port=getattr(args, "port", 0),
                    on_listening=_announce_listening,
                )
            else:
                await serve_acp(service)
            return 0
        finally:
            await asyncio.shield(application.close())

    async def run_server(
        self,
        args: argparse.Namespace,
        settings: ApplicationSettings,
    ) -> int:
        """Open the process composition and serve the local desktop HTTP+WS daemon."""

        from neuro_code.bootstrap.server import run_desktop_server

        return await run_desktop_server(args, settings)


def _agent_preference_defaults(
    config: AppConfig, settings: ApplicationSettings
) -> AgentPreferences:
    """Project the effective non-TUI configuration for ordinary Settings rows."""

    compaction = ContextCompactionPolicy()
    wake_limits = BackgroundWakeLimits()
    search_route = config.web_search_route
    search_mode = (
        "custom"
        if config.web_search_mode is WebSearchMode.SIDECAR
        else config.web_search_mode.value
    )
    return AgentPreferences(
        enter_behavior="send",
        prompt_soft_wrap=True,
        text_arrival_animation=True,
        notify_completed=False,
        notify_failed=False,
        wake_max_per_session=wake_limits.max_wakes_per_session,
        wake_cooldown_seconds=int(wake_limits.cooldown_seconds),
        compaction_recent_items=compaction.minimum_recent_items,
        compaction_summary_tokens=compaction.max_summary_tokens,
        execution_profile=settings.execution_profile.value,
        max_steps=None,
        failover=settings.failover,
        timeout_seconds=max(1, int(config.provider.timeout_seconds)),
        max_output_tokens=config.provider.max_output_tokens,
        web_search_mode=search_mode,
        web_search_profile=(
            search_route.provider_profile
            if search_mode == "custom" and search_route is not None
            else None
        ),
        web_fetch_mode=config.web_fetch_mode.value,
        lsp_enabled=any(profile.enabled for profile in config.language_servers.values()),
        show_tool_intent=True,
        verification_command=None,
    )
