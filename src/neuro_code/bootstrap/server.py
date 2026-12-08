"""Composition-root adapter wiring ``ApplicationComposition`` into ``interfaces.server``."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Literal, cast

from neuro_code.application.permissions.policy import (
    PermissionEffect,
    PermissionManager,
    PermissionRule,
)
from neuro_code.application.ports.approval import PermissionApprover
from neuro_code.application.ports.configuration import AppConfig, override_provider
from neuro_code.application.ports.git_inspection import GitInspectionApplication, GitInspectionView
from neuro_code.application.ports.storage import SessionStore
from neuro_code.application.ports.terminal import InteractiveTerminalSession
from neuro_code.application.ports.ui_preferences import UiPreferencesStore
from neuro_code.application.ports.user_interaction import UserInteractionPort
from neuro_code.application.sessions.binding import ConversationBinding
from neuro_code.application.sessions.library import SessionLibraryStore
from neuro_code.application.sessions.service import SessionApplicationService
from neuro_code.application.sessions.summary import SessionSummaryQueryService
from neuro_code.application.sessions.terminal_sessions import LocalInteractiveTerminalManager
from neuro_code.application.settings import ApplicationSettings
from neuro_code.bootstrap.composition import ApplicationComposition
from neuro_code.domain.conversation.events import AgentEventKind
from neuro_code.domain.conversation.interaction_mode import InteractionMode
from neuro_code.domain.conversation.reasoning import ReasoningEffort
from neuro_code.domain.sandbox.models import SandboxProfile
from neuro_code.domain.terminal.models import DEFAULT_TERMINAL_OUTPUT_CAPACITY, TerminalSize
from neuro_code.domain.workspace_undo import WorkspaceUndoAssociation
from neuro_code.infrastructure.persistence.ui_preferences import JsonUiPreferencesStore
from neuro_code.infrastructure.workspace.paths import FilesystemWorkspacePathResolver
from neuro_code.interfaces.server.app import serve_desktop_server
from neuro_code.interfaces.server.auth import resolve_server_token, validate_loopback_host
from neuro_code.interfaces.server.runtime import DesktopServerRuntime
from neuro_code.interfaces.server.schemas import (
    ExtensionsResponse,
    LspExtensionSchema,
    McpExtensionSchema,
    ProviderListResponse,
    ProviderProfileSchema,
    SessionDiffFileSchema,
    SessionDiffResponse,
    SkillExtensionSchema,
    SwitchProviderResponse,
)
from neuro_code.shared.errors import ConfigurationError, TerminalError


def _default_shell_argv() -> tuple[str, tuple[str, ...]]:
    if os.name == "nt":
        comspec = os.environ.get("COMSPEC", "cmd.exe")
        return comspec, ()
    shell = os.environ.get("SHELL", "/bin/sh")
    return shell, ()


class BootstrapServerBackend:
    """Concrete backend implementation injecting ``ApplicationComposition`` into server routes."""

    def __init__(
        self,
        application: ApplicationComposition,
        *,
        ui_preferences: UiPreferencesStore | None = None,
    ) -> None:
        self._application = application
        self._config: AppConfig = application.config
        self._git_inspection = application.create_git_inspection_service(config=self._config)
        self._ui_preferences: UiPreferencesStore = (
            ui_preferences
            if ui_preferences is not None
            else JsonUiPreferencesStore(self._config.state_dir / "ui-preferences.json")
        )
        self._terminals: LocalInteractiveTerminalManager | None = None
        self._terminal_lock = asyncio.Lock()

    @property
    def workspace_root(self) -> Path:
        return self._config.cwd

    @property
    def sandbox_profile(self) -> SandboxProfile:
        return self._config.sandbox_profile

    def redaction_values(self) -> tuple[str, ...]:
        return self._config.redaction_values(os.environ)

    @property
    def session_store(self) -> SessionStore:
        return self._application.store

    @property
    def library_store(self) -> SessionLibraryStore:
        return cast(SessionLibraryStore, self._application.store)

    @property
    def session_service(self) -> SessionApplicationService:
        return self._application.session_service

    @property
    def session_summary_queries(self) -> SessionSummaryQueryService:
        return self._application.session_summary_queries

    @property
    def git_inspection(self) -> GitInspectionApplication:
        return self._git_inspection

    @property
    def ui_preferences(self) -> UiPreferencesStore:
        return self._ui_preferences

    def list_provider_profiles(self) -> ProviderListResponse:
        profiles: list[ProviderProfileSchema] = []
        for name, profile in sorted(self._config.providers.items()):
            redacted = profile.redacted_dict(os.environ)
            profiles.append(
                ProviderProfileSchema(
                    name=name,
                    protocol=str(redacted.get("protocol", profile.protocol)),
                    model=str(redacted.get("model", profile.model)),
                    available=bool(profile.available),
                    credential_configured=bool(redacted.get("credential_configured", False)),
                    default=name == self._config.default_provider,
                    selected=name == self._config.selected_provider,
                    context_window_tokens=profile.context_window_tokens,
                    base_url=profile.base_url,
                )
            )
        return ProviderListResponse(
            selected_profile=self._config.selected_provider,
            default_profile=self._config.default_provider,
            profiles=profiles,
        )

    def switch_active_provider(
        self,
        profile_name: str,
        *,
        model: str | None = None,
    ) -> SwitchProviderResponse:
        if profile_name not in self._config.providers:
            raise ConfigurationError(f"unknown provider profile: {profile_name}")
        target = self._config.providers[profile_name]
        redacted = target.redacted_dict(os.environ)
        if not target.available or not bool(redacted.get("credential_configured", False)):
            raise ConfigurationError(
                f"provider profile {profile_name!r} is not available or missing credentials"
            )
        previous_profile = self._config.selected_provider
        previous_model = (
            self._config.providers[previous_profile].model
            if previous_profile is not None and previous_profile in self._config.providers
            else None
        )
        updated = override_provider(
            self._config,
            provider=profile_name,
            model=model,
        )
        self._config = updated
        selected = updated.provider
        changed = previous_profile != profile_name or previous_model != selected.model
        return SwitchProviderResponse(
            selected_profile=profile_name,
            provider=selected.name,
            model=selected.model,
            changed=changed,
            context_window_tokens=selected.context_window_tokens,
        )

    def discover_extensions(self) -> ExtensionsResponse:
        skill_result = self._application.rediscover_skills(self._config.cwd)
        skills = [
            SkillExtensionSchema(
                name=skill.name,
                description=skill.description,
                source=skill.scope.name.lower(),
                location=skill.relative_path,
            )
            for skill in skill_result.files
        ]
        mcp_servers = [
            McpExtensionSchema(
                name=profile.name,
                transport=profile.transport,
                enabled=profile.enabled,
                status="configured" if profile.enabled else "disabled",
            )
            for profile in sorted(self._config.mcp_servers.values(), key=lambda p: p.name)
        ]
        lsp_servers = [
            LspExtensionSchema(
                name=profile.name,
                languages=[profile.language],
                enabled=profile.enabled,
                status="configured" if profile.enabled else "disabled",
            )
            for profile in sorted(self._config.language_servers.values(), key=lambda p: p.name)
        ]
        return ExtensionsResponse(
            skills=skills,
            mcp_servers=mcp_servers,
            lsp_servers=lsp_servers,
        )

    async def open_session_binding(
        self,
        session_id: str | None,
        *,
        approver: PermissionApprover,
        user_interaction: UserInteractionPort,
        interaction_mode: InteractionMode,
        reasoning_effort: ReasoningEffort,
    ) -> ConversationBinding:
        binding = await self._application.create_binding(
            config=self._config,
            resume_id=session_id,
            approver=approver,
            user_interaction=user_interaction,
            reasoning_effort=reasoning_effort,
            enable_background_tasks=True,
        )
        binding.runner.set_interaction_mode(interaction_mode)
        return binding

    async def latest_undo_state(self, session_id: str) -> WorkspaceUndoAssociation | None:
        latest: WorkspaceUndoAssociation | None = None
        latest_sequence = -1
        for raw in await self._application.store.load_events(session_id):
            if raw.get("kind") != AgentEventKind.WORKSPACE_UNDO_STATE.value:
                continue
            data = raw.get("data")
            created_at = raw.get("created_at")
            sequence = raw.get("sequence")
            if not isinstance(sequence, int) or isinstance(sequence, bool) or sequence < 0:
                continue
            try:
                timestamp = (
                    created_at
                    if isinstance(created_at, datetime)
                    else datetime.fromisoformat(str(created_at))
                )
                candidate = WorkspaceUndoAssociation.from_event_data(
                    session_id,
                    data,
                    updated_at=timestamp,
                )
            except (TypeError, ValueError, OverflowError):
                continue
            if latest is None or sequence > latest_sequence:
                latest = candidate
                latest_sequence = sequence
        return latest

    async def session_workspace_diff(
        self,
        session_id: str,
        binding: ConversationBinding | None,
    ) -> SessionDiffResponse:
        del binding
        try:
            inspection = await self._git_inspection.inspect(
                self._config.cwd,
                GitInspectionView.ALL,
            )
        except Exception:
            return SessionDiffResponse(
                session_id=session_id,
                files=[],
                unified_diff="",
                omitted_files=0,
                scan_limited=False,
            )
        sections: list[str] = []
        if inspection.staged_diff is not None and inspection.staged_diff.text:
            sections.append(inspection.staged_diff.text)
        if inspection.unstaged_diff is not None and inspection.unstaged_diff.text:
            sections.append(inspection.unstaged_diff.text)
        unified = "\n".join(sections)
        files: list[SessionDiffFileSchema] = []
        for entry in inspection.status.entries:
            status: Literal["created", "deleted", "modified"]
            if entry.kind.value == "untracked" or "A" in entry.xy:
                status = "created"
            elif "D" in entry.xy:
                status = "deleted"
            else:
                status = "modified"
            files.append(
                SessionDiffFileSchema(
                    path=entry.path,
                    status=status,
                    additions=0,
                    deletions=0,
                )
            )
        return SessionDiffResponse(
            session_id=session_id,
            files=files,
            unified_diff=unified,
            omitted_files=0,
            scan_limited=inspection.completeness.value != "complete",
        )

    async def _ensure_terminal_manager(self) -> LocalInteractiveTerminalManager:
        async with self._terminal_lock:
            if self._terminals is not None:
                return self._terminals
            # Preserve any explicit deny rules from process settings; otherwise
            # allow authenticated user-initiated desktop terminals inside the
            # configured workspace and OS sandbox boundary.
            deny_rules = tuple(
                rule
                for rule in self._application.settings.permission_rules
                if rule.effect is PermissionEffect.DENY
            )
            permissions = PermissionManager(
                rules=(
                    *deny_rules,
                    PermissionRule(PermissionEffect.ALLOW, "create_terminal"),
                )
            )
            sandbox = self._application.create_local_process_sandbox(config=self._config)
            self._terminals = LocalInteractiveTerminalManager(
                workspace=self._config.cwd,
                workspace_path_resolver=FilesystemWorkspacePathResolver(),
                permissions=permissions,
                sandbox_profile=self._config.sandbox_profile,
                local_process_sandbox=sandbox,
                protected_environment_variables=self._config.protected_environment_variables,
            )
            return self._terminals

    async def create_terminal_session(
        self,
        *,
        command: str | None,
        args: Sequence[str],
        cwd: str,
        columns: int,
        rows: int,
    ) -> InteractiveTerminalSession:
        manager = await self._ensure_terminal_manager()
        if command is None:
            executable, default_args = _default_shell_argv()
            argv_args: Sequence[str] = (*default_args, *args)
        else:
            executable = command
            argv_args = tuple(args)
        return await manager.create_exec(
            call_id=f"desktop-terminal-{os.getpid()}",
            executable=executable,
            arguments=argv_args,
            cwd=cwd,
            env={},
            size=TerminalSize(columns, rows),
            output_capacity=DEFAULT_TERMINAL_OUTPUT_CAPACITY,
        )

    async def get_terminal_session(
        self,
        terminal_id: str,
    ) -> InteractiveTerminalSession | None:
        if self._terminals is None:
            return None
        try:
            return await self._terminals.get_session(terminal_id)
        except TerminalError:
            return None

    async def close(self) -> None:
        if self._terminals is not None:
            try:
                await self._terminals.shutdown()
            finally:
                self._terminals = None
        await self._application.close()


async def run_desktop_server(
    args: argparse.Namespace,
    settings: ApplicationSettings,
) -> int:
    """Open composition root, validate loopback/token, and serve desktop daemon."""

    host = validate_loopback_host(str(getattr(args, "host", "127.0.0.1")))
    port = int(getattr(args, "port", 0))
    resolved_token = resolve_server_token(
        environ=os.environ,
        token_stdin=bool(getattr(args, "token_stdin", False)),
        dev_generate_token=bool(getattr(args, "dev_generate_token", False)),
    )

    # Keep stdout clean for the single-line JSON ready handshake; route logs to stderr.
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, force=True)

    application = await ApplicationComposition.open(settings)
    backend = BootstrapServerBackend(application)
    runtime = DesktopServerRuntime(backend)
    return await serve_desktop_server(
        runtime,
        host=host,
        port=port,
        token=resolved_token.value,
        dev_include_token_in_handshake=resolved_token.generated,
    )


__all__ = ["BootstrapServerBackend", "run_desktop_server"]
