"""Desktop composer discovery, image input and session approval boundaries."""

from __future__ import annotations

import asyncio
import base64
import os
from pathlib import Path

import aiohttp
import pytest

from neuro_code.application.permissions.contracts import (
    PermissionApprovalKind,
    build_permission_request,
)
from neuro_code.application.permissions.policy import PermissionManager
from neuro_code.application.permissions.scopes import PermissionScopeContext
from neuro_code.domain.conversation.messages import Message, Role
from neuro_code.interfaces.server.routes.common import APP_RUNTIME_KEY
from tests.test_server_worktrees import API, create, receive, server
from tests.test_server_worktrees import workspace as workspace

pytestmark = pytest.mark.asyncio
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="


async def test_discovery(workspace: Path) -> None:
    async with server(workspace) as client:
        tree = await create(client)
        sid = tree["id"]
        root = Path(tree["cwd"])
        (root / "task-name.py").touch()
        (workspace / "task-local.py").touch()
        (workspace / ".gitignore").write_text("private*\n*.tmp\n")
        (workspace / "private.py").touch()
        (workspace / "x.tmp").touch()
        for name in ["node_modules", ".venv", "build", "__pycache__", "dist"]:
            (workspace / name).mkdir()
            (workspace / name / "bad.py").touch()
        url = API + "/workspace/files"
        files = (await (await client.get(url)).json())["files"]
        assert set(files) == {"hello.txt", "task-local.py", ".gitignore"}
        assert (await (await client.get(url + "?q=tskn&session_id=" + sid)).json())["files"] == [
            "task-name.py"
        ]
        assert (await client.get(url + "?limit=9999")).status == 400
        for base, cmd in [(workspace, "local"), (root, "tree"), (workspace.parent, "user")]:
            folder = base / ".neuro-code/commands"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{cmd}.md").write_text("---\ndescription: Example\n---\nReview $ARGUMENTS")
            (folder / "huge.md").write_text("a" * 33000)
        outside = workspace.parent / "outside.md"
        outside.write_text("secret")
        folder = root / ".neuro-code/commands"
        os.link(outside, folder / "hard.md")
        if os.name != "nt":
            (folder / "escape.md").symlink_to(outside)
            (root / "outside").symlink_to(workspace)
        commands = API + "/commands"
        rows = (await (await client.get(commands + "?session_id=" + sid)).json())["commands"]
        assert [row["name"] for row in rows] == ["tree", "user"]
        assert rows[0]["description"] == "Example"
        assert rows[0]["template"] == "Review $ARGUMENTS"
        assert (await (await client.get(commands)).json())["commands"][0]["name"] == "local"
        await asyncio.to_thread(root.rename, root.with_name("missing"))
        for endpoint in [url, commands]:
            assert (await client.get(endpoint + "?session_id=" + sid)).status == 409


async def test_clipboard_image(workspace: Path) -> None:
    folder = workspace.parent / "state/desktop-uploads"
    folder.mkdir()
    expired = folder / ("a" * 32 + ".png")
    expired.touch()
    os.utime(expired, (1, 1))
    async with server(workspace) as client:
        assert not expired.exists()
        url = API + "/attachments/upload"
        body = {"filename": "shot.png", "mime_type": "image/png", "data": PNG}
        for invalid in [
            {"filename": "../a.png"},
            {"mime_type": "text/plain"},
            {"mime_type": "image/gif"},
            {"data": "invalid"},
            {"data": PNG[:-8]},
        ]:
            assert (await client.post(url, json=body | invalid)).status == 400
        assert (await client.post(url, json=body | {"data": "A" * 7000000})).status == 413
        response = await client.post(url, json=body)
        assert response.status == 201, await response.text()
        info = await response.json()
        path = Path(info["path"])
        assert path.parent == folder
        assert path.name != "shot.png"
        assert await asyncio.to_thread(path.read_bytes) == base64.b64decode(PNG)
        sid = (await create(client, execution_mode="local"))["id"]
        async with client.ws_connect(f"{API}/ws/sessions/{sid}") as ws:
            await ws.send_json(
                {
                    "type": "prompt",
                    "text": "describe",
                    "attachments": [
                        {"path": "hello.txt"},
                        {"path": str(path), "filename": "shot.png"},
                    ],
                }
            )
            await receive(ws, "turn_completed")
        items = await client.app[APP_RUNTIME_KEY].backend.session_store.load_session_items(sid)
        user = next(m for m in items if isinstance(m, Message) and m.role is Role.USER)
        assert PNG in str(user.content_parts[-1].to_dict())
        session_url = f"{API}/sessions/{sid}"
        entry = (await (await client.get(session_url)).json())["messages"][0]
        assert entry["content"] == "describe"
        file, image = entry["attachments"]
        assert file["filename"] == "hello.txt"
        assert file["kind"] == "file"
        assert image["filename"] == "shot.png"
        assert image["available"]
        assert image["kind"] == "image"
        assert image["size_bytes"] == len(base64.b64decode(PNG))
        endpoint = session_url + "/attachments/" + image["attachment_id"]
        response = await client.get(endpoint)
        assert response.status == 200
        assert response.content_type == "image/png"
        assert response.headers["Cache-Control"] == "private, max-age=300"
        assert await response.read() == base64.b64decode(PNG)
        async with aiohttp.ClientSession() as anonymous:
            assert (await anonymous.get(client.make_url(endpoint))).status == 401
        other = (await create(client, execution_mode="local"))["id"]
        assert (await client.get(endpoint.replace(sid, other))).status == 404
        assert (
            await client.get(session_url + "/attachments/" + file["attachment_id"])
        ).status == 404
        await asyncio.to_thread(path.unlink)
        assert (await client.get(endpoint)).status == 404
        entry = (await (await client.get(session_url)).json())["messages"][0]
        assert not entry["attachments"][1]["available"]


async def test_scoped_commands(workspace: Path) -> None:
    async with server(workspace) as client:
        sid = (await create(client, execution_mode="local"))["id"]
        controller = await client.app[APP_RUNTIME_KEY].get_session_controller(sid)
        policy = PermissionManager(interactive=True)

        def run(command: str) -> asyncio.Task:
            args = {"command": command}
            decision = policy.decide("bash", args, side_effecting=True)
            candidates = policy.scope_candidates(
                "bash", args, decision=decision, workspace_root=workspace
            )
            assert candidates
            request = build_permission_request(
                "test",
                "bash",
                args,
                "prompt",
                scope_candidates=candidates,
                scope_context=PermissionScopeContext(sid, str(workspace)),
            )
            return asyncio.create_task(controller._approver.request(request))

        async with client.ws_connect(f"{API}/ws/sessions/{sid}") as ws:
            task = run("pytest tests/a.py")
            approval = await receive(ws, "approval_requested")
            key = approval["scope_candidates"][0]["id"]
            await ws.send_json(
                {
                    "type": "approval_response",
                    "approval_id": approval["approval_id"],
                    "decision": "allow_session",
                    "scope_candidate_id": key,
                }
            )
            assert (await receive(ws, "approval_resolved"))["scope"]["pattern"] == "test"
            assert (await task).kind is PermissionApprovalKind.ALLOW_SCOPE
            assert (await asyncio.wait_for(run("pytest tests/b.py"), 2)).cache_hit
            for _ in range(2):
                task = run("ruff check src")
                approval = await receive(ws, "approval_requested")
                await ws.send_json(
                    {
                        "type": "approval_response",
                        "approval_id": approval["approval_id"],
                        "decision": "allow_session",
                        "scope_candidate_id": key,
                    }
                )
                assert (await receive(ws, "approval_resolved"))["decision"] == "allow_once"
                assert (await task).kind is PermissionApprovalKind.ALLOW_ONCE
