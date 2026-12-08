"""Tests for WriteFileTool and its security, permission, diff, and undo wiring."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from neuro_code.application.agents.binding import tool_capability
from neuro_code.application.execution_policy import NORMAL_EXECUTION_BUDGET
from neuro_code.application.memory.instruction_tracker import InstructionTracker
from neuro_code.application.permissions.contracts import (
    PermissionApproval,
    PermissionRequest,
    build_permission_request,
)
from neuro_code.application.permissions.policy import (
    PermissionDecision,
    PermissionDecisionSource,
    PermissionEffect,
    PermissionManager,
    PermissionMode,
)
from neuro_code.application.permissions.scopes import PermissionScopeKind
from neuro_code.application.ports.model import (
    ModelCapability,
    ModelCapabilitySet,
    ModelProvider,
    ModelToolPolicy,
)
from neuro_code.application.ports.tools import ToolContext
from neuro_code.application.ports.workspace import FilesystemAccessOperation
from neuro_code.application.settings import ApplicationSettings
from neuro_code.application.workflows.subagent_capabilities import SubagentCapabilitySet
from neuro_code.bootstrap.composition import ApplicationComposition
from neuro_code.domain.agents.profile import AgentCapability
from neuro_code.domain.conversation.context import ModelContext
from neuro_code.domain.conversation.events import (
    ModelCompleted,
    ModelEvent,
    ModelToolCall,
)
from neuro_code.domain.conversation.messages import ToolCall
from neuro_code.domain.sandbox.models import SandboxProfile
from neuro_code.domain.tools import ToolDefinition
from neuro_code.domain.workspace_undo import WorkspaceUndoState
from neuro_code.infrastructure.tools.filesystem_mutation import (
    MAX_APPLY_PATCH_FILE_BYTES,
    WriteFileTool,
)
from neuro_code.infrastructure.tools.registry import default_tool_registry
from neuro_code.infrastructure.tools.workspace_diff import (
    WorkspaceDiffTool,
    WorkspaceMutationJournal,
)
from neuro_code.infrastructure.workspace.instructions import FilesystemInstructionDiscovery
from neuro_code.interfaces.acp.updates import _TOOL_KINDS
from neuro_code.interfaces.tui.controllers.tool_activity.presentation import (
    ToolActivityPresentationMixin,
)
from neuro_code.interfaces.tui.state import ToolFeedbackState
from neuro_code.shared.errors import ConfigurationError, ToolError


class _ClientFileSystemStub:
    def __init__(self, *, supports_read: bool = True, supports_write: bool = True) -> None:
        self.supports_read = supports_read
        self.supports_write = supports_write
        self.written: dict[Path, str] = {}

    async def read_text_file(
        self,
        path: Path,
        *,
        line: int | None = None,
        limit: int | None = None,
    ) -> str:
        del line, limit
        return self.written[path]

    async def write_text_file(self, path: Path, content: str) -> None:
        self.written[path] = content


class _ScriptedWriteProvider:
    provider_name = "fixture"
    model_name = "fixture-model"
    affinity_fingerprint = "fixture-affinity"
    context_window_tokens = None
    capabilities = ModelCapabilitySet(frozenset({ModelCapability.FUNCTION_TOOLS}))

    def __init__(self, turns: Sequence[Sequence[ModelEvent]]) -> None:
        self._turns = list(turns)

    async def stream(
        self,
        context: ModelContext,
        tools: Sequence[ToolDefinition],
        *,
        tool_policy: ModelToolPolicy | None = None,
    ) -> AsyncIterator[ModelEvent]:
        del context, tools, tool_policy
        events = self._turns.pop(0)
        for event in events:
            yield event


class _AllowApprover:
    def __init__(self) -> None:
        self.requests: list[PermissionRequest] = []

    async def request(self, request: PermissionRequest) -> PermissionApproval:
        self.requests.append(request)
        return PermissionApproval.allow_once()


class _PresentationHarness(ToolActivityPresentationMixin):
    pass


def _canonical_path(directory: str) -> Path:
    return Path(directory).resolve()


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        },
    )


class WriteFileToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_create_new_file_with_nested_parents_and_overwrite_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _canonical_path(directory)
            tool = WriteFileTool()
            context = ToolContext(root)

            # Create new nested file with CRLF preserved verbatim.
            plan = tool.prepare_filesystem_targets(
                {"path": "pkg/sub/hello.txt", "content": "line1\r\nline2\r\n"},
                context,
            )
            self.assertIsNotNone(plan)
            assert plan is not None
            self.assertEqual(plan.target_at(0).operation, FilesystemAccessOperation.CREATE)

            result = await tool.execute(
                {"path": "pkg/sub/hello.txt", "content": "line1\r\nline2\r\n"},
                ToolContext(root, filesystem_access_plan=plan),
            )
            self.assertFalse(result.is_error)
            self.assertIn("created pkg/sub/hello.txt", result.content)
            self.assertIsNotNone(result.metadata)
            assert result.metadata is not None
            self.assertTrue(result.metadata["created"])
            self.assertEqual(result.metadata["changed_files"], ["pkg/sub/hello.txt"])
            target = root / "pkg" / "sub" / "hello.txt"
            self.assertEqual(target.read_bytes(), b"line1\r\nline2\r\n")

            # Overwrite existing file: plan switches to UPDATE.
            update_plan = tool.prepare_filesystem_targets(
                {"path": "pkg/sub/hello.txt", "content": "replaced\n"},
                context,
            )
            assert update_plan is not None
            self.assertEqual(update_plan.target_at(0).operation, FilesystemAccessOperation.UPDATE)
            overwrite = await tool.execute(
                {"path": "pkg/sub/hello.txt", "content": "replaced\n"},
                ToolContext(root, filesystem_access_plan=update_plan),
            )
            self.assertFalse(overwrite.is_error)
            self.assertIn("wrote pkg/sub/hello.txt", overwrite.content)
            assert overwrite.metadata is not None
            self.assertFalse(overwrite.metadata["created"])
            self.assertEqual(target.read_bytes(), b"replaced\n")

    async def test_create_parents_false_and_validation_errors(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _canonical_path(directory)
            tool = WriteFileTool()
            (root / "dir").mkdir()
            (root / "file.txt").write_text("existing", encoding="utf-8")

            with self.assertRaisesRegex(ToolError, "parent directory does not exist"):
                await tool.execute(
                    {"path": "missing/child.txt", "content": "x", "create_parents": False},
                    ToolContext(root),
                )
            with self.assertRaisesRegex(ToolError, "target is a directory"):
                await tool.execute({"path": "dir", "content": "x"}, ToolContext(root))
            with self.assertRaisesRegex(ToolError, "parent path is not a directory"):
                await tool.execute(
                    {"path": "file.txt/child.txt", "content": "x"},
                    ToolContext(root),
                )
            with self.assertRaisesRegex(ToolError, "content must be a string"):
                await tool.execute({"path": "a.txt", "content": 123}, ToolContext(root))
            with self.assertRaisesRegex(ToolError, f"exceeds {MAX_APPLY_PATCH_FILE_BYTES}"):
                await tool.execute(
                    {"path": "big.txt", "content": "x" * (MAX_APPLY_PATCH_FILE_BYTES + 1)},
                    ToolContext(root),
                )

    async def test_security_boundaries_escape_symlink_sandbox_and_additional_roots(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _canonical_path(directory)
            workspace = root / "workspace"
            extra = root / "extra"
            workspace.mkdir()
            extra.mkdir()
            tool = WriteFileTool()

            with self.assertRaises(ToolError):
                tool.prepare_filesystem_targets(
                    {"path": "../outside.txt", "content": "nope"},
                    ToolContext(workspace),
                )
            with self.assertRaisesRegex(ToolError, "escapes the workspace"):
                await tool.execute(
                    {"path": "../outside.txt", "content": "nope"},
                    ToolContext(workspace),
                )

            with (
                patch(
                    "neuro_code.infrastructure.workspace.paths._is_link_like",
                    side_effect=lambda p: p.name == "link.txt",
                ),
                self.assertRaisesRegex(ToolError, "symlinks, junctions, or reparse points"),
            ):
                tool.prepare_filesystem_targets(
                    {"path": "link.txt", "content": "nope"},
                    ToolContext(workspace),
                )

            with (
                patch(
                    "neuro_code.infrastructure.tools.filesystem_security._is_link_like",
                    side_effect=lambda p: p.name == "linkdir",
                ),
                self.assertRaisesRegex(ToolError, "must not traverse symlinks or junctions"),
            ):
                await tool.execute(
                    {"path": "linkdir/file.txt", "content": "nope"},
                    ToolContext(workspace),
                )

            with self.assertRaisesRegex(ToolError, "prohibits workspace edits"):
                await tool.execute(
                    {"path": "a.txt", "content": "nope"},
                    ToolContext(workspace, sandbox_profile=SandboxProfile.READ_ONLY),
                )

            with self.assertRaisesRegex(
                ToolError,
                "sandboxed sessions permit only read access to additional workspace directories",
            ):
                await tool.execute(
                    {"path": str(extra / "out.txt"), "content": "nope"},
                    ToolContext(
                        workspace,
                        sandbox_profile=SandboxProfile.WORKSPACE,
                        additional_workspace_roots=(extra,),
                    ),
                )

    async def test_instruction_tracker_preflight_blocks_until_seen(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _canonical_path(directory)
            sub = root / "sub"
            sub.mkdir()
            (sub / "AGENTS.md").write_text("Follow local rules.\n", encoding="utf-8")
            tracker = InstructionTracker(
                FilesystemInstructionDiscovery(),
                root,
            )
            tool = WriteFileTool()
            context = ToolContext(root, instruction_tracker=tracker)

            first = await tool.execute({"path": "sub/new.py", "content": "x = 1\n"}, context)
            self.assertTrue(first.is_error)
            self.assertIsNotNone(first.metadata)
            assert first.metadata is not None
            self.assertEqual(first.metadata["preflight"], "new_instructions")
            self.assertFalse((sub / "new.py").exists())

            # Next model step observes the updated instructions before re-issuing write_file.
            tracker.model_context_result()
            second = await tool.execute({"path": "sub/new.py", "content": "x = 1\n"}, context)
            self.assertFalse(second.is_error)
            self.assertEqual((sub / "new.py").read_text(encoding="utf-8"), "x = 1\n")

    async def test_acp_client_filesystem_delegation_and_registry(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _canonical_path(directory)
            writable = _ClientFileSystemStub(supports_read=True, supports_write=True)
            readonly = _ClientFileSystemStub(supports_read=True, supports_write=False)

            writable_reg = default_tool_registry(client_file_system=writable)
            self.assertIn("write_file", writable_reg.names())
            self.assertTrue(writable_reg.has_synthetic_intent("write_file"))

            readonly_reg = default_tool_registry(client_file_system=readonly)
            self.assertNotIn("write_file", readonly_reg.names())
            self.assertNotIn("write_file", default_tool_registry(SandboxProfile.READ_ONLY).names())

            tool = WriteFileTool()
            self.assertIsNone(
                tool.prepare_filesystem_targets(
                    {"path": "remote.txt", "content": "hello"},
                    ToolContext(root, client_file_system=writable),
                )
            )
            result = await tool.execute(
                {"path": "remote.txt", "content": "hello"},
                ToolContext(root, client_file_system=writable),
            )
            self.assertFalse(result.is_error)
            assert result.metadata is not None
            self.assertTrue(result.metadata["client_delegated"])
            self.assertEqual(writable.written[root / "remote.txt"], "hello")

            with self.assertRaisesRegex(ToolError, "does not support text-file writes"):
                await tool.execute(
                    {"path": "remote.txt", "content": "hello"},
                    ToolContext(root, client_file_system=readonly),
                )

    def test_permissions_scopes_capabilities_budget_acp_and_tui_wiring(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _canonical_path(directory)
            tool = WriteFileTool()
            context = ToolContext(root)

            # AcceptEdits allows write_file.
            accept_edits = PermissionManager(mode=PermissionMode.ACCEPT_EDITS, interactive=False)
            normal_plan = tool.prepare_filesystem_targets(
                {"path": "src/app.py", "content": "x = 1\n"},
                context,
            )
            assert normal_plan is not None
            self.assertTrue(
                accept_edits.decide_targets(
                    "write_file",
                    normal_plan.targets,
                    side_effecting=True,
                ).allowed
            )

            # Interactive default ASK produces WORKSPACE_EDITS for ordinary files,
            # but withholds broad scope for protected credential paths.
            interactive = PermissionManager(mode=PermissionMode.DEFAULT, interactive=True)
            ask_decision = PermissionDecision(
                PermissionEffect.ASK,
                "interactive approval required",
                PermissionDecisionSource.DEFAULT,
            )
            candidates = interactive.scope_candidates(
                "write_file",
                {"path": "src/app.py", "content": "x = 1\n"},
                decision=ask_decision,
                targets=normal_plan.targets,
                workspace_root=root,
            )
            self.assertEqual(len(candidates), 1)
            self.assertEqual(candidates[0].kind, PermissionScopeKind.WORKSPACE_EDITS)

            secret_plan = tool.prepare_filesystem_targets(
                {"path": ".env", "content": "API_KEY=secret"},
                context,
            )
            assert secret_plan is not None
            self.assertEqual(
                interactive.scope_candidates(
                    "write_file",
                    {"path": ".env", "content": "API_KEY=secret"},
                    decision=ask_decision,
                    targets=secret_plan.targets,
                    workspace_root=root,
                ),
                (),
            )

            # Approval summary hides raw content.
            req = build_permission_request(
                "call-1",
                "write_file",
                {"path": "src/app.py", "content": "TOP_SECRET_VALUE"},
                "approval required",
            )
            self.assertIn("Write workspace file: src/app.py", req.summary)
            self.assertNotIn("TOP_SECRET_VALUE", req.summary)

            # Budget, AgentCapability, and read-only subagent guard.
            self.assertIn(
                "write_file",
                {entry.tool_name for entry in NORMAL_EXECUTION_BUDGET.per_tool_limits},
            )
            self.assertEqual(tool_capability("write_file"), AgentCapability.WORKSPACE_WRITE)
            with self.assertRaises(ConfigurationError):
                SubagentCapabilitySet(
                    allowed_tool_names=frozenset({"read_file", "write_file"}),
                    filesystem_read=True,
                    filesystem_write=False,
                    bash=False,
                    terminal=False,
                    background_tasks=False,
                    mcp_tool_names=frozenset(),
                    mcp_server_names=frozenset(),
                    network_access=SubagentCapabilitySet.from_runtime(
                        tool_names=("read_file",),
                        cwd=root,
                        sandbox_profile=SandboxProfile.OFF,
                        enable_background_tasks=False,
                        max_steps=4,
                    ).network_access,
                    cwd=root,
                    workspace_roots=(root,),
                    sandbox_profile=SandboxProfile.OFF,
                    max_steps=4,
                )

            # ACP kind and TUI fallback change report.
            self.assertEqual(_TOOL_KINDS["write_file"], "edit")
            self.assertEqual(_TOOL_KINDS["apply_patch"], "edit")
            harness = _PresentationHarness()
            report = harness._tool_change_report(
                ToolFeedbackState(
                    call_id="c1",
                    name="write_file",
                    entry_index=0,
                    phase="completed",
                    arguments={"path": "new.py", "content": "a = 1\nb = 2\n"},
                    metadata={"created": True},
                )
            )
            self.assertIsNotNone(report)
            assert report is not None
            self.assertEqual(report["files"][0]["status"], "created")
            self.assertEqual(report["files"][0]["additions"], 2)

    async def test_write_file_tracks_workspace_diff_and_triggers_turn_undo_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = _canonical_path(directory)
            repo = root / "repo"
            state_dir = root / "state"
            repo.mkdir()
            (repo / "existing.txt").write_text("before\n", encoding="utf-8")
            _git(repo, "init")
            _git(repo, "add", "existing.txt")
            _git(repo, "commit", "-m", "initial")

            # Verify WorkspaceMutationJournal recognizes write_file as structured edit.
            journal = WorkspaceMutationJournal()
            journal.begin_task()
            journal.before_mutation(
                (repo,),
                tool_name="write_file",
                explicit_redactions=(),
                target_paths=(str(repo / "journaled.txt"),),
            )
            await WriteFileTool().execute(
                {"path": "journaled.txt", "content": "hello\n"},
                ToolContext(repo),
            )
            journal.after_mutation(
                (repo,),
                tool_name="write_file",
                mutation_metadata=None,
                explicit_redactions=(),
                target_paths=(str(repo / "journaled.txt"),),
            )
            diff_result = await WorkspaceDiffTool().execute(
                {},
                ToolContext(repo, workspace_change_journal=journal),
            )
            self.assertIsNotNone(diff_result.metadata)
            assert diff_result.metadata is not None
            coverage: Mapping[str, Any] = diff_result.metadata["coverage"]  # type: ignore[assignment]
            self.assertTrue(coverage["structured_edits"])
            self.assertIn("journaled.txt", diff_result.metadata["added_files"])  # type: ignore[operator]
            (repo / "journaled.txt").unlink()

            # Verify full runtime pipeline: permission approval + write_file + /undo rollback.
            provider = _ScriptedWriteProvider(
                (
                    (
                        ModelToolCall(
                            ToolCall(
                                "call-write-new",
                                "write_file",
                                {"path": "created.py", "content": "VALUE = 1\n"},
                            )
                        ),
                        ModelToolCall(
                            ToolCall(
                                "call-write-update",
                                "write_file",
                                {"path": "existing.txt", "content": "after\n"},
                            )
                        ),
                        ModelCompleted(stop_reason="tool_calls"),
                    ),
                    (ModelCompleted(stop_reason="stop", response_text="done"),),
                )
            )
            approver = _AllowApprover()
            state_dir.mkdir(parents=True, exist_ok=True)
            (state_dir / "config.toml").write_text(
                """
[routing]
default = "fixture"

[providers.fixture]
protocol = "openai-chat"
model = "fixture-model"
base_url = "https://fixture.invalid/v1"
api_key_env = "FIXTURE_KEY"
""".strip()
                + "\n",
                encoding="utf-8",
            )
            env = {
                **os.environ,
                "HOME": str(root),
                "NEURO_CODE_HOME": str(state_dir),
                "FIXTURE_KEY": "fixture-secret",
            }
            with patch.dict("os.environ", env, clear=True):
                application = await ApplicationComposition.open(
                    ApplicationSettings(cwd=repo),
                    provider_factory=lambda config, failover: cast(ModelProvider, provider),
                )
                try:
                    binding = await application.create_binding(approver=approver)
                    try:
                        await binding.runner.run("write files")
                        self.assertEqual(len(approver.requests), 2)
                        self.assertTrue((repo / "created.py").exists())
                        self.assertEqual(
                            (repo / "existing.txt").read_text(encoding="utf-8"),
                            "after\n",
                        )

                        undo_result = await binding.undo_workspace()
                        self.assertEqual(undo_result.state, WorkspaceUndoState.ROLLED_BACK)
                        self.assertTrue(undo_result.restored)
                        self.assertFalse((repo / "created.py").exists())
                        self.assertEqual(
                            (repo / "existing.txt").read_text(encoding="utf-8"),
                            "before\n",
                        )
                    finally:
                        await binding.close()
                finally:
                    await application.close()


if __name__ == "__main__":
    unittest.main()
