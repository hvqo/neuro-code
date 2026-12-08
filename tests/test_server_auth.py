"""Security, loopback, token, Origin, and ready-handshake tests for desktop server."""

from __future__ import annotations

import asyncio
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from neuro_code.application.ports.model import ModelProvider
from neuro_code.application.settings import ApplicationSettings
from neuro_code.bootstrap.composition import ApplicationComposition
from neuro_code.bootstrap.server import BootstrapServerBackend
from neuro_code.interfaces.cli.parser import build_parser
from neuro_code.interfaces.server.app import create_server_app, serve_desktop_server
from neuro_code.interfaces.server.auth import (
    SERVER_TOKEN_ENV_VAR,
    is_allowed_origin,
    is_loopback_host,
    resolve_server_token,
    validate_loopback_host,
    verify_bearer_token,
)
from neuro_code.interfaces.server.runtime import DesktopServerRuntime
from neuro_code.shared.errors import ConfigurationError


def _prepare_fixture_workspace(
    directory: str, *, secret: str = "sk-fixture-topsecret-12345"
) -> tuple[Path, Path, dict[str, str]]:
    root = Path(directory).resolve()
    workspace = root / "workspace"
    state_dir = root / "state"
    workspace.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "config.toml").write_text(
        '[routing]\ndefault = "fixture"\n\n'
        "[providers.fixture]\n"
        'protocol = "openai-chat"\n'
        'model = "fixture-model"\n'
        'base_url = "https://fixture.invalid/v1"\n'
        'api_key_env = "FIXTURE_API_KEY"\n',
        encoding="utf-8",
    )
    env = {
        "HOME": str(root),
        "USERPROFILE": str(root),
        "NEURO_CODE_HOME": str(state_dir),
        "FIXTURE_API_KEY": secret,
    }
    return workspace, state_dir, env


class _StubProvider:
    provider_name = "fixture"
    model_name = "fixture-model"
    affinity_fingerprint = "fixture:fixture-model"
    context_window_tokens = 128_000

    async def stream(self, *args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        if False:
            yield None


class ServerAuthUnitTests(unittest.TestCase):
    def test_loopback_host_validation_is_fail_closed(self) -> None:
        for allowed in ("127.0.0.1", "127.0.0.2", "::1", "[::1]", "localhost", "LOCALHOST"):
            self.assertTrue(is_loopback_host(allowed), allowed)
        self.assertEqual(validate_loopback_host(" 127.0.0.1 "), "127.0.0.1")
        self.assertEqual(validate_loopback_host("[::1]"), "::1")

        for rejected in ("", "   ", "0.0.0.0", "::", "192.168.1.10", "10.0.0.1", "example.com"):
            self.assertFalse(is_loopback_host(rejected), rejected)
            with self.assertRaises(ConfigurationError):
                validate_loopback_host(rejected)

    def test_token_resolution_env_stdin_dev_and_fail_closed(self) -> None:
        from_env = resolve_server_token(environ={SERVER_TOKEN_ENV_VAR: "env-secret-token"})
        self.assertEqual(from_env.value, "env-secret-token")
        self.assertFalse(from_env.generated)

        from_stdin = resolve_server_token(
            environ={},
            token_stdin=True,
            stdin_stream=io.StringIO("stdin-secret-token\n"),
        )
        self.assertEqual(from_stdin.value, "stdin-secret-token")
        self.assertFalse(from_stdin.generated)

        generated = resolve_server_token(environ={}, dev_generate_token=True)
        self.assertGreaterEqual(len(generated.value), 32)
        self.assertTrue(generated.generated)

        with self.assertRaisesRegex(ConfigurationError, "authentication token is required"):
            resolve_server_token(environ={})

        with self.assertRaisesRegex(ConfigurationError, "must not be empty"):
            resolve_server_token(environ={}, token_stdin=True, stdin_stream=io.StringIO("   \n"))

        with self.assertRaisesRegex(ConfigurationError, "whitespace or control"):
            resolve_server_token(environ={SERVER_TOKEN_ENV_VAR: "bad token with space"})

    def test_bearer_token_and_origin_allowlist(self) -> None:
        self.assertTrue(verify_bearer_token("Bearer my-secret", "my-secret"))
        self.assertTrue(verify_bearer_token("bearer my-secret", "my-secret"))
        self.assertFalse(verify_bearer_token(None, "my-secret"))
        self.assertFalse(verify_bearer_token("Basic my-secret", "my-secret"))
        self.assertFalse(verify_bearer_token("Bearer wrong", "my-secret"))
        self.assertFalse(verify_bearer_token("Bearer ", "my-secret"))

        for allowed in (
            None,
            "",
            "app://neuro-code",
            "file:///index.html",
            "http://localhost",
            "http://localhost:5173",
            "http://127.0.0.1:3000",
            "http://[::1]:5173",
        ):
            self.assertTrue(is_allowed_origin(allowed), f"expected allowed: {allowed!r}")

        for rejected in (
            "null",
            "https://evil.example.com",
            "http://evil.example.com",
            "http://localhost.evil.com:5173",
            "http://192.168.1.5:5173",
            "http://user:pass@localhost:5173",
            "http://localhost:5173/extra",
            "javascript:alert(1)",
        ):
            self.assertFalse(is_allowed_origin(rejected), f"expected rejected: {rejected!r}")

    def test_cli_server_subcommand_forbids_token_argv_flag(self) -> None:
        parser = build_parser()
        parsed = parser.parse_args(
            [
                "server",
                "--host",
                "127.0.0.1",
                "--port",
                "8765",
                "--workspace",
                "/tmp/project",
                "--sandbox",
                "read-only",
                "--token-stdin",
                "--dev-generate-token",
            ]
        )
        self.assertEqual(parsed.command, "server")
        self.assertEqual(parsed.host, "127.0.0.1")
        self.assertEqual(parsed.port, 8765)
        self.assertEqual(parsed.cwd, Path("/tmp/project"))
        self.assertEqual(parsed.sandbox, "read-only")
        self.assertTrue(parsed.token_stdin)
        self.assertTrue(parsed.dev_generate_token)

        with self.assertRaises(SystemExit) as exit_ctx:
            parser.parse_args(["server", "--token", "leaked-on-argv"])
        self.assertEqual(exit_ctx.exception.code, 2)


class ServerAuthHttpAndHandshakeTests(unittest.IsolatedAsyncioTestCase):
    async def test_http_auth_origin_redaction_and_error_handling(self) -> None:
        token = "super-secret-desktop-token"
        secret_key = "sk-fixture-topsecret-12345"
        with tempfile.TemporaryDirectory() as directory:
            workspace, _, env = _prepare_fixture_workspace(directory, secret=secret_key)
            with patch.dict("os.environ", env, clear=False):
                composition = await ApplicationComposition.open(
                    ApplicationSettings(cwd=workspace, sandbox="off"),
                    provider_factory=lambda cfg, fo: cast(ModelProvider, _StubProvider()),
                )
                runtime = DesktopServerRuntime(BootstrapServerBackend(composition))
                app = create_server_app(runtime, token=token)

                async def _boom_handler(request: web.Request) -> web.Response:
                    del request
                    raise RuntimeError(f"leaked secret {secret_key} and token {token}")

                app.router.add_get("/api/v1/test-boom", _boom_handler)

                async with TestClient(TestServer(app)) as client:
                    # 1. Health endpoint is unauthenticated and minimal.
                    health = await client.get("/api/v1/health")
                    self.assertEqual(health.status, 200)
                    health_body = await health.json()
                    self.assertEqual(set(health_body), {"status", "version", "api_version"})
                    self.assertEqual(health_body["status"], "ok")
                    self.assertEqual(health_body["api_version"], "v1")
                    self.assertEqual(health.headers.get("Cache-Control"), "no-store")
                    self.assertEqual(health.headers.get("X-Content-Type-Options"), "nosniff")

                    # 2. Protected REST endpoints require valid Bearer token.
                    no_auth = await client.get("/api/v1/workspace")
                    self.assertEqual(no_auth.status, 401)
                    self.assertEqual((await no_auth.json())["code"], "unauthorized")

                    bad_auth = await client.get(
                        "/api/v1/workspace",
                        headers={"Authorization": "Bearer wrong-token"},
                    )
                    self.assertEqual(bad_auth.status, 401)

                    ok = await client.get(
                        "/api/v1/workspace",
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    self.assertEqual(ok.status, 200)

                    # 3. Unhandled exceptions are sanitized and never leak credentials or tracebacks.
                    boom = await client.get(
                        "/api/v1/test-boom",
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    self.assertEqual(boom.status, 500)
                    boom_text = await boom.text()
                    self.assertNotIn(secret_key, boom_text)
                    self.assertNotIn(token, boom_text)
                    self.assertNotIn("Traceback", boom_text)
                    self.assertEqual((await boom.json())["code"], "internal_error")

                    # 4. WebSocket handshake enforces Origin allowlist and token.
                    bad_origin = await client.get(
                        "/api/v1/ws/sessions/nonexistent",
                        headers={
                            "Origin": "https://evil.example.com",
                            "Authorization": f"Bearer {token}",
                        },
                    )
                    self.assertEqual(bad_origin.status, 403)
                    self.assertEqual((await bad_origin.json())["code"], "forbidden_origin")

                    no_ws_token = await client.get(
                        "/api/v1/ws/sessions/nonexistent",
                        headers={"Origin": "http://localhost:5173"},
                    )
                    self.assertEqual(no_ws_token.status, 401)

                    bad_ws_token = await client.get(
                        "/api/v1/ws/sessions/nonexistent?token=wrong",
                        headers={"Origin": "app://neuro-code"},
                    )
                    self.assertEqual(bad_ws_token.status, 401)

                    # Valid Origin + token passes auth middleware and hits route 404.
                    valid_ws_missing_session = await client.get(
                        f"/api/v1/ws/sessions/nonexistent?token={token}",
                        headers={"Origin": "app://neuro-code"},
                    )
                    self.assertEqual(valid_ws_missing_session.status, 404)

                    # Subprotocol neuro-auth.<token> also authenticates cleanly.
                    proto_ws = await client.get(
                        "/api/v1/ws/sessions/nonexistent",
                        headers={
                            "Origin": "http://localhost:5173",
                            "Sec-WebSocket-Protocol": f"neuro-auth.{token}",
                        },
                    )
                    self.assertEqual(proto_ws.status, 404)

                    # CORS preflight succeeds for allowlisted loopback/app origins and fails closed otherwise.
                    cors_ok = await client.options(
                        "/api/v1/sessions",
                        headers={"Origin": "http://127.0.0.1:5173"},
                    )
                    self.assertEqual(cors_ok.status, 204)
                    self.assertEqual(
                        cors_ok.headers.get("Access-Control-Allow-Origin"),
                        "http://127.0.0.1:5173",
                    )
                    self.assertIn(
                        "Authorization",
                        cors_ok.headers.get("Access-Control-Allow-Headers", ""),
                    )

                    cors_bad = await client.options(
                        "/api/v1/sessions",
                        headers={"Origin": "https://evil.example.com"},
                    )
                    self.assertEqual(cors_bad.status, 403)
                    self.assertIsNone(cors_bad.headers.get("Access-Control-Allow-Origin"))

                    cors_health = await client.get(
                        "/api/v1/health",
                        headers={"Origin": "http://127.0.0.1:5173"},
                    )
                    self.assertEqual(cors_health.status, 200)
                    self.assertEqual(
                        cors_health.headers.get("Access-Control-Allow-Origin"),
                        "http://127.0.0.1:5173",
                    )

                    # Non-git workspace returns available=False on /workspace/git.
                    non_git = await client.get(
                        "/api/v1/workspace/git",
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    self.assertEqual(non_git.status, 200)
                    self.assertFalse((await non_git.json())["available"])

    async def test_serve_desktop_server_emits_ready_handshake_and_shuts_down_cleanly(self) -> None:
        token = "dev-generated-token-value"
        with tempfile.TemporaryDirectory() as directory:
            workspace, _, env = _prepare_fixture_workspace(directory)
            with patch.dict("os.environ", env, clear=False):
                composition = await ApplicationComposition.open(
                    ApplicationSettings(cwd=workspace, sandbox="off"),
                    provider_factory=lambda cfg, fo: cast(ModelProvider, _StubProvider()),
                )
                runtime = DesktopServerRuntime(BootstrapServerBackend(composition))
                handshake_buf = io.StringIO()
                stop_event = asyncio.Event()

                server_task = asyncio.create_task(
                    serve_desktop_server(
                        runtime,
                        host="127.0.0.1",
                        port=0,
                        token=token,
                        dev_include_token_in_handshake=True,
                        handshake_stream=handshake_buf,
                        stop_event=stop_event,
                        install_signal_handlers=False,
                    )
                )
                for _ in range(100):
                    if handshake_buf.getvalue().strip():
                        break
                    await asyncio.sleep(0.02)

                line = handshake_buf.getvalue().strip()
                self.assertTrue(line)
                handshake = json.loads(line)
                self.assertEqual(handshake["event"], "ready")
                self.assertEqual(handshake["host"], "127.0.0.1")
                self.assertGreater(handshake["port"], 0)
                self.assertEqual(handshake["api_version"], "v1")
                self.assertEqual(handshake["token"], token)

                stop_event.set()
                exit_code = await asyncio.wait_for(server_task, timeout=10.0)
                self.assertEqual(exit_code, 0)
                # Idempotent second shutdown succeeds cleanly.
                await runtime.shutdown()


if __name__ == "__main__":
    unittest.main()
