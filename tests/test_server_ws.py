"""Bidirectional WebSocket tests: streaming turns, approvals, cancel, ask_user, and terminals."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from neuro_code.application.ports.model import (
    ModelCapability,
    ModelCapabilitySet,
    ModelProvider,
    ModelToolPolicy,
)
from neuro_code.application.ports.terminal import InteractiveTerminalSession
from neuro_code.application.settings import ApplicationSettings
from neuro_code.bootstrap.composition import ApplicationComposition
from neuro_code.bootstrap.server import BootstrapServerBackend
from neuro_code.domain.conversation.context import ModelContext
from neuro_code.domain.conversation.events import (
    AgentEvent,
    AgentEventKind,
    ModelCompleted,
    ModelReasoningDelta,
    ModelTextDelta,
    ModelToolCall,
)
from neuro_code.domain.conversation.messages import Message, Role, ToolCall
from neuro_code.domain.terminal.models import TerminalOutputChunk, TerminalSignal, TerminalSize
from neuro_code.domain.tools import ToolDefinition
from neuro_code.interfaces.server.app import create_server_app
from neuro_code.interfaces.server.runtime import (
    DesktopServerRuntime,
    map_agent_event,
    project_visible_messages,
)
from neuro_code.interfaces.server.schemas import ServerEventType


def _prepare_workspace(directory: str) -> tuple[Path, dict[str, str]]:
    root = Path(directory).resolve()
    workspace = root / "workspace"
    state_dir = root / "state"
    workspace.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    (workspace / "hello.txt").write_text("hello world\n", encoding="utf-8")
    (state_dir / "config.toml").write_text(
        '[routing]\ndefault = "fixture"\n\n'
        "[providers.fixture]\n"
        'protocol = "openai-chat"\n'
        'model = "fixture-model"\n'
        'base_url = "https://fixture.invalid/v1"\n'
        'api_key_env = "FIXTURE_KEY"\n',
        encoding="utf-8",
    )
    env = {
        "HOME": str(root),
        "USERPROFILE": str(root),
        "NEURO_CODE_HOME": str(state_dir),
        "FIXTURE_KEY": "sk-ws-secret-12345",
    }
    return workspace, env


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _exists(path: Path) -> bool:
    return path.exists()


async def _recv_json(ws: Any, *, max_wait_seconds: float = 10.0) -> dict[str, Any]:
    msg = await ws.receive(timeout=max_wait_seconds)
    if msg.type != WSMsgType.TEXT:
        raise AssertionError(f"expected TEXT WebSocket frame, got {msg.type!r}: {msg.data!r}")
    return cast(dict[str, Any], json.loads(msg.data))


class _ScriptedWsProvider:
    provider_name = "fixture"
    model_name = "fixture-model"
    affinity_fingerprint = "fixture:fixture-model"
    context_window_tokens = 128_000
    capabilities = ModelCapabilitySet(frozenset({ModelCapability.FUNCTION_TOOLS}))

    def __init__(self, turns: Sequence[Sequence[Any]], *, delay_seconds: float = 0.0) -> None:
        self._turns = list(turns)
        self._delay_seconds = delay_seconds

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
            else (ModelCompleted(stop_reason="stop", response_text="done"),)
        )
        for event in events:
            if self._delay_seconds > 0:
                await asyncio.sleep(self._delay_seconds)
            yield event


class _PromptKeyedApprovalProvider:
    """Deterministic provider that requests one write_file per user prompt."""

    provider_name = "fixture"
    model_name = "fixture-model"
    affinity_fingerprint = "fixture:fixture-model"
    context_window_tokens = 128_000
    capabilities = ModelCapabilitySet(frozenset({ModelCapability.FUNCTION_TOOLS}))

    def __init__(self, target_by_prompt: dict[str, tuple[str, str, str]]) -> None:
        self._targets = target_by_prompt
        self._emitted_calls: set[str] = set()

    async def stream(
        self,
        context: ModelContext,
        tools: Sequence[ToolDefinition],
        *,
        tool_policy: ModelToolPolicy | None = None,
    ) -> AsyncIterator[Any]:
        del tools
        last_user = next(
            (
                item.content
                for item in reversed(context.items)
                if isinstance(item, Message)
                and item.role is Role.USER
                and item.synthetic_reason is None
            ),
            "",
        )
        if tool_policy is not ModelToolPolicy.DISABLED and last_user in self._targets:
            call_id, path, content = self._targets[last_user]
            if call_id not in self._emitted_calls:
                self._emitted_calls.add(call_id)
                yield ModelToolCall(
                    ToolCall(
                        call_id,
                        "write_file",
                        {"path": path, "content": content, "intent": f"Create {path}"},
                    )
                )
                yield ModelCompleted(stop_reason="tool_calls")
                return
        yield ModelTextDelta(f"Handled: {last_user}")
        yield ModelCompleted(stop_reason="stop", response_text=f"Handled: {last_user}")


class _FakeTerminalSession:
    def __init__(self, session_id: str = "term-fake-1") -> None:
        self.session_id = session_id
        self.process_id = 42424
        self._size = TerminalSize(80, 24)
        self._buffer = bytearray(b"welcome\n")
        self._eof = False
        self._exit_code: int | None = None
        self.written: list[bytes] = []
        self.resizes: list[TerminalSize] = []
        self.signals: list[TerminalSignal] = []
        self.closed = False

    @property
    def size(self) -> TerminalSize:
        return self._size

    async def read(
        self,
        *,
        after_offset: int = 0,
        max_bytes: int = 65_536,
        wait_seconds: float = 0.0,
    ) -> TerminalOutputChunk:
        if after_offset < len(self._buffer):
            data = bytes(self._buffer[after_offset : after_offset + max_bytes])
            next_offset = after_offset + len(data)
            return TerminalOutputChunk(
                data=data,
                next_offset=next_offset,
                dropped_bytes=0,
                eof=self._eof and next_offset >= len(self._buffer),
            )
        if self._eof:
            return TerminalOutputChunk(b"", len(self._buffer), 0, True)
        await asyncio.sleep(min(wait_seconds, 0.02))
        if after_offset < len(self._buffer):
            data = bytes(self._buffer[after_offset : after_offset + max_bytes])
            next_offset = after_offset + len(data)
            return TerminalOutputChunk(
                data=data,
                next_offset=next_offset,
                dropped_bytes=0,
                eof=self._eof and next_offset >= len(self._buffer),
            )
        return TerminalOutputChunk(b"", after_offset, 0, self._eof)

    async def write(self, data: bytes) -> None:
        self.written.append(data)
        self._buffer.extend(b"echo:" + data)
        if b"exit" in data:
            self._exit_code = 0
            self._eof = True

    async def resize(self, size: TerminalSize) -> None:
        self._size = size
        self.resizes.append(size)

    async def send_signal(self, signal: TerminalSignal) -> None:
        self.signals.append(signal)

    async def wait(self, *, timeout_seconds: float | None = None) -> int | None:
        del timeout_seconds
        return self._exit_code

    async def close(self) -> None:
        self.closed = True
        self._eof = True


class ServerWebSocketTests(unittest.IsolatedAsyncioTestCase):
    async def test_session_ws_streams_turn_events_ping_and_concurrent_guard(self) -> None:
        token = "ws-test-token"
        headers = {"Authorization": f"Bearer {token}", "Origin": "http://localhost:5173"}

        with tempfile.TemporaryDirectory() as directory:
            workspace, env = _prepare_workspace(directory)
            provider = _ScriptedWsProvider(
                (
                    (
                        ModelReasoningDelta("Inspecting hello.txt"),
                        ModelToolCall(ToolCall("read-1", "read_file", {"path": "hello.txt"})),
                        ModelCompleted(stop_reason="tool_calls"),
                    ),
                    (
                        ModelTextDelta("File says hello world."),
                        ModelCompleted(stop_reason="stop", response_text="File says hello world."),
                    ),
                )
            )
            with patch.dict("os.environ", env, clear=False):
                composition = await ApplicationComposition.open(
                    ApplicationSettings(cwd=workspace, sandbox="off"),
                    provider_factory=lambda cfg, fo: cast(ModelProvider, provider),
                )
                runtime = DesktopServerRuntime(BootstrapServerBackend(composition))
                app = create_server_app(runtime, token=token)

                async with TestClient(TestServer(app)) as client:
                    created = await client.post("/api/v1/sessions", headers=headers, json={})
                    session_id = (await created.json())["session"]["id"]

                    async with client.ws_connect(
                        f"/api/v1/ws/sessions/{session_id}",
                        headers=headers,
                    ) as ws:
                        await ws.send_json({"type": "ping"})
                        pong = await _recv_json(ws, max_wait_seconds=5)
                        self.assertEqual(pong["type"], "pong")

                        await ws.send_json({"type": "unknown_cmd"})
                        invalid = await _recv_json(ws, max_wait_seconds=5)
                        self.assertEqual(invalid["type"], "error")
                        self.assertEqual(invalid["payload"]["code"], "invalid_command")

                        await ws.send_json({"type": "prompt", "text": "Read hello.txt"})
                        events: list[dict[str, Any]] = []
                        while True:
                            event = await _recv_json(ws, max_wait_seconds=10)
                            events.append(event)
                            if event["type"] == "turn_completed":
                                break

                        seqs = [e["seq"] for e in events]
                        self.assertEqual(seqs, sorted(seqs))
                        self.assertEqual(len(set(seqs)), len(seqs))
                        types = [e["type"] for e in events]
                        self.assertIn("reasoning_delta", types)
                        self.assertIn("tool_requested", types)
                        self.assertIn("tool_started", types)
                        self.assertIn("tool_completed", types)
                        self.assertIn("text_delta", types)
                        self.assertEqual(types[-1], "turn_completed")
                        self.assertIn("hello world", events[-1]["payload"]["response"])

    async def test_session_ws_approval_allow_deny_and_disconnect_fail_closed(self) -> None:
        token = "ws-approval-token"
        headers = {"Authorization": f"Bearer {token}", "Origin": "app://neuro-code"}

        with tempfile.TemporaryDirectory() as directory:
            workspace, env = _prepare_workspace(directory)
            provider = _PromptKeyedApprovalProvider(
                {
                    "Write allowed.txt": ("write-allow", "allowed.txt", "approved\n"),
                    "Write denied.txt": ("write-deny", "denied.txt", "blocked\n"),
                    "Write dropped.txt": ("write-drop", "dropped.txt", "must-not-write\n"),
                }
            )
            with patch.dict("os.environ", env, clear=False):
                composition = await ApplicationComposition.open(
                    ApplicationSettings(cwd=workspace, sandbox="off"),
                    provider_factory=lambda cfg, fo: cast(ModelProvider, provider),
                )
                runtime = DesktopServerRuntime(BootstrapServerBackend(composition))
                app = create_server_app(runtime, token=token)

                async with TestClient(TestServer(app)) as client:
                    created = await client.post("/api/v1/sessions", headers=headers, json={})
                    session_id = (await created.json())["session"]["id"]

                    async with client.ws_connect(
                        f"/api/v1/ws/sessions/{session_id}",
                        headers=headers,
                    ) as ws:
                        # Unknown approval / user_input IDs return structured errors.
                        await ws.send_json(
                            {
                                "type": "approval_response",
                                "approval_id": "apr-nonexistent",
                                "decision": "deny",
                            }
                        )
                        unknown_apr = await _recv_json(ws, max_wait_seconds=5)
                        self.assertEqual(unknown_apr["type"], "error")
                        self.assertEqual(unknown_apr["payload"]["code"], "unknown_approval")

                        await ws.send_json(
                            {
                                "type": "user_input_response",
                                "request_id": "req-nonexistent",
                                "answer": "hi",
                            }
                        )
                        unknown_ui = await _recv_json(ws, max_wait_seconds=5)
                        self.assertEqual(unknown_ui["type"], "error")
                        self.assertEqual(unknown_ui["payload"]["code"], "unknown_user_input")

                        # Turn 1: Approve once.
                        await ws.send_json({"type": "prompt", "text": "Write allowed.txt"})
                        while True:
                            event = await _recv_json(ws, max_wait_seconds=10)
                            if event["type"] == "approval_requested":
                                self.assertEqual(event["payload"]["tool_name"], "write_file")
                                self.assertEqual(
                                    event["payload"]["intent"],
                                    "Create allowed.txt",
                                )
                                await ws.send_json(
                                    {
                                        "type": "approval_response",
                                        "approval_id": event["payload"]["approval_id"],
                                        "decision": "allow_once",
                                    }
                                )
                            elif event["type"] == "turn_completed":
                                break
                        self.assertEqual(_read_text(workspace / "allowed.txt"), "approved\n")

                        # Turn 2: Deny.
                        await ws.send_json({"type": "prompt", "text": "Write denied.txt"})
                        saw_denied = False
                        while True:
                            event = await _recv_json(ws, max_wait_seconds=10)
                            if event["type"] == "approval_requested":
                                await ws.send_json(
                                    {
                                        "type": "approval_response",
                                        "approval_id": event["payload"]["approval_id"],
                                        "decision": "deny",
                                        "reason": "user rejected",
                                    }
                                )
                            elif event["type"] == "approval_resolved":
                                self.assertFalse(event["payload"]["allowed"])
                                saw_denied = True
                            elif event["type"] == "turn_completed":
                                break
                        self.assertTrue(saw_denied)
                        self.assertFalse(_exists(workspace / "denied.txt"))

                        # Turn 3: Disconnect while waiting for approval -> must fail closed!
                        await ws.send_json({"type": "prompt", "text": "Write dropped.txt"})
                        while True:
                            event = await _recv_json(ws, max_wait_seconds=10)
                            if event["type"] == "approval_requested":
                                break
                    # WS closed here without replying to approval.
                    controller = runtime.peek_session_controller(session_id)
                    assert controller is not None
                    if controller._active_turn is not None:
                        await asyncio.wait_for(controller._active_turn, timeout=10.0)
                    self.assertFalse(_exists(workspace / "dropped.txt"))

    async def test_session_ws_cancel_and_ask_user_interaction(self) -> None:
        token = "ws-cancel-ask-token"
        headers = {"Authorization": f"Bearer {token}", "Origin": "file:///app.html"}

        with tempfile.TemporaryDirectory() as directory:
            workspace, env = _prepare_workspace(directory)
            # 1. ask_user round-trip.
            ask_provider = _ScriptedWsProvider(
                (
                    (
                        ModelToolCall(
                            ToolCall(
                                "ask-1",
                                "ask_user",
                                {
                                    "question": "Pick a target format",
                                    "options": [
                                        {"label": "JSON"},
                                        {"label": "YAML"},
                                    ],
                                    "allow_free_text": False,
                                },
                            )
                        ),
                        ModelCompleted(stop_reason="tool_calls"),
                    ),
                    (
                        ModelTextDelta("Using JSON."),
                        ModelCompleted(stop_reason="stop", response_text="Using JSON."),
                    ),
                    # Slow turn for cancel test.
                    (
                        ModelTextDelta("part-1 "),
                        ModelTextDelta("part-2 "),
                        ModelCompleted(stop_reason="stop", response_text="done"),
                    ),
                ),
                delay_seconds=0.0,
            )
            with patch.dict("os.environ", env, clear=False):
                composition = await ApplicationComposition.open(
                    ApplicationSettings(cwd=workspace, sandbox="off"),
                    provider_factory=lambda cfg, fo: cast(ModelProvider, ask_provider),
                )
                runtime = DesktopServerRuntime(BootstrapServerBackend(composition))
                app = create_server_app(runtime, token=token)

                async with TestClient(TestServer(app)) as client:
                    created = await client.post("/api/v1/sessions", headers=headers, json={})
                    session_id = (await created.json())["session"]["id"]

                    async with client.ws_connect(
                        f"/api/v1/ws/sessions/{session_id}",
                        headers=headers,
                    ) as ws:
                        await ws.send_json({"type": "prompt", "text": "Choose format"})
                        saw_resolved = False
                        while True:
                            event = await _recv_json(ws, max_wait_seconds=10)
                            if event["type"] == "user_input_requested":
                                self.assertEqual(
                                    event["payload"]["question"],
                                    "Pick a target format",
                                )
                                first_option_id = event["payload"]["options"][0]["id"]
                                await ws.send_json(
                                    {
                                        "type": "user_input_response",
                                        "request_id": event["payload"]["request_id"],
                                        "answer": first_option_id,
                                    }
                                )
                            elif event["type"] == "user_input_resolved":
                                self.assertEqual(event["payload"]["selected_option"], "1")
                                saw_resolved = True
                            elif event["type"] == "turn_completed":
                                self.assertIn("JSON", event["payload"]["response"])
                                break
                        self.assertTrue(saw_resolved)

                        # Now slow down provider and cancel mid-turn.
                        ask_provider._delay_seconds = 1.0
                        await ws.send_json({"type": "prompt", "text": "Slow turn"})
                        await asyncio.sleep(0.05)
                        # Concurrent prompt while running returns structured turn_in_progress error.
                        await ws.send_json({"type": "prompt", "text": "Second overlapping turn"})
                        err_event = await _recv_json(ws, max_wait_seconds=5)
                        self.assertEqual(err_event["type"], "error")
                        self.assertEqual(err_event["payload"]["code"], "turn_in_progress")

                        await ws.send_json({"type": "cancel"})
                        cancelled = False
                        for _ in range(10):
                            event = await _recv_json(ws, max_wait_seconds=5)
                            if event["type"] == "turn_cancelled":
                                cancelled = True
                                break
                        self.assertTrue(cancelled)

    async def test_interactive_terminal_create_stream_resize_exit_and_cleanup(self) -> None:
        token = "ws-terminal-token"
        headers = {"Authorization": f"Bearer {token}", "Origin": "http://127.0.0.1:5173"}

        with tempfile.TemporaryDirectory() as directory:
            workspace, env = _prepare_workspace(directory)
            fake_terminal = _FakeTerminalSession("term-fake-1")

            with patch.dict("os.environ", env, clear=False):
                composition = await ApplicationComposition.open(
                    ApplicationSettings(cwd=workspace, sandbox="off"),
                    provider_factory=lambda cfg, fo: cast(ModelProvider, _ScriptedWsProvider(())),
                )
                backend = BootstrapServerBackend(composition)

                async def _create_fake_terminal(**kwargs: Any) -> InteractiveTerminalSession:
                    del kwargs
                    return cast(InteractiveTerminalSession, fake_terminal)

                async def _get_fake_terminal(
                    terminal_id: str,
                ) -> InteractiveTerminalSession | None:
                    if terminal_id == fake_terminal.session_id:
                        return cast(InteractiveTerminalSession, fake_terminal)
                    return None

                runtime = DesktopServerRuntime(backend)
                app = create_server_app(runtime, token=token)

                with (
                    patch.object(
                        backend, "create_terminal_session", side_effect=_create_fake_terminal
                    ),
                    patch.object(backend, "get_terminal_session", side_effect=_get_fake_terminal),
                ):
                    async with TestClient(TestServer(app)) as client:
                        missing = await client.get(
                            f"/api/v1/ws/terminals/missing?token={token}",
                            headers={"Origin": "http://127.0.0.1:5173"},
                        )
                        self.assertEqual(missing.status, 404)

                        created = await client.post(
                            "/api/v1/terminals",
                            headers=headers,
                            json={"columns": 100, "rows": 30},
                        )
                        self.assertEqual(created.status, 201)
                        term_info = await created.json()
                        self.assertEqual(term_info["terminal_id"], "term-fake-1")
                        self.assertEqual(term_info["process_id"], 42424)

                        async with client.ws_connect(
                            "/api/v1/ws/terminals/term-fake-1",
                            headers=headers,
                        ) as ws:
                            first_out = await _recv_json(ws, max_wait_seconds=5)
                            self.assertEqual(first_out["type"], "output")
                            self.assertEqual(first_out["data"], "welcome\n")

                            await ws.send_json({"type": "ping"})
                            pong = await _recv_json(ws, max_wait_seconds=5)
                            self.assertEqual(pong["type"], "pong")

                            await ws.send_json({"type": "bogus"})
                            err_msg = await _recv_json(ws, max_wait_seconds=5)
                            self.assertEqual(err_msg["type"], "error")
                            self.assertEqual(err_msg["code"], "invalid_command")

                            await ws.send_json({"type": "resize", "cols": 120, "rows": 40})
                            await ws.send_json({"type": "signal", "signal": "interrupt"})
                            await ws.send_json({"type": "input", "data": "exit\n"})

                            saw_echo = False
                            saw_exit = False
                            for _ in range(10):
                                msg = await _recv_json(ws, max_wait_seconds=5)
                                if msg["type"] == "output" and "echo:exit" in msg["data"]:
                                    saw_echo = True
                                elif msg["type"] == "exit":
                                    self.assertEqual(msg["exit_code"], 0)
                                    saw_exit = True
                                    break
                            self.assertTrue(saw_echo)
                            self.assertTrue(saw_exit)

                        # Closing WS guarantees session.close() was called.
                        self.assertTrue(fake_terminal.closed)
                        self.assertEqual(fake_terminal.resizes, [TerminalSize(120, 40)])
                        self.assertEqual(fake_terminal.signals, [TerminalSignal.INTERRUPT])

    def test_event_mapper_projects_all_lifecycle_events_with_redaction(self) -> None:
        secret = "sk-topsecret-mapper-value"
        cases = (
            (
                AgentEvent.create(
                    1,
                    AgentEventKind.TOOL_PROGRESS,
                    {
                        "call_id": "c1",
                        "tool": "subagent",
                        "message": f"running {secret}",
                        "nested": {"k": secret},
                        "items": [secret, 1],
                    },
                ),
                ServerEventType.TOOL_PROGRESS,
            ),
            (
                AgentEvent.create(
                    2,
                    AgentEventKind.TOOL_FAILED,
                    {"call_id": "c1", "tool": "bash", "error": f"boom {secret}"},
                ),
                ServerEventType.TOOL_FAILED,
            ),
            (
                AgentEvent.create(
                    3,
                    AgentEventKind.CONTEXT_USAGE_UPDATED,
                    {"input_tokens": 500, "output_tokens": 100, "context_window_tokens": 1000},
                ),
                ServerEventType.CONTEXT_USAGE_UPDATED,
            ),
            (
                AgentEvent.create(
                    4,
                    AgentEventKind.PLAN_UPDATED,
                    {
                        "plan": {
                            "explanation": "stepwise",
                            "plan": [{"step": "Do A", "status": "in_progress"}],
                        }
                    },
                ),
                ServerEventType.PLAN_UPDATED,
            ),
            (
                AgentEvent.create(
                    5,
                    AgentEventKind.WORKSPACE_UNDO_STATE,
                    {"state": "available", "turn_id": "t1", "checkpoint_id": "cp1"},
                ),
                ServerEventType.WORKSPACE_UNDO_STATE,
            ),
            (
                AgentEvent.create(
                    6, AgentEventKind.CONTEXT_COMPACTION_STARTED, {"reason": "soft_limit"}
                ),
                ServerEventType.COMPACTION_STARTED,
            ),
            (
                AgentEvent.create(
                    7, AgentEventKind.CONTEXT_COMPACTION_COMPLETED, {"summary": "compacted"}
                ),
                ServerEventType.COMPACTION_COMPLETED,
            ),
        )
        for event, expected_type in cases:
            mapped = map_agent_event(event, redaction_values=(secret,))
            self.assertIsNotNone(mapped)
            assert mapped is not None
            event_type, payload = mapped
            self.assertEqual(event_type, expected_type)
            self.assertNotIn(secret, str(payload))
        self.assertIsNone(map_agent_event(AgentEvent.create(8, AgentEventKind.SESSION_STARTED, {})))

    def test_event_mapper_handles_canonical_runtime_payload_keys(self) -> None:
        secret = "sk-canonical-secret"
        req = map_agent_event(
            AgentEvent.create(
                1,
                AgentEventKind.TOOL_REQUESTED,
                {"id": "call-1", "name": "list_dir", "arguments": {"path": ""}},
            ),
            redaction_values=(secret,),
        )
        assert req is not None
        self.assertEqual(req[0], ServerEventType.TOOL_REQUESTED)
        self.assertEqual(req[1]["call_id"], "call-1")
        self.assertEqual(req[1]["tool_name"], "list_dir")
        # Empty string arguments must stay empty (never coerced to "request failed").
        self.assertEqual(req[1]["arguments"], {"path": ""})

        started = map_agent_event(
            AgentEvent.create(2, AgentEventKind.TOOL_STARTED, {"id": "call-2", "name": "grep"}),
            redaction_values=(secret,),
        )
        assert started is not None
        self.assertEqual(started[1]["call_id"], "call-2")
        self.assertEqual(started[1]["tool_name"], "grep")

        completed = map_agent_event(
            AgentEvent.create(
                3,
                AgentEventKind.TOOL_COMPLETED,
                {"id": "call-2", "name": "grep", "content": "", "is_error": False},
            ),
            redaction_values=(secret,),
        )
        assert completed is not None
        self.assertEqual(completed[1]["call_id"], "call-2")
        self.assertEqual(completed[1]["tool_name"], "grep")
        self.assertEqual(completed[1]["output"], "")

        failed = map_agent_event(
            AgentEvent.create(
                4,
                AgentEventKind.TOOL_FAILED,
                {"id": "call-3", "name": "bash", "content": f"denied {secret}"},
            ),
            redaction_values=(secret,),
        )
        assert failed is not None
        self.assertEqual(failed[1]["call_id"], "call-3")
        self.assertEqual(failed[1]["tool_name"], "bash")
        self.assertIn("denied", failed[1]["error"])
        self.assertNotIn(secret, failed[1]["error"])

        delta = map_agent_event(
            AgentEvent.create(5, AgentEventKind.TEXT_DELTA, {"text": "   "}),
            redaction_values=(secret,),
        )
        assert delta is not None
        self.assertEqual(delta[1]["text"], "   ")

        thinking = map_agent_event(
            AgentEvent.create(6, AgentEventKind.MODEL_THINKING_COMPLETED, {"duration_seconds": 2.5})
        )
        assert thinking is not None
        self.assertEqual(thinking[1]["elapsed_ms"], 2500.0)

        usage = map_agent_event(
            AgentEvent.create(
                7,
                AgentEventKind.CONTEXT_USAGE_UPDATED,
                {"used_tokens": 56_873, "input_tokens": 50_000, "output_tokens": 1_200},
            ),
            context_window_tokens=1_000_000,
        )
        assert usage is not None
        self.assertEqual(usage[1]["estimated_tokens"], 56_873)
        self.assertEqual(usage[1]["context_window_tokens"], 1_000_000)
        self.assertAlmostEqual(usage[1]["utilization_ratio"], 0.0569)

        plan = map_agent_event(
            AgentEvent.create(
                8,
                AgentEventKind.PLAN_UPDATED,
                {
                    "explanation": "direct shape",
                    "plan": [{"step": "Inspect files", "status": "completed"}],
                },
            )
        )
        assert plan is not None
        self.assertEqual(plan[1]["explanation"], "direct shape")
        self.assertEqual(plan[1]["steps"], [{"step": "Inspect files", "status": "completed"}])

    def test_project_visible_messages_preserves_empty_tool_step_and_pairs_tool_calls(self) -> None:
        items = [
            Message(Role.USER, "Check the workspace"),
            Message(
                Role.ASSISTANT,
                "",
                reasoning_content="Let me inspect files first.",
                tool_calls=(
                    ToolCall(id="call-a", name="list_dir", arguments={"path": "."}),
                    ToolCall(id="call-b", name="grep", arguments={"query": "Theme"}),
                ),
            ),
            Message(Role.TOOL, "src/\ndesktop/", name="list_dir", tool_call_id="call-a"),
            Message(Role.TOOL, "layoutStore.ts:10", name="grep", tool_call_id="call-b"),
            Message(Role.ASSISTANT, "All good!"),
        ]
        projected = project_visible_messages(items, redaction_values=("sk-secret",))
        assistant_step = projected[1]
        self.assertEqual(assistant_step["role"], "assistant")
        self.assertEqual(assistant_step["content"], "")
        self.assertEqual(assistant_step["reasoning"], "Let me inspect files first.")
        self.assertEqual(len(assistant_step["tool_calls"]), 2)
        self.assertEqual(assistant_step["tool_calls"][0]["call_id"], "call-a")
        self.assertEqual(assistant_step["tool_calls"][0]["output"], "src/\ndesktop/")
        self.assertEqual(assistant_step["tool_calls"][1]["tool_name"], "grep")
        self.assertEqual(assistant_step["tool_calls"][1]["output"], "layoutStore.ts:10")


if __name__ == "__main__":
    unittest.main()
