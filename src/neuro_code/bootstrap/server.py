"""Composition-root adapter wiring ``ApplicationComposition`` into ``interfaces.server``."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import sys
import tempfile
import time
import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, cast

from neuro_code.application.checkpoints.turn_undo import TurnWorkspaceCheckpointCoordinator
from neuro_code.application.permissions.policy import (
    PermissionEffect,
    PermissionManager,
    PermissionRule,
    PermissionRuleStore,
)
from neuro_code.application.ports.agent_preferences import AgentPreferences
from neuro_code.application.ports.approval import PermissionApprover
from neuro_code.application.ports.configuration import (
    AppConfig,
    override_provider,
    override_sandbox,
)
from neuro_code.application.ports.git_inspection import GitInspectionApplication, GitInspectionView
from neuro_code.application.ports.provider_catalog import (
    ProviderCatalog,
    ProviderCatalogError,
    ProviderConnectionSpec,
)
from neuro_code.application.ports.provider_services import DEFAULT_PROVIDER_SERVICE_CATALOG
from neuro_code.application.ports.provider_settings import ManagedProviderProfile
from neuro_code.application.ports.storage import SessionStore
from neuro_code.application.ports.terminal import InteractiveTerminalSession
from neuro_code.application.ports.ui_preferences import UiPreferencesStore
from neuro_code.application.ports.user_interaction import UserInteractionPort
from neuro_code.application.ports.web_fetch import WebFetchMode
from neuro_code.application.ports.web_search import WebSearchMode
from neuro_code.application.sessions.binding import ConversationBinding
from neuro_code.application.sessions.library import SessionLibraryStore
from neuro_code.application.sessions.service import SessionApplicationService
from neuro_code.application.sessions.summary import SessionSummaryQueryService
from neuro_code.application.sessions.terminal_sessions import LocalInteractiveTerminalManager
from neuro_code.application.settings import ApplicationSettings
from neuro_code.application.workflows.subagent_runs import SubagentRuns
from neuro_code.bootstrap import managed_mcp
from neuro_code.bootstrap.composition import ApplicationComposition
from neuro_code.bootstrap.configuration import load_config
from neuro_code.domain.conversation.events import AgentEventKind
from neuro_code.domain.conversation.interaction_mode import InteractionMode
from neuro_code.domain.conversation.reasoning import ReasoningEffort
from neuro_code.domain.sandbox.models import SandboxProfile
from neuro_code.domain.terminal.models import DEFAULT_TERMINAL_OUTPUT_CAPACITY, TerminalSize
from neuro_code.domain.workspace.skills import editable_skill_body
from neuro_code.domain.workspace_undo import WorkspaceUndoAssociation
from neuro_code.infrastructure.git.inspection import project_git_diff
from neuro_code.infrastructure.persistence.ui_preferences import JsonUiPreferencesStore
from neuro_code.infrastructure.providers.provider_catalog import HttpProviderCatalog
from neuro_code.infrastructure.providers.provider_settings import JsonProviderSettingsStore
from neuro_code.infrastructure.workspace import composer
from neuro_code.infrastructure.workspace.paths import FilesystemWorkspacePathResolver
from neuro_code.infrastructure.workspace.skill_editor import FilesystemSkillEditor
from neuro_code.interfaces.server.app import serve_desktop_server
from neuro_code.interfaces.server.auth import (
    resolve_server_token,
    sanitize_error_message,
    validate_loopback_host,
)
from neuro_code.interfaces.server.memory import DesktopMemory
from neuro_code.interfaces.server.runtime import DesktopServerRuntime
from neuro_code.interfaces.server.schemas import (
    CreatePermissionRuleRequest,
    CreateProviderRequest,
    ExtensionsResponse,
    FontScaleName,
    LspExtensionSchema,
    McpExtensionSchema,
    PermissionRuleSchema,
    ProviderListResponse,
    ProviderProfileSchema,
    ProviderTestResponse,
    ProxyModeName,
    SandboxProfileName,
    SessionDiffFileSchema,
    SessionDiffResponse,
    SkillDetailResponse,
    SkillExtensionSchema,
    SwitchProviderResponse,
    UpdateMcpRequest,
    UpdateProviderRequest,
    UpdateSkillRequest,
    WebFetchModeName,
    WebSearchModeName,
)
from neuro_code.interfaces.server.worktrees import DesktopWorktrees
from neuro_code.shared.async_utils import run_blocking
from neuro_code.shared.errors import ConfigurationError, TerminalError

_DESKTOP_PREFS_VERSION = 1
_DESKTOP_PREFS_FILENAME = "desktop-preferences.json"
_VALID_FONT_SCALES = frozenset({"standard", "comfortable", "large"})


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
        provider_catalog: ProviderCatalog | None = None,
    ) -> None:
        self._application = application
        self._config: AppConfig = application.config
        self.memory = DesktopMemory(
            self.workspace_root,
            self.library_store,
            application.project_memory_store,
            application.project_memory_extractions,
        )
        self._extensions_lock = asyncio.Lock()
        self._skills = FilesystemSkillEditor(self.workspace_root)
        self._git_inspection = application.create_git_inspection_service(config=self._config)
        self._ui_preferences: UiPreferencesStore = (
            ui_preferences
            if ui_preferences is not None
            else JsonUiPreferencesStore(self._config.state_dir / "ui-preferences.json")
        )
        self._provider_settings = JsonProviderSettingsStore(self._config.state_dir)
        self._provider_catalog: ProviderCatalog = (
            provider_catalog if provider_catalog is not None else HttpProviderCatalog()
        )
        self._desktop_prefs_path = self._config.state_dir / _DESKTOP_PREFS_FILENAME
        self._desktop_prefs_lock = asyncio.Lock()
        self._permission_rules_lock = asyncio.Lock()
        self.worktrees = DesktopWorktrees(
            application.create_worktree_service(), application.store, self._config.cwd
        )
        self._terminals: dict[Path, LocalInteractiveTerminalManager] = {}
        self._terminal_lock = asyncio.Lock()
        self._upload_lock = asyncio.Lock()

        # Load persisted desktop-specific overrides (font scale, terminal toggle, memory toggle)
        # while respecting any explicit CLI --sandbox flag set at startup.
        desktop_prefs = self._read_desktop_prefs_sync()
        self._font_scale: FontScaleName = cast(
            FontScaleName,
            desktop_prefs.get("font_scale")
            if desktop_prefs.get("font_scale") in _VALID_FONT_SCALES
            else "comfortable",
        )
        self._interactive_terminal_enabled: bool = bool(
            desktop_prefs.get("interactive_terminal_enabled", True)
        )
        self._project_memory_enabled: bool = bool(desktop_prefs.get("project_memory_enabled", True))
        saved_sandbox = desktop_prefs.get("sandbox_profile")
        if (
            self._application.settings.sandbox is None
            and isinstance(saved_sandbox, str)
            and saved_sandbox in {p.value for p in SandboxProfile}
        ):
            self._config = override_sandbox(self._config, SandboxProfile(saved_sandbox))

    async def search_files(self, root: Path, query: str, limit: int) -> list[str]:
        return await asyncio.to_thread(composer.search_files, root, query, limit)

    async def prompt_commands(
        self, root: Path
    ) -> list[tuple[str, str, str, Literal["workspace", "user"]]]:
        return await asyncio.to_thread(composer.commands, root)

    def upload_key(self, path: Path) -> str | None:
        return composer.upload_key(self._config.state_dir, path)

    def upload_exists(self, key: str) -> bool:
        return composer.upload_exists(self._config.state_dir, key)

    async def upload_image(self, data: bytes, suffix: str) -> Path:
        async with self._upload_lock:
            return await asyncio.to_thread(
                composer.save_upload, self._config.state_dir, data, suffix
            )

    async def prune_uploads(self) -> None:
        with contextlib.suppress(OSError, ValueError):
            await asyncio.to_thread(composer.prune_uploads, self._config.state_dir)

    @property
    def workspace_root(self) -> Path:
        return self._config.cwd

    @property
    def sandbox_profile(self) -> SandboxProfile:
        return self._config.sandbox_profile

    def redaction_values(self) -> tuple[str, ...]:
        return self._config.redaction_values(os.environ)

    @property
    def subagent_runs(self) -> SubagentRuns:
        return self._application.subagent_runs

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

    def _permission_rules_path(self) -> Path:
        if self._application.settings.permission_rules_path is not None:
            return self._application.settings.permission_rules_path
        return self._config.state_dir / "permission-rules.json"

    def _read_desktop_prefs_sync(self) -> dict[str, Any]:
        try:
            payload = json.loads(self._desktop_prefs_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
            return {}
        if not isinstance(payload, dict) or payload.get("version") != _DESKTOP_PREFS_VERSION:
            return {}
        return payload

    def _write_desktop_prefs_sync(self, updates: dict[str, Any]) -> None:
        payload = self._read_desktop_prefs_sync()
        payload["version"] = _DESKTOP_PREFS_VERSION
        payload.update(updates)
        self._desktop_prefs_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self._desktop_prefs_path.parent,
                prefix=f".{self._desktop_prefs_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as tmp:
                temp_path = Path(tmp.name)
                json.dump(payload, tmp, ensure_ascii=False, indent=2)
                tmp.write("\n")
                tmp.flush()
                os.fsync(tmp.fileno())
            with contextlib.suppress(OSError):
                os.chmod(temp_path, 0o600)
            os.replace(temp_path, self._desktop_prefs_path)
            temp_path = None
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    async def _reload_config(self, *, preferred_profile: str | None = None) -> None:
        current_sandbox = self._config.sandbox_profile
        current_web_search = self._config.web_search_mode
        current_web_fetch = self._config.web_fetch_mode
        reloaded = await run_blocking(load_config, self._config.cwd)
        reloaded = override_sandbox(reloaded, current_sandbox)
        reloaded = replace(
            reloaded,
            web_search_mode=current_web_search,
            web_fetch_mode=current_web_fetch,
        )
        if preferred_profile and preferred_profile in reloaded.providers:
            target = reloaded.providers[preferred_profile]
            redacted = target.redacted_dict(os.environ)
            if target.available and bool(redacted.get("credential_configured", False)):
                reloaded = override_provider(reloaded, provider=preferred_profile)
        self._config = reloaded
        self._application.config = reloaded

    def _managed_profile_names(self) -> set[str]:
        try:
            # Synchronously check managed metadata if present to tag managed profiles.
            metadata_path = self._provider_settings.metadata_path
            if not metadata_path.is_file():
                return set()
            raw = json.loads(metadata_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("providers"), list):
                return {
                    str(entry["name"])
                    for entry in raw["providers"]
                    if isinstance(entry, dict) and isinstance(entry.get("name"), str)
                }
        except (OSError, UnicodeError, json.JSONDecodeError):
            pass
        return set()

    def _project_provider_profile(
        self,
        name: str,
        *,
        managed_names: set[str],
    ) -> ProviderProfileSchema:
        profile = self._config.providers[name]
        redacted = profile.redacted_dict(os.environ)
        return ProviderProfileSchema(
            name=name,
            protocol=str(redacted.get("protocol", profile.protocol)),
            model=str(redacted.get("model", profile.model)),
            available=bool(profile.available),
            credential_configured=bool(redacted.get("credential_configured", False)),
            default=name == self._config.default_provider,
            selected=name == self._config.selected_provider,
            context_window_tokens=profile.context_window_tokens,
            base_url=profile.base_url,
            service_id=profile.service_id,
            dialect=profile.dialect,
            proxy_mode=cast(ProxyModeName, profile.proxy_mode),
            proxy_url_env=profile.proxy_url_env,
            managed=name in managed_names or profile.auth == "stored",
        )

    def list_provider_profiles(self) -> ProviderListResponse:
        managed_names = self._managed_profile_names()
        profiles = [
            self._project_provider_profile(name, managed_names=managed_names)
            for name in sorted(self._config.providers)
        ]
        return ProviderListResponse(
            selected_profile=self._config.selected_provider,
            default_profile=self._config.default_provider,
            profiles=profiles,
        )

    async def create_provider_profile(
        self,
        request: CreateProviderRequest,
    ) -> ProviderProfileSchema:
        name = request.name.strip()
        existing_managed = await self._provider_settings.load()
        if existing_managed.profile(name) is not None:
            raise ConfigurationError(f"provider profile {name!r} already exists")
        proxy_mode = request.proxy_mode
        proxy_url_env = request.proxy_url_env.strip() if request.proxy_url_env else None
        if proxy_mode != "explicit":
            proxy_url_env = None
        managed = ManagedProviderProfile(
            name=name,
            protocol=request.protocol,
            model=request.model.strip(),
            base_url=request.base_url.strip(),
            dialect=request.dialect,
            service_id=request.service_id.strip() if request.service_id else None,
            context_window_tokens=request.context_window_tokens,
            proxy_mode=proxy_mode,
            proxy_url_env=proxy_url_env,
            api_key=request.api_key.strip(),
        )
        await self._provider_settings.save_profile(managed, make_default=request.make_default)
        await self._reload_config(preferred_profile=name if request.make_default else None)
        managed_names = self._managed_profile_names()
        return self._project_provider_profile(name, managed_names=managed_names)

    async def update_provider_profile(
        self,
        name: str,
        request: UpdateProviderRequest,
    ) -> ProviderProfileSchema:
        current_settings = await self._provider_settings.load()
        existing = current_settings.profile(name)
        config_existing = self._config.providers.get(name)
        if existing is None and config_existing is None:
            raise ConfigurationError(f"unknown provider profile: {name}")

        protocol = (
            request.protocol
            if request.protocol is not None
            else (existing.protocol if existing is not None else config_existing.protocol)  # type: ignore[union-attr]
        )
        model = (
            request.model.strip()
            if request.model is not None
            else (existing.model if existing is not None else config_existing.model)  # type: ignore[union-attr]
        )
        base_url = (
            request.base_url.strip()
            if request.base_url is not None
            else (existing.base_url if existing is not None else config_existing.base_url)  # type: ignore[union-attr]
        )
        dialect = (
            request.dialect
            if request.dialect is not None
            else (existing.dialect if existing is not None else config_existing.dialect)  # type: ignore[union-attr]
        )
        service_id = (
            request.service_id.strip() or None
            if request.service_id is not None
            else (existing.service_id if existing is not None else config_existing.service_id)  # type: ignore[union-attr]
        )
        if request.clear_context_window_tokens:
            context_window_tokens = None
        elif request.context_window_tokens is not None:
            context_window_tokens = request.context_window_tokens
        else:
            context_window_tokens = (
                existing.context_window_tokens
                if existing is not None
                else config_existing.context_window_tokens  # type: ignore[union-attr]
            )
        proxy_mode = (
            request.proxy_mode
            if request.proxy_mode is not None
            else (existing.proxy_mode if existing is not None else config_existing.proxy_mode)  # type: ignore[union-attr]
        )
        if request.proxy_mode is not None and request.proxy_mode != "explicit":
            proxy_url_env = None
        elif request.proxy_url_env is not None:
            proxy_url_env = request.proxy_url_env.strip() or None
        else:
            proxy_url_env = (
                existing.proxy_url_env if existing is not None else config_existing.proxy_url_env  # type: ignore[union-attr]
            )
        api_key = request.api_key.strip() if request.api_key is not None else None
        if api_key is None and existing is None and config_existing is not None:
            # Allow promoting a config.toml env-backed profile only if an API key is available.
            with contextlib.suppress(ConfigurationError):
                api_key = config_existing.api_key(os.environ)

        updated = ManagedProviderProfile(
            name=name,
            protocol=protocol,
            model=model,
            base_url=base_url,
            dialect=dialect,
            service_id=service_id,
            context_window_tokens=context_window_tokens,
            proxy_mode=proxy_mode,
            proxy_url_env=proxy_url_env,
            api_key=api_key,
        )
        make_default = (
            request.make_default
            if request.make_default is not None
            else (current_settings.default_provider == name)
        )
        await self._provider_settings.save_profile(updated, make_default=make_default)
        await self._reload_config(preferred_profile=name if make_default else None)
        managed_names = self._managed_profile_names()
        return self._project_provider_profile(name, managed_names=managed_names)

    async def delete_provider_profile(self, name: str) -> None:
        current = await self._provider_settings.load()
        if current.profile(name) is None:
            if name in self._config.providers:
                raise ConfigurationError(
                    f"provider profile {name!r} is defined in config.toml and cannot be deleted from UI"
                )
            raise ConfigurationError(f"unknown provider profile: {name}")
        await self._provider_settings.delete_profile(name)
        await self._reload_config()

    async def test_provider_profile(self, name: str) -> ProviderTestResponse:
        if name not in self._config.providers:
            raise ConfigurationError(f"unknown provider profile: {name}")
        profile = self._config.providers[name]
        started = time.perf_counter()
        try:
            api_key = profile.api_key(os.environ)
            http_policy = profile.http_client_policy(os.environ)
            service = DEFAULT_PROVIDER_SERVICE_CATALOG.match_profile(
                service_id=profile.service_id,
                protocol=profile.protocol,
                dialect=profile.dialect,
                base_url=profile.base_url,
            )
            catalog_strategy = (
                service.catalog_strategy_for(profile.protocol) if service is not None else None
            )
            spec = ProviderConnectionSpec(
                protocol=profile.protocol,
                base_url=profile.base_url,
                api_key=api_key,
                dialect=profile.dialect,
                service_id=profile.service_id,
                catalog_strategy=catalog_strategy,
            )
            result = await self._provider_catalog.discover_models(spec, http_policy=http_policy)
        except ProviderCatalogError as error:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            message = sanitize_error_message(
                str(error),
                redaction_values=self.redaction_values(),
            )
            return ProviderTestResponse(
                profile=name,
                ok=False,
                latency_ms=elapsed_ms,
                models=[],
                truncated=False,
                message=message,
                error_kind=error.kind,
                status_code=error.status_code,
            )
        except ConfigurationError as error:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            return ProviderTestResponse(
                profile=name,
                ok=False,
                latency_ms=elapsed_ms,
                models=[],
                truncated=False,
                message=sanitize_error_message(
                    str(error),
                    redaction_values=self.redaction_values(),
                ),
                error_kind="configuration",
            )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return ProviderTestResponse(
            profile=name,
            ok=True,
            latency_ms=elapsed_ms,
            models=list(result.models),
            truncated=result.truncated,
            message=f"Connected ({len(result.models)} models discovered)",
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

    async def get_runtime_settings_fields(self) -> dict[str, Any]:
        shell_exec, _ = _default_shell_argv()
        agent_prefs = AgentPreferences()
        with contextlib.suppress(ValueError, OSError):
            agent_prefs = await self._ui_preferences.load_effective_agent_preferences(
                self._config.cwd
            )
        effective_search = (
            agent_prefs.web_search_mode
            if agent_prefs.web_search_mode in {m.value for m in WebSearchMode}
            else self._config.web_search_mode.value
        )
        effective_fetch = (
            agent_prefs.web_fetch_mode
            if agent_prefs.web_fetch_mode in {m.value for m in WebFetchMode}
            else self._config.web_fetch_mode.value
        )
        return {
            "font_scale": self._font_scale,
            "web_search_mode": effective_search,
            "web_fetch_mode": effective_fetch,
            "interactive_terminal_enabled": self._interactive_terminal_enabled,
            "shell": shell_exec,
            "state_dir": str(self._config.state_dir),
            "project_memory_enabled": self._project_memory_enabled,
        }

    async def apply_runtime_settings_update(
        self,
        *,
        sandbox_profile: SandboxProfileName | None = None,
        font_scale: FontScaleName | None = None,
        web_search_mode: WebSearchModeName | None = None,
        web_fetch_mode: WebFetchModeName | None = None,
        interactive_terminal_enabled: bool | None = None,
        project_memory_enabled: bool | None = None,
    ) -> bool:
        needs_reset = False
        desktop_updates: dict[str, Any] = {}

        if sandbox_profile is not None:
            parsed_sandbox = SandboxProfile(sandbox_profile)
            if parsed_sandbox is not self._config.sandbox_profile:
                self._config = override_sandbox(self._config, parsed_sandbox)
                self._application.config = self._config
                needs_reset = True
                await self.close_terminals()
            desktop_updates["sandbox_profile"] = parsed_sandbox.value

        if font_scale is not None:
            if font_scale not in _VALID_FONT_SCALES:
                raise ConfigurationError(f"unsupported font_scale: {font_scale}")
            self._font_scale = font_scale
            desktop_updates["font_scale"] = font_scale

        if interactive_terminal_enabled is not None:
            if interactive_terminal_enabled != self._interactive_terminal_enabled:
                self._interactive_terminal_enabled = interactive_terminal_enabled
                needs_reset = True
            desktop_updates["interactive_terminal_enabled"] = interactive_terminal_enabled

        if project_memory_enabled is not None:
            self._project_memory_enabled = project_memory_enabled
            desktop_updates["project_memory_enabled"] = project_memory_enabled

        if desktop_updates:
            async with self._desktop_prefs_lock:
                await run_blocking(self._write_desktop_prefs_sync, desktop_updates)

        if web_search_mode is not None or web_fetch_mode is not None:
            current_prefs = AgentPreferences()
            with contextlib.suppress(ValueError, OSError):
                current_prefs = await self._ui_preferences.load_agent_preferences()
            new_search = (
                WebSearchMode(web_search_mode).value
                if web_search_mode is not None
                else current_prefs.web_search_mode
            )
            new_fetch = (
                WebFetchMode(web_fetch_mode).value
                if web_fetch_mode is not None
                else current_prefs.web_fetch_mode
            )
            updated_prefs = replace(
                current_prefs,
                web_search_mode=new_search,
                web_search_profile=None
                if web_search_mode is not None
                else current_prefs.web_search_profile,
                web_fetch_mode=new_fetch,
            )
            await self._ui_preferences.save_agent_preferences(updated_prefs)
            self._config = replace(
                self._config,
                web_search_mode=(
                    WebSearchMode(web_search_mode)
                    if web_search_mode is not None
                    else self._config.web_search_mode
                ),
                web_fetch_mode=(
                    WebFetchMode(web_fetch_mode)
                    if web_fetch_mode is not None
                    else self._config.web_fetch_mode
                ),
            )
            self._application.config = self._config
            needs_reset = True

        return needs_reset

    async def list_permission_rules(self) -> list[PermissionRuleSchema]:
        async with self._permission_rules_lock:
            persisted = await run_blocking(
                lambda: PermissionRuleStore(self._permission_rules_path()).load()
            )
        items: list[PermissionRuleSchema] = []
        for idx, rule in enumerate(persisted):
            items.append(
                PermissionRuleSchema(
                    index=idx,
                    effect=rule.effect.value,
                    pattern=rule.pattern,
                    path_pattern=rule.path_pattern,
                    operation=rule.operation,
                    editable=True,
                )
            )
        offset = len(items)
        for idx, rule in enumerate(self._application.settings.permission_rules):
            items.append(
                PermissionRuleSchema(
                    index=offset + idx,
                    effect=rule.effect.value,
                    pattern=rule.pattern,
                    path_pattern=rule.path_pattern,
                    operation=rule.operation,
                    editable=False,
                )
            )
        return items

    async def add_permission_rule(
        self,
        request: CreatePermissionRuleRequest,
    ) -> list[PermissionRuleSchema]:
        rule = PermissionRule(
            PermissionEffect(request.effect),
            request.pattern.strip(),
            request.path_pattern.strip() if request.path_pattern else None,
            request.operation.strip() if request.operation else None,
        )
        async with self._permission_rules_lock:
            store = PermissionRuleStore(self._permission_rules_path())
            current = await run_blocking(store.load)
            updated = tuple(dict.fromkeys((*current, rule)))
            await run_blocking(store.save, updated)
        return await self.list_permission_rules()

    async def delete_permission_rule(self, index: int) -> list[PermissionRuleSchema]:
        async with self._permission_rules_lock:
            store = PermissionRuleStore(self._permission_rules_path())
            current = await run_blocking(store.load)
            if index < 0 or index >= len(current):
                raise ConfigurationError(
                    f"permission rule index {index} is out of range or read-only"
                )
            updated = tuple(rule for idx, rule in enumerate(current) if idx != index)
            await run_blocking(store.save, updated)
        return await self.list_permission_rules()

    async def edit_mcp(
        self, name: str, body: UpdateMcpRequest | None, *, create: bool
    ) -> McpExtensionSchema | None:
        async with self._extensions_lock:
            original = await run_blocking(
                managed_mcp.edit_config, self._config, name, body, create=create
            )
            try:
                await self._reload_config(preferred_profile=self._config.selected_provider)
            except BaseException as error:
                await run_blocking(
                    managed_mcp.replace_config, self._config.state_dir / "config.toml", original
                )
                if isinstance(error, ConfigurationError):
                    raise ValueError("Cannot reload MCP configuration") from error
                raise
            return managed_mcp.summary(self._config.mcp_servers[name], set()) if body else None

    async def skill(
        self, scope: str, name: str, body: UpdateSkillRequest | None, *, create: bool, delete: bool
    ) -> SkillDetailResponse | None:
        async with self._extensions_lock:
            if delete:
                await run_blocking(self._skills.delete, scope, name)
                return None
            if body:
                await run_blocking(
                    self._skills.save, scope, name, body.description, body.content, create=create
                )
            item, markdown = await run_blocking(self._skills.read, scope, name)
            return SkillDetailResponse(
                name=item.name,
                description=item.description,
                source=scope,
                location=item.relative_path,
                content=editable_skill_body(markdown),
                markdown=markdown,
            )

    async def reload_extensions(self) -> ExtensionsResponse:
        async with self._extensions_lock:
            try:
                await self._reload_config(preferred_profile=self._config.selected_provider)
            except ConfigurationError as error:
                raise ValueError("Cannot reload extension configuration") from error
            return await run_blocking(self._discover_extensions)

    async def discover_extensions(self) -> ExtensionsResponse:
        async with self._extensions_lock:
            return await run_blocking(self._discover_extensions)

    def _discover_extensions(self) -> ExtensionsResponse:
        skills = [
            SkillExtensionSchema(
                name=item.name,
                description=item.description,
                source=scope,
                location=item.relative_path,
            )
            for scope in ("workspace", "user")
            for item in self._skills.list_scope(scope)
        ]
        external = managed_mcp.external_names(self._config)
        mcp_servers = [
            managed_mcp.summary(profile, external)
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
        persisted_rules = await run_blocking(
            lambda: PermissionRuleStore(self._permission_rules_path()).load()
        )
        root = await self.worktrees.session_root(session_id) if session_id else self.workspace_root
        binding = await self._application.create_binding(
            config=replace(self._config, cwd=root),
            resume_id=session_id,
            approver=approver,
            user_interaction=user_interaction,
            reasoning_effort=reasoning_effort,
            enable_background_tasks=True,
            enable_local_attached_terminals=self._interactive_terminal_enabled,
            inherited_permission_rules=persisted_rules,
        )
        binding.runner.set_interaction_mode(
            interaction_mode,
            unrestricted_auto=interaction_mode is InteractionMode.AUTO,
        )
        return binding

    async def checkpoints(self, session_id: str) -> TurnWorkspaceCheckpointCoordinator:
        root = await self.worktrees.session_root(session_id)
        coordinator = self._application.create_workspace_undo_coordinator(
            config=replace(self._config, cwd=root), interactive_terminals=self._terminals.get(root)
        )
        await coordinator.initialize()
        return coordinator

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
        *,
        baseline: bool = False,
    ) -> SessionDiffResponse:
        del binding
        if baseline:
            identifier = (await self.worktrees.aliases()).get(session_id)
            if not identifier:
                raise ConfigurationError("Baseline diff requires a managed worktree")
            snapshot = await self.worktrees.record(identifier)
            patch = await self.worktrees.service.baseline_patch(identifier)
            display = project_git_diff(patch.patch, redaction_values=self.redaction_values())
            return SessionDiffResponse(
                session_id=session_id,
                base_commit_sha=snapshot.base_commit_sha,
                files=[
                    SessionDiffFileSchema(
                        path=item.path,
                        status=item.status,
                        additions=item.additions,
                        deletions=item.deletions,
                    )
                    for item in patch.files
                ],
                unified_diff=display.text,
                scan_limited=display.completeness.value != "complete",
            )
        root = await self.worktrees.session_root(session_id)
        try:
            inspection = await self._git_inspection.inspect(
                root,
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

    async def _ensure_terminal_manager(self, root: Path) -> LocalInteractiveTerminalManager:
        async with self._terminal_lock:
            if root in self._terminals:
                return self._terminals[root]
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
            sandbox = self._application.create_local_process_sandbox(
                config=replace(self._config, cwd=root)
            )
            self._terminals[root] = LocalInteractiveTerminalManager(
                workspace=root,
                workspace_path_resolver=FilesystemWorkspacePathResolver(),
                permissions=permissions,
                sandbox_profile=self._config.sandbox_profile,
                local_process_sandbox=sandbox,
                protected_environment_variables=self._config.protected_environment_variables,
            )
            return self._terminals[root]

    async def create_terminal_session(
        self,
        *,
        root: Path,
        command: str | None,
        args: Sequence[str],
        cwd: str,
        columns: int,
        rows: int,
    ) -> InteractiveTerminalSession:
        if not self._interactive_terminal_enabled:
            raise TerminalError("interactive terminal is disabled in settings")
        manager = await self._ensure_terminal_manager(root)
        if command is None:
            executable, default_args = _default_shell_argv()
            argv_args: Sequence[str] = (*default_args, *args)
        else:
            executable = command
            argv_args = tuple(args)
        # Winsock needs SystemRoot even for loopback. Pass only shell lookup
        # variables through the manager's existing protection and sandbox policy.
        names = (
            ("PATH", "SystemRoot", "PATHEXT", "ComSpec", "SystemDrive")
            if os.name == "nt"
            else ("PATH",)
        )
        return await manager.create_exec(
            call_id=f"desktop-terminal-{uuid.uuid4().hex[:12]}",
            executable=executable,
            arguments=argv_args,
            cwd=cwd,
            env={key: os.environ[key] for key in names if key in os.environ},
            size=TerminalSize(columns, rows),
            output_capacity=DEFAULT_TERMINAL_OUTPUT_CAPACITY,
        )

    async def get_terminal_session(
        self,
        terminal_id: str,
    ) -> InteractiveTerminalSession | None:
        for manager in tuple(self._terminals.values()):
            with contextlib.suppress(TerminalError):
                session = await manager.get_session(terminal_id)
                if session is not None:
                    return session
        return None

    async def close_terminals(self, root: Path | None = None) -> None:
        async with self._terminal_lock:
            for path in tuple(self._terminals):
                if root is None or root == path:
                    await self._terminals.pop(path).shutdown()

    async def close(self) -> None:
        with contextlib.suppress(TerminalError):
            await self.close_terminals()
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

    application = await ApplicationComposition.open(settings, require_provider=False)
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
