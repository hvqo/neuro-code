from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from neuro_code.application.ports.sandbox import (
    LocalProcessEnvironmentPolicy,
    LocalProcessFilesystemPolicy,
    LocalProcessLifecycle,
    LocalProcessLifecycleCapability,
    LocalProcessNetworkPolicy,
    LocalProcessPurpose,
    LocalProcessStdioMode,
    LocalWorkspaceAccess,
    LocalWorkspaceAccessMode,
    SandboxedProcessRequest,
)
from neuro_code.application.ports.windows_sandbox import (
    WindowsSandboxIdentityKind,
    WindowsSandboxSetupRequest,
    WindowsSandboxSetupSnapshot,
    WindowsSandboxSetupState,
)
from neuro_code.bootstrap.factories import _default_local_process_sandbox_factory
from neuro_code.domain.sandbox.models import SandboxProfile
from neuro_code.domain.terminal.models import TerminalSize
from neuro_code.infrastructure.sandbox.windows_native_local_process import (
    WindowsNativeLocalProcessSandbox,
    WindowsRuntimeControllerTransport,
    WindowsRuntimeIdentity,
    WindowsTrustedRunnerProvenance,
    _required_capabilities,
    _validated_child_token_attestation,
    _WindowsNativeOwnedLocalProcess,
    _WindowsNativePtySession,
)
from neuro_code.infrastructure.sandbox.windows_native_runner import (
    _FILE_CREATE_PIPE_INSTANCE,
    _PIPE_CONTROL_READ_ACCESS,
    _PIPE_EVENT_WRITE_ACCESS,
    RunnerLaunch,
    WindowsNamedPipeReader,
    WindowsNamedPipeWriter,
    _handle_control_eof,
    _RunnerChild,
    _valid_console_size,
)
from neuro_code.infrastructure.sandbox.windows_native_runtime_logic import (
    WORLD_SID,
    build_windows_child_command,
    build_windows_child_sid_policy,
    build_windows_environment_block_text,
    build_windows_runner_environment,
    format_cmd_shell_command_line,
    normalize_windows_environment,
    resolve_windows_application_name,
)
from neuro_code.infrastructure.sandbox.windows_native_runtime_protocol import (
    MAX_FRAME_PAYLOAD,
    RuntimeChannel,
    RuntimeFrame,
    RuntimeFrameDecoder,
    RuntimeFrameType,
    decode_json,
    encode_frame,
    encode_json,
    validate_channel_frame,
)
from neuro_code.infrastructure.sandbox.windows_sandbox_accounts import WindowsAccountSid
from neuro_code.infrastructure.sandbox.windows_sandbox_identity import (
    WINDOWS_NATIVE_SANDBOX_W3_CAPABILITIES,
    SyntheticWindowsSid,
)
from neuro_code.shared.errors import SandboxError


class _ReadySetupAuthority:
    def __init__(self, state: WindowsSandboxSetupState) -> None:
        self.state = state
        self.requests: list[object] = []

    @property
    def privilege_boundary(self):  # type: ignore[no-untyped-def]
        return None

    def inspect(self, request):  # type: ignore[no-untyped-def]
        self.requests.append(request)
        return WindowsSandboxSetupSnapshot(self.state)

    def setup(self, request):  # type: ignore[no-untyped-def]
        raise AssertionError("runtime must never call setup")

    def repair(self, request):  # type: ignore[no-untyped-def]
        raise AssertionError("runtime must never call repair")

    def cleanup(self, request):  # type: ignore[no-untyped-def]
        raise AssertionError("runtime must never call cleanup")


class _IdentityProvider:
    def __init__(self) -> None:
        self.kinds: list[WindowsSandboxIdentityKind] = []

    def resolve(self, request, kind):  # type: ignore[no-untyped-def]
        self.kinds.append(kind)
        return WindowsRuntimeIdentity(
            kind=kind,
            username=f"NeuroSandbox{kind.value.title()}",
            password="not-a-real-password",
            user_sid=WindowsAccountSid("S-1-5-21-1-2-3-4000"),
            write_sid=SyntheticWindowsSid.from_components((1, 2, 3, 4)),
        )


def _request(
    root: Path,
    *,
    profile: SandboxProfile = SandboxProfile.WORKSPACE,
    purpose: LocalProcessPurpose = LocalProcessPurpose.BASH,
    stdio: LocalProcessStdioMode = LocalProcessStdioMode.CAPTURE,
    network: LocalProcessNetworkPolicy = LocalProcessNetworkPolicy.INHERIT,
) -> SandboxedProcessRequest:
    return SandboxedProcessRequest.shell(
        "echo ok",
        purpose=purpose,
        cwd=root,
        sandbox_profile=profile,
        filesystem_policy=LocalProcessFilesystemPolicy(
            (LocalWorkspaceAccess(root, LocalWorkspaceAccessMode.READ_WRITE),),
        ),
        network_policy=network,
        environment_policy=LocalProcessEnvironmentPolicy({"PATH": r"C:\\Windows\\System32"}),
        stdio_mode=stdio,
        lifecycle=LocalProcessLifecycle(
            required_capability=LocalProcessLifecycleCapability.PROCESS_GROUP_BEST_EFFORT,
        ),
    )


class WindowsNativeRuntimeProtocolTests(unittest.TestCase):
    def test_frames_are_binary_safe_and_incremental(self) -> None:
        payload = bytes(range(256)) * 512
        encoded = encode_frame(RuntimeFrameType.STDOUT, payload)
        decoder = RuntimeFrameDecoder()
        frames: list[RuntimeFrame] = []
        for offset in range(0, len(encoded), 137):
            frames.extend(decoder.feed(encoded[offset : offset + 137]))
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].kind, RuntimeFrameType.STDOUT)
        self.assertEqual(frames[0].payload, payload)
        decoder.finish()

    def test_payload_limit_is_explicit(self) -> None:
        with self.assertRaises(ValueError):
            encode_frame(RuntimeFrameType.STDOUT, b"x" * (MAX_FRAME_PAYLOAD + 1))

    def test_directional_channels_reject_cross_direction_frames(self) -> None:
        for kind in (
            RuntimeFrameType.STDOUT,
            RuntimeFrameType.STDERR,
            RuntimeFrameType.EXIT,
            RuntimeFrameType.ERROR,
            RuntimeFrameType.PTY_OUTPUT,
        ):
            with self.assertRaises(SandboxError):
                validate_channel_frame(RuntimeChannel.CONTROL, kind)
        for kind in (
            RuntimeFrameType.SPAWN_REQUEST,
            RuntimeFrameType.STDIN,
            RuntimeFrameType.CLOSE_STDIN,
            RuntimeFrameType.TERMINATE,
            RuntimeFrameType.RESIZE,
        ):
            with self.assertRaises(SandboxError):
                validate_channel_frame(RuntimeChannel.EVENT, kind)

    def test_pty_frames_keep_directional_binary_contract(self) -> None:
        resize = encode_json({"version": 1, "columns": 120, "rows": 40})
        self.assertEqual(
            RuntimeFrameDecoder().feed(encode_frame(RuntimeFrameType.RESIZE, resize)),
            (RuntimeFrame(RuntimeFrameType.RESIZE, resize),),
        )
        self.assertEqual(
            RuntimeFrameDecoder().feed(encode_frame(RuntimeFrameType.PTY_OUTPUT, b"raw\x00bytes")),
            (RuntimeFrame(RuntimeFrameType.PTY_OUTPUT, b"raw\x00bytes"),),
        )

    def test_pty_dimensions_are_bounded_and_reject_zero_or_bool(self) -> None:
        self.assertTrue(_valid_console_size(80, 25))
        self.assertTrue(_valid_console_size(32_767, 32_767))
        self.assertFalse(_valid_console_size(0, 25))
        self.assertFalse(_valid_console_size(80, 32_768))
        self.assertFalse(_valid_console_size(True, 25))

    def test_pty_output_is_raw_and_exit_is_final_event(self) -> None:
        output: list[bytes] = []
        eof = []
        errors: list[BaseException] = []
        session = _WindowsNativePtySession(
            transport=WindowsRuntimeControllerTransport(
                control=_StatePipe(),  # type: ignore[arg-type]
                events=_StatePipe(),  # type: ignore[arg-type]
            ),
            runner=RunnerLaunch(process_handle=1, process_id=42),
            pid=42,
            size=TerminalSize(80, 25),
            on_output=output.append,
            on_eof=lambda: eof.append(True),
            on_error=errors.append,
            decoder=RuntimeFrameDecoder(),
            initial_frames=(
                RuntimeFrame(RuntimeFrameType.PTY_OUTPUT, b"raw\x00bytes"),
                RuntimeFrame(
                    RuntimeFrameType.EXIT,
                    encode_json(
                        {
                            "returncode": 7,
                            "termination_observation": {
                                "state": "FINAL_CHILD_STILL_ACTIVE",
                                "unsafe": "must-not-leak",
                            },
                        }
                    ),
                ),
                RuntimeFrame(RuntimeFrameType.PTY_OUTPUT, b"after-exit"),
            ),
            security_attestation={},
        )
        self.assertTrue(session._done.wait(2.0))
        self.assertEqual(output, [b"raw\x00bytes"])
        self.assertEqual(eof, [True])
        self.assertEqual(errors, [])
        self.assertEqual(session.poll_exit(), 7)
        self.assertEqual(session.diagnostic_snapshot()["runner_state"], "NOT_OBSERVED")
        self.assertFalse(session.diagnostic_snapshot()["runner_forced_termination"])
        self.assertFalse(session.diagnostic_snapshot()["controller_forced_runner_termination"])
        self.assertEqual(
            session.diagnostic_snapshot()["termination_observation"],
            {"state": "FINAL_CHILD_STILL_ACTIVE"},
        )
        session.close()
        session.close()

    def test_pty_event_failure_calls_error_once_and_close_is_idempotent(self) -> None:
        eof: list[bool] = []
        errors: list[BaseException] = []
        session = _WindowsNativePtySession(
            transport=WindowsRuntimeControllerTransport(
                control=_StatePipe(),  # type: ignore[arg-type]
                events=_StatePipe(),  # type: ignore[arg-type]
            ),
            runner=RunnerLaunch(process_handle=1, process_id=43),
            pid=43,
            size=TerminalSize(80, 25),
            on_output=lambda _data: None,
            on_eof=lambda: eof.append(True),
            on_error=errors.append,
            decoder=RuntimeFrameDecoder(),
            initial_frames=(),
            security_attestation={},
        )
        self.assertTrue(session._done.wait(2.0))
        self.assertEqual(eof, [])
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], SandboxError)
        self.assertIsNone(session.poll_exit())
        self.assertFalse(session.diagnostic_snapshot()["controller_forced_runner_termination"])
        session.close()
        session.close()

    def test_large_stdin_frame_is_binary_safe(self) -> None:
        payload = b"\x00\xff" * 40_000
        decoder = RuntimeFrameDecoder()
        frames = decoder.feed(encode_frame(RuntimeFrameType.STDIN, payload))
        self.assertEqual(frames, (RuntimeFrame(RuntimeFrameType.STDIN, payload),))

    def test_protocol_rejects_noncanonical_types_and_invalid_frames(self) -> None:
        with self.assertRaises(TypeError):
            encode_frame(1)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            encode_frame(RuntimeFrameType.STDOUT, bytearray(b"not-bytes"))  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            RuntimeFrameDecoder().feed(bytearray(b"frame"))  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            validate_channel_frame("control", RuntimeFrameType.STDIN)  # type: ignore[arg-type]

        too_large = (MAX_FRAME_PAYLOAD + 1).to_bytes(4, "little") + bytes([RuntimeFrameType.STDOUT])
        with self.assertRaises(SandboxError):
            RuntimeFrameDecoder().feed(too_large)
        invalid_kind = (0).to_bytes(4, "little") + b"\xff"
        with self.assertRaises(SandboxError):
            RuntimeFrameDecoder().feed(invalid_kind)
        decoder = RuntimeFrameDecoder()
        decoder.feed(encode_frame(RuntimeFrameType.STDOUT, b"partial")[:-1])
        with self.assertRaises(SandboxError):
            decoder.finish()

    def test_protocol_json_is_utf8_bounded_and_fail_closed(self) -> None:
        value = {"message": "中文", "count": 2}
        self.assertEqual(decode_json(encode_json(value)), value)
        with self.assertRaises(SandboxError):
            decode_json(b"{not-json")
        with self.assertRaises(SandboxError):
            decode_json(b"\xff")
        with self.assertRaises(SandboxError):
            encode_json({"not": object()})


class _FakeDirectionalPipeApi:
    def __init__(self) -> None:
        self.writes: list[bytes] = []
        self.read_release = threading.Event()
        self.closed: list[int] = []
        self.last_read_error = None

    def read(self, handle: int) -> bytes:
        del handle
        self.read_release.wait(timeout=2)
        return b""

    def write(self, handle: int, payload: bytes) -> None:
        del handle
        self.writes.append(payload)

    def close(self, handle: int) -> None:
        self.closed.append(handle)


class _StatePipe:
    def __init__(self, *chunks: bytes) -> None:
        self._chunks = list(chunks)
        self.writes: list[bytes] = []
        self.closed = False
        self.last_read_error = None

    def read(self) -> bytes:
        if not self._chunks:
            time.sleep(0.01)
        return self._chunks.pop(0) if self._chunks else b""

    def write(self, payload: bytes) -> None:
        self.writes.append(payload)

    def close(self) -> None:
        self.closed = True

    def observe_process(self, *_args: object, **_kwargs: object) -> dict[str, object]:
        return {"state": "RUNNER_EXITED"}


class _FakeRunnerChildForControlEof:
    def __init__(self, *, exit_sent: bool, owned_scope_quiesced: bool) -> None:
        self.exit_sent = exit_sent
        self.owned_scope_quiesced = owned_scope_quiesced
        self.event_failed = False
        self.fail_closed_calls = 0

    def wait_for_exit_sent(self, _timeout_seconds: float) -> bool:
        raise AssertionError("control EOF must not use a time-based grace period")

    def fail_closed(self) -> None:
        self.fail_closed_calls += 1


class _FakeJobActiveProcessState:
    def __init__(self, active_processes: int) -> None:
        self.active_processes = active_processes


class WindowsRunnerControlEofStateTests(unittest.TestCase):
    def test_final_exit_sent_makes_eof_harmless(self) -> None:
        child = _FakeRunnerChildForControlEof(
            exit_sent=True,
            owned_scope_quiesced=False,
        )

        self.assertTrue(_handle_control_eof(child))  # type: ignore[arg-type]
        self.assertEqual(child.fail_closed_calls, 0)

    def test_quiesced_owned_scope_makes_eof_harmless(self) -> None:
        child = _FakeRunnerChildForControlEof(
            exit_sent=False,
            owned_scope_quiesced=True,
        )

        self.assertTrue(_handle_control_eof(child))  # type: ignore[arg-type]
        self.assertEqual(child.fail_closed_calls, 0)

    def test_active_owned_scope_fails_closed_without_waiting(self) -> None:
        child = _FakeRunnerChildForControlEof(
            exit_sent=False,
            owned_scope_quiesced=False,
        )

        self.assertFalse(_handle_control_eof(child))  # type: ignore[arg-type]
        self.assertEqual(child.fail_closed_calls, 1)

    def test_direct_child_exit_does_not_prove_scope_quiescence(self) -> None:
        # The leader has exited, but an owned descendant remains active.  The
        # actual runner property must keep the quiesced event unset until the
        # Job reports zero ActiveProcesses.
        child = object.__new__(_RunnerChild)
        child._direct_child_exited = threading.Event()
        child._direct_child_exited.set()
        child._owned_scope_quiesced = threading.Event()
        child._job = _FakeJobActiveProcessState(1)  # type: ignore[assignment]

        self.assertFalse(child.owned_scope_quiesced)
        self.assertFalse(child._owned_scope_quiesced.is_set())

    def test_job_empty_sets_scope_quiesced_event(self) -> None:
        child = object.__new__(_RunnerChild)
        child._direct_child_exited = threading.Event()
        child._direct_child_exited.set()
        child._owned_scope_quiesced = threading.Event()
        child._job = _FakeJobActiveProcessState(0)  # type: ignore[assignment]

        self.assertTrue(child.owned_scope_quiesced)
        self.assertTrue(child._owned_scope_quiesced.is_set())

    def test_event_failure_is_not_hidden_by_quiesced_scope(self) -> None:
        child = _FakeRunnerChildForControlEof(
            exit_sent=False,
            owned_scope_quiesced=True,
        )
        child.event_failed = True

        self.assertFalse(_handle_control_eof(child))  # type: ignore[arg-type]
        self.assertEqual(child.fail_closed_calls, 1)


class WindowsNativeDirectionalTransportTests(unittest.TestCase):
    def test_pipe_client_masks_are_specific_and_cannot_create_instances(self) -> None:
        self.assertNotEqual(_PIPE_CONTROL_READ_ACCESS, 0)
        self.assertNotEqual(_PIPE_EVENT_WRITE_ACCESS, 0)
        self.assertEqual(_PIPE_CONTROL_READ_ACCESS & _FILE_CREATE_PIPE_INSTANCE, 0)
        self.assertEqual(_PIPE_EVENT_WRITE_ACCESS & _FILE_CREATE_PIPE_INSTANCE, 0)

    def test_control_and_event_are_distinct_one_way_endpoints(self) -> None:
        api = _FakeDirectionalPipeApi()
        control = WindowsNamedPipeWriter(101, api=api)  # type: ignore[arg-type]
        events = WindowsNamedPipeReader(202, api=api)  # type: ignore[arg-type]
        self.assertNotEqual(control.handle, events.handle)
        self.assertTrue(hasattr(control, "write"))
        self.assertFalse(hasattr(control, "read"))
        self.assertTrue(hasattr(events, "read"))
        self.assertFalse(hasattr(events, "write"))

    def test_concurrent_event_writes_are_serialized_as_complete_frames(self) -> None:
        api = _FakeDirectionalPipeApi()
        events = WindowsNamedPipeWriter(202, api=api)  # type: ignore[arg-type]
        frames_to_write = [
            (
                (RuntimeFrameType.STDOUT, RuntimeFrameType.STDERR, RuntimeFrameType.EXIT)[
                    index % 3
                ],
                b"event-" + bytes([index]) * 70_000,
            )
            for index in range(8)
        ]
        threads = [
            threading.Thread(
                target=events.write,
                args=(encode_frame(kind, payload),),
            )
            for kind, payload in frames_to_write
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=2)
        decoder = RuntimeFrameDecoder()
        frames = decoder.feed(b"".join(api.writes))
        self.assertEqual(len(frames), len(frames_to_write))
        self.assertEqual(
            {(frame.kind, frame.payload) for frame in frames},
            set(frames_to_write),
        )

    def test_blocking_control_read_does_not_prevent_event_write(self) -> None:
        api = _FakeDirectionalPipeApi()
        control = WindowsNamedPipeReader(101, api=api)  # type: ignore[arg-type]
        events = WindowsNamedPipeWriter(202, api=api)  # type: ignore[arg-type]
        reader = threading.Thread(target=control.read, daemon=True)
        reader.start()
        started = time.monotonic()
        events.write(encode_frame(RuntimeFrameType.EXIT, b"done"))
        elapsed = time.monotonic() - started
        api.read_release.set()
        reader.join(timeout=2)
        self.assertLess(elapsed, 0.5)
        self.assertEqual(len(api.writes), 1)


class WindowsNativeRuntimeContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_event_eof_before_exit_is_a_bounded_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "workspace"
            root.mkdir()
            process = _WindowsNativeOwnedLocalProcess(
                transport=WindowsRuntimeControllerTransport(
                    control=_StatePipe(),  # type: ignore[arg-type]
                    events=_StatePipe(),  # type: ignore[arg-type]
                ),
                runner=RunnerLaunch(process_handle=1, process_id=42),
                pid=42,
                request=_request(root),
            )
            with self.assertRaisesRegex(SandboxError, "disconnected before Exit"):
                await process.wait()
            diagnostic = process.diagnostic_snapshot()
            self.assertIsNotNone(diagnostic)
            self.assertEqual(diagnostic["pipe"], "EVENT_PIPE_BROKEN")  # type: ignore[index]

    async def test_exit_preserves_nonzero_code_and_error_diagnostic_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "workspace"
            root.mkdir()
            payload = encode_json(
                {
                    "version": 1,
                    "returncode": 23,
                    "child": {"state": "EXITED", "exit_code": 23},
                }
            )
            process = _WindowsNativeOwnedLocalProcess(
                transport=WindowsRuntimeControllerTransport(
                    control=_StatePipe(),  # type: ignore[arg-type]
                    events=_StatePipe(),  # type: ignore[arg-type]
                ),
                runner=RunnerLaunch(process_handle=1, process_id=42),
                pid=42,
                request=_request(root),
                initial_frames=(RuntimeFrame(RuntimeFrameType.EXIT, payload),),
            )
            self.assertEqual(await process.wait(), 23)
            self.assertEqual(process.returncode, 23)
            diagnostic = process.diagnostic_snapshot()
            self.assertIsNotNone(diagnostic)
            self.assertEqual(diagnostic["child"]["exit_code"], 23)  # type: ignore[index]

            error_process = _WindowsNativeOwnedLocalProcess(
                transport=WindowsRuntimeControllerTransport(
                    control=_StatePipe(),  # type: ignore[arg-type]
                    events=_StatePipe(),  # type: ignore[arg-type]
                ),
                runner=RunnerLaunch(process_handle=1, process_id=42),
                pid=42,
                request=_request(root),
                security_attestation={"user_sid": "S-1-5-21-safe"},
                initial_frames=(
                    RuntimeFrame(
                        RuntimeFrameType.ERROR,
                        encode_json({"message": "credential=secret" * 100}),
                    ),
                ),
            )
            with self.assertRaisesRegex(SandboxError, "credential=secret"):
                await error_process.wait()
            self.assertNotIn("credential=secret", repr(error_process.diagnostic_snapshot()))

    async def test_stdin_rejects_after_exit_and_close_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "workspace"
            root.mkdir()
            control = _StatePipe()
            process = _WindowsNativeOwnedLocalProcess(
                transport=WindowsRuntimeControllerTransport(
                    control=control,  # type: ignore[arg-type]
                    events=_StatePipe(),  # type: ignore[arg-type]
                ),
                runner=RunnerLaunch(process_handle=1, process_id=42),
                pid=42,
                request=_request(root),
                initial_frames=(
                    RuntimeFrame(RuntimeFrameType.EXIT, encode_json({"returncode": 0})),
                ),
            )
            self.assertEqual(await process.wait(), 0)
            with self.assertRaisesRegex(RuntimeError, "process is closed"):
                await process.write_stdin(b"must-not-send")
            await process.close_stdin()
            self.assertEqual(control.writes, [])

    def test_trusted_runner_provenance_accepts_external_workspace(self) -> None:
        provenance = WindowsTrustedRunnerProvenance.resolve()
        with tempfile.TemporaryDirectory() as directory:
            writable = Path(directory) / "workspace"
            writable.mkdir()
            provenance.assert_disjoint((writable,))

    def test_trusted_runner_provenance_rejects_package_and_ancestor_overlap(self) -> None:
        provenance = WindowsTrustedRunnerProvenance.resolve()
        with self.assertRaisesRegex(
            SandboxError, "trusted runner provenance overlaps model-writable authority"
        ):
            provenance.assert_disjoint((provenance.package_root,))
        with self.assertRaisesRegex(
            SandboxError, "trusted runner provenance overlaps model-writable authority"
        ):
            provenance.assert_disjoint((provenance.package_root.parent,))

    def test_editable_checkout_fails_before_runner_launch(self) -> None:
        repository = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            installation = Path(directory) / "installation"
            installation.mkdir()
            setup_request = WindowsSandboxSetupRequest(
                installation_root=installation,
                read_roots=(repository,),
                writable_roots=(repository,),
                sensitive_read_paths=(),
            )
            launcher = mock.Mock()
            adapter = WindowsNativeLocalProcessSandbox(
                SandboxProfile.WORKSPACE,
                repository,
                Path(directory) / "state",
                setup_authority=_ReadySetupAuthority(WindowsSandboxSetupState.READY),
                setup_request_factory=lambda _request: setup_request,
                runner_launcher=launcher,
            )
            provenance = WindowsTrustedRunnerProvenance.resolve()
            with (
                mock.patch(
                    "neuro_code.infrastructure.sandbox.windows_native_local_process._runtime_is_windows",
                    return_value=True,
                ),
                mock.patch.object(
                    WindowsTrustedRunnerProvenance, "resolve", return_value=provenance
                ),
                self.assertRaisesRegex(
                    SandboxError,
                    "trusted runner provenance overlaps model-writable authority",
                ),
            ):
                adapter._validate(_request(repository))
            launcher.assert_not_called()

    async def test_coalesced_spawn_ready_frames_are_not_dropped(self) -> None:
        class _Pipe:
            def __init__(self, *chunks: bytes) -> None:
                self.closed = False
                self._chunks = list(chunks)

            def read(self) -> bytes:
                return self._chunks.pop(0) if self._chunks else b""

            def write(self, payload: bytes) -> None:
                del payload

            def close(self) -> None:
                self.closed = True

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "workspace"
            root.mkdir()
            encoded_exit = encode_frame(
                RuntimeFrameType.EXIT,
                encode_json({"version": 1, "returncode": 0}),
            )
            decoder = RuntimeFrameDecoder()
            decoder.feed(encoded_exit[:2])
            process = _WindowsNativeOwnedLocalProcess(
                transport=WindowsRuntimeControllerTransport(
                    control=_Pipe(),  # type: ignore[arg-type]
                    events=_Pipe(encoded_exit[2:]),  # type: ignore[arg-type]
                ),
                runner=RunnerLaunch(process_handle=1, process_id=42),
                pid=42,
                request=_request(root),
                decoder=decoder,
                initial_frames=(RuntimeFrame(RuntimeFrameType.STDOUT, b"fast-child\n"),),
            )
            self.assertEqual(await process.stdout.read(), b"fast-child\n")  # type: ignore[union-attr]
            self.assertEqual(await process.wait(), 0)

    def test_composition_routes_enabled_windows_profiles_to_w3(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "workspace"
            root.mkdir()
            with (
                mock.patch(
                    "neuro_code.bootstrap.factories._runtime_platform",
                    return_value="win32",
                ),
                mock.patch(
                    "neuro_code.bootstrap.factories.WindowsNativeLocalProcessSandbox"
                ) as adapter,
            ):
                result = _default_local_process_sandbox_factory(
                    SandboxProfile.WORKSPACE,
                    root,
                    Path(directory) / "state",
                )
            self.assertIs(result, adapter.return_value)
            adapter.assert_called_once_with(
                SandboxProfile.WORKSPACE,
                root,
                Path(directory) / "state",
            )

    async def test_non_windows_fails_closed_before_runner_creation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "workspace"
            root.mkdir()
            authority = _ReadySetupAuthority(WindowsSandboxSetupState.READY)
            launcher = mock.Mock()
            adapter = WindowsNativeLocalProcessSandbox(
                SandboxProfile.WORKSPACE,
                root,
                Path(directory) / "state",
                setup_authority=authority,
                runner_launcher=launcher,
            )
            with mock.patch.object(os, "name", "posix"), self.assertRaises(SandboxError):
                await adapter.spawn(_request(root))
            launcher.assert_not_called()
            self.assertEqual(authority.requests, [])

    def test_profile_requirements_are_orthogonal_to_lifecycle(self) -> None:
        workspace = _required_capabilities(SandboxProfile.WORKSPACE)
        read_only = _required_capabilities(SandboxProfile.READ_ONLY)
        strict = _required_capabilities(SandboxProfile.STRICT)
        self.assertEqual(workspace.read_isolation.value, "limited")
        self.assertEqual(workspace.write_isolation.value, "strong")
        self.assertEqual(workspace.network_isolation.value, "unsupported")
        self.assertEqual(read_only.network_isolation.value, "strong")
        self.assertEqual(strict.read_isolation.value, "strong")
        self.assertEqual(
            LocalProcessLifecycle().required_capability,
            LocalProcessLifecycleCapability.PROCESS_GROUP_BEST_EFFORT,
        )

    def test_spawn_ready_attestation_requires_exact_synthetic_write_sid(self) -> None:
        expected = SyntheticWindowsSid.from_components((1, 2, 3, 4))
        payload = {
            "user_sid": "S-1-5-21-10-20-30-40",
            "restricted_sids": ["S-1-1-0"],
            "is_restricted": True,
            "change_notify_privilege_enabled": True,
            "unexpected_enabled_privilege_count": 0,
        }
        with self.assertRaisesRegex(SandboxError, "unexpected restricting SID set"):
            _validated_child_token_attestation(payload, expected_write_sid=expected)

    def test_runtime_advertises_w3_capabilities_for_native_acceptance(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "workspace"
            root.mkdir()
            adapter = WindowsNativeLocalProcessSandbox(
                SandboxProfile.WORKSPACE,
                root,
                Path(directory) / "state",
                setup_authority=_ReadySetupAuthority(WindowsSandboxSetupState.READY),
            )
            self.assertEqual(adapter.security_capabilities, WINDOWS_NATIVE_SANDBOX_W3_CAPABILITIES)

    def test_enabled_runtime_rejects_pty_and_interactive_requests(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "workspace"
            root.mkdir()
            adapter = WindowsNativeLocalProcessSandbox(
                SandboxProfile.WORKSPACE,
                root,
                Path(directory) / "state",
                setup_authority=_ReadySetupAuthority(WindowsSandboxSetupState.READY),
            )
            with mock.patch.object(os, "name", "nt"):
                with self.assertRaises(SandboxError):
                    adapter._validate(_request(root, stdio=LocalProcessStdioMode.PTY))
                with self.assertRaises(SandboxError):
                    adapter._validate(
                        _request(
                            root,
                            purpose=LocalProcessPurpose.INTERACTIVE_TERMINAL,
                        )
                    )

    def test_public_spawn_terminal_uses_the_single_production_implementation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "workspace"
            root.mkdir()
            adapter = WindowsNativeLocalProcessSandbox(
                SandboxProfile.WORKSPACE,
                root,
                Path(directory) / "state",
            )
            session = object()
            with mock.patch.object(adapter, "_spawn_terminal", return_value=session) as spawn:
                result = adapter.spawn_terminal(
                    _request(
                        root,
                        purpose=LocalProcessPurpose.INTERACTIVE_TERMINAL,
                        stdio=LocalProcessStdioMode.PTY,
                    ),
                    size=TerminalSize(80, 25),
                    on_output=lambda _data: None,
                    on_eof=lambda: None,
                    on_error=lambda _error: None,
                )
            self.assertIs(result, session)
            spawn.assert_called_once()

    def test_public_strict_spawn_terminal_fails_closed_before_runner(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "workspace"
            root.mkdir()
            launcher = mock.Mock()
            adapter = WindowsNativeLocalProcessSandbox(
                SandboxProfile.STRICT,
                root,
                Path(directory) / "state",
                setup_authority=_ReadySetupAuthority(WindowsSandboxSetupState.READY),
                runner_launcher=launcher,
            )
            with mock.patch.object(os, "name", "nt"), self.assertRaises(SandboxError):
                adapter.spawn_terminal(
                    _request(
                        root,
                        profile=SandboxProfile.STRICT,
                        purpose=LocalProcessPurpose.INTERACTIVE_TERMINAL,
                        stdio=LocalProcessStdioMode.PTY,
                        network=LocalProcessNetworkPolicy.ISOLATED,
                    ),
                    size=TerminalSize(80, 25),
                    on_output=lambda _data: None,
                    on_eof=lambda: None,
                    on_error=lambda _error: None,
                )
            launcher.assert_not_called()

    def test_setup_not_ready_fails_before_identity_or_runner(self) -> None:
        for state in (
            WindowsSandboxSetupState.NEEDS_SETUP,
            WindowsSandboxSetupState.NEEDS_REPAIR,
            WindowsSandboxSetupState.UNSUPPORTED,
        ):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / "workspace"
                root.mkdir()
                provider = _IdentityProvider()
                launcher = mock.Mock()
                adapter = WindowsNativeLocalProcessSandbox(
                    SandboxProfile.WORKSPACE,
                    root,
                    Path(directory) / "state",
                    setup_authority=_ReadySetupAuthority(state),
                    identity_provider=provider,
                    runner_launcher=launcher,
                )
                with mock.patch.object(os, "name", "nt"), self.assertRaises(SandboxError):
                    adapter.spawn_terminal(
                        _request(
                            root,
                            purpose=LocalProcessPurpose.INTERACTIVE_TERMINAL,
                            stdio=LocalProcessStdioMode.PTY,
                        ),
                        size=TerminalSize(80, 25),
                        on_output=lambda _data: None,
                        on_eof=lambda: None,
                        on_error=lambda _error: None,
                    )
                self.assertEqual(provider.kinds, [])
                launcher.assert_not_called()

    def test_strict_fails_closed_because_read_is_limited(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "workspace"
            root.mkdir()
            adapter = WindowsNativeLocalProcessSandbox(
                SandboxProfile.STRICT,
                root,
                Path(directory) / "state",
                setup_authority=_ReadySetupAuthority(WindowsSandboxSetupState.READY),
            )
            with mock.patch.object(os, "name", "nt"), self.assertRaises(SandboxError):
                adapter._validate(
                    _request(
                        root,
                        profile=SandboxProfile.STRICT,
                        network=LocalProcessNetworkPolicy.ISOLATED,
                    )
                )

    def test_runtime_scope_cannot_widen_prepared_setup_roots(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prepared = root / "prepared"
            requested = root / "outside"
            prepared.mkdir()
            requested.mkdir()
            setup = WindowsSandboxSetupRequest(
                installation_root=root / "installation",
                read_roots=(prepared,),
                writable_roots=(prepared,),
                sensitive_read_paths=(),
            )
            adapter = WindowsNativeLocalProcessSandbox(
                SandboxProfile.WORKSPACE,
                prepared,
                root / "state",
            )
            with self.assertRaises(SandboxError):
                adapter._validate_setup_scope(
                    _request(requested),
                    setup,
                )

    def test_child_environment_removes_case_insensitive_python_injection(self) -> None:
        with mock.patch.dict(
            os.environ,
            {"SystemRoot": r"C:\\Windows", "PATH": r"C:\\Windows\\System32"},
            clear=True,
        ):
            values = WindowsNativeLocalProcessSandbox._child_environment(
                LocalProcessEnvironmentPolicy(
                    {
                        "PythonPath": r"C:\\attacker",
                        "pythonhome": r"C:\\attacker",
                        "Path": r"C:\\explicit",
                    }
                )
            )
        self.assertNotIn("PythonPath", values)
        self.assertNotIn("pythonhome", values)
        self.assertEqual(values["PATH"], r"C:\\explicit")

    def test_child_environment_preserves_windows_runtime_core_paths(self) -> None:
        with mock.patch.dict(
            os.environ,
            {"SystemRoot": r"C:\Windows", "SystemDrive": "C:"},
            clear=True,
        ):
            values = WindowsNativeLocalProcessSandbox._child_environment(
                LocalProcessEnvironmentPolicy({"PATH": r"C:\\Windows\\System32"})
            )
        self.assertEqual(values["WINDIR"], r"C:\Windows")
        self.assertEqual(
            values["COMSPEC"].replace("/", "\\").replace("\\\\", "\\"),
            r"C:\Windows\System32\cmd.exe",
        )
        self.assertEqual(values["PROGRAMFILES"], r"C:\Program Files")
        self.assertEqual(values["PROGRAMW6432"], r"C:\Program Files")
        self.assertEqual(values["PROGRAMFILES(X86)"], r"C:\Program Files (x86)")
        self.assertEqual(values["COMMONPROGRAMFILES"], r"C:\Program Files\Common Files")
        self.assertEqual(values["COMMONPROGRAMFILES(X86)"], r"C:\Program Files (x86)\Common Files")
        self.assertEqual(values["COMMONPROGRAMW6432"], r"C:\Program Files\Common Files")
        self.assertEqual(values["PROGRAMDATA"], r"C:\ProgramData")
        self.assertEqual(values["ALLUSERSPROFILE"], r"C:\ProgramData")
        self.assertEqual(values["PUBLIC"], r"C:\Users\Public")
        self.assertEqual(values["OS"], "Windows_NT")
        self.assertEqual(
            values["PSMODULEPATH"],
            r"C:\Program Files\WindowsPowerShell\Modules;"
            r"C:\Windows\System32\WindowsPowerShell\v1.0\Modules",
        )
        self.assertEqual(values["PSHOME"], r"C:\Windows\System32\WindowsPowerShell\v1.0")


class WindowsNativeRuntimeHardeningTests(unittest.TestCase):
    def test_sid_policy_excludes_everyone_from_default_dacl_and_private_desktop(self) -> None:
        write_sid = SyntheticWindowsSid.from_components((1, 2, 3, 4))
        runner_sid = "S-1-5-21-100-200-300-2000"
        logon_sid = "S-1-5-5-0-99999"
        policy = build_windows_child_sid_policy(
            write_sid=write_sid,
            runner_sid=runner_sid,
            runner_logon_sid=logon_sid,
        )
        self.assertEqual(
            policy.restricting_sids,
            (write_sid.value, runner_sid, logon_sid, WORLD_SID),
        )
        self.assertNotIn(WORLD_SID, policy.default_dacl_sids)
        self.assertNotIn(WORLD_SID, policy.private_desktop_sids)
        self.assertEqual(policy.default_dacl_sids, (runner_sid, logon_sid, write_sid.value))
        self.assertEqual(policy.private_desktop_sids, (runner_sid, logon_sid, write_sid.value))
        with self.assertRaises(TypeError):
            build_windows_child_sid_policy(
                write_sid="S-1-9-1",  # type: ignore[arg-type]
                runner_sid=runner_sid,
                runner_logon_sid=logon_sid,
            )
        with self.assertRaises(SandboxError):
            build_windows_child_sid_policy(
                write_sid=write_sid,
                runner_sid="not-a-sid",
                runner_logon_sid=logon_sid,
            )
        with self.assertRaises(SandboxError):
            build_windows_child_sid_policy(
                write_sid=write_sid,
                runner_sid=runner_sid,
                runner_logon_sid="not-a-sid",
            )

    def test_environment_block_deduplicates_case_insensitively(self) -> None:
        normalized = normalize_windows_environment(
            {"Path": r"C:\Old", "PATH": r"C:\New", "windir": r"C:\Win1", "WINDIR": r"C:\Win2"}
        )
        self.assertEqual(normalized, {"PATH": r"C:\New", "WINDIR": r"C:\Win2"})
        block = build_windows_environment_block_text({"Path": r"C:\Old", "PATH": r"C:\New"})
        self.assertEqual(block, "PATH=C:\\New\x00\x00")
        self.assertEqual(build_windows_environment_block_text({}), "\x00\x00")
        with self.assertRaises(ValueError):
            normalize_windows_environment({"BAD=NAME": "1"})
        with self.assertRaises(ValueError):
            normalize_windows_environment({"GOOD": "bad\x00value"})
        with self.assertRaises(TypeError):
            normalize_windows_environment({"GOOD": 123})  # type: ignore[dict-item]
        self.assertEqual(
            normalize_windows_environment({"=C:": r"C:\work"}, allow_drive_entries=True),
            {"=C:": r"C:\work"},
        )

    def test_cmd_shell_quoting_uses_cmd_s_rules_without_msvc_backslash_escaping(self) -> None:
        cmd_line = format_cmd_shell_command_line(
            r"C:\Windows\System32\cmd.exe",
            'echo "hello world" && echo trailing\\',
        )
        self.assertEqual(
            cmd_line,
            r'"C:\Windows\System32\cmd.exe" /d /s /c "echo "hello world" && echo trailing\"',
        )
        self.assertNotIn(r"\"hello", cmd_line)
        with self.assertRaises(SandboxError):
            format_cmd_shell_command_line(r'C:\bad"cmd.exe', "echo ok")
        with self.assertRaises(SandboxError):
            format_cmd_shell_command_line(r"C:\Windows\System32\cmd.exe", "echo a\necho b")

    def test_application_name_resolution_ignores_model_writable_cwd_decoy(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cwd = root / "workspace"
            bin_dir = root / "trusted-bin"
            cwd.mkdir()
            bin_dir.mkdir()
            # Match PATHEXT literally, including on case-sensitive test hosts.
            (cwd / "tool.EXE").write_text("evil", encoding="utf-8")
            real_tool = bin_dir / "tool.EXE"
            real_tool.write_text("trusted", encoding="utf-8")

            resolved = resolve_windows_application_name(
                "tool",
                {"PATH": f".;{cwd.name};{bin_dir}", "PATHEXT": ".EXE;.CMD"},
                cwd=cwd,
            )
            self.assertEqual(Path(resolved).resolve(), real_tool.resolve())
            app, cmdline = build_windows_child_command(
                executable="tool",
                arguments=["--version"],
                shell_command=None,
                environment={"PATH": str(bin_dir), "PATHEXT": ".EXE"},
                system_root=r"C:\Windows",
                cwd=cwd,
            )
            self.assertEqual(Path(app).resolve(), real_tool.resolve())
            self.assertIn("--version", cmdline)

            shell_app, shell_cmdline = build_windows_child_command(
                executable=None,
                arguments=[],
                shell_command='echo "quoted"',
                environment={},
                system_root=r"C:\Windows",
                cwd=cwd,
            )
            self.assertTrue(shell_app.endswith("cmd.exe"))
            self.assertIn('/d /s /c "echo "quoted""', shell_cmdline)

            with self.assertRaises(SandboxError):
                resolve_windows_application_name("C:relative.exe", {}, cwd=cwd)
            with self.assertRaises(SandboxError):
                resolve_windows_application_name("missing_tool_xyz", {"PATH": str(bin_dir)})
            with self.assertRaises(SandboxError):
                resolve_windows_application_name("sub/tool.exe", {}, cwd=None)
            self.assertEqual(
                Path(resolve_windows_application_name("sub/tool.exe", {}, cwd=cwd)),
                (cwd / "sub" / "tool.exe").resolve(strict=False),
            )

    def test_runner_environment_requires_system_root_and_strips_pythonpath(self) -> None:
        env = build_windows_runner_environment(
            {
                "SYSTEMROOT": r"C:\Windows",
                "PYTHONPATH": r"C:\attacker",
                "PATH": r"C:\Windows\System32",
            }
        )
        self.assertEqual(env["SystemRoot"], r"C:\Windows")
        self.assertEqual(env["PYTHONNOUSERSITE"], "1")
        self.assertEqual(env["PYTHONUTF8"], "1")
        self.assertNotIn("PYTHONPATH", env)
        with self.assertRaises(SandboxError):
            build_windows_runner_environment({"PATH": r"C:\Windows\System32"})

    def test_named_pipe_close_cancels_pending_io_before_closing_handle(self) -> None:
        events: list[tuple[str, int]] = []

        class _CancelTrackingApi(_FakeDirectionalPipeApi):
            def cancel_io(self, handle: int) -> None:
                events.append(("cancel", handle))

            def close(self, handle: int) -> None:
                events.append(("close", handle))
                super().close(handle)

        api = _CancelTrackingApi()
        pipe = WindowsNamedPipeReader(777, api=api)  # type: ignore[arg-type]
        pipe.close()
        pipe.close()
        self.assertEqual(events, [("cancel", 777), ("close", 777)])

    def test_accept_runner_pipes_waits_cleanly_without_busy_spin_and_handles_timeout(self) -> None:
        class _FakeServer:
            def __init__(
                self,
                delay: float,
                endpoint: object | None = None,
                error: BaseException | None = None,
            ) -> None:
                self._delay = delay
                self._endpoint = endpoint
                self._error = error
                self.closed = False

            def accept_for_runner(self, runner_handle: int) -> object:
                del runner_handle
                if self._delay:
                    time.sleep(self._delay)
                if self._error is not None:
                    raise self._error
                return self._endpoint

            def close(self) -> None:
                self.closed = True

        control_ep = object()
        event_ep = object()
        c_ep, e_ep = WindowsNativeLocalProcessSandbox._accept_runner_pipes(
            _FakeServer(0.0, control_ep),  # type: ignore[arg-type]
            _FakeServer(0.08, event_ep),  # type: ignore[arg-type]
            runner_handle=1,
        )
        self.assertIs(c_ep, control_ep)
        self.assertIs(e_ep, event_ep)

        slow_a = _FakeServer(1.0, control_ep)
        slow_b = _FakeServer(1.0, event_ep)
        with self.assertRaisesRegex(SandboxError, "did not connect"):
            WindowsNativeLocalProcessSandbox._accept_runner_pipes(
                slow_a,  # type: ignore[arg-type]
                slow_b,  # type: ignore[arg-type]
                runner_handle=1,
                timeout_seconds=0.05,
            )
        self.assertTrue(slow_a.closed)
        self.assertTrue(slow_b.closed)

        fail_a = _FakeServer(0.0, error=SandboxError("pipe broken"))
        ok_b = _FakeServer(0.2, event_ep)
        with self.assertRaisesRegex(SandboxError, "pipe broken"):
            WindowsNativeLocalProcessSandbox._accept_runner_pipes(
                fail_a,  # type: ignore[arg-type]
                ok_b,  # type: ignore[arg-type]
                runner_handle=1,
            )
        self.assertTrue(fail_a.closed)
        self.assertTrue(ok_b.closed)

    def test_runner_child_resize_is_serialized_against_conpty_close(self) -> None:
        child = object.__new__(_RunnerChild)
        child._conpty_lock = threading.RLock()
        child._stdin_lock = threading.RLock()
        child._handle_lock = threading.RLock()
        child._pty_mode = True
        child._pseudo_console_handle = 999
        child._output_handles = {101, 102}
        resized: list[tuple[int, int, int]] = []
        closed: list[int] = []

        class _FakeChildApi:
            def resize_pseudo_console(self, handle: int, columns: int, rows: int) -> None:
                resized.append((handle, columns, rows))

            def close_handle(self, handle: int) -> None:
                closed.append(handle)

        child._api = _FakeChildApi()  # type: ignore[assignment]
        frame = RuntimeFrame(
            RuntimeFrameType.RESIZE,
            encode_json({"version": 1, "columns": 100, "rows": 30}),
        )
        self.assertTrue(child.handle(frame))
        self.assertEqual(resized, [(999, 100, 30)])
        child._pseudo_console_handle = None
        with self.assertRaisesRegex(SandboxError, "resize is not available"):
            child.handle(frame)
        child._close_output_handle(101)
        child._close_output_handle(101)
        self.assertEqual(closed, [101])

    def test_token_attestation_and_lifecycle_diagnostics_validate_bounds(self) -> None:
        from neuro_code.infrastructure.sandbox.windows_native_runtime_logic import (
            _bounded_lifecycle_diagnostic,
            validate_windows_setup_scope,
        )

        write_sid = SyntheticWindowsSid.from_components((1, 2, 3, 4))
        user_sid = "S-1-5-21-10-20-30-40"
        logon_sid = "S-1-5-5-0-12345"
        valid = {
            "user_sid": user_sid,
            "restricted_sids": [write_sid.value, user_sid, logon_sid, WORLD_SID],
            "is_restricted": True,
            "change_notify_privilege_enabled": True,
            "unexpected_enabled_privilege_count": 0,
        }
        attested = _validated_child_token_attestation(
            valid,
            expected_write_sid=write_sid,
            expected_user_sid=user_sid,
        )
        self.assertEqual(attested["user_sid"], user_sid)
        self.assertTrue(attested["is_restricted"])

        for bad in (
            None,
            {**valid, "user_sid": "bad"},
            {**valid, "user_sid": "S-1-5-21-1-2-3-999"},
            {**valid, "restricted_sids": "bad"},
            {**valid, "restricted_sids": [write_sid.value]},
            {**valid, "is_restricted": "yes"},
            {**valid, "unexpected_enabled_privilege_count": -1},
        ):
            with self.assertRaises(SandboxError):
                _validated_child_token_attestation(
                    bad,
                    expected_write_sid=write_sid,
                    expected_user_sid=user_sid,
                )

        self.assertIsNone(_bounded_lifecycle_diagnostic("not-a-dict"))
        self.assertIsNone(_bounded_lifecycle_diagnostic({"unknown": 1}))
        self.assertEqual(
            _bounded_lifecycle_diagnostic(
                {
                    "job_active_processes_after_quiesce": 0,
                    "relay_threads_after_join": 1,
                    "job_active_processes_query_error": "OSError",
                    "ignored_secret": "do-not-keep",
                }
            ),
            {
                "job_active_processes_after_quiesce": 0,
                "relay_threads_after_join": 1,
                "job_active_processes_query_error": "OSError",
            },
        )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            readonly = root / "readonly"
            workspace.mkdir()
            readonly.mkdir()
            setup = WindowsSandboxSetupRequest(
                installation_root=root / "installation",
                read_roots=(workspace, readonly),
                writable_roots=(readonly,),
                sensitive_read_paths=(),
            )
            with self.assertRaisesRegex(SandboxError, "prepared write authority"):
                validate_windows_setup_scope(_request(workspace), setup)
            with self.assertRaisesRegex(SandboxError, "not canonical"):
                validate_windows_setup_scope(_request(workspace), object())  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
