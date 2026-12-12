"""End-to-end restore policy using real Git projections and SQLite sessions."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from aiohttp.test_utils import TestClient

from neuro_code.application.checkpoints.service import WorkspaceCheckpointApplicationService
from neuro_code.application.ports.checkpoints import CheckpointFailureKind, WorkspaceCheckpointError
from tests.test_server_worktrees import API, receive, server
from tests.test_server_worktrees import workspace as workspace

pytestmark = pytest.mark.asyncio


async def start(client: TestClient, *, tree: bool = False) -> tuple[str, Path]:
    response = await client.post(
        API + "/sessions", json={"execution_mode": "worktree" if tree else "local"}
    )
    data = (await response.json())["session"]
    return API + "/sessions/" + data["id"], Path(data["cwd"])


async def turn(
    client: TestClient, path: str, prompt: str, *, busy_target: str | None = None
) -> None:
    async with client.ws_connect(path.replace("/sessions/", "/ws/sessions/")) as ws:
        await ws.send_json({"type": "prompt", "text": prompt})
        approval = await receive(ws, "approval_requested")
        if busy_target:
            assert (await restore(client, path, busy_target)).status == 409
        await ws.send_json(
            {
                "type": "approval_response",
                "approval_id": approval["approval_id"],
                "decision": "allow_once",
            }
        )
        await receive(ws, "turn_completed")


async def restore(
    client: TestClient, path: str, cid: str, mode: str = "code_and_conversation"
) -> Any:
    return await client.post(path + "/checkpoints/" + cid + "/restore", json={"mode": mode})


async def timeline(client: TestClient, path: str) -> list[dict[str, Any]]:
    response = await client.get(path + "/checkpoints")
    assert response.status == 200, await response.text()
    return (await response.json())["checkpoints"]


async def prompts(client: TestClient, path: str) -> list[str]:
    result = await (await client.get(path)).json()
    return [m["content"] for m in result["messages"] if m["role"] == "user"]


@pytest.mark.parametrize(
    ("tree", "mode"),
    [(False, "code_only"), (False, "code_and_conversation"), (True, "code_and_conversation")],
)
async def test_history_and_restore(workspace: Path, tree: bool, mode: str) -> None:
    async with server(workspace) as client:
        path, root = await start(client, tree=tree)
        assert not await timeline(client, path)
        for prompt in ("first", "second", "third"):
            await turn(client, path, prompt)
        nodes = await timeline(client, path)
        assert [n["prompt_preview"] for n in nodes] == ["third", "second", "first"], nodes
        assert [n["user_ordinal"] for n in nodes] == [2, 1, 0], nodes
        assert all(n["available"] for n in nodes), nodes
        assert [n["is_latest"] for n in nodes] == [True, False, False]
        assert nodes[1]["changed_files"] == ["hello.txt"]
        target = nodes[1]["checkpoint_id"]
        response = await restore(client, path, target, mode)
        assert response.status == 200, await response.text()
        data = await response.json()
        assert data["restored_files"] == ["hello.txt"]
        assert data["rolled_back_turns"] == 2
        assert data["restored_prompt"] == ("second" if mode == "code_and_conversation" else None)
        assert (root / "hello.txt").read_text() == "first\n"
        if tree:
            assert (workspace / "hello.txt").read_text() == "hello world\n"
        assert await prompts(client, path) == (
            ["first"] if mode == "code_and_conversation" else ["first", "second", "third"]
        )
    async with server(workspace) as client:
        reloaded = await timeline(client, path)
        assert [n["available"] for n in reloaded] == [False, False, True], reloaded
        assert (await restore(client, path, target)).status == 409
        assert (await restore(client, path, nodes[0]["checkpoint_id"])).status == 409
        assert (await restore(client, path, nodes[2]["checkpoint_id"])).status == 200
        assert not await prompts(client, path)
        assert (root / "hello.txt").read_text() == "hello world\n"


async def test_busy_invalid_and_missing_artifact(workspace: Path) -> None:
    async with server(workspace) as client:
        path, root = await start(client)
        assert (await restore(client, path, "unknown")).status == 404
        await turn(client, path, "first")
        cid = (await timeline(client, path))[0]["checkpoint_id"]
        other, _ = await start(client)
        assert (await restore(client, other, cid)).status == 404
        await turn(client, path, "second", busy_target=cid)
        assert (await restore(client, path, cid, "bad")).status == 400
        db = workspace.parent / "state/checkpoints.db"
        with closing(sqlite3.connect(db)) as connection:
            artifact = Path(
                connection.execute(
                    "SELECT artifact_path FROM checkpoints WHERE checkpoint_id=?", (cid,)
                ).fetchone()[0]
            )
        await asyncio.to_thread(artifact.rename, artifact.with_name("removed"))
        assert not (await timeline(client, path))[1]["available"]
        assert (await restore(client, path, cid)).status == 409
        assert (root / "hello.txt").read_text() == "second\n"
        assert await prompts(client, path) == ["first", "second"]


async def test_failed_restore_preserves_conversation(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(*args: Any, **kwargs: Any) -> None:
        raise WorkspaceCheckpointError("failed", kind=CheckpointFailureKind.COMMAND_FAILED)

    async with server(workspace) as client:
        path, root = await start(client)
        await turn(client, path, "first")
        cid = (await timeline(client, path))[0]["checkpoint_id"]
        monkeypatch.setattr(WorkspaceCheckpointApplicationService, "rollback", fail)
        assert (await restore(client, path, cid)).status == 409
        assert await prompts(client, path) == ["first"]
        assert (root / "hello.txt").read_text() == "first\n"
        assert (await timeline(client, path))[0]["available"]


async def test_missing_worktree(workspace: Path) -> None:
    async with server(workspace) as client:
        path, root = await start(client, tree=True)
        await turn(client, path, "first")
        cid = (await timeline(client, path))[0]["checkpoint_id"]
        await asyncio.to_thread(root.rename, root.with_name("missing"))
        assert (await restore(client, path, cid)).status == 409
        assert (workspace / "hello.txt").read_text() == "hello world\n"


async def test_external_edit_between_turns_blocks_only_older_history(workspace: Path) -> None:
    async with server(workspace) as client:
        path, root = await start(client)
        await turn(client, path, "first")
        personal = root / "personal.txt"
        await asyncio.to_thread(personal.write_text, "manual edit")
        await turn(client, path, "second")
        newest, older = await timeline(client, path)
        assert newest["available"]
        assert older["unavailable_reason"] == "workspace_changed"
        assert (await restore(client, path, older["checkpoint_id"])).status == 409
        assert personal.read_text() == "manual edit"
        assert (root / "hello.txt").read_text() == "second\n"
        assert await prompts(client, path) == ["first", "second"]
