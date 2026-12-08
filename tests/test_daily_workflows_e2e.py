"""Phase 7 community daily-workflow end-to-end acceptance suite.

Exercises the seven core daily workflows through real composition, persistence,
tool execution, workspace checkpointing, project memory, automatic compaction,
local MCP stdio transport, parallel read-only subagent execution, ACP client
filesystem/terminal delegation, and cross-platform sandbox boundaries.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from acp.interfaces import Client
from acp.schema import (
    AgentMessageChunk,
    AllowedOutcome,
    ClientCapabilities,
    CreateTerminalResponse,
    EnvVariable,
    FileSystemCapabilities,
    Implementation,
    PermissionOption,
    ReadTextFileResponse,
    ReleaseTerminalResponse,
    RequestPermissionResponse,
    TerminalOutputResponse,
    TextContentBlock,
    ToolCallUpdate,
    WaitForTerminalExitResponse,
    WriteTextFileResponse,
)

from neuro_code.application.memory.project_memory_extraction import (
    ProjectMemoryExtractionManager,
    ProjectMemoryExtractionStatus,
)
from neuro_code.application.permissions.contracts import (
    PermissionApproval,
    PermissionApprovalKind,
    PermissionRequest,
)
from neuro_code.application.ports.agent_preferences import AgentPreferences
from neuro_code.application.ports.model import (
    ModelCapability,
    ModelCapabilitySet,
    ModelProvider,
    ModelToolPolicy,
)
from neuro_code.application.settings import ApplicationSettings
from neuro_code.bootstrap.cli import BootstrapCliServices
from neuro_code.bootstrap.composition import ApplicationComposition
from neuro_code.domain.conversation.compaction import DurableCompactionItem
from neuro_code.domain.conversation.context import ModelContext
from neuro_code.domain.conversation.events import (
    AgentEventKind,
    ModelCompleted,
    ModelEvent,
    ModelTextDelta,
    ModelToolCall,
)
from neuro_code.domain.conversation.messages import Message, Role, SyntheticReason, ToolCall
from neuro_code.domain.conversation.prompt_continuity import ModelRequestSource
from neuro_code.domain.execution import AgentExecutionStatus
from neuro_code.domain.sandbox import SandboxProfile
from neuro_code.domain.session_tasks import SessionTaskKind, SessionTaskStatus
from neuro_code.domain.tools import ToolDefinition
from neuro_code.domain.workspace_undo import WorkspaceUndoState
from neuro_code.infrastructure.tools.registry import default_tool_registry
from neuro_code.interfaces.acp.agent import NeuroCodeAcpAgent
from neuro_code.interfaces.cli.app import run as run_cli

MCP_FIXTURE = Path(__file__).parent / "fixtures" / "mcp_stdio_server.py"


def _isolated_env(home_dir: Path, state_dir: Path) -> dict[str, str]:
    """Preserve OS tooling paths while isolating Neuro Code home/state/env."""

    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("NEURO_CODE_")
        and key
        not in {
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
            "GEMINI_API_KEY",
            "DEEPSEEK_API_KEY",
            "XAI_API_KEY",
        }
    }
    env["HOME"] = str(home_dir)
    env["USERPROFILE"] = str(home_dir)
    env["NEURO_CODE_HOME"] = str(state_dir)
    env["FIXTURE_API_KEY"] = "fixture-key-value"
    return env


def _write_provider_config(
    state_dir: Path,
    *,
    context_window_tokens: int = 32_000,
    max_output_tokens: int = 1024,
) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "config.toml").write_text(
        f"""
[routing]
default = "fixture"

[providers.fixture]
protocol = "openai-chat"
model = "fixture-model"
base_url = "https://fixture.example/v1"
api_key_env = "FIXTURE_API_KEY"
context_window_tokens = {context_window_tokens}
max_output_tokens = {max_output_tokens}
""".strip()
        + "\n",
        encoding="utf-8",
    )


def _init_git_repo(repo_root: Path) -> None:
    """Create a real minimal Git repository with one initial commit."""

    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Neuro Acceptance",
        "GIT_AUTHOR_EMAIL": "acceptance@example.invalid",
        "GIT_COMMITTER_NAME": "Neuro Acceptance",
        "GIT_COMMITTER_EMAIL": "acceptance@example.invalid",
    }
    for command in (
        ["git", "init", "-q"],
        ["git", "add", "."],
        ["git", "commit", "-q", "-m", "initial commit"],
    ):
        subprocess.run(
            command,
            cwd=repo_root,
            env=env,
            check=True,
            capture_output=True,
        )


class _AlwaysAllowApprover:
    """Interactive approver double that records and approves permission prompts."""

    def __init__(self) -> None:
        self.requests: list[PermissionRequest] = []

    async def request(self, request: PermissionRequest) -> PermissionApproval:
        self.requests.append(request)
        return PermissionApproval(
            kind=PermissionApprovalKind.ALLOW_ONCE,
            reason="approved by daily workflow acceptance test",
        )


class _ScriptedModelProvider:
    """Deterministic ModelProvider backed by an async stream callback."""

    capabilities = ModelCapabilitySet.from_supported(ModelCapability.FUNCTION_TOOLS)

    def __init__(
        self,
        handler: Callable[
            [ModelContext, Sequence[ToolDefinition], ModelToolPolicy],
            AsyncIterator[ModelEvent],
        ],
        *,
        provider_name: str = "fixture",
        model_name: str = "fixture-model",
        context_affinity: str | None = "profile-v1:fixture",
    ) -> None:
        self._handler = handler
        self.provider_name = provider_name
        self.model_name = model_name
        self.context_affinity = context_affinity

    async def stream(
        self,
        context: ModelContext,
        tools: Sequence[ToolDefinition],
        *,
        tool_policy: ModelToolPolicy = ModelToolPolicy.ALLOWED,
    ) -> AsyncIterator[ModelEvent]:
        async for event in self._handler(context, tools, tool_policy):
            yield event


class _RecordingAcpClient:
    """In-process ACP client implementing FS read/write, terminal, and approvals."""

    def __init__(self, files: dict[Path, str]) -> None:
        self.files = {path.resolve(): content for path, content in files.items()}
        self.updates: list[tuple[str, Any]] = []
        self.permission_requests: list[tuple[str, ToolCallUpdate, list[PermissionOption]]] = []
        self.read_text_file_requests: list[tuple[str, str]] = []
        self.write_text_file_requests: list[tuple[str, str, str]] = []
        self.create_terminal_requests: list[tuple[str, str, list[str] | None, str | None]] = []
        self.released_terminals: list[tuple[str, str]] = []

    async def session_update(self, session_id: str, update: Any, **_kwargs: Any) -> None:
        self.updates.append((session_id, update))

    async def request_permission(
        self,
        session_id: str,
        tool_call: ToolCallUpdate,
        options: list[PermissionOption],
        **_kwargs: Any,
    ) -> RequestPermissionResponse:
        self.permission_requests.append((session_id, tool_call, options))
        return RequestPermissionResponse(
            outcome=AllowedOutcome(outcome="selected", option_id="allow_once")
        )

    def _resolve_key(self, path: str) -> Path:
        return Path(path).resolve()

    def _write_disk_file(self, resolved: Path, content: str) -> None:
        self.files[resolved] = content
        resolved.write_text(content, encoding="utf-8")

    async def read_text_file(
        self,
        session_id: str,
        path: str,
        line: int | None = None,
        limit: int | None = None,
        **_kwargs: Any,
    ) -> ReadTextFileResponse:
        del line, limit
        self.read_text_file_requests.append((session_id, path))
        return ReadTextFileResponse(content=self.files[self._resolve_key(path)])

    async def write_text_file(
        self,
        session_id: str,
        path: str,
        content: str,
        **_kwargs: Any,
    ) -> WriteTextFileResponse:
        self.write_text_file_requests.append((session_id, path, content))
        self._write_disk_file(self._resolve_key(path), content)
        return WriteTextFileResponse()

    async def create_terminal(
        self,
        session_id: str,
        command: str,
        args: list[str] | None = None,
        env: list[EnvVariable] | None = None,
        cwd: str | None = None,
        output_byte_limit: int | None = None,
        **_kwargs: Any,
    ) -> CreateTerminalResponse:
        del env, output_byte_limit
        self.create_terminal_requests.append((session_id, command, args, cwd))
        return CreateTerminalResponse(terminal_id="acp-term-1")

    async def wait_for_terminal_exit(
        self,
        session_id: str,
        terminal_id: str,
        **_kwargs: Any,
    ) -> WaitForTerminalExitResponse:
        del session_id, terminal_id
        return WaitForTerminalExitResponse(exit_code=0)

    async def terminal_output(
        self,
        session_id: str,
        terminal_id: str,
        **_kwargs: Any,
    ) -> TerminalOutputResponse:
        del session_id, terminal_id
        return TerminalOutputResponse(output="acp-client-terminal-ok\n", truncated=False)

    async def release_terminal(
        self,
        session_id: str,
        terminal_id: str,
        **_kwargs: Any,
    ) -> ReleaseTerminalResponse:
        self.released_terminals.append((session_id, terminal_id))
        return ReleaseTerminalResponse()

    async def kill_terminal(self, session_id: str, terminal_id: str, **_kwargs: Any) -> None:
        del session_id, terminal_id


class DailyWorkflowsEndToEndTests(unittest.IsolatedAsyncioTestCase):
    """Acceptance suite for the seven Phase 7 daily community workflows."""

    async def _wait_for_extraction_outcome(
        self,
        manager: ProjectMemoryExtractionManager,
    ) -> ProjectMemoryExtractionStatus:
        deadline = asyncio.get_running_loop().time() + 15.0
        while True:
            terminal = [
                outcome.status
                for outcome in manager.outcomes
                if outcome.status is not ProjectMemoryExtractionStatus.SCHEDULED
            ]
            if terminal:
                return terminal[-1]
            if asyncio.get_running_loop().time() >= deadline:
                self.fail("timed out waiting for background project memory extraction")
            await asyncio.sleep(0.02)

    async def test_1_first_run_coding_read_only_check_and_undo_rollback(self) -> None:
        """Multi-turn read/grep/apply_patch + read-only bash check stays /undo-able."""

        with tempfile.TemporaryDirectory(prefix="neuro-p7-undo-") as directory:
            root = Path(directory)
            repo = root / "repo"
            state_dir = root / "state"
            (repo / "src").mkdir(parents=True)
            original_source = "def add(a: int, b: int) -> int:\n    return a + b\n"
            target_file = repo / "src" / "calc.py"
            target_file.write_text(original_source, encoding="utf-8")
            _init_git_repo(repo)
            _write_provider_config(state_dir)

            patch_text = (
                "*** Begin Patch\n"
                "*** Update File: src/calc.py\n"
                "@@\n"
                " def add(a: int, b: int) -> int:\n"
                "-    return a + b\n"
                "+    return a + b + 1\n"
                "*** End Patch\n"
            )
            step_counter = 0

            async def handle_stream(
                context: ModelContext,
                tools: Sequence[ToolDefinition],
                tool_policy: ModelToolPolicy,
            ) -> AsyncIterator[ModelEvent]:
                nonlocal step_counter
                del tools, tool_policy
                step_counter += 1
                tool_results = [
                    item
                    for item in context.items
                    if isinstance(item, Message) and item.role is Role.TOOL
                ]
                if step_counter == 1:
                    # Turn 1 step 1: read and search the file before editing.
                    yield ModelToolCall(ToolCall("call-read", "read_file", {"path": "src/calc.py"}))
                    yield ModelToolCall(
                        ToolCall("call-grep", "grep", {"pattern": "def add", "path": "src"})
                    )
                    yield ModelCompleted("tool_use")
                    return
                if step_counter == 2:
                    self.assertGreaterEqual(len(tool_results), 2)
                    yield ModelTextDelta("Inspected src/calc.py and found def add.")
                    yield ModelCompleted("stop")
                    return
                if step_counter == 3:
                    # Turn 2 step 1: apply_patch edit to tracked file.
                    yield ModelToolCall(
                        ToolCall("call-patch", "apply_patch", {"patch": patch_text})
                    )
                    yield ModelCompleted("tool_use")
                    return
                if step_counter == 4:
                    # Turn 2 step 2: pure read-only bash check in the SAME turn.
                    yield ModelToolCall(
                        ToolCall("call-status", "bash", {"command": "git status --short"})
                    )
                    yield ModelCompleted("tool_use")
                    return
                yield ModelTextDelta("Patched src/calc.py and checked git status.")
                yield ModelCompleted("stop")

            approver = _AlwaysAllowApprover()
            with patch.dict("os.environ", _isolated_env(root, state_dir), clear=True):
                application = await ApplicationComposition.open(
                    ApplicationSettings(cwd=repo),
                    provider_factory=lambda config, failover: cast(
                        ModelProvider,
                        _ScriptedModelProvider(handle_stream),
                    ),
                )
                try:
                    binding = await application.create_binding(
                        approver=approver,
                    )
                    try:
                        turn1 = await binding.runner.run("Inspect src/calc.py first.")
                        self.assertEqual(turn1.outcome.status, AgentExecutionStatus.COMPLETED)

                        turn2 = await binding.runner.run("Update add() and verify with git status.")
                        self.assertEqual(turn2.outcome.status, AgentExecutionStatus.COMPLETED)
                        self.assertIn("return a + b + 1", target_file.read_text(encoding="utf-8"))
                        self.assertGreaterEqual(len(approver.requests), 1)

                        # Read-only git status in Turn 2 must NOT invalidate /undo.
                        undo_result = await binding.undo_workspace()
                        self.assertIs(undo_result.state, WorkspaceUndoState.ROLLED_BACK)
                        self.assertTrue(undo_result.restored)
                        self.assertEqual(
                            target_file.read_text(encoding="utf-8"),
                            original_source,
                        )
                    finally:
                        await binding.close()
                finally:
                    await application.close()

    async def test_2_cross_session_project_memory_extraction_and_recall(self) -> None:
        """Session A extracts a project memory that Session B discovers and reads."""

        with tempfile.TemporaryDirectory(prefix="neuro-p7-memory-") as directory:
            root = Path(directory)
            workspace = root / "workspace"
            workspace.mkdir()
            state_dir = root / "state"
            _write_provider_config(state_dir)

            session_b_saw_memory_index = False
            recalled_memory_id: str | None = None

            async def handle_stream(
                context: ModelContext,
                tools: Sequence[ToolDefinition],
                tool_policy: ModelToolPolicy,
            ) -> AsyncIterator[ModelEvent]:
                nonlocal session_b_saw_memory_index, recalled_memory_id
                del tools
                if tool_policy is ModelToolPolicy.DISABLED:
                    # Background ProjectMemoryExtractionManager request.
                    payload = json.dumps(
                        {
                            "memories": [
                                {
                                    "id": None,
                                    "name": "Billing integer cents",
                                    "description": (
                                        "Why: avoid float rounding drift. "
                                        "How to apply: store amounts in integer cents."
                                    ),
                                    "type": "project",
                                    "content": (
                                        "All billing ledger amounts MUST be stored and "
                                        "transferred as integer cents rather than floats."
                                    ),
                                }
                            ]
                        }
                    )
                    yield ModelCompleted("stop", response_text=payload)
                    return

                index_messages = [
                    item
                    for item in context.items
                    if isinstance(item, Message)
                    and item.synthetic_reason is SyntheticReason.PROJECT_MEMORY_INDEX
                ]
                tool_results = [
                    item
                    for item in context.items
                    if isinstance(item, Message) and item.role is Role.TOOL
                ]
                if not index_messages:
                    # Session A: user shares a durable architectural rule.
                    yield ModelTextDelta("Understood: we will store billing amounts in cents.")
                    yield ModelCompleted("stop")
                    return

                session_b_saw_memory_index = True
                if not tool_results:
                    # Extract memory_id from the injected MEMORY.md index and call read tool.
                    index_text = index_messages[0].content
                    memory_id = next(
                        token.strip("`(),.:;[]")
                        for token in index_text.split()
                        if token.strip("`(),.:;[]").startswith("mem-")
                    )
                    recalled_memory_id = memory_id
                    yield ModelToolCall(
                        ToolCall(
                            "call-mem-read",
                            "read_project_memory",
                            {"memory_id": memory_id},
                        )
                    )
                    yield ModelCompleted("tool_use")
                    return

                yield ModelTextDelta(f"Recalled project rule: {tool_results[0].content}")
                yield ModelCompleted("stop")

            with patch.dict("os.environ", _isolated_env(root, state_dir), clear=True):
                application = await ApplicationComposition.open(
                    ApplicationSettings(cwd=workspace),
                    provider_factory=lambda config, failover: cast(
                        ModelProvider,
                        _ScriptedModelProvider(handle_stream),
                    ),
                )
                try:
                    project = await application.store.create_project("BillingApp", str(workspace))

                    # Session A: complete one turn in the project, triggering extraction.
                    binding_a = await application.create_binding(
                        normal_requirements_enabled=False,
                    )
                    try:
                        binding_a.runner.set_project_id(project.id)
                        result_a = await binding_a.runner.run(
                            "Remember that billing amounts always use integer cents."
                        )
                        self.assertEqual(result_a.outcome.status, AgentExecutionStatus.COMPLETED)
                    finally:
                        await binding_a.close()

                    terminal_status = await self._wait_for_extraction_outcome(
                        application.project_memory_extractions
                    )
                    self.assertEqual(
                        terminal_status,
                        ProjectMemoryExtractionStatus.SAVED,
                    )
                    snapshot = application.project_memory_store.load_snapshot(project.id)
                    self.assertEqual(len(snapshot.memories), 1)

                    # Session B: fresh session attached to the same project recalls it.
                    binding_b = await application.create_binding(
                        normal_requirements_enabled=False,
                    )
                    try:
                        binding_b.runner.set_project_id(project.id)
                        result_b = await binding_b.runner.run(
                            "What is our billing numeric representation convention?"
                        )
                        self.assertEqual(result_b.outcome.status, AgentExecutionStatus.COMPLETED)
                        self.assertTrue(session_b_saw_memory_index)
                        self.assertIsNotNone(recalled_memory_id)
                        self.assertIn("integer cents", result_b.response)

                        durable_b = await application.store.load_session_items(
                            result_b.session_id or ""
                        )
                        self.assertFalse(
                            any(
                                isinstance(item, Message)
                                and item.synthetic_reason is SyntheticReason.PROJECT_MEMORY_INDEX
                                for item in durable_b
                            )
                        )
                    finally:
                        await binding_b.close()
                finally:
                    await application.close()

    async def test_3_long_conversation_automatic_compaction_and_budget_events(self) -> None:
        """Exceeding the context budget triggers automatic compaction and durable summary."""

        with tempfile.TemporaryDirectory(prefix="neuro-p7-compact-") as directory:
            root = Path(directory)
            workspace = root / "workspace"
            workspace.mkdir()
            (workspace / "notes.txt").write_text(
                "latest concise repository note for step two\n",
                encoding="utf-8",
            )
            state_dir = root / "state"
            _write_provider_config(
                state_dir,
                context_window_tokens=14_000,
                max_output_tokens=256,
            )

            saw_compaction_summary_in_next_step = False
            normal_call_index = 0
            # Substantial earlier-turn history (~7,500 tokens) that is safely compactable
            # once Turn 2 crosses the 80% threshold (11,200 / 14,000 tokens).
            earlier_history_payload = "Recorded detailed earlier codebase exploration note. " * 550

            async def handle_stream(
                context: ModelContext,
                tools: Sequence[ToolDefinition],
                tool_policy: ModelToolPolicy,
            ) -> AsyncIterator[ModelEvent]:
                nonlocal saw_compaction_summary_in_next_step, normal_call_index
                del tools
                if tool_policy is ModelToolPolicy.DISABLED:
                    # Compaction summarizer model request.
                    yield ModelCompleted(
                        "stop",
                        response_text="Compacted summary: reviewed earlier notes and notes.txt.",
                    )
                    return

                normal_call_index += 1
                if normal_call_index == 1:
                    yield ModelTextDelta(earlier_history_payload)
                    yield ModelCompleted("stop", input_tokens=4_500, output_tokens=7_000)
                    return
                if normal_call_index == 2:
                    yield ModelToolCall(ToolCall("call-notes", "read_file", {"path": "notes.txt"}))
                    # Report token pressure above the 80% soft compaction threshold (11,200/14,000).
                    yield ModelCompleted("tool_use", input_tokens=11_800, output_tokens=120)
                    return

                saw_compaction_summary_in_next_step = any(
                    isinstance(item, Message)
                    and item.synthetic_reason is SyntheticReason.COMPACTION_SUMMARY
                    for item in context.items
                )
                yield ModelTextDelta("Completed after automatic context compaction.")
                yield ModelCompleted("stop", input_tokens=4_200, output_tokens=60)

            with patch.dict("os.environ", _isolated_env(root, state_dir), clear=True):
                application = await ApplicationComposition.open(
                    ApplicationSettings(
                        cwd=workspace,
                        interactive_preferences=AgentPreferences(
                            compaction_recent_items=1,
                            compaction_summary_tokens=64,
                        ),
                    ),
                    provider_factory=lambda config, failover: cast(
                        ModelProvider,
                        _ScriptedModelProvider(
                            handle_stream,
                            provider_name=config.main_route.provider_profile,
                            model_name=config.main_route.model,
                            context_affinity=config.provider.context_affinity,
                        ),
                    ),
                )
                try:
                    binding = await application.create_binding(
                        normal_requirements_enabled=False,
                    )
                    try:
                        t1 = await binding.runner.run("Start long review session.")
                        self.assertEqual(t1.outcome.status, AgentExecutionStatus.COMPLETED)

                        t2 = await binding.runner.run("Read notes.txt and summarize.")
                        self.assertEqual(t2.outcome.status, AgentExecutionStatus.COMPLETED)
                        kinds = [event.kind for event in t2.events]
                        self.assertIn(AgentEventKind.CONTEXT_PREFLIGHT, kinds)
                        self.assertIn(AgentEventKind.CONTEXT_USAGE_UPDATED, kinds)
                        self.assertIn(AgentEventKind.CONTEXT_COMPACTION_STARTED, kinds)
                        self.assertIn(AgentEventKind.CONTEXT_COMPACTION_COMPLETED, kinds)
                        self.assertLess(
                            kinds.index(AgentEventKind.CONTEXT_COMPACTION_STARTED),
                            kinds.index(AgentEventKind.CONTEXT_COMPACTION_COMPLETED),
                        )
                        self.assertTrue(saw_compaction_summary_in_next_step)

                        compaction_items = await application.store.load_compaction_items(
                            t2.session_id or ""
                        )
                        self.assertEqual(len(compaction_items), 1)
                        self.assertIsInstance(compaction_items[0], DurableCompactionItem)
                        self.assertIn("Compacted summary", compaction_items[0].summary)
                    finally:
                        await binding.close()
                finally:
                    await application.close()

    async def test_4_local_mcp_server_survives_single_tool_failure(self) -> None:
        """A single failing MCP tool call returns an error result without dropping the session."""

        with tempfile.TemporaryDirectory(prefix="neuro-p7-mcp-") as directory:
            root = Path(directory)
            workspace = root / "workspace"
            (workspace / ".neuro-code").mkdir(parents=True)
            state_dir = root / "state"
            _write_provider_config(state_dir)
            (workspace / ".neuro-code" / "config.toml").write_text(
                f"""
[mcp.servers.fixture]
command = {json.dumps(sys.executable)}
args = [{json.dumps(str(MCP_FIXTURE))}]
""".strip()
                + "\n",
                encoding="utf-8",
            )

            step = 0

            async def handle_stream(
                context: ModelContext,
                tools: Sequence[ToolDefinition],
                tool_policy: ModelToolPolicy,
            ) -> AsyncIterator[ModelEvent]:
                nonlocal step
                del tools, tool_policy
                step += 1
                tool_results = [
                    item
                    for item in context.items
                    if isinstance(item, Message) and item.role is Role.TOOL
                ]
                if step == 1:
                    yield ModelToolCall(ToolCall("mcp-fail", "fixture__empty_error", {}))
                    yield ModelCompleted("tool_use")
                    return
                if step == 2:
                    self.assertEqual(len(tool_results), 1)
                    yield ModelToolCall(
                        ToolCall(
                            "mcp-ok",
                            "fixture__echo",
                            {"text": "mcp-connection-still-alive"},
                        )
                    )
                    yield ModelCompleted("tool_use")
                    return
                yield ModelTextDelta(f"Recovered via MCP echo: {tool_results[-1].content}")
                yield ModelCompleted("stop")

            approver = _AlwaysAllowApprover()
            with patch.dict("os.environ", _isolated_env(root, state_dir), clear=True):
                application = await ApplicationComposition.open(
                    ApplicationSettings(cwd=workspace),
                    provider_factory=lambda config, failover: cast(
                        ModelProvider,
                        _ScriptedModelProvider(handle_stream),
                    ),
                )
                try:
                    binding = await application.create_binding(
                        approver=approver,
                        normal_requirements_enabled=False,
                    )
                    try:
                        result = await binding.runner.run(
                            "Call the failing MCP tool, then verify the server with echo."
                        )
                        self.assertEqual(result.outcome.status, AgentExecutionStatus.COMPLETED)
                        failed_tools = [
                            event.data["name"]
                            for event in result.events
                            if event.kind is AgentEventKind.TOOL_FAILED
                        ]
                        completed_tools = [
                            event.data["name"]
                            for event in result.events
                            if event.kind is AgentEventKind.TOOL_COMPLETED
                        ]
                        self.assertIn("fixture__empty_error", failed_tools)
                        self.assertIn("fixture__echo", completed_tools)
                        self.assertIn("mcp-connection-still-alive", result.response)
                        approved_tools = [req.tool_name for req in approver.requests]
                        self.assertEqual(
                            approved_tools,
                            ["fixture__empty_error", "fixture__echo"],
                        )
                    finally:
                        await binding.close()
                finally:
                    await application.close()

    async def test_5_main_agent_parallel_readonly_subagent_research(self) -> None:
        """Main Agent launches parallel read-only subagent calls and synthesizes findings."""

        with tempfile.TemporaryDirectory(prefix="neuro-p7-subagent-") as directory:
            root = Path(directory)
            workspace = root / "workspace"
            (workspace / "src" / "auth").mkdir(parents=True)
            (workspace / "src" / "billing").mkdir(parents=True)
            (workspace / "src" / "auth" / "token.py").write_text(
                "TOKEN_TTL_SECONDS = 900\n",
                encoding="utf-8",
            )
            (workspace / "src" / "billing" / "invoice.py").write_text(
                "CURRENCY_UNIT = 'cents'\n",
                encoding="utf-8",
            )
            state_dir = root / "state"
            _write_provider_config(state_dir)

            child_entry_count = 0
            both_children_entered = asyncio.Event()
            child_tool_sets: list[set[str]] = []

            async def handle_stream(
                context: ModelContext,
                tools: Sequence[ToolDefinition],
                tool_policy: ModelToolPolicy,
            ) -> AsyncIterator[ModelEvent]:
                nonlocal child_entry_count
                del tool_policy
                tool_results = [
                    item
                    for item in context.items
                    if isinstance(item, Message) and item.role is Role.TOOL
                ]
                if context.request_source is ModelRequestSource.SUBAGENT:
                    if not tool_results:
                        child_tool_sets.append({tool.name for tool in tools})
                        child_entry_count += 1
                        if child_entry_count >= 2:
                            both_children_entered.set()
                        await asyncio.wait_for(both_children_entered.wait(), timeout=20.0)
                        user_prompt = " ".join(
                            item.content
                            for item in context.items
                            if isinstance(item, Message) and item.role is Role.USER
                        )
                        target = (
                            "src/auth/token.py"
                            if "auth" in user_prompt.lower()
                            else "src/billing/invoice.py"
                        )
                        yield ModelToolCall(
                            ToolCall(f"read-{target}", "read_file", {"path": target})
                        )
                        yield ModelCompleted("tool_use")
                        return
                    yield ModelTextDelta(f"Finding: {tool_results[0].content.strip()}")
                    yield ModelCompleted("stop")
                    return

                if not tool_results:
                    yield ModelToolCall(
                        ToolCall(
                            "sub-auth",
                            "subagent",
                            {
                                "prompt": "Inspect auth token TTL.",
                                "focus_paths": ["src/auth"],
                            },
                        )
                    )
                    yield ModelToolCall(
                        ToolCall(
                            "sub-billing",
                            "subagent",
                            {
                                "prompt": "Inspect billing currency unit.",
                                "focus_paths": ["src/billing"],
                            },
                        )
                    )
                    yield ModelCompleted("tool_use")
                    return

                combined = " | ".join(item.content for item in tool_results)
                yield ModelTextDelta(f"Synthesized parallel findings: {combined}")
                yield ModelCompleted("stop")

            with patch.dict("os.environ", _isolated_env(root, state_dir), clear=True):
                application = await ApplicationComposition.open(
                    ApplicationSettings(cwd=workspace),
                    provider_factory=lambda config, failover: cast(
                        ModelProvider,
                        _ScriptedModelProvider(handle_stream),
                    ),
                )
                try:
                    binding = await application.create_binding(
                        normal_requirements_enabled=False,
                    )
                    try:
                        result = await binding.runner.run(
                            "Research auth and billing constants in parallel."
                        )
                        self.assertEqual(result.outcome.status, AgentExecutionStatus.COMPLETED)
                        self.assertTrue(both_children_entered.is_set())
                        self.assertIn("TOKEN_TTL_SECONDS = 900", result.response)
                        self.assertIn("CURRENCY_UNIT = 'cents'", result.response)
                        self.assertEqual(len(child_tool_sets), 2)
                        for tool_names in child_tool_sets:
                            self.assertIn("read_file", tool_names)
                            self.assertTrue(
                                tool_names.isdisjoint(
                                    {"apply_patch", "write_file", "bash", "subagent"}
                                )
                            )

                        links = await application.store.list_subagent_links(result.session_id or "")
                        self.assertEqual(len(links), 2)
                        tasks = await application.store.list_session_tasks(result.session_id or "")
                        subagent_tasks = [
                            task for task in tasks if task.kind is SessionTaskKind.SUBAGENT
                        ]
                        self.assertEqual(len(subagent_tasks), 2)
                        self.assertTrue(
                            all(
                                task.status is SessionTaskStatus.COMPLETED
                                for task in subagent_tasks
                            )
                        )
                    finally:
                        await binding.close()
                finally:
                    await application.close()

    async def test_6_acp_connection_client_filesystem_and_terminal_capabilities(self) -> None:
        """ACP session exercises client fs/read_text_file, fs/write_text_file, and terminal."""

        with tempfile.TemporaryDirectory(prefix="neuro-p7-acp-") as directory:
            root = Path(directory)
            workspace = root / "workspace"
            workspace.mkdir()
            target_file = workspace / "app.txt"
            target_file.write_text("disk-stale-value", encoding="utf-8")
            state_dir = root / "state"
            _write_provider_config(state_dir)

            step = 0

            async def handle_stream(
                context: ModelContext,
                tools: Sequence[ToolDefinition],
                tool_policy: ModelToolPolicy,
            ) -> AsyncIterator[ModelEvent]:
                nonlocal step
                del tools, tool_policy
                step += 1
                tool_results = [
                    item
                    for item in context.items
                    if isinstance(item, Message) and item.role is Role.TOOL
                ]
                if step == 1:
                    yield ModelToolCall(ToolCall("acp-read", "read_file", {"path": "app.txt"}))
                    yield ModelToolCall(
                        ToolCall(
                            "acp-edit",
                            "search_replace",
                            {
                                "path": "app.txt",
                                "old": "client-buffer-before",
                                "new": "client-buffer-after",
                            },
                        )
                    )
                    yield ModelToolCall(
                        ToolCall(
                            "acp-term",
                            "terminal_exec",
                            {"command": "git", "args": ["status", "--short"]},
                        )
                    )
                    yield ModelCompleted("tool_use")
                    return
                summary = " | ".join(item.content.strip() for item in tool_results)
                yield ModelTextDelta(f"ACP delegated turn complete: {summary}")
                yield ModelCompleted("stop")

            with patch.dict("os.environ", _isolated_env(root, state_dir), clear=True):
                application = await ApplicationComposition.open(
                    ApplicationSettings(cwd=workspace),
                    provider_factory=lambda config, failover: cast(
                        ModelProvider,
                        _ScriptedModelProvider(handle_stream),
                    ),
                )
                try:
                    acp_service = BootstrapCliServices().create_acp_service(application)
                    agent = NeuroCodeAcpAgent(acp_service)
                    client = _RecordingAcpClient({target_file: "client-buffer-before"})
                    agent.on_connect(cast(Client, client))

                    init_response = await agent.initialize(
                        1,
                        ClientCapabilities(
                            fs=FileSystemCapabilities(read_text_file=True, write_text_file=True),
                            terminal=True,
                        ),
                        Implementation(name="daily-acceptance-client", version="1.0"),
                    )
                    self.assertEqual(init_response.protocol_version, 1)

                    created = await agent.new_session(str(workspace))
                    prompt_response = await agent.prompt(
                        created.session_id,
                        [TextContentBlock(type="text", text="Read, edit, and run terminal.")],
                    )
                    self.assertEqual(prompt_response.stop_reason, "end_turn")
                    await agent.close_session(created.session_id)

                    self.assertGreaterEqual(len(client.read_text_file_requests), 1)
                    self.assertEqual(len(client.write_text_file_requests), 1)
                    self.assertEqual(client.write_text_file_requests[0][2], "client-buffer-after")
                    self.assertEqual(len(client.create_terminal_requests), 1)
                    self.assertEqual(len(client.released_terminals), 1)
                    self.assertGreaterEqual(len(client.permission_requests), 2)

                    chunks = [
                        update.content.text
                        for _, update in client.updates
                        if isinstance(update, AgentMessageChunk)
                        and isinstance(update.content, TextContentBlock)
                    ]
                    streamed_text = "".join(chunks)
                    self.assertIn("acp-client-terminal-ok", streamed_text)
                finally:
                    await application.close()

    async def test_7_sandbox_status_cli_and_readonly_sandbox_boundary(self) -> None:
        """CLI `sandbox status --json` reports platform backend and read-only blocks writes."""

        with tempfile.TemporaryDirectory(prefix="neuro-p7-sandbox-") as directory:
            root = Path(directory)
            workspace = root / "workspace"
            workspace.mkdir()
            state_dir = root / "state"
            _write_provider_config(state_dir)

            stdout = io.StringIO()
            with (
                patch.dict("os.environ", _isolated_env(root, state_dir), clear=True),
                redirect_stdout(stdout),
            ):
                exit_code = run_cli(
                    ["sandbox", "status", "--json", "--cwd", str(workspace)],
                    services=BootstrapCliServices(),
                )

            self.assertEqual(exit_code, 0)
            payload = cast(Mapping[str, Any], json.loads(stdout.getvalue()))
            self.assertEqual(payload.get("action"), "status")
            self.assertIn("platform", payload)
            self.assertIn("backend", payload)
            self.assertIn("state", payload)
            self.assertIn("workspace", payload)

            # Verify read-only sandbox profile omits direct file-mutating tools.
            read_only_tools = set(default_tool_registry(SandboxProfile.READ_ONLY).names())
            self.assertIn("read_file", read_only_tools)
            self.assertIn("list_dir", read_only_tools)
            self.assertIn("grep", read_only_tools)
            self.assertTrue(
                read_only_tools.isdisjoint({"apply_patch", "search_replace", "write_file"})
            )

            # Verify ApplicationComposition honors explicit read-only sandbox profile.
            async def handle_stream(
                context: ModelContext,
                tools: Sequence[ToolDefinition],
                tool_policy: ModelToolPolicy,
            ) -> AsyncIterator[ModelEvent]:
                del context, tool_policy
                offered = {tool.name for tool in tools}
                self.assertTrue(offered.isdisjoint({"apply_patch", "search_replace", "write_file"}))
                yield ModelTextDelta("Read-only sandbox boundary verified.")
                yield ModelCompleted("stop")

            with patch.dict("os.environ", _isolated_env(root, state_dir), clear=True):
                application = await ApplicationComposition.open(
                    ApplicationSettings(cwd=workspace, sandbox=SandboxProfile.READ_ONLY.value),
                    provider_factory=lambda config, failover: cast(
                        ModelProvider,
                        _ScriptedModelProvider(handle_stream),
                    ),
                )
                try:
                    binding = await application.create_binding(
                        normal_requirements_enabled=False,
                    )
                    try:
                        result = await binding.runner.run("Confirm read-only boundary.")
                        self.assertEqual(result.outcome.status, AgentExecutionStatus.COMPLETED)
                        self.assertIn("Read-only sandbox boundary verified.", result.response)
                    finally:
                        await binding.close()
                finally:
                    await application.close()


if __name__ == "__main__":
    unittest.main()
