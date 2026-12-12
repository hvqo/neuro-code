"""Exercise authenticated management against real configuration, skills and memory files."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

import pytest

from tests.test_server_worktrees import API, server
from tests.test_server_ws import _prepare_workspace

pytestmark = pytest.mark.asyncio
EXT = f"{API}/extensions"
MCP = EXT + "/mcp"
SKILLS = EXT + "/skills"
MEM = f"{API}/memory"


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    workspace, env = _prepare_workspace(str(tmp_path))
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("NEURO_CODE_CC_SWITCH_CONFIG", raising=False)
    return workspace


async def test_mcp_managed_and_remote(root: Path) -> None:
    path = root.parent / "state/config.toml"
    original = path.read_text() + "# preserve this comment\n"
    path.write_text(original)
    async with server(root) as client:
        req = {
            "name": "local",
            "command": "node",
            "args": ["--token", "opaque-value"],
            "env": {"ACCESS": "opaque-value"},
        }
        response = await client.post(MCP, json=req)
        assert response.status == 201, await response.text()
        assert "opaque-value" not in await response.text()
        assert (await response.json())["env_keys"] == ["ACCESS"]
        assert (await client.post(MCP, json=req)).status == 409
        response = await client.patch(
            MCP + "/local", json={"enabled": False, "env": {"ACCESS": ""}}
        )
        assert (await response.json())["status"] == "disabled"
        assert (await client.get(EXT)).status == 200
        assert (
            tomllib.loads(path.read_text())["mcp"]["servers"]["local"]["env"]["ACCESS"]
            == "opaque-value"
        )
        assert path.read_text().startswith(original)
        for transport in ("http", "sse"):
            remote = {
                "name": transport,
                "transport": transport,
                "url": "https://example.org/mcp?access=private",
                "headers": {"Authorization": "Bearer private"},
            }
            response = await client.post(MCP, json=remote)
            assert response.status == 201, await response.text()
            assert "private" not in await response.text()
            assert (await response.json())["header_keys"] == ["Authorization"]
            assert (
                await client.patch(MCP + "/" + transport, json={"headers": {"Authorization": ""}})
            ).status == 200
            assert (
                tomllib.loads(path.read_text())["mcp"]["servers"][transport]["headers"][
                    "Authorization"
                ]
                == "Bearer private"
            )
        result = await client.get(EXT)
        assert "private" not in await result.text()
        assert "opaque-value" not in await result.text()
        assert len((await result.json())["mcp_servers"]) == 3
        switched = await client.patch(
            MCP + "/local", json={"transport": "http", "url": "https://example.org/mcp"}
        )
        assert switched.status == 200, await switched.text()
        assert (await switched.json())["env_keys"] == []
        assert "opaque-value" not in path.read_text()
        for name in ("local", "http", "sse"):
            assert (await client.delete(MCP + "/" + name)).status == 204
        assert (await client.delete(MCP + "/gone")).status == 404
        assert (await client.patch(MCP + "/gone", json={"enabled": True})).status == 404
        assert not (await (await client.get(EXT)).json())["mcp_servers"]
        for invalid in (
            {"name": "../bad", "command": "x"},
            {"name": "x"},
            {"name": "x", "transport": "http", "url": "bad"},
            {"name": "x", "transport": "stdio", "command": "x", "env": {"bad key": "opaque-value"}},
        ):
            before = path.read_bytes()
            response = await client.post(MCP, json=invalid)
            assert response.status == 400, invalid
            assert "opaque-value" not in await response.text()
            assert path.read_bytes() == before


async def test_mcp_failed_reload_restores_user_config(root: Path) -> None:
    path = root.parent / "state/config.toml"
    original = path.read_bytes()
    async with server(root) as client:
        project = root / ".neuro-code/config.toml"
        project.parent.mkdir()
        project.write_text("[mcp.servers.incomplete]\nenabled = false\n")
        response = await client.post(MCP, json={"name": "new", "command": "node"})
        assert response.status == 400
        assert path.read_bytes() == original
        project.unlink()
        assert not (await (await client.get(EXT)).json())["mcp_servers"]


async def test_external_and_reload(root: Path) -> None:
    project = root / ".neuro-code/config.toml"
    project.parent.mkdir()
    project.write_text('[mcp.servers.project]\ncommand=["node","tool"]\n')
    async with server(root) as client:
        item = (await (await client.get(EXT)).json())["mcp_servers"][0]
        assert item["source"] == "external"
        assert item["args"] == ["tool"]
        assert (await client.delete(MCP + "/project")).status == 409
        project.write_text("")
        assert not (await (await client.post(EXT + "/reload")).json())["mcp_servers"]


async def test_skills_scopes_and_validation(root: Path) -> None:
    async with server(root) as client:
        for scope in ("workspace", "user"):
            req = {"name": "demo", "description": "Example", "content": scope, "scope": scope}
            response = await client.post(SKILLS, json=req)
            assert response.status == 201, await response.text()
            assert (await client.post(SKILLS, json=req)).status == 409
        assert len((await (await client.post(EXT + "/reload")).json())["skills"]) == 2
        for scope in ("user", "workspace"):
            path = SKILLS + f"/{scope}/demo"
            response = await (await client.get(path)).json()
            assert response["content"] == scope
            assert "name: demo" in response["markdown"]
            body = {"content": "Changed", "description": "Updated #1"}
            assert (await client.put(path, json=body)).status == 200
            assert (await (await client.get(path)).json())["description"] == "Updated #1"
            assert (await client.delete(path)).status == 204
            assert (await client.get(path)).status == 404
        for name in ("..", "../escape", "hidden/file", r"hidden\file", ".hidden", "", "con"):
            assert (await client.post(SKILLS, json={**req, "name": name})).status == 400
        assert (await client.get(SKILLS + "/workspace/..%2Fhidden")).status == 400
        assert (await client.delete(SKILLS + "/other/demo")).status == 400
        assert not (await (await client.get(EXT)).json())["skills"]


async def test_preserve_existing_skill_metadata_and_assets(root: Path) -> None:
    folder = root / ".agents/skills/existing"
    folder.mkdir(parents=True)
    skill = folder / "SKILL.md"
    skill.write_text("---\nname: existing\ndescription: Old\nwhen-to-use: Always\n---\nBody")
    asset = folder / "notes.txt"
    asset.write_text("Keep")
    async with server(root) as client:
        url = SKILLS + "/workspace/existing"
        body = {"description": 'A "quoted" description', "content": "    Indented code"}
        response = await client.put(url, json=body)
        assert (await response.json())["description"] == body["description"]
        assert (await response.json())["content"] == body["content"]
        assert "when-to-use: Always" in skill.read_text()
        assert (await client.delete(url)).status == 204
        assert asset.read_text() == "Keep"


async def test_skill_link_boundary(root: Path) -> None:
    outside = root.parent / "outside"
    outside.mkdir()
    (outside / "SKILL.md").write_text("untouched")
    link = root / ".neuro/skills/demo"
    link.parent.mkdir(parents=True)
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outside), str(link))
    else:
        link.symlink_to(outside, target_is_directory=True)
    async with server(root) as client:
        url = SKILLS + "/workspace/demo"
        body = {"description": "Test", "content": "Test"}
        assert (await client.get(url)).status == 400
        assert (await client.put(url, json=body)).status == 400
        assert (
            await client.post(SKILLS, json={**body, "scope": "workspace", "name": "demo"})
        ).status == 400
        assert (await client.delete(url)).status == 400
        assert (outside / "SKILL.md").read_text() == "untouched"


async def test_project_memory_index_and_scope(root: Path) -> None:
    async with server(root) as client:
        assert not (await (await client.get(MEM)).json())["projects"]
        body = {
            "name": "Example",
            "description": "Remember this",
            "type": "feedback",
            "content": "Body",
        }
        response = await client.post(MEM, json=body)
        assert response.status == 201, await response.text()
        url = MEM + "/" + (await response.json())["id"]
        assert (await (await client.get(url)).json())["content"] == "Body"
        result = await (await client.get(MEM)).json()
        pid = result["project_id"]
        index = root.parent / "state/project-memory" / pid / "MEMORY.md"
        assert "Example" in result["index"] == index.read_text()
        response = await client.patch(
            url, json={"name": "Edited", "type": "reference", "content": "Text"}
        )
        assert (await response.json())["type"] == "reference"
        assert "Edited" in index.read_text()
        assert "Example" not in index.read_text()
        assert (await client.delete(url)).status == 204
        assert (await client.get(url)).status == 404
        assert (await client.delete(url)).status == 404
        assert not index.exists()
        assert (await client.get(MEM + "/..%2Ftest")).status == 400
        assert (await client.delete(MEM + "/invalid")).status == 400
        for _ in range(2):
            assert (await client.post(MEM, json=body)).status == 201
        other = await (
            await client.post(API + "/projects", json={"name": "Other", "cwd": str(root.parent)})
        ).json()
        assert (await client.delete(MEM + "?project_id=" + other["id"])).status == 404
        await client.post(API + "/projects", json={"name": "Second"})
        assert (await client.delete(MEM)).status == 400
        assert index.exists()
        assert (await client.delete(MEM + "?project_id=" + pid)).status == 204
        assert not index.exists()
        assert not (await (await client.get(MEM + "?project_id=" + pid)).json())["memories"]
