from __future__ import annotations

import sys
from pathlib import Path

import pytest
from aiohttp import ClientSession

from neuro_code.interfaces.server.routes.diagnostics import _public_url
from tests.test_server_worktrees import API, TOKEN, create, receive, server, workspace

__all__ = ["workspace"]


def test_url_discards_credentials_and_custom_paths() -> None:
    assert _public_url("https://user:pwd@example.org:987/key?q=secret") == "https://example.org:987"
    assert _public_url("https://example.org/v1") == "https://example.org/v1"
    assert _public_url("http://[") is None


async def test_diagnostics(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = "sk-test-secret-abcdef123456"
    proxy = "http://user:proxy-password@proxy.invalid:8000"
    monkeypatch.setenv("FIXTURE_KEY", key)
    monkeypatch.setenv("FIXTURE_PROXY", proxy)
    config = workspace.parent / "state" / "config.toml"
    config.write_text(
        config.read_text().replace("fixture-model", f"{key}-{TOKEN}-{proxy}")
        + 'proxy_mode = "explicit"\nproxy_url_env = "FIXTURE_PROXY"\n[lsp.servers.fake]\nlanguage="python"\ncommand=["offline"]\nextensions=[".py"]\n',
        encoding="utf8",
    )
    url = f"{API}/diagnostics"
    async with server(workspace) as client:
        async with ClientSession() as anon:
            assert (await anon.get(client.make_url(url))).status == 401
        session = await create(client)
        sid = session["id"]
        async with client.ws_connect(f"{API}/ws/sessions/{sid}") as ws:
            await ws.send_json({"type": "prompt", "text": "first"})
            approval = await receive(ws, "approval_requested")
            await ws.send_json(
                {
                    "type": "approval_response",
                    "approval_id": approval["approval_id"],
                    "decision": "allow_once",
                }
            )
            await receive(ws, "turn_completed")
        terminal = await client.post(
            f"{API}/terminals",
            json={
                "session_id": sid,
                "command": sys.executable,
                "args": ["-c", "import time; time.sleep(60)"],
            },
        )
        assert terminal.status == 201
        response = await client.get(url, params={"session_id": sid})
        assert response.status == 200, await response.text()
        raw = await response.text()
        for value in (key, TOKEN, proxy, "proxy-password", "hello.txt"):
            assert value not in raw
        snapshot = await response.json()
        assert snapshot["workspace"] == str(workspace)
        assert snapshot["git"]["is_repository"]
        assert len(snapshot["git"]["head_sha"]) == 12
        assert snapshot["sandbox"]["profile"] == "off"
        assert snapshot["providers"][0]["has_api_key"]
        assert snapshot["extensions"]["lsp_count"] == 1
        assert snapshot["worktrees_count"] == 1
        assert snapshot["running_terminals_count"] == 1
        assert snapshot["session_trace_summary"]["tool_calls"] == 1
        assert (await (await client.get(url)).json())["session_trace_summary"] is None


async def test_settings_survive_restart(workspace: Path) -> None:
    for theme, language in (("porcelain", "zh-CN"), ("graphite", "en"), ("system", "zh-CN")):
        async with server(workspace) as client:
            response = await client.patch(
                f"{API}/settings", json={"theme": theme, "language": language}
            )
            assert response.status == 200
        async with server(workspace) as client:
            saved = await (await client.get(f"{API}/settings")).json()
            assert (saved["theme"], saved["language"]) == (theme, language)
