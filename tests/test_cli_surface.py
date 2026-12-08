"""Focused unit tests for CLI interaction, inspection, sessions, and store boundaries."""

from __future__ import annotations

import argparse
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from unittest.mock import patch

from neuro_code.application.memory.compaction_runtime import (
    ContextCompactionCommandResult,
    ContextCompactionCommandStatus,
)
from neuro_code.application.ports.configuration import AppConfig, ProviderProfile
from neuro_code.application.ports.git_inspection import (
    GitChangeKind,
    GitDiffProjection,
    GitInspectionCompleteness,
    GitInspectionError,
    GitInspectionFailureKind,
    GitInspectionResult,
    GitInspectionView,
    GitRepositoryState,
    GitStatusEntry,
    GitStatusProjection,
)
from neuro_code.application.ports.storage import SessionStore
from neuro_code.application.ports.tools import MAX_TOOL_OUTPUT_ARTIFACT_READ_BYTES
from neuro_code.application.ports.user_interaction import (
    InteractionUnavailable,
    UserInputOption,
    UserInputRequest,
)
from neuro_code.application.runtime.agent import AgentRunResult
from neuro_code.application.settings import ApplicationSettings
from neuro_code.application.tools.service import SessionToolOutputArtifactApplicationService
from neuro_code.domain.conversation.events import AgentEvent, AgentEventKind
from neuro_code.domain.conversation.messages import ContentPart, Message, Role
from neuro_code.domain.execution import TurnInput, TurnRecoveryAttempt
from neuro_code.domain.sandbox import SandboxProfile
from neuro_code.domain.workspace.instructions import (
    InstructionDiscoveryResult,
    InstructionFile,
    InstructionRejection,
    InstructionRejectionReason,
)
from neuro_code.domain.workspace.skills import (
    SkillDiscoveryResult,
    SkillInfo,
    SkillRejection,
    SkillRejectionReason,
    SkillScope,
)
from neuro_code.domain.workspace_undo import (
    WorkspaceUndoReason,
    WorkspaceUndoResult,
    WorkspaceUndoState,
)
from neuro_code.infrastructure.persistence.output_artifacts import FileToolOutputArtifactStore
from neuro_code.infrastructure.persistence.sqlite_session import SqliteSessionStore
from neuro_code.interfaces.cli.contracts import CliServices
from neuro_code.interfaces.cli.inspection import (
    run_completions_command,
    run_inspect_command,
    run_providers_command,
    run_version_command,
)
from neuro_code.interfaces.cli.interaction import CliUserInteraction
from neuro_code.interfaces.cli.sessions import (
    SessionCliApplication,
    SessionCliServices,
    run_sessions_command,
)
from neuro_code.shared.errors import ConfigurationError, SessionError


def _sample_config(root: Path, *, with_provider: bool = True) -> AppConfig:
    providers: dict[str, ProviderProfile] = {}
    default_provider: str | None = None
    selected_provider: str | None = None
    fallback_providers: tuple[str, ...] = ()
    if with_provider:
        providers = {
            "primary": ProviderProfile(
                name="primary",
                protocol="openai-chat",
                model="fixture-model",
                base_url="https://api.example.invalid/v1",
                api_key_env="FIXTURE_KEY",
            ),
            "backup": ProviderProfile(
                name="backup",
                protocol="openai-chat",
                model="backup-model",
                base_url="https://backup.example.invalid/v1",
                api_key_env="BACKUP_KEY",
            ),
        }
        default_provider = "primary"
        selected_provider = "primary"
        fallback_providers = ("backup",)
    return AppConfig(
        cwd=root,
        state_dir=root / ".state",
        providers=providers,
        default_provider=default_provider,
        selected_provider=selected_provider,
        fallback_providers=fallback_providers,
        sandbox_profile=SandboxProfile.OFF,
    )


def _sample_git_result(root: Path) -> GitInspectionResult:
    return GitInspectionResult(
        repository=GitRepositoryState(
            root=root.resolve(),
            repository_id="a" * 40,
            head_sha="b" * 40,
            branch="main",
            detached=False,
            upstream="origin/main",
            ahead=1,
            behind=2,
        ),
        status=GitStatusProjection(
            entries=(
                GitStatusEntry(
                    path="src/new.py",
                    kind=GitChangeKind.RENAMED,
                    index_status="R",
                    worktree_status=".",
                    original_path="src/old.py",
                    submodule=True,
                ),
            ),
            staged_count=1,
            unstaged_count=0,
            untracked_count=0,
            unmerged_count=0,
        ),
        view=GitInspectionView.ALL,
        staged_diff=GitDiffProjection(
            text="diff --git a/src/old.py b/src/new.py",
            byte_count=36,
            completeness=GitInspectionCompleteness.COMPLETE,
            binary_paths=("assets/logo.png",),
            redacted=True,
        ),
        unstaged_diff=GitDiffProjection(
            text="",
            byte_count=0,
            completeness=GitInspectionCompleteness.COMPLETE,
            binary_paths=(),
            redacted=False,
        ),
    )


class _StubGitService:
    def __init__(self, result: GitInspectionResult | BaseException) -> None:
        self._result = result

    async def inspect(
        self,
        workspace: Path,
        view: GitInspectionView = GitInspectionView.ALL,
        /,
    ) -> GitInspectionResult:
        del workspace, view
        if isinstance(self._result, BaseException):
            raise self._result
        return self._result


class _StubInspectServices:
    def __init__(
        self,
        config: AppConfig,
        *,
        instructions: InstructionDiscoveryResult,
        skills: SkillDiscoveryResult,
        git_result: GitInspectionResult | BaseException,
    ) -> None:
        self._config = config
        self._instructions = instructions
        self._skills = skills
        self._git_result = git_result

    def load_config(self, cwd: Path | None) -> AppConfig:
        del cwd
        return self._config

    def discover_instructions(self, cwd: Path) -> InstructionDiscoveryResult:
        del cwd
        return self._instructions

    def discover_skills(self, cwd: Path) -> SkillDiscoveryResult:
        del cwd
        return self._skills

    def create_git_inspection_service(self, config: AppConfig) -> _StubGitService:
        del config
        return _StubGitService(self._git_result)


class _StubRunner:
    def __init__(self, compaction_result: ContextCompactionCommandResult) -> None:
        self._compaction_result = compaction_result

    async def compact_now(self) -> ContextCompactionCommandResult:
        return self._compaction_result

    async def retry_recovery(self, turn_id: str) -> AgentRunResult:
        return AgentRunResult(
            session_id="session-1",
            response=f"retried {turn_id}",
            items=(),
            messages=(),
            events=(),
            steps=2,
        )


class _StubBinding:
    def __init__(
        self,
        runner: _StubRunner,
        undo_result: WorkspaceUndoResult,
    ) -> None:
        self._runner = runner
        self._undo_result = undo_result

    @property
    def runner(self) -> _StubRunner:
        return self._runner

    async def undo_workspace(self) -> WorkspaceUndoResult:
        return self._undo_result


class _StubApplication:
    def __init__(self, binding: _StubBinding) -> None:
        self._binding = binding
        self.closed = False

    async def config_for_session_resume(self, session_id: str) -> object:
        return session_id

    async def create_binding(self, *, resume_id: str | None = None) -> _StubBinding:
        del resume_id
        return self._binding

    async def close(self) -> None:
        self.closed = True


class _StubSessionCliServices:
    def __init__(
        self,
        config: AppConfig,
        store: SqliteSessionStore,
        application: _StubApplication,
    ) -> None:
        self._config = config
        self._store = store
        self._application = application

    def load_config(self, cwd: Path | None) -> AppConfig:
        del cwd
        return self._config

    async def create_session_store(self, config: AppConfig) -> SessionStore:
        del config
        return self._store

    def create_tool_output_artifact_service(
        self,
        config: AppConfig,
        store: SessionStore,
    ) -> SessionToolOutputArtifactApplicationService:
        artifact_store = FileToolOutputArtifactStore(config.state_dir / "tool-output")
        return SessionToolOutputArtifactApplicationService(
            store,
            artifact_store,
            garbage_collector=artifact_store,
        )

    async def open_application(self, settings: ApplicationSettings) -> SessionCliApplication:
        del settings
        return self._application


def _sessions_args(**overrides: object) -> argparse.Namespace:
    defaults: dict[str, object] = {
        "session_action": "list",
        "query": None,
        "title": None,
        "json": False,
        "action": "inspect",
        "reason": "explicit_user_resolution",
        "limit": 50,
        "offset": 0,
        "include_content": False,
        "max_bytes": MAX_TOOL_OUTPUT_ARTIFACT_READ_BYTES,
        "prune": False,
        "cwd": None,
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


class CliUserInteractionTests(unittest.IsolatedAsyncioTestCase):
    async def test_cli_user_interaction_covers_tty_options_and_free_text_rules(self) -> None:
        req = UserInputRequest(
            request_id="req-1",
            question="Choose strategy?",
            options=(
                UserInputOption("opt-a", "Fast", "minimal checks"),
                UserInputOption("opt-b", "Thorough"),
            ),
            allow_free_text=True,
        )
        with self.assertRaises(InteractionUnavailable):
            await CliUserInteraction(interactive=False).request(req)

        with (
            patch("neuro_code.interfaces.cli.interaction.sys.stdin.isatty", return_value=False),
            self.assertRaises(InteractionUnavailable),
        ):
            await CliUserInteraction(interactive=True).request(req)

        with (
            patch("neuro_code.interfaces.cli.interaction.sys.stdin.isatty", return_value=True),
            patch("builtins.input", return_value="   "),
            redirect_stdout(io.StringIO()),
            self.assertRaises(InteractionUnavailable),
        ):
            await CliUserInteraction(interactive=True).request(req)

        buf = io.StringIO()
        with (
            patch("neuro_code.interfaces.cli.interaction.sys.stdin.isatty", return_value=True),
            patch("builtins.input", return_value="1"),
            redirect_stdout(buf),
        ):
            response = await CliUserInteraction(interactive=True).request(req)
        self.assertEqual(response.selected_option, "1")
        self.assertIn("Fast — minimal checks", buf.getvalue())

        with (
            patch("neuro_code.interfaces.cli.interaction.sys.stdin.isatty", return_value=True),
            patch("builtins.input", return_value="custom note"),
            redirect_stdout(io.StringIO()),
        ):
            free_resp = await CliUserInteraction(interactive=True).request(req)
        self.assertEqual(free_resp.text, "custom note")

        strict_req = UserInputRequest(
            request_id="req-2",
            question="Pick only one",
            options=(UserInputOption("opt-a", "Only"),),
            allow_free_text=False,
        )
        with (
            patch("neuro_code.interfaces.cli.interaction.sys.stdin.isatty", return_value=True),
            patch("builtins.input", return_value="free text"),
            redirect_stdout(io.StringIO()),
            self.assertRaises(InteractionUnavailable),
        ):
            await CliUserInteraction(interactive=True).request(strict_req)


class CliInspectionSurfaceTests(unittest.TestCase):
    def test_version_and_completions_render_every_format(self) -> None:
        plain = io.StringIO()
        with redirect_stdout(plain):
            self.assertEqual(run_version_command(argparse.Namespace(json=False)), 0)
        self.assertIn("neuro-code ", plain.getvalue())

        as_json = io.StringIO()
        with redirect_stdout(as_json):
            self.assertEqual(run_version_command(argparse.Namespace(json=True)), 0)
        self.assertEqual(json.loads(as_json.getvalue())["name"], "neuro-code")

        for shell, marker in (
            ("bash", "complete -F _neuro_code"),
            ("zsh", "#compdef neuro"),
            ("fish", "complete -c neuro"),
            ("powershell", "Register-ArgumentCompleter"),
        ):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(run_completions_command(argparse.Namespace(shell=shell)), 0)
            self.assertIn(marker, out.getvalue())

    def test_inspect_config_git_and_providers_plain_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            instructions = InstructionDiscoveryResult(
                files=(
                    InstructionFile(
                        relative_path="AGENTS.md",
                        content="be concise",
                        depth=0,
                    ),
                ),
                rejections=(
                    InstructionRejection(
                        relative_path="bad/AGENTS.md",
                        reason=InstructionRejectionReason.SYMLINK_ESCAPE,
                    ),
                ),
                fingerprint="f" * 64,
            )
            skills = SkillDiscoveryResult(
                files=(
                    SkillInfo(
                        name="demo",
                        description="Demo skill",
                        when_to_use="whenever demoing",
                        relative_path=".agents/skills/demo/SKILL.md",
                        scope=SkillScope.LOCAL,
                        depth=0,
                        root=root,
                    ),
                ),
                rejections=(
                    SkillRejection(
                        relative_path=".agents/skills/bad/SKILL.md",
                        reason=SkillRejectionReason.SYMLINK_ESCAPE,
                        scope=SkillScope.LOCAL,
                    ),
                ),
                fingerprint="e" * 64,
            )
            services = _StubInspectServices(
                _sample_config(root, with_provider=True),
                instructions=instructions,
                skills=skills,
                git_result=_sample_git_result(root),
            )
            cli_services = cast(CliServices, services)

            # Plain & JSON config inspect
            out_plain = io.StringIO()
            with redirect_stdout(out_plain):
                run_inspect_command(
                    argparse.Namespace(cwd=root, json=False, inspect_kind=None, view="all"),
                    cli_services,
                )
            self.assertIn("instruction_rejections:", out_plain.getvalue())
            self.assertIn("skill_rejections:", out_plain.getvalue())

            out_json = io.StringIO()
            with redirect_stdout(out_json):
                run_inspect_command(
                    argparse.Namespace(cwd=root, json=True, inspect_kind=None, view="all"),
                    cli_services,
                )
            parsed = json.loads(out_json.getvalue())
            self.assertEqual(len(parsed["instructions"]["files"]), 1)
            self.assertEqual(len(parsed["skills"]["files"]), 1)

            with self.assertRaisesRegex(ConfigurationError, "--view is only valid"):
                run_inspect_command(
                    argparse.Namespace(cwd=root, json=False, inspect_kind=None, view="status"),
                    cli_services,
                )

            # Plain & JSON git inspect + failure path
            git_plain = io.StringIO()
            with redirect_stdout(git_plain):
                run_inspect_command(
                    argparse.Namespace(cwd=root, json=False, inspect_kind="git", view="all"),
                    cli_services,
                )
            self.assertIn("from src/old.py", git_plain.getvalue())
            self.assertIn("assets/logo.png", git_plain.getvalue())

            git_json = io.StringIO()
            with redirect_stdout(git_json):
                run_inspect_command(
                    argparse.Namespace(cwd=root, json=True, inspect_kind="git", view="all"),
                    cli_services,
                )
            self.assertEqual(json.loads(git_json.getvalue())["repository"]["branch"], "main")

            failing_services = cast(
                CliServices,
                _StubInspectServices(
                    _sample_config(root, with_provider=False),
                    instructions=InstructionDiscoveryResult(
                        files=(), rejections=(), fingerprint="0" * 64
                    ),
                    skills=SkillDiscoveryResult(files=(), rejections=(), fingerprint="0" * 64),
                    git_result=GitInspectionError(
                        "not a repo", kind=GitInspectionFailureKind.NOT_REPOSITORY
                    ),
                ),
            )
            with self.assertRaisesRegex(ConfigurationError, "git inspection failed"):
                run_inspect_command(
                    argparse.Namespace(cwd=root, json=False, inspect_kind="git", view="all"),
                    failing_services,
                )

            # No-provider plain config + providers list/inspect
            empty_plain = io.StringIO()
            with redirect_stdout(empty_plain):
                run_inspect_command(
                    argparse.Namespace(cwd=root, json=False, inspect_kind=None, view="all"),
                    failing_services,
                )
            self.assertIn("provider: (not configured)", empty_plain.getvalue())

            for cmd_args, expected in (
                (argparse.Namespace(cwd=root, provider_command="list", json=False), "primary"),
                (argparse.Namespace(cwd=root, provider_command="list", json=True), '"backup"'),
                (
                    argparse.Namespace(
                        cwd=root, provider_command="inspect", profile="primary", json=False
                    ),
                    "protocol: openai-chat",
                ),
                (
                    argparse.Namespace(
                        cwd=root, provider_command="inspect", profile="primary", json=True
                    ),
                    '"openai-chat"',
                ),
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    run_providers_command(cmd_args, cli_services)
                self.assertIn(expected, buf.getvalue())

            empty_list = io.StringIO()
            with redirect_stdout(empty_list):
                run_providers_command(
                    argparse.Namespace(cwd=root, provider_command="list", json=False),
                    failing_services,
                )
            self.assertIn("No provider profiles configured.", empty_list.getvalue())

            with self.assertRaisesRegex(ConfigurationError, "no provider profile was selected"):
                run_providers_command(
                    argparse.Namespace(
                        cwd=root, provider_command="inspect", profile=None, json=False
                    ),
                    failing_services,
                )
            with self.assertRaisesRegex(ConfigurationError, "does not exist"):
                run_providers_command(
                    argparse.Namespace(
                        cwd=root, provider_command="inspect", profile="missing", json=False
                    ),
                    cli_services,
                )


class CliSessionsSurfaceTests(unittest.IsolatedAsyncioTestCase):
    async def test_sessions_cli_actions_and_validation_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = _sample_config(root)
            store = SqliteSessionStore(config.state_dir / "sessions.db")
            await store.initialize()

            runner = _StubRunner(
                ContextCompactionCommandResult(
                    status=ContextCompactionCommandStatus.COMPLETED,
                    triggered=True,
                    compaction_id="cmp-1",
                    source_item_count=10,
                    candidate_item_count=4,
                    summary_tokens=120,
                    summary_truncated=False,
                )
            )
            application = _StubApplication(
                _StubBinding(
                    runner,
                    WorkspaceUndoResult(state=WorkspaceUndoState.ROLLED_BACK, restored=True),
                )
            )
            services = cast(SessionCliServices, _StubSessionCliServices(config, store, application))

            # Empty list plain + json
            buf = io.StringIO()
            with redirect_stdout(buf):
                await run_sessions_command(_sessions_args(session_action="list"), services)
            self.assertIn("No sessions found.", buf.getvalue())

            # Create session + save message for search/rename/list
            session_id = await store.create_session(str(root), "primary", "fixture-model")
            await store.save_messages(session_id, [Message(Role.USER, "alpha needle prompt")])

            for args, expected in (
                (_sessions_args(session_action="list"), session_id),
                (_sessions_args(session_action="list", json=True), session_id),
                (
                    _sessions_args(session_action="search", query="needle", include_content=True),
                    "match=",
                ),
                (_sessions_args(session_action="search", query="needle", json=True), session_id),
                (
                    _sessions_args(session_action="search", query="nonexistentword"),
                    "No matching sessions",
                ),
                (
                    _sessions_args(session_action="rename", query=session_id, title="Renamed"),
                    "Renamed session",
                ),
                (
                    _sessions_args(
                        session_action="rename", query=session_id, title="Renamed 2", json=True
                    ),
                    "Renamed 2",
                ),
                (_sessions_args(session_action="compact", query=session_id), "cmp-1"),
                (_sessions_args(session_action="compact", query=session_id, json=True), '"cmp-1"'),
                (_sessions_args(session_action="undo", query=session_id), "Workspace restored"),
                (
                    _sessions_args(session_action="undo", query=session_id, json=True),
                    '"rolled_back"',
                ),
                (_sessions_args(session_action="artifacts", prune=True), "Pruned 0 artifact(s)"),
                (_sessions_args(session_action="artifacts", prune=True, json=True), '"deleted": 0'),
                (
                    _sessions_args(session_action="artifacts", query=session_id),
                    "No tool output artifacts",
                ),
                (_sessions_args(session_action="artifacts", query=session_id, json=True), "[]"),
                (
                    _sessions_args(session_action="recover", query=session_id),
                    "No turn recovery attempts",
                ),
                (_sessions_args(session_action="recover", query=session_id, json=True), "[]"),
            ):
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(await run_sessions_command(args, services), 0)
                self.assertIn(expected, out.getvalue())

            # Undo unavailable variants
            for undo_res, expected_text in (
                (
                    WorkspaceUndoResult(
                        state=WorkspaceUndoState.UNAVAILABLE,
                        reason=WorkspaceUndoReason.LIVE_MUTATOR,
                    ),
                    "live mutator",
                ),
                (
                    WorkspaceUndoResult(
                        state=WorkspaceUndoState.UNAVAILABLE,
                        reason=WorkspaceUndoReason.NO_CHECKPOINT,
                    ),
                    "No workspace undo",
                ),
                (
                    WorkspaceUndoResult(
                        state=WorkspaceUndoState.UNAVAILABLE,
                        reason=WorkspaceUndoReason.HEAD_CHANGED,
                    ),
                    "head_changed",
                ),
            ):
                app_var = _StubApplication(_StubBinding(runner, undo_res))
                svc_var = cast(SessionCliServices, _StubSessionCliServices(config, store, app_var))
                out = io.StringIO()
                with redirect_stdout(out):
                    await run_sessions_command(
                        _sessions_args(session_action="undo", query=session_id), svc_var
                    )
                self.assertIn(expected_text, out.getvalue())

            # Artifact list + read (plain + truncated + json)
            artifact_store = FileToolOutputArtifactStore(config.state_dir / "tool-output")
            stored = await artifact_store.save(tool_name="bash", content=b"line1\nline2\nline3")
            await store.append_event(
                session_id,
                AgentEvent.create(
                    1,
                    AgentEventKind.TOOL_COMPLETED,
                    {
                        "tool_name": "bash",
                        "metadata": {
                            "output_artifact_id": stored.artifact_id,
                            "output_artifact_path": stored.relative_path,
                            "output_artifact_bytes": stored.byte_count,
                            "output_artifact_truncated": stored.truncated,
                        },
                    },
                ),
            )
            for args, expected in (
                (_sessions_args(session_action="artifacts", query=session_id), stored.artifact_id),
                (
                    _sessions_args(
                        session_action="artifacts",
                        query=session_id,
                        title=stored.artifact_id,
                        max_bytes=5,
                    ),
                    "[output truncated",
                ),
                (
                    _sessions_args(
                        session_action="artifacts",
                        query=session_id,
                        title=stored.artifact_id,
                        json=True,
                    ),
                    stored.artifact_id,
                ),
            ):
                out = io.StringIO()
                with redirect_stdout(out):
                    await run_sessions_command(args, services)
                self.assertIn(expected, out.getvalue())

            # Recovery inspect / abandon / retry
            attempt = TurnRecoveryAttempt.create(
                turn_id="turn-rec-1",
                session_id=session_id,
                input=TurnInput("retry me", (ContentPart.from_text("retry me"),)),
                accepted_at=datetime.now(UTC),
            )
            await store.start_turn_attempt(attempt)
            for args, expected in (
                (
                    _sessions_args(session_action="recover", query=session_id, action="inspect"),
                    "turn-rec-1",
                ),
                (
                    _sessions_args(
                        session_action="recover",
                        query=session_id,
                        action="retry",
                        title="turn-rec-1",
                    ),
                    "retried",
                ),
                (
                    _sessions_args(
                        session_action="recover",
                        query=session_id,
                        action="retry",
                        title="turn-rec-1",
                        json=True,
                    ),
                    '"retried"',
                ),
                (
                    _sessions_args(
                        session_action="recover",
                        query=session_id,
                        action="abandon",
                        title="turn-rec-1",
                    ),
                    "abandoned",
                ),
            ):
                out = io.StringIO()
                with redirect_stdout(out):
                    await run_sessions_command(args, services)
                self.assertIn(expected, out.getvalue())

            # Validation errors across actions
            for bad_args in (
                _sessions_args(session_action="undo", query=""),
                _sessions_args(session_action="undo", query=session_id, title="extra"),
                _sessions_args(session_action="recover", query=""),
                _sessions_args(session_action="recover", query=session_id, limit=5),
                _sessions_args(
                    session_action="recover", query=session_id, action="inspect", title="t"
                ),
                _sessions_args(
                    session_action="recover", query=session_id, action="abandon", title=""
                ),
                _sessions_args(
                    session_action="recover", query=session_id, action="bogus", title="t"
                ),
                _sessions_args(session_action="compact", query=""),
                _sessions_args(session_action="compact", query=session_id, title="extra"),
                _sessions_args(session_action="artifacts", prune=True, query=session_id),
                _sessions_args(session_action="artifacts", prune=True, limit=5),
                _sessions_args(session_action="artifacts", query=""),
                _sessions_args(session_action="artifacts", query=session_id, offset=1),
                _sessions_args(session_action="artifacts", query=session_id, max_bytes=10),
                _sessions_args(session_action="artifacts", query=session_id, title="a", limit=5),
                _sessions_args(session_action="list", prune=True),
                _sessions_args(session_action="search", query="ok", title="extra"),
                _sessions_args(session_action="search", query="  "),
                _sessions_args(session_action="rename", query="", title="t"),
                _sessions_args(session_action="rename", query=session_id, title=" "),
                _sessions_args(session_action="rename", query=session_id, title="t", limit=5),
                _sessions_args(session_action="list", query="extra"),
                _sessions_args(session_action="list", title="extra"),
                _sessions_args(session_action="list", offset=1),
            ):
                with self.assertRaises(ConfigurationError):
                    await run_sessions_command(bad_args, services)

    async def test_sqlite_store_validation_and_peek_edge_cases(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "sessions.db"
            store = SqliteSessionStore(db_path)
            # Peek on missing db returns None without creating it.
            self.assertIsNone(await store.peek_session_sandbox_profile("missing"))
            self.assertFalse(db_path.exists())

            await store.initialize()
            session_id = await store.create_session(str(directory), "p", "m")
            await store.save_messages(session_id, [Message(Role.USER, "hello world")])

            with self.assertRaises(SessionError):
                await store.list_sessions(limit=0)
            with self.assertRaises(SessionError):
                await store.list_sessions_page(limit=0)
            with self.assertRaises(SessionError):
                await store.list_sessions_page(limit=5, before_id="abc")
            with self.assertRaises(SessionError):
                await store.list_sessions_page(
                    limit=5,
                    before_updated_at=datetime(2026, 1, 1, tzinfo=UTC).replace(tzinfo=None),
                    before_id="abc",
                )
            with self.assertRaises(SessionError):
                await store.list_sessions_page(
                    limit=5,
                    before_updated_at=datetime(2026, 1, 1, tzinfo=UTC),
                    before_id="",
                )
            with self.assertRaises(SessionError):
                await store.list_projects(limit=0)
            with self.assertRaises(SessionError):
                await store.create_project("demo", "   ")
            with self.assertRaises(SessionError):
                await store.assign_session_project(session_id, "   ")
            with self.assertRaises(SessionError):
                await store.list_sessions_by_project(None, limit=0)
            with self.assertRaises(SessionError):
                await store.search_sessions("   ")
            with self.assertRaises(SessionError):
                await store.search_sessions("x" * 1001)
            with self.assertRaises(SessionError):
                await store.search_sessions("hello", cwd="")
            with self.assertRaises(SessionError):
                await store.search_sessions("hello", limit=0)
            with self.assertRaises(SessionError):
                await store.search_sessions("hello", offset=-1)
            with self.assertRaises(SessionError):
                await store.search_sessions("!!!")
            with self.assertRaises(ValueError):
                await store.load_session_items_bounded(session_id, max_bytes=0)
            with self.assertRaises(SessionError):
                await store.load_session_items_bounded(session_id, max_bytes=2)

            # Peek rejects active WAL sidecar cleanly.
            wal_file = db_path.with_name(f"{db_path.name}-wal")
            wal_file.write_bytes(b"active")
            try:
                with self.assertRaisesRegex(SessionError, "active WAL"):
                    await store.peek_session_sandbox_profile(session_id)
            finally:
                wal_file.unlink(missing_ok=True)
                db_path.with_name(f"{db_path.name}-shm").unlink(missing_ok=True)

            # Peek on valid DB without WAL returns None for unknown session and profile for known.
            plain_db = Path(directory) / "plain.db"
            conn = sqlite3.connect(plain_db)
            conn.execute("CREATE TABLE other(id TEXT)")
            conn.commit()
            conn.close()
            self.assertIsNone(await SqliteSessionStore(plain_db).peek_session_sandbox_profile("s1"))


if __name__ == "__main__":
    unittest.main()
