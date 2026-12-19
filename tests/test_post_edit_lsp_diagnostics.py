"""Offline feedback through real JSON-RPC and the production agent binding."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from collections.abc import AsyncIterator, Sequence
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from neuro_code.application.permissions.policy import (
    PermissionEffect,
    PermissionManager,
    PermissionRule,
)
from neuro_code.application.ports.model import ModelProvider, ModelToolPolicy
from neuro_code.application.ports.tools import ToolContext
from neuro_code.application.settings import ApplicationSettings
from neuro_code.bootstrap.composition import ApplicationComposition
from neuro_code.domain.conversation.context import ModelContext
from neuro_code.domain.conversation.events import ModelCompleted, ModelEvent, ModelToolCall
from neuro_code.domain.conversation.messages import ToolCall
from neuro_code.domain.tools import ToolDefinition
from neuro_code.infrastructure.lsp.manager import LanguageServerManager
from neuro_code.infrastructure.sandbox.local_process import ProcessTreeLocalProcessSandbox
from neuro_code.infrastructure.tools.filesystem_mutation import (
    ApplyPatchTool,
    SearchReplaceTool,
    WriteFileTool,
)
from tests.test_lsp_service import _FIXTURE, _config
from tests.test_write_file_tool import (
    _AllowApprover,
    _ClientFileSystemStub,
    _git,
    _ScriptedWriteProvider,
)


def manager(root: Path, mode: str = "post-edit") -> LanguageServerManager:
    config = _config(root, mode)
    if mode == "missing":
        config = replace(
            config,
            language_servers={
                "fake": replace(
                    config.language_servers["fake"], command=("missing-neuro-lsp-fixture",)
                )
            },
        )
    if mode == "none":
        config = replace(config, language_servers={})
    service = LanguageServerManager(
        config=config,
        workspace_root=root,
        local_process_sandbox=ProcessTreeLocalProcessSandbox(),
        redaction_values=("fixture-secret",),
    )
    service.set_visibility_policy(PermissionManager())
    return service


async def test_refresh_order_redaction_and_fix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("neuro_code.infrastructure.lsp.manager.LSP_DIAGNOSTIC_WAIT_SECONDS", 0.25)
    service = manager(tmp_path)
    write = WriteFileTool()
    edit = SearchReplaceTool()
    write.post_edit = edit.post_edit = service.post_edit
    context = ToolContext(tmp_path)
    try:
        first = await write.execute(
            {
                "path": "src/run.py",
                "content": "WARN\n  BAD\nINFO\nHINT\nBAD fixture-secret /home/private/key\n",
            },
            context,
        )
        assert first.content.split("\n\n")[-1].splitlines() == [
            "[LSP Diagnostics (2 errors, 1 warning)]",
            "- src/run.py:2:3 [error] BAD (fake)",
            "- src/run.py:5:1 [error] BAD [REDACTED] [path] (fake)",
            "- src/run.py:1:1 [warning] WARN (fake)",
        ]
        changed = await edit.execute(
            {"path": "src/run.py", "old": "WARN", "new": "BAD import"}, context
        )
        assert "src/run.py:1:1 [error] BAD import" in changed.content
        for text in ("SILENT", "BAD", "STALE", "BAD", "INFO\nHINT"):
            result = await write.execute({"path": "src/run.py", "content": text}, context)
            assert ("LSP Diagnostics" in result.content) == (text == "BAD")
        many = await write.execute({"path": "src/run.py", "content": "BAD\n" * 12}, context)
        assert many.content.count("[error]") == 10
        assert many.content.endswith("... and 2 more")
    finally:
        await service.close()


async def test_mixed_patch_and_worktree_scope(tmp_path: Path) -> None:
    root = tmp_path / "checkout"
    root.mkdir()
    (root / "old.py").write_text("ok\n")
    (root / "gone.py").write_text("BAD\n")
    service = manager(root)
    tool = ApplyPatchTool()
    tool.post_edit = service.post_edit
    patch = "*** Begin Patch\n*** Delete File: gone.py\n*** Update File: old.py\n@@\n-ok\n+BAD\n"
    patch += "".join(f"*** Add File: new{i}.py\n+BAD\n" for i in range(6)) + "*** End Patch\n"
    try:
        result = await tool.execute({"patch": patch}, ToolContext(root))
        assert not result.is_error
        assert result.content.count("[error]") == 5
        assert "old.py:1:1" in result.content
        assert "new3.py:1:1" in result.content
        assert "new4.py:1:1" not in result.content
        assert "gone.py:1:1" not in result.content
        assert not (root / "gone.py").exists()
        assert (root / "new5.py").exists()
        assert not (tmp_path / "new0.py").exists()
        assert str(tmp_path) not in result.content
    finally:
        await service.close()


@pytest.mark.parametrize("mode", ["timeout", "crash", "missing", "initialize-error"])
async def test_fail_open(tmp_path: Path, mode: str) -> None:
    service = manager(tmp_path, mode)
    write = WriteFileTool()
    write.post_edit = service.post_edit
    try:
        start = time.monotonic()
        result = await write.execute({"path": "main.py", "content": "BAD"}, ToolContext(tmp_path))
        assert time.monotonic() - start < 2.5
        assert result.content == "created main.py (3 bytes)"
        assert not result.is_error
        assert (tmp_path / "main.py").read_text() == "BAD"
    finally:
        await service.close()


@pytest.mark.parametrize(
    ("mode", "name"), [("none", "skip.py"), ("post-edit", "skip.md"), ("post-edit", "deny.py")]
)
async def test_no_unnecessary_launch(
    tmp_path: Path, mode: str, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = manager(tmp_path, mode)
    service.set_visibility_policy(
        PermissionManager(
            rules=(
                PermissionRule(
                    PermissionEffect.DENY, "lsp", path_pattern="deny.py", operation="read"
                ),
            )
        )
    )

    async def forbidden(*args: object) -> None:
        pytest.fail("unexpected launch")

    monkeypatch.setattr(service, "_get_route", forbidden)
    write = WriteFileTool()
    write.post_edit = service.post_edit
    try:
        result = await write.execute({"path": name, "content": "BAD"}, ToolContext(tmp_path))
        assert result.content == f"created {name} (3 bytes)"
    finally:
        await service.close()


async def test_acp_uses_written_buffer(tmp_path: Path) -> None:
    service = manager(tmp_path)
    write = WriteFileTool()
    write.post_edit = service.post_edit
    client = _ClientFileSystemStub()
    try:
        result = await write.execute(
            {"path": "buffer.py", "content": "BAD"},
            ToolContext(tmp_path, client_file_system=client),
        )
        assert "buffer.py:1:1 [error]" in result.content
        assert not (tmp_path / "buffer.py").exists()
    finally:
        await service.close()


class FixProvider(_ScriptedWriteProvider):
    rounds = 0
    observed: tuple[str, ...] = ()

    async def stream(
        self,
        context: ModelContext,
        tools: Sequence[ToolDefinition],
        *,
        tool_policy: ModelToolPolicy | None = None,
    ) -> AsyncIterator[ModelEvent]:
        self.rounds += 1
        self.observed = tuple(m.tool_call_id for m in context.messages if m.tool_call_id)
        if self.rounds == 1:
            yield ModelToolCall(
                ToolCall("introduce", "write_file", {"path": "main.py", "content": "BAD\n"})
            )
        elif self.rounds == 2:
            assert "main.py:1:1 [error] BAD" in next(
                m.content for m in context.messages if m.tool_call_id == "introduce"
            )
            yield ModelToolCall(
                ToolCall("fix", "search_replace", {"path": "main.py", "old": "BAD", "new": "pass"})
            )
        else:
            assert "replaced 1" in next(
                m.content for m in context.messages if m.tool_call_id == "fix"
            )
            assert "LSP Diagnostics" not in next(
                m.content for m in context.messages if m.tool_call_id == "fix"
            )
            yield ModelCompleted(stop_reason="stop", response_text="fixed")
            return
        yield ModelCompleted(stop_reason="tool_calls")


async def test_agent_corrects_without_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    _git(root, "init")
    (root / "main.py").write_text("original\n")
    _git(root, "add", "main.py")
    _git(root, "commit", "-m", "base")
    checkout = tmp_path / "task"
    _git(root, "worktree", "add", "--detach", str(checkout), "HEAD")
    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("NEURO_CODE_HOME", str(state))
    monkeypatch.setenv("FIXTURE_KEY", "fixture-secret")
    command = json.dumps([sys.executable, str(_FIXTURE), "--mode", "post-edit"])
    (state / "config.toml").write_text(
        f"""
[routing]
default = "fixture"
[providers.fixture]
protocol = "openai-chat"
model = "fixture-model"
base_url = "https://fixture.invalid/v1"
api_key_env = "FIXTURE_KEY"
[lsp.servers.fake]
language = "python"
command = {command}
extensions = [".py"]
enabled = true
""",
        encoding="utf8",
    )
    provider = FixProvider(())
    app = await ApplicationComposition.open(
        ApplicationSettings(cwd=root),
        provider_factory=lambda config, failover: cast(ModelProvider, provider),
    )
    try:
        binding = await app.create_binding(
            config=replace(app.config, cwd=checkout), approver=_AllowApprover()
        )
        try:
            await binding.runner.run("write then correct")
            assert provider.observed == ("introduce", "fix")
            assert (checkout / "main.py").read_text() == "pass\n"
            assert (root / "main.py").read_text() == "original\n"
        finally:
            await binding.close()
    finally:
        await app.close()


async def test_patch_has_one_deadline_even_during_slow_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = manager(tmp_path)
    tool = ApplyPatchTool()
    tool.post_edit = service.post_edit
    monkeypatch.setattr("neuro_code.infrastructure.lsp.post_edit._BUDGET_SECONDS", 0.1)
    started: list[Path] = []
    cleanup = asyncio.Event()

    async def stalled(path: Path, content: str | None) -> None:
        started.append(path)
        try:
            await asyncio.Event().wait()
        finally:
            await cleanup.wait()

    monkeypatch.setattr(service.post_edit, "_refresh", stalled)
    try:
        patch = (
            "*** Begin Patch\n"
            + "".join(f"*** Add File: n{i}.py\n+BAD\n" for i in range(5))
            + "*** End Patch\n"
        )
        async with asyncio.timeout(1):
            result = await tool.execute({"patch": patch}, ToolContext(tmp_path))
        assert started == [tmp_path / "n0.py"]
        assert not result.is_error
        assert "LSP Diagnostics" not in result.content
        assert (tmp_path / "n4.py").read_text() == "BAD\n"
    finally:
        cleanup.set()
        await service.close()
