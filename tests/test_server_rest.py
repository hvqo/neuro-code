"""End-to-end REST API tests for the local desktop server."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

from neuro_code.application.ports.http import HttpClientPolicy
from neuro_code.application.ports.model import (
    ModelCapability,
    ModelCapabilitySet,
    ModelProvider,
    ModelToolPolicy,
)
from neuro_code.application.ports.provider_catalog import (
    ProviderCatalogError,
    ProviderCatalogResult,
    ProviderConnectionSpec,
)
from neuro_code.application.settings import ApplicationSettings
from neuro_code.bootstrap.composition import ApplicationComposition
from neuro_code.bootstrap.server import BootstrapServerBackend
from neuro_code.domain.conversation.context import ModelContext
from neuro_code.domain.conversation.events import ModelCompleted, ModelTextDelta, ModelToolCall
from neuro_code.domain.conversation.messages import Message, Role, ToolCall
from neuro_code.domain.plans import PlanStep, PlanStepStatus, SessionPlan
from neuro_code.domain.tools import ToolDefinition
from neuro_code.interfaces.server.app import create_server_app
from neuro_code.interfaces.server.runtime import DesktopServerRuntime


def _init_git_repo_and_config(
    directory: str,
    *,
    secret: str = "sk-fixture-rest-secret-99999",
) -> tuple[Path, Path, dict[str, str]]:
    root = Path(directory).resolve()
    repo = root / "repo"
    state_dir = root / "state"
    repo.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)

    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    skill_dir = repo / ".neuro" / "skills" / "demo-skill"
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: Demo workspace skill\n---\nBody text.\n",
        encoding="utf-8",
    )

    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "initial commit"],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    (state_dir / "config.toml").write_text(
        """
[routing]
default = "primary"

[providers.primary]
protocol = "openai-chat"
model = "primary-model"
base_url = "https://primary.invalid/v1"
api_key_env = "PRIMARY_KEY"
context_window_tokens = 128000

[providers.secondary]
protocol = "openai-chat"
model = "secondary-model"
base_url = "https://secondary.invalid/v1"
api_key_env = "SECONDARY_KEY"
context_window_tokens = 64000

[providers.unconfigured]
protocol = "openai-chat"
model = "missing-key-model"
base_url = "https://missing.invalid/v1"
api_key_env = "MISSING_KEY"

[lsp.python]
language = "python"
command = ["pyright-langserver", "--stdio"]
extensions = [".py"]
enabled = true

[mcp.servers.docs]
transport = "stdio"
command = ["echo", "mcp"]
enabled = false
""".strip()
        + "\n",
        encoding="utf-8",
    )
    env = {
        "HOME": str(root),
        "USERPROFILE": str(root),
        "NEURO_CODE_HOME": str(state_dir),
        "PRIMARY_KEY": secret,
        "SECONDARY_KEY": "sk-secondary-secret-88888",
    }
    return repo, state_dir, env


class _ScriptedProvider:
    provider_name = "primary"
    model_name = "primary-model"
    affinity_fingerprint = "primary:primary-model"
    context_window_tokens = 128_000
    capabilities = ModelCapabilitySet(frozenset({ModelCapability.FUNCTION_TOOLS}))

    def __init__(self, turns: Sequence[Sequence[Any]]) -> None:
        self._turns = list(turns)

    async def stream(
        self,
        context: ModelContext,
        tools: Sequence[ToolDefinition],
        *,
        tool_policy: ModelToolPolicy | None = None,
    ) -> AsyncIterator[Any]:
        del context, tools, tool_policy
        events = (
            self._turns.pop(0)
            if self._turns
            else (ModelCompleted(stop_reason="stop", response_text="ok"),)
        )
        for event in events:
            yield event


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _write_text(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


class ServerRestApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_projects_sessions_git_diff_undo_providers_settings_extensions_and_trace(
        self,
    ) -> None:
        token = "rest-api-test-token"
        headers = {"Authorization": f"Bearer {token}"}
        secret = "sk-fixture-rest-secret-99999"

        with tempfile.TemporaryDirectory() as directory:
            repo, _, env = _init_git_repo_and_config(directory, secret=secret)
            provider = _ScriptedProvider(
                (
                    (
                        ModelToolCall(
                            ToolCall(
                                "call-write-1",
                                "write_file",
                                {
                                    "path": "app.py",
                                    "content": "VALUE = 42\n",
                                    "intent": "Update VALUE to 42",
                                },
                            )
                        ),
                        ModelCompleted(stop_reason="tool_calls"),
                    ),
                    (
                        ModelTextDelta("Updated app.py."),
                        ModelCompleted(stop_reason="stop", response_text="Updated app.py."),
                    ),
                )
            )
            with patch.dict("os.environ", env, clear=False):
                composition = await ApplicationComposition.open(
                    ApplicationSettings(cwd=repo, sandbox="off"),
                    provider_factory=lambda cfg, fo: cast(ModelProvider, provider),
                )
                runtime = DesktopServerRuntime(BootstrapServerBackend(composition))
                app = create_server_app(runtime, token=token)

                async with TestClient(TestServer(app)) as client:
                    # 1. Workspace metadata includes Git branch & active config.
                    ws_resp = await client.get("/api/v1/workspace", headers=headers)
                    self.assertEqual(ws_resp.status, 200)
                    ws_data = await ws_resp.json()
                    self.assertEqual(ws_data["sandbox_profile"], "off")
                    self.assertEqual(ws_data["selected_provider"], "primary")
                    self.assertEqual(ws_data["selected_model"], "primary-model")
                    self.assertIsNotNone(ws_data["git"])
                    self.assertFalse(ws_data["git"]["dirty"])

                    # 2. Projects CRUD.
                    proj_create = await client.post(
                        "/api/v1/projects",
                        headers=headers,
                        json={"name": "Desktop App"},
                    )
                    self.assertEqual(proj_create.status, 201)
                    project = await proj_create.json()
                    project_id = project["id"]
                    self.assertEqual(project["name"], "Desktop App")

                    proj_list = await client.get("/api/v1/projects", headers=headers)
                    self.assertEqual(proj_list.status, 200)
                    self.assertEqual(len((await proj_list.json())["projects"]), 1)

                    proj_patch = await client.patch(
                        f"/api/v1/projects/{project_id}",
                        headers=headers,
                        json={"name": "Desktop Client"},
                    )
                    self.assertEqual(proj_patch.status, 200)
                    self.assertEqual((await proj_patch.json())["name"], "Desktop Client")

                    # 3. Sessions CRUD, FTS5 search, detail, fork, compact, delete.
                    sess_create = await client.post(
                        "/api/v1/sessions",
                        headers=headers,
                        json={"project_id": project_id, "title": "Refactor search index"},
                    )
                    self.assertEqual(sess_create.status, 201)
                    session_id = (await sess_create.json())["session"]["id"]

                    await composition.store.save_messages(
                        session_id,
                        (
                            Message(Role.SYSTEM, "hidden system prompt"),
                            Message(Role.USER, "Find needle_alpha_token in repository"),
                            Message(
                                Role.ASSISTANT,
                                f"Found it; key={secret}",
                                reasoning_content="checking symbols",
                            ),
                        ),
                    )
                    await composition.store.save_session_plan(
                        session_id,
                        SessionPlan(
                            steps=(PlanStep("Inspect index", PlanStepStatus.COMPLETED),),
                            explanation="Simple plan",
                        ),
                    )

                    list_by_proj = await client.get(
                        f"/api/v1/sessions?project_id={project_id}",
                        headers=headers,
                    )
                    self.assertEqual(list_by_proj.status, 200)
                    self.assertEqual((await list_by_proj.json())["total"], 1)

                    fts_search = await client.get(
                        "/api/v1/sessions?q=needle_alpha_token",
                        headers=headers,
                    )
                    self.assertEqual(fts_search.status, 200)
                    fts_data = await fts_search.json()
                    self.assertEqual(fts_data["total"], 1)
                    self.assertEqual(fts_data["sessions"][0]["id"], session_id)

                    detail_resp = await client.get(
                        f"/api/v1/sessions/{session_id}",
                        headers=headers,
                    )
                    self.assertEqual(detail_resp.status, 200)
                    detail = await detail_resp.json()
                    self.assertEqual(len(detail["messages"]), 2)
                    self.assertNotIn(secret, str(detail))
                    self.assertEqual(detail["messages"][1]["reasoning"], "checking symbols")
                    self.assertEqual(detail["plan"]["explanation"], "Simple plan")
                    self.assertFalse(detail["undo"]["available"])
                    self.assertEqual(detail["context_usage"]["context_window_tokens"], 128_000)

                    patch_sess = await client.patch(
                        f"/api/v1/sessions/{session_id}",
                        headers=headers,
                        json={"title": "Renamed Session", "clear_project": True},
                    )
                    self.assertEqual(patch_sess.status, 200)
                    patched = await patch_sess.json()
                    self.assertEqual(patched["title"], "Renamed Session")
                    self.assertIsNone(patched["project_id"])

                    fork_resp = await client.post(
                        f"/api/v1/sessions/{session_id}/fork",
                        headers=headers,
                    )
                    self.assertEqual(fork_resp.status, 201)
                    fork_data = await fork_resp.json()
                    forked_id = fork_data["session"]["id"]
                    self.assertEqual(fork_data["parent_session_id"], session_id)
                    self.assertNotEqual(forked_id, session_id)

                    compact_resp = await client.post(
                        f"/api/v1/sessions/{forked_id}/compact",
                        headers=headers,
                    )
                    self.assertEqual(compact_resp.status, 200)
                    self.assertEqual((await compact_resp.json())["session_id"], forked_id)

                    del_fork = await client.delete(
                        f"/api/v1/sessions/{forked_id}",
                        headers=headers,
                    )
                    self.assertEqual(del_fork.status, 204)
                    missing_fork = await client.get(
                        f"/api/v1/sessions/{forked_id}",
                        headers=headers,
                    )
                    self.assertEqual(missing_fork.status, 404)

                    # 4. Settings & Extensions (redacted!).
                    settings_get = await client.get("/api/v1/settings", headers=headers)
                    self.assertEqual(settings_get.status, 200)
                    self.assertEqual((await settings_get.json())["interaction_mode"], "normal")

                    settings_patch = await client.patch(
                        "/api/v1/settings",
                        headers=headers,
                        json={
                            "interaction_mode": "accept-edits",
                            "reasoning_effort": "xhigh",
                            "language": "zh-CN",
                        },
                    )
                    self.assertEqual(settings_patch.status, 200)
                    updated_settings = await settings_patch.json()
                    self.assertEqual(updated_settings["interaction_mode"], "accept-edits")
                    self.assertEqual(updated_settings["reasoning_effort"], "xhigh")
                    self.assertEqual(updated_settings["language"], "zh-CN")

                    ext_resp = await client.get("/api/v1/extensions", headers=headers)
                    self.assertEqual(ext_resp.status, 200)
                    ext = await ext_resp.json()
                    self.assertEqual([s["name"] for s in ext["skills"]], ["demo-skill"])
                    self.assertEqual([m["name"] for m in ext["mcp_servers"]], ["docs"])
                    self.assertEqual([lsp["name"] for lsp in ext["lsp_servers"]], ["python"])

                    # 5. Git inspection, Session Diff, Trace, and /undo rollback.
                    # Run one edit turn under accept-edits so write_file executes and records checkpoint + trace.
                    controller = await runtime.get_session_controller(session_id)
                    started = await controller.start_prompt("Update VALUE to 42")
                    self.assertTrue(started)
                    assert controller._active_turn is not None
                    await controller._active_turn
                    self.assertEqual(_read_text(repo / "app.py"), "VALUE = 42\n")

                    git_resp = await client.get("/api/v1/workspace/git", headers=headers)
                    self.assertEqual(git_resp.status, 200)
                    git_data = await git_resp.json()
                    self.assertTrue(git_data["available"])
                    self.assertEqual(git_data["status"]["unstaged_count"], 1)
                    self.assertIn("VALUE = 42", git_data["unstaged_diff"]["text"])

                    bad_git = await client.get(
                        "/api/v1/workspace/git?view=invalid",
                        headers=headers,
                    )
                    self.assertEqual(bad_git.status, 400)

                    diff_resp = await client.get(
                        f"/api/v1/sessions/{session_id}/diff",
                        headers=headers,
                    )
                    self.assertEqual(diff_resp.status, 200)
                    diff_data = await diff_resp.json()
                    self.assertEqual([f["path"] for f in diff_data["files"]], ["app.py"])
                    self.assertIn("VALUE = 42", diff_data["unified_diff"])

                    trace_resp = await client.get(
                        f"/api/v1/sessions/{session_id}/trace",
                        headers=headers,
                    )
                    self.assertEqual(trace_resp.status, 200)
                    trace_data = await trace_resp.json()
                    self.assertIsNotNone(trace_data["latest"])
                    self.assertGreaterEqual(len(trace_data["turns"]), 1)
                    self.assertGreaterEqual(trace_data["latest"]["summary"]["tool_calls"], 1)

                    undo_status = await client.get(
                        f"/api/v1/sessions/{session_id}/undo",
                        headers=headers,
                    )
                    self.assertEqual(undo_status.status, 200)
                    self.assertTrue((await undo_status.json())["available"])

                    undo_exec = await client.post(
                        f"/api/v1/sessions/{session_id}/undo",
                        headers=headers,
                    )
                    self.assertEqual(undo_exec.status, 200)
                    undo_exec_data = await undo_exec.json()
                    self.assertTrue(undo_exec_data["rolled_back"])
                    self.assertEqual(_read_text(repo / "app.py"), "VALUE = 1\n")

                    # 6. Providers listing (redacted) & active switch.
                    prov_list = await client.get("/api/v1/providers", headers=headers)
                    self.assertEqual(prov_list.status, 200)
                    prov_raw = await prov_list.text()
                    self.assertNotIn(secret, prov_raw)
                    self.assertNotIn("sk-secondary-secret-88888", prov_raw)
                    prov_data = await prov_list.json()
                    self.assertEqual(prov_data["selected_profile"], "primary")

                    switch_ok = await client.put(
                        "/api/v1/providers/active",
                        headers=headers,
                        json={"profile": "secondary", "model": "secondary-override"},
                    )
                    self.assertEqual(switch_ok.status, 200)
                    sw = await switch_ok.json()
                    self.assertEqual(sw["selected_profile"], "secondary")
                    self.assertEqual(sw["model"], "secondary-override")
                    self.assertTrue(sw["changed"])

                    switch_bad = await client.put(
                        "/api/v1/providers/active",
                        headers=headers,
                        json={"profile": "unconfigured"},
                    )
                    self.assertEqual(switch_bad.status, 400)

                    # Delete project cleans up cleanly.
                    proj_del = await client.delete(
                        f"/api/v1/projects/{project_id}",
                        headers=headers,
                    )
                    self.assertEqual(proj_del.status, 204)

                    # Validation & error paths return clean 400 JSON envelopes.
                    bad_json = await client.post(
                        "/api/v1/projects",
                        headers=headers,
                        data="{not valid json",
                    )
                    self.assertEqual(bad_json.status, 400)

                    empty_body = await client.post(
                        "/api/v1/projects",
                        headers=headers,
                        data="",
                    )
                    self.assertEqual(empty_body.status, 400)

                    extra_field = await client.post(
                        "/api/v1/projects",
                        headers=headers,
                        json={"name": "Valid", "unexpected": True},
                    )
                    self.assertEqual(extra_field.status, 400)

                    bad_limit = await client.get(
                        "/api/v1/sessions?limit=notanint",
                        headers=headers,
                    )
                    self.assertEqual(bad_limit.status, 400)

                    bad_settings = await client.patch(
                        "/api/v1/settings",
                        headers=headers,
                        json={"theme": "nonexistent-theme"},
                    )
                    self.assertEqual(bad_settings.status, 400)

                    empty_patch = await client.patch(
                        f"/api/v1/sessions/{session_id}",
                        headers=headers,
                        json={},
                    )
                    self.assertEqual(empty_patch.status, 400)

                    # Method not allowed returns clean 405 JSON envelope.
                    bad_method = await client.delete("/api/v1/workspace", headers=headers)
                    self.assertEqual(bad_method.status, 405)
                    self.assertEqual((await bad_method.json())["code"], "method_not_allowed")

    async def test_provider_catalog_crud_connectivity_and_extended_settings_rules(self) -> None:
        token = "rest-providers-settings-token"
        created_secret = "sk-managed-deepseek-secret-77777"

        class _FakeCatalog:
            def __init__(self) -> None:
                self.should_fail = False

            async def discover_models(
                self,
                spec: ProviderConnectionSpec,
                *,
                http_policy: HttpClientPolicy,
            ) -> ProviderCatalogResult:
                del http_policy
                if self.should_fail:
                    raise ProviderCatalogError(
                        "authentication",
                        status_code=401,
                        detail=f"bad key {spec.api_key}",
                    )
                return ProviderCatalogResult(models=("deepseek-chat", "deepseek-reasoner"))

        fake_catalog = _FakeCatalog()

        with tempfile.TemporaryDirectory() as directory:
            repo, _, env = _init_git_repo_and_config(directory)
            with patch.dict("os.environ", env, clear=False):
                composition = await ApplicationComposition.open(
                    ApplicationSettings(cwd=repo, sandbox="off"),
                    provider_factory=lambda cfg, fo: cast(ModelProvider, _ScriptedProvider([])),
                )
                backend = BootstrapServerBackend(composition, provider_catalog=fake_catalog)
                runtime = DesktopServerRuntime(backend)
                app = create_server_app(runtime, token=token)
                headers = {"Authorization": f"Bearer {token}"}

                async with TestClient(TestServer(app)) as client:
                    # 1. Provider catalog exposes all 13 services and supported protocols.
                    cat_resp = await client.get("/api/v1/providers/catalog", headers=headers)
                    self.assertEqual(cat_resp.status, 200)
                    cat = await cat_resp.json()
                    self.assertEqual(len(cat["services"]), 13)
                    self.assertIn("openai-chat", cat["protocols"])
                    service_ids = {s["service_id"] for s in cat["services"]}
                    self.assertIn("deepseek", service_ids)
                    self.assertIn("kimi", service_ids)
                    self.assertIn("bailian", service_ids)

                    # 2. Create managed provider profile (secret never echoed back).
                    create_resp = await client.post(
                        "/api/v1/providers",
                        headers=headers,
                        json={
                            "name": "my-deepseek",
                            "service_id": "deepseek",
                            "protocol": "openai-chat",
                            "dialect": "deepseek-v4",
                            "base_url": "https://api.deepseek.com/v1",
                            "model": "deepseek-chat",
                            "api_key": created_secret,
                            "context_window_tokens": 128000,
                            "proxy_mode": "direct",
                            "make_default": True,
                        },
                    )
                    self.assertEqual(create_resp.status, 201)
                    created_text = await create_resp.text()
                    self.assertNotIn(created_secret, created_text)
                    created = await create_resp.json()
                    self.assertEqual(created["name"], "my-deepseek")
                    self.assertTrue(created["managed"])
                    self.assertTrue(created["credential_configured"])
                    self.assertTrue(created["default"])
                    self.assertEqual(created["proxy_mode"], "direct")

                    # Duplicate name returns 400.
                    dup_resp = await client.post(
                        "/api/v1/providers",
                        headers=headers,
                        json={
                            "name": "my-deepseek",
                            "protocol": "openai-chat",
                            "base_url": "https://api.deepseek.com/v1",
                            "model": "deepseek-chat",
                            "api_key": created_secret,
                        },
                    )
                    self.assertEqual(dup_resp.status, 400)

                    # 3. Update managed provider profile without re-sending API key.
                    patch_resp = await client.patch(
                        "/api/v1/providers/my-deepseek",
                        headers=headers,
                        json={"model": "deepseek-reasoner", "proxy_mode": "environment"},
                    )
                    self.assertEqual(patch_resp.status, 200)
                    patched = await patch_resp.json()
                    self.assertEqual(patched["model"], "deepseek-reasoner")
                    self.assertEqual(patched["proxy_mode"], "environment")

                    # 4. Connectivity test succeeds & returns discovered models; failures redact secret.
                    test_ok = await client.post(
                        "/api/v1/providers/my-deepseek/test",
                        headers=headers,
                    )
                    self.assertEqual(test_ok.status, 200)
                    ok_body = await test_ok.json()
                    self.assertTrue(ok_body["ok"])
                    self.assertEqual(ok_body["models"], ["deepseek-chat", "deepseek-reasoner"])

                    fake_catalog.should_fail = True
                    test_fail = await client.post(
                        "/api/v1/providers/my-deepseek/test",
                        headers=headers,
                    )
                    self.assertEqual(test_fail.status, 200)
                    fail_text = await test_fail.text()
                    self.assertNotIn(created_secret, fail_text)
                    fail_body = await test_fail.json()
                    self.assertFalse(fail_body["ok"])
                    self.assertEqual(fail_body["error_kind"], "authentication")
                    self.assertEqual(fail_body["status_code"], 401)

                    # 5. Delete managed provider profile.
                    del_resp = await client.delete(
                        "/api/v1/providers/my-deepseek",
                        headers=headers,
                    )
                    self.assertEqual(del_resp.status, 204)

                    # Deleting config.toml-only profile returns 400.
                    del_cfg = await client.delete(
                        "/api/v1/providers/primary",
                        headers=headers,
                    )
                    self.assertEqual(del_cfg.status, 400)

                    # 6. Extended settings read/write + theme aliases + sandbox/web/font/terminal.
                    upd_settings = await client.patch(
                        "/api/v1/settings",
                        headers=headers,
                        json={
                            "theme": "dark",
                            "language": "zh-CN",
                            "sandbox_profile": "workspace",
                            "font_scale": "large",
                            "web_search_mode": "sidecar",
                            "web_fetch_mode": "local",
                            "interactive_terminal_enabled": False,
                            "project_memory_enabled": False,
                        },
                    )
                    self.assertEqual(upd_settings.status, 200)
                    settings_data = await upd_settings.json()
                    self.assertEqual(settings_data["theme"], "graphite")
                    self.assertEqual(settings_data["language"], "zh-CN")
                    self.assertEqual(settings_data["sandbox_profile"], "workspace")
                    self.assertEqual(settings_data["font_scale"], "large")
                    self.assertEqual(settings_data["web_search_mode"], "sidecar")
                    self.assertEqual(settings_data["web_fetch_mode"], "local")
                    self.assertFalse(settings_data["interactive_terminal_enabled"])
                    self.assertFalse(settings_data["project_memory_enabled"])
                    self.assertTrue(settings_data["state_dir"])
                    self.assertTrue(settings_data["shell"])

                    # 7. Permission rules add & delete persist atomically.
                    add_rule = await client.post(
                        "/api/v1/settings/permission-rules",
                        headers=headers,
                        json={"effect": "deny", "pattern": "bash:rm -rf *"},
                    )
                    self.assertEqual(add_rule.status, 201)
                    rules = (await add_rule.json())["permission_rules"]
                    self.assertEqual(len(rules), 1)
                    self.assertEqual(rules[0]["effect"], "deny")
                    self.assertEqual(rules[0]["pattern"], "bash:rm -rf *")
                    self.assertTrue(rules[0]["editable"])

                    del_rule = await client.delete(
                        "/api/v1/settings/permission-rules/0",
                        headers=headers,
                    )
                    self.assertEqual(del_rule.status, 200)
                    self.assertEqual((await del_rule.json())["permission_rules"], [])

                    bad_rule_idx = await client.delete(
                        "/api/v1/settings/permission-rules/99",
                        headers=headers,
                    )
                    self.assertEqual(bad_rule_idx.status, 400)

    async def test_desktop_server_boots_cleanly_with_zero_configured_providers(self) -> None:
        token = "fresh-install-token"

        def _prepare_empty(directory: str) -> tuple[Path, dict[str, str]]:
            root = Path(directory).resolve()
            workspace = root / "workspace"
            state_dir = root / "empty-state"
            workspace.mkdir(parents=True, exist_ok=True)
            state_dir.mkdir(parents=True, exist_ok=True)
            return workspace, {
                "HOME": str(root),
                "USERPROFILE": str(root),
                "NEURO_CODE_HOME": str(state_dir),
            }

        with tempfile.TemporaryDirectory() as directory:
            workspace, env = _prepare_empty(directory)
            with patch.dict("os.environ", env, clear=True):
                composition = await ApplicationComposition.open(
                    ApplicationSettings(cwd=workspace, sandbox="off"),
                    require_provider=False,
                )
                runtime = DesktopServerRuntime(BootstrapServerBackend(composition))
                app = create_server_app(runtime, token=token)
                headers = {"Authorization": f"Bearer {token}"}

                async with TestClient(TestServer(app)) as client:
                    prov_resp = await client.get("/api/v1/providers", headers=headers)
                    self.assertEqual(prov_resp.status, 200)
                    prov_data = await prov_resp.json()
                    self.assertEqual(prov_data["profiles"], [])
                    self.assertIsNone(prov_data["selected_profile"])

                    # User can configure their very first provider directly from Settings!
                    create_resp = await client.post(
                        "/api/v1/providers",
                        headers=headers,
                        json={
                            "name": "first-openai",
                            "service_id": "openai",
                            "protocol": "openai-responses",
                            "base_url": "https://api.openai.com/v1",
                            "model": "gpt-5",
                            "api_key": "sk-first-provider-test-key",
                            "make_default": True,
                        },
                    )
                    self.assertEqual(create_resp.status, 201)
                    created = await create_resp.json()
                    self.assertEqual(created["name"], "first-openai")
                    self.assertTrue(created["selected"])


if __name__ == "__main__":
    unittest.main()
