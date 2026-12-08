from __future__ import annotations

import asyncio
import builtins
import sys
import unittest
from types import ModuleType
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import neuro_code.interfaces.acp.transport as transport
from neuro_code.shared.errors import ConfigurationError


class _FakeAgent:
    def __init__(self) -> None:
        self.connections: list[Any] = []
        self.shutdown_calls = 0

    def on_connect(self, connection: Any) -> None:
        self.connections.append(connection)

    async def shutdown(self) -> None:
        self.shutdown_calls += 1


class _FakeReader:
    def __init__(self, *, limit: int) -> None:
        self.limit = limit
        self.data: list[bytes] = []
        self.eof = False
        self.eof_event = asyncio.Event()

    def feed_data(self, data: bytes) -> None:
        self.data.append(data)

    def feed_eof(self) -> None:
        self.eof = True
        self.eof_event.set()


class _FakeConnection:
    def __init__(
        self,
        reader: _FakeReader,
        *,
        wait_for_eof: bool = True,
        listen_ready: asyncio.Event | None = None,
    ) -> None:
        self.reader = reader
        self.wait_for_eof = wait_for_eof
        self.listen_ready = listen_ready
        self.listen_calls = 0
        self.close_calls = 0

    async def listen(self) -> None:
        self.listen_calls += 1
        if self.listen_ready is not None:
            await self.listen_ready.wait()
        elif self.wait_for_eof:
            await self.reader.eof_event.wait()

    async def close(self) -> None:
        self.close_calls += 1


class _FakeWebSocket:
    def __init__(self, messages: list[object] | None = None, *, block: bool = False) -> None:
        self.messages = messages or []
        self.index = 0
        self.block = block
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.cancelled = False
        self.sent: list[Any] = []

    def __aiter__(self) -> _FakeWebSocket:
        return self

    async def __anext__(self) -> object:
        if self.index < len(self.messages):
            message = self.messages[self.index]
            self.index += 1
            return message
        if not self.block:
            raise StopAsyncIteration
        self.started.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        raise StopAsyncIteration

    async def send(self, value: Any) -> None:
        self.sent.append(value)


class _StopServer(Exception):
    pass


class _ServerContext:
    def __init__(self, handler: Any, websockets: list[_FakeWebSocket]) -> None:
        self.handler = handler
        self.websockets = websockets

    async def __aenter__(self) -> _ServerContext:
        for websocket in self.websockets:
            await self.handler(websocket)
        raise _StopServer

    async def __aexit__(self, *_args: Any) -> bool:
        return False


def _fake_websockets_module(
    websockets: list[_FakeWebSocket], calls: list[tuple[Any, str, int, dict[str, Any]]]
) -> ModuleType:
    fake_server = ModuleType("websockets.asyncio.server")

    def serve(handler: Any, host: str, port: int, **kwargs: Any) -> _ServerContext:
        calls.append((handler, host, port, kwargs))
        return _ServerContext(handler, websockets)

    fake_server.__dict__["serve"] = serve
    return fake_server


class AcpTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_uses_canonical_bound_and_closes_connection_and_agent_once(self) -> None:
        agent = _FakeAgent()
        reader = object()
        writer = object()
        streams = AsyncMock(return_value=(reader, writer))
        connection = _FakeConnection(
            _FakeReader(limit=transport.ACP_STDIO_BUFFER_LIMIT_BYTES),
            wait_for_eof=False,
        )
        created: list[tuple[Any, Any, Any]] = []

        def create_connection(candidate: Any, candidate_writer: Any, candidate_reader: Any) -> Any:
            created.append((candidate, candidate_writer, candidate_reader))
            return connection

        await transport.serve_stdio(
            agent,
            streams_factory=streams,
            connection_factory=create_connection,
        )

        streams.assert_awaited_once_with(limit=transport.ACP_STDIO_BUFFER_LIMIT_BYTES)
        self.assertEqual(created, [(agent, writer, reader)])
        self.assertEqual(connection.listen_calls, 1)
        self.assertEqual(connection.close_calls, 1)
        self.assertEqual(agent.shutdown_calls, 1)

    async def test_stdio_stream_setup_failure_still_shuts_down_injected_agent(self) -> None:
        agent = _FakeAgent()

        async def fail_streams(**_kwargs: Any) -> tuple[Any, Any]:
            raise RuntimeError("stream setup failed")

        with self.assertRaisesRegex(RuntimeError, "stream setup failed"):
            await transport.serve_stdio(agent, streams_factory=fail_streams)

        self.assertEqual(agent.shutdown_calls, 1)

    async def test_websocket_text_binary_utf8_newline_bound_and_per_connection_agents(self) -> None:
        agents: list[_FakeAgent] = []
        connections: list[_FakeConnection] = []
        readers: list[_FakeReader] = []
        calls: list[tuple[Any, str, int, dict[str, Any]]] = []
        websockets = [
            _FakeWebSocket(["你好", b'{"jsonrpc":"2.0"}\n']),
            _FakeWebSocket([b"second"]),
        ]

        def create_agent() -> _FakeAgent:
            agent = _FakeAgent()
            agents.append(agent)
            return agent

        def create_reader(*, limit: int) -> _FakeReader:
            reader = _FakeReader(limit=limit)
            readers.append(reader)
            return reader

        def create_connection(agent: Any, _writer: Any, reader: _FakeReader) -> _FakeConnection:
            self.assertIs(agent, agents[len(connections)])
            connection = _FakeConnection(reader)
            connections.append(connection)
            return connection

        fake_server = _fake_websockets_module(websockets, calls)
        with (
            patch.dict(sys.modules, {"websockets.asyncio.server": fake_server}),
            patch.object(transport.asyncio, "StreamReader", create_reader),
            self.assertRaises(_StopServer),
        ):
            await transport.serve_websocket(
                create_agent,
                host="127.0.0.1",
                port=8765,
                connection_factory=create_connection,
                writer_factory=lambda websocket: ("writer", websocket),
            )

        self.assertEqual(len(calls), 1)
        self.assertEqual(
            calls[0][1:],
            (
                "127.0.0.1",
                8765,
                {
                    "origins": transport.ALLOWED_WEBSOCKET_ORIGINS,
                    "max_size": transport.ACP_STDIO_BUFFER_LIMIT_BYTES,
                    "max_queue": 16,
                },
            ),
        )
        self.assertEqual(
            readers[0].data,
            ["你好".encode() + b"\n", b'{"jsonrpc":"2.0"}\n'],
        )
        self.assertEqual(readers[1].data, [b"second\n"])
        self.assertTrue(
            all(reader.limit == transport.ACP_STDIO_BUFFER_LIMIT_BYTES for reader in readers)
        )
        self.assertTrue(all(reader.eof for reader in readers))
        self.assertEqual([connection.close_calls for connection in connections], [1, 1])
        self.assertEqual([agent.shutdown_calls for agent in agents], [1, 1])
        self.assertIsNot(agents[0], agents[1])
        self.assertFalse(
            any(
                task.get_name() == "neuro-code-acp-websocket-reader" for task in asyncio.all_tasks()
            )
        )

    async def test_websocket_unsupported_and_oversized_messages_close_without_leaking_feeder(
        self,
    ) -> None:
        for message in (object(), b"x" * (transport.ACP_STDIO_BUFFER_LIMIT_BYTES + 1)):
            with self.subTest(message_type=type(message).__name__):
                agent = _FakeAgent()
                websocket = _FakeWebSocket([message])
                reader: _FakeReader | None = None
                connection: _FakeConnection | None = None

                def create_reader(*, limit: int) -> _FakeReader:
                    nonlocal reader
                    reader = _FakeReader(limit=limit)
                    return reader

                def create_connection(
                    _agent: Any, _writer: Any, candidate: _FakeReader
                ) -> _FakeConnection:
                    nonlocal connection
                    connection = _FakeConnection(candidate)
                    return connection

                calls: list[tuple[Any, str, int, dict[str, Any]]] = []
                fake_server = _fake_websockets_module([websocket], calls)
                with (
                    patch.dict(sys.modules, {"websockets.asyncio.server": fake_server}),
                    patch.object(transport.asyncio, "StreamReader", create_reader),
                    self.assertRaises(_StopServer),
                ):
                    await transport.serve_websocket(
                        lambda candidate=agent: candidate,
                        connection_factory=create_connection,
                        writer_factory=lambda _websocket: object(),
                    )

                assert reader is not None
                assert connection is not None
                self.assertEqual(reader.data, [])
                self.assertTrue(reader.eof)
                self.assertEqual(connection.close_calls, 1)
                self.assertEqual(agent.shutdown_calls, 1)
                self.assertFalse(
                    any(
                        task.get_name() == "neuro-code-acp-websocket-reader"
                        for task in asyncio.all_tasks()
                    )
                )

    async def test_websocket_feeder_cancellation_is_joined(self) -> None:
        agent = _FakeAgent()
        websocket = _FakeWebSocket(block=True)
        reader: _FakeReader | None = None
        connection: _FakeConnection | None = None

        def create_reader(*, limit: int) -> _FakeReader:
            nonlocal reader
            reader = _FakeReader(limit=limit)
            return reader

        def create_connection(_agent: Any, _writer: Any, candidate: _FakeReader) -> _FakeConnection:
            nonlocal connection
            connection = _FakeConnection(
                candidate,
                wait_for_eof=False,
                listen_ready=websocket.started,
            )
            return connection

        calls: list[tuple[Any, str, int, dict[str, Any]]] = []
        fake_server = _fake_websockets_module([websocket], calls)
        with (
            patch.dict(sys.modules, {"websockets.asyncio.server": fake_server}),
            patch.object(transport.asyncio, "StreamReader", create_reader),
            self.assertRaises(_StopServer),
        ):
            await transport.serve_websocket(
                lambda: agent,
                connection_factory=create_connection,
                writer_factory=lambda _websocket: object(),
            )

        assert reader is not None
        assert connection is not None
        self.assertTrue(websocket.started.is_set())
        self.assertTrue(websocket.cancelled)
        self.assertTrue(reader.eof)
        self.assertEqual(connection.close_calls, 1)
        self.assertEqual(agent.shutdown_calls, 1)
        self.assertFalse(
            any(
                task.get_name() == "neuro-code-acp-websocket-reader" for task in asyncio.all_tasks()
            )
        )

    async def test_missing_websockets_dependency_remains_fail_closed(self) -> None:
        agent_factory = Mock()
        original_import = builtins.__import__

        def reject_websockets(name: str, *args: Any, **kwargs: Any) -> Any:
            if name == "websockets.asyncio.server":
                raise ImportError("fixture dependency missing")
            return original_import(name, *args, **kwargs)

        with (
            patch("builtins.__import__", side_effect=reject_websockets),
            self.assertRaisesRegex(ConfigurationError, "requires the websockets dependency"),
        ):
            await transport.serve_websocket(agent_factory)

        agent_factory.assert_not_called()

    async def test_canonical_symbols_are_owned_by_the_transport_module(self) -> None:
        self.assertEqual(transport._build_acp_router.__module__, transport.__name__)
        self.assertEqual(transport._AcpSdkConnection.__module__, transport.__name__)
        self.assertEqual(transport._WebSocketWriter.__module__, transport.__name__)
        self.assertEqual(transport.serve_stdio.__module__, transport.__name__)
        self.assertEqual(transport.serve_websocket.__module__, transport.__name__)

    async def test_real_sdk_connection_supports_all_client_methods_over_in_memory_streams(
        self,
    ) -> None:
        import json

        class _PipeWriter:
            def __init__(self, target: asyncio.StreamReader) -> None:
                self._target = target
                self._closed = False

            def write(self, data: bytes) -> None:
                if self._closed:
                    raise ConnectionError("closed")
                self._target.feed_data(data)

            async def drain(self) -> None:
                await asyncio.sleep(0)

            def close(self) -> None:
                if not self._closed:
                    self._closed = True
                    self._target.feed_eof()

            async def wait_closed(self) -> None:
                return

            def is_closing(self) -> bool:
                return self._closed

            def get_extra_info(self, name: str, default: object = None) -> object:
                del name
                return default

        client_to_agent = asyncio.StreamReader(limit=transport.ACP_STDIO_BUFFER_LIMIT_BYTES)
        agent_to_client = asyncio.StreamReader(limit=transport.ACP_STDIO_BUFFER_LIMIT_BYTES)
        agent_writer = _PipeWriter(agent_to_client)
        client_writer = _PipeWriter(client_to_agent)
        agent = _FakeAgent()
        connection = transport._AcpSdkConnection(
            agent,
            agent_writer,  # type: ignore[arg-type]
            client_to_agent,
        )
        self.assertEqual(agent.connections, [connection])

        seen_methods: list[str] = []

        async def client_peer() -> None:
            while True:
                raw = await agent_to_client.readline()
                if not raw:
                    break
                msg = json.loads(raw.decode("utf-8"))
                method = msg.get("method")
                request_id = msg.get("id")
                seen_methods.append(str(method))
                if request_id is None:
                    continue
                if method == "fs/read_text_file":
                    result: object = {"content": "hello-from-client"}
                elif method == "fs/write_text_file":
                    result = {}
                elif method == "terminal/create":
                    result = {"terminalId": "term-42"}
                elif method == "terminal/output":
                    result = {"output": "ok\n", "truncated": False}
                elif method == "terminal/wait_for_exit":
                    result = {"exitCode": 0}
                elif method in {"terminal/kill", "terminal/release"}:
                    result = {}
                elif method == "_neuro-code/test":
                    result = {"echoed": msg.get("params", {}).get("ping")}
                else:
                    result = {}
                response = {"jsonrpc": "2.0", "id": request_id, "result": result}
                client_writer.write((json.dumps(response) + "\n").encode("utf-8"))
                await client_writer.drain()

        listen_task = asyncio.create_task(connection.listen())
        peer_task = asyncio.create_task(client_peer())
        try:
            read_resp = await connection.read_text_file("s1", "/tmp/a.txt", line=1, limit=10)
            self.assertEqual(read_resp.content, "hello-from-client")
            await connection.write_text_file("s1", "/tmp/a.txt", "updated")
            created = await connection.create_terminal("s1", "echo", args=["hi"])
            self.assertEqual(created.terminal_id, "term-42")
            output = await connection.terminal_output("s1", "term-42")
            self.assertEqual(output.output, "ok\n")
            exited = await connection.wait_for_terminal_exit("s1", "term-42")
            self.assertEqual(exited.exit_code, 0)
            await connection.kill_terminal("s1", "term-42")
            await connection.release_terminal("s1", "term-42")
            ext_resp = await connection.ext_method("neuro-code/test", {"ping": "pong"})
            self.assertEqual(ext_resp, {"echoed": "pong"})
        finally:
            client_writer.close()
            agent_writer.close()
            await connection.close()
            await asyncio.gather(listen_task, peer_task, return_exceptions=True)

        self.assertEqual(
            seen_methods,
            [
                "fs/read_text_file",
                "fs/write_text_file",
                "terminal/create",
                "terminal/output",
                "terminal/wait_for_exit",
                "terminal/kill",
                "terminal/release",
                "_neuro-code/test",
            ],
        )

    async def test_real_loopback_websocket_emits_bound_port_sends_text_and_validates_origin(
        self,
    ) -> None:
        import json

        from websockets.asyncio.client import connect
        from websockets.exceptions import InvalidStatus

        class _LoopbackAgent:
            def __init__(self) -> None:
                self.conn: Any = None
                self.shutdown_calls = 0

            def on_connect(self, conn: Any) -> None:
                self.conn = conn

            async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
                return {"method": method, "echo": params.get("value")}

            async def shutdown(self) -> None:
                self.shutdown_calls += 1

        agents: list[_LoopbackAgent] = []

        def factory() -> _LoopbackAgent:
            agent = _LoopbackAgent()
            agents.append(agent)
            return agent

        listening = asyncio.Event()
        bound: list[tuple[str, int]] = []

        def on_listening(host: str, port: int) -> None:
            bound.append((host, port))
            listening.set()

        server_task = asyncio.create_task(
            transport.serve_websocket(
                factory,
                host="127.0.0.1",
                port=0,
                on_listening=on_listening,
            )
        )
        try:
            await asyncio.wait_for(listening.wait(), timeout=5.0)
            self.assertEqual(len(bound), 1)
            bound_host, bound_port = bound[0]
            self.assertGreater(bound_port, 0)
            uri = f"ws://{bound_host}:{bound_port}"

            # Foreign browser Origin must be rejected with HTTP 403.
            with self.assertRaises(InvalidStatus) as rejected:
                async with connect(uri, origin="https://evil.example"):
                    pass
            self.assertEqual(rejected.exception.response.status_code, 403)

            # Loopback Origin and absent Origin must both succeed and receive UTF-8 text frames.
            for origin in (None, "http://localhost:5173"):
                kwargs: dict[str, Any] = {"origin": origin} if origin is not None else {}
                async with connect(uri, **kwargs) as ws:
                    await ws.send(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": 1,
                                "method": "_neuro-code/ping",
                                "params": {"value": "ok"},
                            }
                        )
                    )
                    raw_reply = await asyncio.wait_for(ws.recv(), timeout=5.0)
                    self.assertIsInstance(raw_reply, str)
                    assert isinstance(raw_reply, str)
                    decoded = json.loads(raw_reply)
                    self.assertEqual(
                        decoded["result"],
                        {"method": "neuro-code/ping", "echo": "ok"},
                    )
        finally:
            server_task.cancel()
            await asyncio.gather(server_task, return_exceptions=True)

        self.assertGreaterEqual(len(agents), 2)
        self.assertTrue(all(agent.shutdown_calls == 1 for agent in agents))


if __name__ == "__main__":
    unittest.main()
