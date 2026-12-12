"""Desktop Worktree integration with real Git, storage, checkpoints and PTYs."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

import pytest
from aiohttp.test_utils import TestClient, TestServer

from neuro_code.application.ports.model import ModelProvider
from neuro_code.application.settings import ApplicationSettings
from neuro_code.bootstrap.composition import ApplicationComposition
from neuro_code.bootstrap.server import BootstrapServerBackend
from neuro_code.interfaces.server.app import create_server_app
from neuro_code.interfaces.server.runtime import DesktopServerRuntime
from tests.test_server_ws import _prepare_workspace, _PromptKeyedApprovalProvider

pytestmark = pytest.mark.asyncio
API = "/api/v1"
TOKEN = "desktop-test-token"


def _git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=root)


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo, env = _prepare_workspace(str(tmp_path))
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "0")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    _git(
        repo,
        "-c",
        "user.email=test@example.org",
        "-c",
        "user.name=Test",
        "commit",
        "-qm",
        "initial",
    )
    return repo


@asynccontextmanager
async def server(root: Path) -> AsyncIterator[TestClient]:
    provider = _PromptKeyedApprovalProvider(
        {
            "first": ("call-first", "hello.txt", "first\n"),
            "second": ("call-second", "hello.txt", "second\n"),
        }
    )
    application = await ApplicationComposition.open(
        ApplicationSettings(cwd=root, sandbox="off"),
        provider_factory=lambda cfg, fo: cast(ModelProvider, provider),
    )
    runtime = DesktopServerRuntime(BootstrapServerBackend(application))
    app = create_server_app(runtime, token=TOKEN)
    async with TestClient(TestServer(app), headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client


async def create(client: TestClient, **options: Any) -> dict[str, Any]:
    response = await client.post(f"{API}/sessions", json={"execution_mode": "worktree", **options})
    assert response.status == 201, await response.text()
    return cast(dict[str, Any], (await response.json())["session"])


async def test_non_git_and_repository_scope(workspace: Path) -> None:
    other = workspace.parent / "other"
    other.mkdir()
    async with server(other) as client:
        assert await (await client.get(f"{API}/worktrees")).json() == {
            "git_available": False,
            "worktrees": [],
        }
        assert (await client.post(f"{API}/worktrees", json={})).status == 400
    async with server(workspace) as client:
        assert (await client.post(f"{API}/worktrees", json={"branch": "-bad"})).status == 400
        session = await create(client, branch_name="neuro/persist")
        url = f"{API}/worktrees/{session['worktree_id']}"
        detail = f"{API}/sessions/{session['id']}"
    _git(other, "init", "-q")
    _git(
        other,
        "-c",
        "user.email=test@example.org",
        "-c",
        "user.name=Test",
        "commit",
        "--allow-empty",
        "-qm",
        "initial",
    )
    async with server(other) as client:
        assert (await (await client.get(f"{API}/worktrees")).json())["worktrees"] == []
        assert (await client.delete(url + "?force=true")).status == 404
        assert (await client.get(detail + "/diff")).status == 404
    async with server(workspace) as client:
        restored = (await (await client.get(detail)).json())["session"]
        for key in (
            "id",
            "worktree_id",
            "worktree_branch",
            "worktree_path",
            "worktree_state",
            "cwd",
        ):
            assert restored[key] == session[key]
        assert restored["worktree_branch"] == "neuro/persist"
        await asyncio.to_thread(_git, workspace, "worktree", "remove", session["worktree_path"])
        assert (await (await client.get(url)).json())["state"] == "orphaned"
        assert (await (await client.get(detail)).json())["session"]["worktree_state"] == "orphaned"
        assert (await client.get(detail + "/diff")).status == 409
        assert (
            await client.post(f"{API}/terminals", json={"session_id": session["id"]})
        ).status == 409


async def test_binding_dirty_removal_and_terminal(workspace: Path) -> None:
    async with server(workspace) as client:
        response = await client.post(
            f"{API}/worktrees", json={"label": "Feature 1", "base_revision": "HEAD"}
        )
        assert response.status == 201, await response.text()
        tree = await response.json()
        identifier = tree["worktree_id"]
        assert tree["branch"].startswith("neuro/feature-1-")
        session = await create(client, worktree_id=identifier)
        root = Path(tree["path"])
        assert session["cwd"] == str(root)
        assert (
            await client.post(
                f"{API}/sessions", json={"execution_mode": "worktree", "worktree_id": identifier}
            )
        ).status == 409
        url = f"{API}/worktrees/{identifier}"
        assert (await (await client.get(url)).json())["session_id"] == session["id"]
        terminal = await client.post(
            f"{API}/terminals",
            json={
                "session_id": session["id"],
                "command": sys.executable,
                "args": ["-c", "import os; print(os.getcwd(),flush=True)"],
                "columns": 400,
            },
        )
        assert terminal.status == 201, await terminal.text()
        term_id = (await terminal.json())["terminal_id"]
        async with client.ws_connect(f"{API}/ws/terminals/{term_id}") as ws:
            output = ""
            async with asyncio.timeout(15):
                while str(root) not in output:
                    event = await ws.receive_json()
                    assert event["type"] == "output", event
                    output += event["data"]
        assert (
            await client.post(
                f"{API}/terminals", json={"worktree_id": identifier, "cwd": str(workspace)}
            )
        ).status in {400, 403}
        await asyncio.to_thread(
            _git,
            root,
            "-c",
            "user.email=test@example.org",
            "-c",
            "user.name=Test",
            "commit",
            "--allow-empty",
            "-qm",
            "advance branch",
        )
        advanced = await (await client.get(url)).json()
        assert advanced["state"] == "ready"
        assert advanced["head_sha"] != tree["head_sha"]
        await asyncio.to_thread((root / "dirty").write_text, "untracked")
        assert (await client.delete(f"{API}/sessions/{session['id']}")).status == 204
        listed = (await (await client.get(f"{API}/worktrees")).json())["worktrees"]
        assert listed[0]["is_dirty"]
        assert listed[0]["changed_files"] == 1
        assert listed[0]["session_id"] is None
        conflict = await client.delete(url)
        assert conflict.status == 409
        assert (await conflict.json())["code"] == "worktree_dirty"
        await asyncio.to_thread(_git, workspace, "worktree", "lock", str(root))
        locked = await client.delete(url + "?force=true")
        assert locked.status == 409
        assert (await locked.json())["code"] == "worktree_locked"
        assert await asyncio.to_thread((root / "dirty").exists)
        await asyncio.to_thread(_git, workspace, "worktree", "unlock", str(root))
        assert (await client.delete(url + "?force=true")).status == 204
        assert not await asyncio.to_thread(root.exists)
        assert await asyncio.to_thread(_git, workspace, "branch", "--list", tree["branch"])


async def receive(ws: Any, kind: str) -> dict[str, Any]:
    async with asyncio.timeout(45):
        while True:
            event = await ws.receive_json()
            assert event["type"] not in {"error", "turn_failed", "tool_failed"}, event["payload"]
            if event["type"] == kind:
                return cast(dict[str, Any], event["payload"])


async def test_parallel_turns_and_independent_undo(workspace: Path) -> None:
    async with server(workspace) as client:
        first, second = await asyncio.gather(create(client), create(client))
        a, b = Path(first["cwd"]), Path(second["cwd"])
        assert a != b
        assert workspace not in a.parents
        assert workspace not in b.parents
        async with (
            client.ws_connect(f"{API}/ws/sessions/{first['id']}") as left,
            client.ws_connect(f"{API}/ws/sessions/{second['id']}") as right,
        ):
            await left.send_json({"type": "prompt", "text": "first"})
            await right.send_json({"type": "prompt", "text": "second"})
            # Neither approval is released until both independent runners are waiting.
            approvals = await asyncio.gather(
                receive(left, "approval_requested"), receive(right, "approval_requested")
            )
            url = f"{API}/worktrees/{first['worktree_id']}"
            busy = await client.delete(url + "?force=true")
            assert busy.status == 409
            assert (await busy.json())["code"] == "turn_in_progress"
            for ws, approval in zip((left, right), approvals, strict=True):
                await ws.send_json(
                    {
                        "type": "approval_response",
                        "approval_id": approval["approval_id"],
                        "decision": "allow_once",
                    }
                )
            await asyncio.gather(receive(left, "turn_completed"), receive(right, "turn_completed"))
        assert await asyncio.to_thread((a / "hello.txt").read_text) == "first\n"
        assert await asyncio.to_thread((b / "hello.txt").read_text) == "second\n"
        assert not await asyncio.to_thread(_git, workspace, "status", "--porcelain")
        path = f"{API}/sessions/{first['id']}"
        diff = await (await client.get(path + "/diff")).json()
        assert "+first" in diff["unified_diff"]
        assert "+second" not in diff["unified_diff"]
        assert (await (await client.get(path + "/undo")).json())["available"]
        assert (await (await client.post(path + "/undo")).json())["rolled_back"]
        assert await asyncio.to_thread((a / "hello.txt").read_text) == "hello world\n"
        assert await asyncio.to_thread((b / "hello.txt").read_text) == "second\n"
        assert (await client.delete(url)).status == 204
        assert (await (await client.get(path)).json())["session"]["worktree_state"] == "removed"
        assert (await client.post(path + "/undo")).status == 409
        assert not await asyncio.to_thread(_git, workspace, "status", "--porcelain")
