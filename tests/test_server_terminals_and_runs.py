"""Real server ownership, concurrent PTY admission and isolated child controls."""

from __future__ import annotations

import asyncio
import os
import socket
import sys
from pathlib import Path
from typing import Any

import pytest
from aiohttp import WSMsgType

from neuro_code.application.runtime.agent import AgentRunResult
from neuro_code.application.workflows.subagent import RunSubagentRequest
from neuro_code.bootstrap.server import BootstrapServerBackend
from neuro_code.bootstrap.subagent import _CompositionReadOnlySubagentRuntime
from neuro_code.interfaces.server.routes.common import APP_RUNTIME_KEY
from neuro_code.shared.errors import ConfigurationError
from tests.test_server_worktrees import API, create, server
from tests.test_server_worktrees import workspace as workspace

pytestmark = pytest.mark.asyncio
TERMS = API + "/terminals"


async def test_descendants_release_resources_on_delete_and_shutdown(workspace: Path) -> None:
    # A child holds a loopback port. Rebinding verifies process cleanup independently
    # of the root process handle and of the server's in-memory status.
    ports = []
    async with server(workspace) as client:
        for index in range(2):
            marker = workspace / f"port-{index}"
            child = (
                "import socket,time,pathlib; s=socket.socket(); s.bind(('127.0.0.1',0)); "
                f"pathlib.Path('port-{index}').write_text(str(s.getsockname()[1])); time.sleep(60)"
            )
            (workspace / "child.py").write_text(child, encoding="utf8")
            parent = "import subprocess,sys; subprocess.run([sys.executable,'child.py'])"
            response = await client.post(
                TERMS, json={"command": sys.executable, "args": ["-c", parent]}
            )
            assert response.status == 201
            identifier = (await response.json())["terminal_id"]
            entry = client.app[APP_RUNTIME_KEY].terminals.entries[identifier]
            async with asyncio.timeout(10):
                while True:
                    if entry.summary.status == "exited":
                        chunk = await entry.session.read(
                            after_offset=0, max_bytes=4096, wait_seconds=0
                        )
                        pytest.fail(f"Exited {entry.summary.exit_code} with {chunk.data!r}")
                    if marker.exists() and marker.stat().st_size:
                        break
                    await asyncio.sleep(0.05)
            port = int(marker.read_text())
            with socket.socket() as probe, pytest.raises(OSError, match=r".+"):
                probe.bind(("127.0.0.1", port))
            ports.append(port)
            if index == 0:
                assert (await client.delete(f"{TERMS}/{identifier}")).status == 204
                with socket.socket() as probe:
                    probe.bind(("127.0.0.1", port))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", ports[-1]))


async def test_concurrent_terminals_and_shutdown(workspace: Path) -> None:
    async with server(workspace) as client:
        tree = await create(client)
        runtime = client.app[APP_RUNTIME_KEY]

        async def launch(i: int) -> Any:
            return await client.post(
                TERMS,
                json={
                    "title": f"shell {i}",
                    "session_id": tree["id"] if i == 0 else None,
                    "command": sys.executable,
                    "args": ["-c", "import time;time.sleep(120)"],
                },
            )

        first = await launch(0)
        assert first.status == 201, await first.text()
        tid = (await first.json())["terminal_id"]
        replies = await asyncio.gather(*(launch(i) for i in range(1, 9)))
        assert sorted(r.status for r in replies) == [201] * 7 + [409]
        rows = (await (await client.get(TERMS)).json())["terminals"]
        assert len(rows) == 8
        assert rows[0]["title"] == "shell 0"
        assert rows[0]["worktree_id"] == tree["worktree_id"]
        assert rows[0]["worktree_branch"] == tree["worktree_branch"]
        assert Path(rows[0]["cwd"]) == Path(tree["cwd"])
        assert all(r["status"] == "running" and Path(r["cwd"]) == workspace for r in rows[1:])
        sessions = [entry.session for entry in runtime.terminals.entries.values()]
        url = f"{API}/ws/terminals/{tid}"
        async with client.ws_connect(url):
            pass
        assert await sessions[0].wait(timeout_seconds=0) is None
        async with client.ws_connect(url) as ws:
            deletion = asyncio.create_task(client.delete(f"{TERMS}/{tid}"))
            async with asyncio.timeout(12):
                while (await ws.receive()).type == WSMsgType.TEXT:
                    pass
            assert (await deletion).status == 204
        assert (await client.delete(f"{TERMS}/{tid}")).status == 404
        assert await sessions[0].wait(timeout_seconds=1) is not None
        assert await sessions[1].wait(timeout_seconds=0) is None
        short = await client.post(
            TERMS, json={"command": sys.executable, "args": ["-c", "raise SystemExit(3)"]}
        )
        assert short.status == 201
        async with asyncio.timeout(12):
            while True:
                row = (await (await client.get(TERMS)).json())["terminals"][-1]
                if row["status"] == "exited":
                    break
                await asyncio.sleep(0.05)
        assert row["exit_code"] == 3
    assert not runtime.terminals.entries
    for session in sessions:
        assert await session.wait(timeout_seconds=1) is not None


async def test_subagent_relationship_actions(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = asyncio.Event()

    async def run(
        self: _CompositionReadOnlySubagentRuntime, prompt: str, **kwargs: Any
    ) -> AgentRunResult:
        if "wait here" in prompt:
            started.set()
            await asyncio.Event().wait()
        return AgentRunResult(self.child_session_id, "finished", (), (), (), 1)

    monkeypatch.setattr(_CompositionReadOnlySubagentRuntime, "run", run)
    async with server(workspace) as client:
        sid = (await create(client, execution_mode="local"))["id"]
        other = (await create(client, execution_mode="local"))["id"]
        backend = client.app[APP_RUNTIME_KEY].backend
        assert isinstance(backend, BootstrapServerBackend)
        app = backend._application
        service = app.create_read_only_subagent_service()
        url = f"{API}/sessions/{sid}/subagents"

        async def child(prompt: str) -> None:
            await service.run_subagent(
                RunSubagentRequest(sid, prompt), parent_capabilities=app.subagent_global_policy()
            )

        task = asyncio.create_task(child("wait here"))
        async with asyncio.timeout(10):
            while not started.is_set():
                if task.done():
                    await task
                await asyncio.sleep(0.01)
        row = (await (await client.get(url)).json())["subagents"][0]
        assert row["available_actions"] == ["cancel"]
        assert row["task_summary"] == "wait here"
        action = url + "/" + row["subagent_id"] + "/actions"
        assert (
            await client.post(action.replace(sid, other), json={"action": "cancel"})
        ).status == 404
        assert (await client.post(action, json={"action": "resume"})).status == 409
        assert (await client.post(action, json={"action": "invalid"})).status == 400
        assert (await client.post(action, json={"action": "cancel"})).status == 200
        with pytest.raises(ConfigurationError, match="cancelled"):
            await task
        assert (await client.post(action, json={"action": "cancel"})).status == 409
        await child("inspect files")
        done, cancelled = (await (await client.get(url)).json())["subagents"]
        assert cancelled["status"] == "cancelled"
        assert done["result_preview"] == "finished"
        action = url + "/" + done["subagent_id"] + "/actions"
        resume = await client.post(action, json={"action": "resume"})
        assert (await resume.json())["child_session_id"] == done["child_session_id"]
        fork = await client.post(action, json={"action": "fork"})
        assert (await fork.json())["forked_session_id"]


async def test_owned_background_tasks(workspace: Path) -> None:
    async with server(workspace) as client:
        sid = (await create(client, execution_mode="local"))["id"]
        other = (await create(client, execution_mode="local"))["id"]
        runtime = client.app[APP_RUNTIME_KEY]
        controller = await runtime.get_session_controller(sid)
        manager = (await controller.ensure_binding()).background_tasks
        assert manager is not None
        url = f"{API}/sessions/{sid}/background-tasks"

        async def launch(code: str) -> str:
            task = await manager.start_exec(
                sys.executable,
                ("-c", code),
                display_command="echo api_key=sk-test-123456789012345678901234567890",
                cwd=workspace,
                env=os.environ,
                output_byte_limit=8192,
                termination_grace_seconds=0.1,
            )
            return task.task_id

        done = await launch(
            "print('x'*10000);print('api_key=sk-test-123456789012345678901234567890')"
        )
        await manager.get(done, wait_seconds=5)
        live = await launch("import time;time.sleep(120)")
        resp = await client.get(url)
        assert "sk-test" not in await resp.text()
        tasks = {t["task_id"]: t for t in (await resp.json())["tasks"]}
        assert tasks[live]["status"] == "running"
        assert tasks[done]["status"] == "completed"
        assert tasks[done]["exit_code"] == 0
        assert tasks[done]["truncated"]
        assert len(tasks[done]["output_tail"]) == 4096
        cancel = f"{url}/{live}/cancel"
        assert (await client.post(cancel.replace(sid, other))).status == 404
        assert (await client.post(f"{url}/{done}/cancel")).status == 409
        assert (await client.post(cancel)).status == 200
        stopped = await manager.get(live)
        assert stopped
        assert stopped.status.value == "cancelled"
        assert stopped.exit_code is not None
        assert (await client.post(cancel)).status == 409
