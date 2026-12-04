"""Windows native sandbox runtime adapter for W3 workloads and W4 PTY sessions.

The adapter owns only runtime orchestration.  W2 remains the authority for
setup/repair and persistent state.  A spawn is rejected unless W2 reports
``READY``; no runtime path performs UAC, Firewall mutation, or ACL repair.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

from neuro_code.application.ports.sandbox import (
    LocalProcessEnvironmentPolicy,
    LocalProcessLifecycleCapability,
    LocalProcessNetworkPolicy,
    LocalProcessOutput,
    LocalProcessPurpose,
    LocalProcessSandbox,
    LocalProcessSecurityCapabilities,
    LocalProcessStdioMode,
    OwnedLocalProcess,
    SandboxedProcessRequest,
    lifecycle_capability_satisfies,
    security_capability_satisfies,
)
from neuro_code.application.ports.windows_sandbox import (
    WindowsSandboxIdentityKind,
    WindowsSandboxSetupAuthority,
    WindowsSandboxSetupRequest,
    WindowsSandboxSetupState,
)
from neuro_code.domain.sandbox.models import SandboxProfile
from neuro_code.domain.terminal.models import TerminalSignal, TerminalSize
from neuro_code.infrastructure.sandbox.windows_native_runner import (
    RunnerLaunch,
    WindowsNamedPipeReader,
    WindowsNamedPipeServer,
    WindowsNamedPipeWriter,
    _WindowsNamedPipeDirection,
    close_runner_process,
    current_user_sid,
    launch_runner,
    observe_process_id,
)
from neuro_code.infrastructure.sandbox.windows_native_runtime_logic import (
    WindowsRuntimeIdentity,
    WindowsTrustedRunnerProvenance,
    _bounded_lifecycle_diagnostic,
    _default_setup_request,
    _is_within,
    _required_capabilities,
    _validated_child_token_attestation,
    _WindowsNativeDesktopMode,
    build_windows_child_environment,
    build_windows_runner_environment,
    validate_windows_setup_scope,
)
from neuro_code.infrastructure.sandbox.windows_native_runtime_protocol import (
    PROTOCOL_VERSION,
    RuntimeChannel,
    RuntimeFrame,
    RuntimeFrameDecoder,
    RuntimeFrameType,
    decode_json,
    encode_frame,
    encode_json,
    validate_channel_frame,
)
from neuro_code.infrastructure.sandbox.windows_sandbox_identity import (
    WINDOWS_NATIVE_SANDBOX_W3_CAPABILITIES,
)
from neuro_code.infrastructure.sandbox.windows_sandbox_persistence import (
    WindowsDpapiCredentialStore,
)
from neuro_code.infrastructure.sandbox.windows_sandbox_setup import (
    WindowsNativeSandboxSetupAuthority,
    _InstallationRecord,
)
from neuro_code.shared.async_utils import run_blocking
from neuro_code.shared.errors import SandboxError

if TYPE_CHECKING:
    from neuro_code.application.ports.terminal import (
        TerminalEofHandler,
        TerminalErrorHandler,
        TerminalOutputHandler,
        TerminalPlatformSession,
    )
    from neuro_code.domain.terminal.models import TerminalSize

_SUPPORTED_PURPOSES = frozenset(
    {
        LocalProcessPurpose.BASH,
        LocalProcessPurpose.BACKGROUND_BASH,
        LocalProcessPurpose.MCP_STDIO,
        LocalProcessPurpose.LSP_SERVER,
    }
)
_SUPPORTED_STDIO = frozenset(
    {
        LocalProcessStdioMode.CAPTURE,
        LocalProcessStdioMode.MERGED_CAPTURE,
        LocalProcessStdioMode.PROTOCOL,
    }
)


def _runtime_is_windows() -> bool:
    return os.name == "nt"


def _native_acceptance_stage(label: str) -> None:  # pragma: no cover - Windows acceptance tracing
    """Emit bounded setup/transport stages only in the focused native gate."""

    if (
        os.name == "nt"
        and os.environ.get("NEURO_CODE_RUN_NATIVE_WINDOWS_SANDBOX_ACCEPTANCE") == "1"
    ):
        print(f"W3_STAGE={label}", flush=True)


@dataclass(frozen=True, slots=True)
class WindowsRuntimeControllerTransport:
    """One-way controller-owned endpoints for one trusted runner."""

    control: WindowsNamedPipeWriter
    events: WindowsNamedPipeReader


class WindowsRuntimeIdentityProvider(Protocol):
    def resolve(
        self,
        request: WindowsSandboxSetupRequest,
        kind: WindowsSandboxIdentityKind,
    ) -> WindowsRuntimeIdentity: ...


class DpapiWindowsRuntimeIdentityProvider:
    """Read W2's DPAPI record without exposing credentials to callers."""

    def __init__(self, *, credential_store: object | None = None) -> None:
        self._credential_store = credential_store

    def resolve(
        self,
        request: WindowsSandboxSetupRequest,
        kind: WindowsSandboxIdentityKind,
    ) -> WindowsRuntimeIdentity:
        store = self._credential_store
        if store is None:
            store = WindowsDpapiCredentialStore(request.installation_root / "credentials.dpapi")
        try:
            encoded = cast(WindowsDpapiCredentialStore, store).load()
            if encoded is None:
                raise SandboxError("Windows sandbox runtime credentials are not provisioned")
            record = _InstallationRecord.decode(encoded)
            identity = next(item for item in record.identities if item.kind is kind)
            password = identity.password.decode("utf-8")
        except (SandboxError, UnicodeError, StopIteration) as error:
            raise SandboxError("Windows sandbox runtime identity is unavailable") from error
        return WindowsRuntimeIdentity(
            kind=kind,
            username=identity.username,
            password=password,
            user_sid=identity.user_sid,
            write_sid=record.write_sid,
        )


class WindowsNativeLocalProcessSandbox(LocalProcessSandbox):
    """Windows enabled-profile adapter for canonical process and PTY workloads."""

    def __init__(
        self,
        profile: SandboxProfile,
        workspace: Path,
        state_dir: Path,
        *,
        setup_authority: WindowsSandboxSetupAuthority | None = None,
        identity_provider: WindowsRuntimeIdentityProvider | None = None,
        setup_request_factory: Callable[[SandboxedProcessRequest], WindowsSandboxSetupRequest]
        | None = None,
        runner_launcher: Callable[..., RunnerLaunch] = launch_runner,
        pipe_server_factory: Callable[..., WindowsNamedPipeServer] = WindowsNamedPipeServer,
        _diagnostic_desktop_mode: _WindowsNativeDesktopMode = _WindowsNativeDesktopMode.PRIVATE_DESKTOP,
        # Capture-backed children follow the upstream Windows launch contract:
        # redirected stdio is inherited without CREATE_NO_WINDOW.  The private
        # desktop still keeps any console surface off the user's interactive
        # desktop, while this preserves runtimes (notably Windows PowerShell's
        # CLR bootstrap) that require normal console initialization.  PTY
        # requests always override this to False below.
        _diagnostic_create_no_window: bool = False,
    ) -> None:
        if not isinstance(profile, SandboxProfile) or not profile.enabled:
            raise ValueError("Windows native adapter requires an enabled sandbox profile")
        if not isinstance(workspace, Path) or not workspace.is_absolute():
            raise ValueError("Windows native adapter workspace must be absolute")
        if not isinstance(state_dir, Path) or not state_dir.is_absolute():
            raise ValueError("Windows native adapter state_dir must be absolute")
        self._profile = profile
        self._workspace = workspace.expanduser().resolve(strict=False)
        self._state_dir = state_dir.expanduser().resolve(strict=False)
        self._setup_authority = setup_authority or WindowsNativeSandboxSetupAuthority()
        self._identity_provider = identity_provider or DpapiWindowsRuntimeIdentityProvider()
        self._setup_request_factory = setup_request_factory
        self._runner_launcher = runner_launcher
        self._pipe_server_factory = pipe_server_factory
        if not isinstance(_diagnostic_desktop_mode, _WindowsNativeDesktopMode):
            raise ValueError("Windows native diagnostic desktop mode is invalid")
        if not isinstance(_diagnostic_create_no_window, bool):
            raise ValueError("Windows native diagnostic console mode is invalid")
        self._diagnostic_desktop_mode = _diagnostic_desktop_mode
        self._diagnostic_create_no_window = _diagnostic_create_no_window

    @property
    def lifecycle_capability(self) -> LocalProcessLifecycleCapability:
        return LocalProcessLifecycleCapability.STRONG_DESCENDANT_OWNERSHIP

    @property
    def security_capabilities(self) -> LocalProcessSecurityCapabilities:
        """Capabilities provided by the concrete W3 runtime provider.

        Native acceptance and the required PR gate certify this provider
        contract.  W1/W2's foundation actual declaration remains fail-closed;
        the architecture target is not used to admit runtime requests.
        """

        return WINDOWS_NATIVE_SANDBOX_W3_CAPABILITIES

    def _setup_request(self, request: SandboxedProcessRequest) -> WindowsSandboxSetupRequest:
        if self._setup_request_factory is not None:
            return self._setup_request_factory(request)
        return _default_setup_request(
            state_dir=self._state_dir,
            filesystem_policy=request.filesystem_policy,
        )

    @staticmethod
    def _is_within(path: Path, roots: tuple[Path, ...]) -> bool:
        return _is_within(path, roots)

    @classmethod
    def _validate_setup_scope(
        cls,
        request: SandboxedProcessRequest,
        setup_request: WindowsSandboxSetupRequest,
    ) -> None:
        validate_windows_setup_scope(request, setup_request)

    def _validate(self, request: SandboxedProcessRequest) -> WindowsSandboxSetupRequest:
        if not _runtime_is_windows():
            raise SandboxError("Windows native sandbox is only available on Windows")
        if request.sandbox_profile is not self._profile:
            raise SandboxError("Windows native sandbox profile does not match the session")
        if request.purpose not in _SUPPORTED_PURPOSES:
            raise SandboxError(
                "Windows W3 supports only BASH, background Bash, MCP stdio, and LSP servers"
            )
        if request.stdio_mode not in _SUPPORTED_STDIO:
            raise SandboxError("Windows W3 does not provide an interactive PTY sandbox")
        if request.stdio_mode is LocalProcessStdioMode.PROTOCOL and request.uses_shell:
            raise SandboxError("protocol local processes require an argv-safe executable request")
        if not lifecycle_capability_satisfies(
            self.lifecycle_capability, request.lifecycle.required_capability
        ):
            raise SandboxError("Windows native runtime cannot satisfy the requested lifecycle")
        if not security_capability_satisfies(
            self.security_capabilities, _required_capabilities(self._profile)
        ):
            raise SandboxError("Windows native runtime security capabilities are insufficient")
        if (
            not request.filesystem_policy.private_home
            or not request.filesystem_policy.private_temporary_directory
        ):
            raise SandboxError(
                "Windows enabled profiles require private HOME and temporary storage"
            )
        setup_request = self._setup_request(request)
        if (
            setup_request.installation_root == self._workspace
            or setup_request.installation_root.is_relative_to(self._workspace)
        ):
            raise SandboxError("Windows setup state must remain outside the sandbox workspace")
        self._validate_setup_scope(request, setup_request)
        try:
            WindowsTrustedRunnerProvenance.resolve().assert_disjoint(setup_request.writable_roots)
        except SandboxError:
            raise
        except BaseException as error:
            raise SandboxError("trusted runner provenance is unavailable") from error
        try:
            snapshot = self._setup_authority.inspect(setup_request)
        except BaseException as error:
            raise SandboxError("Windows sandbox setup inspection failed closed") from error
        if snapshot.state is not WindowsSandboxSetupState.READY:
            raise SandboxError(
                "Windows sandbox setup is not READY; runtime never performs setup or UAC"
            )
        return setup_request

    @staticmethod
    def _runner_environment() -> dict[str, str]:
        return build_windows_runner_environment()

    @staticmethod
    def _child_environment(policy: LocalProcessEnvironmentPolicy) -> dict[str, str]:
        """Build the explicit final-child environment allowlist."""

        return build_windows_child_environment(policy)

    def _start_runner(
        self,
        request: SandboxedProcessRequest,
        identity: WindowsRuntimeIdentity,
        setup_request: WindowsSandboxSetupRequest,
        *,
        pty_size: TerminalSize | None = None,
    ) -> tuple[
        WindowsRuntimeControllerTransport,
        RunnerLaunch,
        RuntimeFrame,
        RuntimeFrameDecoder,
        tuple[RuntimeFrame, ...],
    ]:
        _native_acceptance_stage("identity_resolve_start")
        controller_sid = current_user_sid()
        control_server = self._pipe_server_factory(
            peer_sids=(controller_sid, identity.user_sid.value),
            direction=_WindowsNamedPipeDirection.OUTBOUND,
        )
        event_server = self._pipe_server_factory(
            peer_sids=(controller_sid, identity.user_sid.value),
            direction=_WindowsNamedPipeDirection.INBOUND,
        )
        _native_acceptance_stage("pipe_servers_ready")
        launch: RunnerLaunch | None = None
        control: WindowsNamedPipeWriter | None = None
        events: WindowsNamedPipeReader | None = None
        try:
            launch = self._runner_launcher(
                username=identity.username,
                password=identity.password,
                control_pipe_name=control_server.name,
                event_pipe_name=event_server.name,
                environment=self._runner_environment(),
            )
            _native_acceptance_stage("runner_launched")
            control_endpoint, event_endpoint = self._accept_runner_pipes(
                control_server,
                event_server,
                launch.process_handle,
            )
            _native_acceptance_stage("control_connected")
            _native_acceptance_stage("event_connected")
            if not isinstance(control_endpoint, WindowsNamedPipeWriter):
                raise SandboxError("Windows control pipe did not provide a writer endpoint")
            if not isinstance(event_endpoint, WindowsNamedPipeReader):
                raise SandboxError("Windows event pipe did not provide a reader endpoint")
            control, events = control_endpoint, event_endpoint
            control_server.close()
            event_server.close()
            payload: dict[str, object] = {
                "version": PROTOCOL_VERSION,
                "write_sid": identity.write_sid.value,
                # The managed local accounts may not have a loaded Windows
                # profile yet.  The runner uses this fixed W2 identity name
                # only as a fallback for the standard per-user profile root;
                # it is never derived from model-controlled request data.
                "profile_username": identity.username,
                "cwd": str(request.cwd),
                "environment": self._child_environment(request.environment_policy),
                "merge_output": request.stdio_mode is LocalProcessStdioMode.MERGED_CAPTURE,
                "pipe_stdin": request.stdio_mode is LocalProcessStdioMode.PROTOCOL,
                "stdio_mode": request.stdio_mode.value,
                # These fields are trusted adapter composition knobs for the
                # native acceptance probes only.  They are not part of the
                # model-facing request or any public sandbox configuration.
                "desktop_mode": self._diagnostic_desktop_mode.value,
                "create_no_window": self._diagnostic_create_no_window,
            }
            if pty_size is not None:
                if request.stdio_mode is not LocalProcessStdioMode.PTY:
                    raise SandboxError("Windows PTY candidate requires PTY stdio")
                payload.update(
                    {
                        "terminal_mode": "pty",
                        "columns": pty_size.columns,
                        "rows": pty_size.rows,
                        "create_no_window": False,
                    }
                )
            if request.uses_shell:
                payload["shell_command"] = request.shell_command
            else:
                payload["executable"] = request.executable
                payload["arguments"] = list(request.arguments)
            control.write(encode_frame(RuntimeFrameType.SPAWN_REQUEST, encode_json(payload)))
            _native_acceptance_stage("spawn_request_sent")
            decoder = RuntimeFrameDecoder()
            while True:
                data = events.read_for_runner(launch.process_handle)
                _native_acceptance_stage("event_read")
                if not data:
                    decoder.finish()
                    raise SandboxError("trusted Windows runner exited before SpawnReady")
                frames = decoder.feed(data)
                for index, frame in enumerate(frames):
                    validate_channel_frame(RuntimeChannel.EVENT, frame.kind)
                    if frame.kind is RuntimeFrameType.SPAWN_READY:
                        # A fast child can produce stdout and Exit before the
                        # controller's first pipe read completes.  Preserve
                        # every frame after SpawnReady for the owned-process
                        # reader instead of dropping coalesced data.
                        return (
                            WindowsRuntimeControllerTransport(control=control, events=events),
                            launch,
                            frame,
                            decoder,
                            frames[index + 1 :],
                        )
                    if frame.kind is RuntimeFrameType.ERROR:
                        # The runner deliberately sends only a bounded, safe
                        # operation/error diagnostic.  Preserve it here so a
                        # native acceptance failure identifies the rejected
                        # Win32 boundary instead of collapsing into a generic
                        # protocol error.  Credentials, command arguments,
                        # token contents, and paths are never included by the
                        # runner's error payload.
                        detail = ""
                        with contextlib.suppress(BaseException):
                            error_payload = decode_json(frame.payload)
                            if isinstance(error_payload, dict):
                                message = error_payload.get("message")
                                if isinstance(message, str) and message:
                                    detail = f": {message[:512]}"
                        raise SandboxError(
                            f"trusted Windows runner rejected the child request{detail}"
                        )
        except BaseException:
            control_server.close()
            event_server.close()
            if control is not None:
                control.close()
            if events is not None:
                events.close()
            if launch is not None:
                with contextlib.suppress(BaseException):
                    _terminate_runner_process(launch.process_handle)
                with contextlib.suppress(BaseException):
                    close_runner_process(launch.process_handle)
            raise

    @staticmethod
    def _accept_runner_pipes(
        control_server: WindowsNamedPipeServer,
        event_server: WindowsNamedPipeServer,
        runner_handle: int,
        *,
        timeout_seconds: float = 35.0,
    ) -> tuple[
        WindowsNamedPipeReader | WindowsNamedPipeWriter,
        WindowsNamedPipeReader | WindowsNamedPipeWriter,
    ]:
        """Accept both synchronous pipe clients without handshake ordering or busy-spin."""

        condition = threading.Condition()
        results: dict[str, WindowsNamedPipeReader | WindowsNamedPipeWriter] = {}
        failures: list[BaseException] = []

        def accept(label: str, server: WindowsNamedPipeServer) -> None:
            try:
                endpoint = server.accept_for_runner(runner_handle)
                _native_acceptance_stage(f"{label}_accept_returned")
                with condition:
                    results[label] = endpoint
                    condition.notify_all()
            except BaseException as error:
                _native_acceptance_stage(
                    f"{label}_accept_error:{type(error).__name__}:{str(error)[:160]}"
                )
                with condition:
                    failures.append(error)
                    condition.notify_all()

        threads = [
            threading.Thread(
                target=accept,
                args=("control", control_server),
                name="neuro-code-windows-control-accept",
                daemon=True,
            ),
            threading.Thread(
                target=accept,
                args=("event", event_server),
                name="neuro-code-windows-event-accept",
                daemon=True,
            ),
        ]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + timeout_seconds
        timed_out = False
        with condition:
            while len(results) < 2 and not failures:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    break
                condition.wait(timeout=min(0.05, remaining))
            first_failure = failures[0] if failures else None
            control_endpoint = results.get("control")
            event_endpoint = results.get("event")
        if timed_out:
            control_server.close()
            event_server.close()
            raise SandboxError("trusted Windows runner did not connect to both named pipes")
        if first_failure is not None:
            control_server.close()
            event_server.close()
            raise first_failure
        if control_endpoint is None or event_endpoint is None:
            raise SandboxError("trusted Windows named-pipe accept returned incomplete endpoints")
        return control_endpoint, event_endpoint

    async def spawn(self, request: SandboxedProcessRequest) -> OwnedLocalProcess:
        setup_request = self._validate(request)
        kind = (
            WindowsSandboxIdentityKind.OFFLINE
            if request.network_policy is LocalProcessNetworkPolicy.ISOLATED
            else WindowsSandboxIdentityKind.ONLINE
        )
        identity = self._identity_provider.resolve(setup_request, kind)
        _native_acceptance_stage("identity_resolved")
        transport, launch, ready, decoder, pending_frames = await run_blocking(
            self._start_runner, request, identity, setup_request
        )
        _native_acceptance_stage("start_runner_returned")
        payload = decode_json(ready.payload)
        if not isinstance(payload, dict) or payload.get("version") != PROTOCOL_VERSION:
            transport.control.close()
            transport.events.close()
            raise SandboxError("trusted Windows runner returned an invalid SpawnReady frame")
        pid = payload.get("pid")
        if not isinstance(pid, int) or pid <= 0:
            transport.control.close()
            transport.events.close()
            raise SandboxError("trusted Windows runner returned an invalid child PID")
        security_attestation = _validated_child_token_attestation(
            payload.get("security"),
            expected_write_sid=identity.write_sid,
            expected_user_sid=identity.user_sid.value,
        )
        return _WindowsNativeOwnedLocalProcess(
            transport=transport,
            runner=launch,
            pid=pid,
            request=request,
            decoder=decoder,
            initial_frames=pending_frames,
            security_attestation=security_attestation,
        )

    def spawn_terminal(
        self,
        request: SandboxedProcessRequest,
        *,
        size: TerminalSize,
        on_output: TerminalOutputHandler,
        on_eof: TerminalEofHandler,
        on_error: TerminalErrorHandler,
    ) -> TerminalPlatformSession:
        """Create the canonical Windows enabled-profile ConPTY session.

        The same validated implementation is used by the focused native
        acceptance gates and by the application terminal manager.  Runtime
        setup is deliberately inspection-only: a non-READY W2 state fails
        closed before identity resolution or final-child creation.
        """

        return self._spawn_terminal(
            request,
            size=size,
            on_output=on_output,
            on_eof=on_eof,
            on_error=on_error,
        )

    def _validate_terminal_request(
        self, request: SandboxedProcessRequest
    ) -> WindowsSandboxSetupRequest:
        """Validate one production Windows ConPTY request before launch."""

        if not _runtime_is_windows():
            raise SandboxError("Windows native sandbox is only available on Windows")
        if request.sandbox_profile is not self._profile:
            raise SandboxError("Windows native sandbox profile does not match the session")
        if request.purpose is not LocalProcessPurpose.INTERACTIVE_TERMINAL:
            raise SandboxError("Windows W4 requires interactive-terminal purpose")
        if request.stdio_mode is not LocalProcessStdioMode.PTY:
            raise SandboxError("Windows W4 requires PTY stdio")
        if request.uses_shell:
            raise SandboxError("Windows W4 requires an argv-safe executable")
        if not lifecycle_capability_satisfies(
            self.lifecycle_capability, request.lifecycle.required_capability
        ):
            raise SandboxError("Windows W4 cannot satisfy the requested lifecycle")
        if not security_capability_satisfies(
            self.security_capabilities, _required_capabilities(self._profile)
        ):
            raise SandboxError("Windows W4 security capabilities are insufficient")
        if (
            not request.filesystem_policy.private_home
            or not request.filesystem_policy.private_temporary_directory
        ):
            raise SandboxError(
                "Windows enabled profiles require private HOME and temporary storage"
            )
        setup_request = self._setup_request(request)
        if (
            setup_request.installation_root == self._workspace
            or setup_request.installation_root.is_relative_to(self._workspace)
        ):
            raise SandboxError("Windows setup state must remain outside the sandbox workspace")
        self._validate_setup_scope(request, setup_request)
        try:
            WindowsTrustedRunnerProvenance.resolve().assert_disjoint(setup_request.writable_roots)
        except SandboxError:
            raise
        except BaseException as error:
            raise SandboxError("trusted runner provenance is unavailable") from error
        try:
            snapshot = self._setup_authority.inspect(setup_request)
        except BaseException as error:
            raise SandboxError("Windows sandbox setup inspection failed closed") from error
        if snapshot.state is not WindowsSandboxSetupState.READY:
            raise SandboxError("Windows sandbox setup is not READY; W4 never performs setup")
        return setup_request

    def _spawn_terminal(
        self,
        request: SandboxedProcessRequest,
        *,
        size: TerminalSize,
        on_output: TerminalOutputHandler,
        on_eof: TerminalEofHandler,
        on_error: TerminalErrorHandler,
    ) -> TerminalPlatformSession:
        """Start one validated production Windows ConPTY session."""

        if not isinstance(size, TerminalSize):
            raise TypeError("size must be a TerminalSize")
        setup_request = self._validate_terminal_request(request)
        kind = (
            WindowsSandboxIdentityKind.OFFLINE
            if request.network_policy is LocalProcessNetworkPolicy.ISOLATED
            else WindowsSandboxIdentityKind.ONLINE
        )
        identity = self._identity_provider.resolve(setup_request, kind)
        transport, launch, ready, decoder, pending_frames = self._start_runner(
            request,
            identity,
            setup_request,
            pty_size=size,
        )
        payload = decode_json(ready.payload)
        if not isinstance(payload, dict) or payload.get("version") != PROTOCOL_VERSION:
            transport.control.close()
            transport.events.close()
            close_runner_process(launch.process_handle)
            raise SandboxError("trusted Windows runner returned an invalid SpawnReady frame")
        pid = payload.get("pid")
        if not isinstance(pid, int) or pid <= 0:
            transport.control.close()
            transport.events.close()
            close_runner_process(launch.process_handle)
            raise SandboxError("trusted Windows runner returned an invalid child PID")
        security_attestation = _validated_child_token_attestation(
            payload.get("security"),
            expected_write_sid=identity.write_sid,
            expected_user_sid=identity.user_sid.value,
        )
        return _WindowsNativePtySession(
            transport=transport,
            runner=launch,
            pid=pid,
            size=size,
            on_output=on_output,
            on_eof=on_eof,
            on_error=on_error,
            decoder=decoder,
            initial_frames=pending_frames,
            security_attestation=security_attestation,
        )


class _WindowsNativePtySession:
    """Controller-side projection of a Windows W4 PTY session."""

    def __init__(
        self,
        *,
        transport: WindowsRuntimeControllerTransport,
        runner: RunnerLaunch,
        pid: int,
        size: TerminalSize,
        on_output: TerminalOutputHandler,
        on_eof: TerminalEofHandler,
        on_error: TerminalErrorHandler,
        decoder: RuntimeFrameDecoder,
        initial_frames: tuple[RuntimeFrame, ...],
        security_attestation: dict[str, object],
    ) -> None:
        self._control = transport.control
        self._events = transport.events
        self._runner = runner
        self._runner_handle: int | None = runner.process_handle
        self._runner_lock = threading.RLock()
        self._pid = pid
        self._size = size
        self._on_output = on_output
        self._on_eof = on_eof
        self._on_error = on_error
        self._decoder = decoder
        self._initial_frames = initial_frames
        self._security_attestation = dict(security_attestation)
        self._returncode: int | None = None
        self._error: BaseException | None = None
        self._done = threading.Event()
        self._closed = False
        self._eof_sent = False
        self._diagnostic: dict[str, object] | None = None
        self._termination_observation: dict[str, object] | None = None
        self._controller_forced_runner_termination = False
        self._write_lock = threading.Lock()
        self._reader = threading.Thread(
            target=self._read_frames,
            name=f"neuro-code-windows-pty-{pid}",
            daemon=True,
        )
        self._reader.start()

    @property
    def process_id(self) -> int:
        return self._pid

    @property
    def lifecycle_capability(self) -> LocalProcessLifecycleCapability:
        return LocalProcessLifecycleCapability.STRONG_DESCENDANT_OWNERSHIP

    @property
    def size(self) -> TerminalSize:
        return self._size

    def _read_frames(self) -> None:
        try:
            for frame in self._initial_frames:
                self._handle_frame(frame)
                if frame.kind is RuntimeFrameType.EXIT:
                    return
            self._initial_frames = ()
            while True:
                data = self._events.read()
                if not data:
                    self._decoder.finish()
                    if self._returncode is None:
                        raise SandboxError("trusted Windows PTY runner disconnected before Exit")
                    return
                for frame in self._decoder.feed(data):
                    validate_channel_frame(RuntimeChannel.EVENT, frame.kind)
                    self._handle_frame(frame)
                    if frame.kind is RuntimeFrameType.EXIT:
                        return
        except BaseException as error:
            self._error = error
            if not self._closed:
                with contextlib.suppress(BaseException):
                    self._on_error(error)
        finally:
            with self._write_lock:
                self._closed = True
                self._control.close()
            wait_runner = getattr(self._events, "wait_process", None)
            runner_result: dict[str, object] = {"state": "NOT_OBSERVED"}
            runner_wait_error: str | None = None
            runner_forced_termination = False
            with self._runner_lock:
                runner_handle = self._runner_handle
                if runner_handle is not None and callable(wait_runner) and os.name == "nt":
                    try:
                        result = wait_runner(
                            runner_handle,
                            timeout_seconds=2.0,
                            active_state="RUNNER_STILL_ACTIVE",
                            exited_state="RUNNER_EXITED",
                        )
                        if isinstance(result, dict):
                            runner_result = {
                                key: value
                                for key, value in result.items()
                                if key in {"state", "exit_code", "wait_error"}
                            }
                        if (
                            isinstance(result, dict)
                            and result.get("state") == "RUNNER_STILL_ACTIVE"
                        ):
                            runner_forced_termination = True
                            _terminate_runner_process(runner_handle)
                            result = wait_runner(
                                runner_handle,
                                timeout_seconds=1.0,
                                active_state="RUNNER_STILL_ACTIVE",
                                exited_state="RUNNER_EXITED",
                            )
                            if isinstance(result, dict):
                                runner_result = {
                                    key: value
                                    for key, value in result.items()
                                    if key in {"state", "exit_code", "wait_error"}
                                }
                    except BaseException as error:
                        runner_wait_error = type(error).__name__
                        runner_result = {"state": "WAIT_FAILED"}
                self._runner_handle = None
                if runner_handle is not None:
                    with contextlib.suppress(BaseException):
                        close_runner_process(runner_handle)
            self._diagnostic = {
                "runner": runner_result,
                "runner_state": runner_result.get("state"),
                "runner_exit_code": runner_result.get("exit_code"),
                "runner_forced_termination": runner_forced_termination,
                "controller_forced_runner_termination": (
                    self._controller_forced_runner_termination
                ),
                "runner_wait_error": runner_wait_error,
                "termination_observation": self._termination_observation,
                "security_attestation": dict(self._security_attestation),
            }
            self._events.close()
            self._done.set()

    def diagnostic_snapshot(self) -> dict[str, object]:
        """Return bounded PTY lifecycle evidence for focused native acceptance."""

        diagnostic = dict(self._diagnostic or {})
        diagnostic.setdefault("runner_state", None)
        diagnostic.setdefault("runner_exit_code", None)
        diagnostic.setdefault("runner_forced_termination", False)
        diagnostic.setdefault("controller_forced_runner_termination", False)
        diagnostic.setdefault("runner_wait_error", None)
        diagnostic.setdefault("termination_observation", self._termination_observation)
        diagnostic["child_exit_code"] = self._returncode
        diagnostic["security_attestation"] = dict(self._security_attestation)
        return diagnostic

    def _handle_frame(self, frame: RuntimeFrame) -> None:
        if frame.kind is RuntimeFrameType.PTY_OUTPUT:
            self._on_output(frame.payload)
            return
        if frame.kind is RuntimeFrameType.EXIT:
            payload = decode_json(frame.payload)
            if not isinstance(payload, dict) or not isinstance(payload.get("returncode"), int):
                raise SandboxError("Windows PTY Exit frame is invalid")
            self._returncode = int(payload["returncode"])
            termination_observation = payload.get("termination_observation")
            bounded_lifecycle = _bounded_lifecycle_diagnostic(payload.get("lifecycle"))
            if isinstance(termination_observation, dict):
                bounded: dict[str, object] = {}
                for key in ("state", "exit_code", "wait_error"):
                    value = termination_observation.get(key)
                    if (key == "state" and isinstance(value, str) and len(value) <= 64) or (
                        key in {"exit_code", "wait_error"} and isinstance(value, int)
                    ):
                        bounded[key] = value
                self._termination_observation = bounded or None
            if bounded_lifecycle:
                self._termination_observation = {
                    **(self._termination_observation or {}),
                    "lifecycle": bounded_lifecycle,
                }
            if not self._eof_sent:
                self._eof_sent = True
                self._on_eof()
            return
        if frame.kind is RuntimeFrameType.ERROR:
            payload = decode_json(frame.payload)
            if not isinstance(payload, dict):
                raise SandboxError("trusted Windows PTY runner reported an invalid error")
            bounded_lifecycle = _bounded_lifecycle_diagnostic(payload.get("lifecycle"))
            self._diagnostic = {
                "pipe": "EVENT_PIPE_BROKEN",
                "runner": {"state": "RUNNER_EXITED"},
                "child": payload.get("child"),
                "lifecycle": bounded_lifecycle,
                "security_attestation": dict(self._security_attestation),
            }
            message = payload.get("message")
            detail = message[:512] if isinstance(message, str) and message else "runtime error"
            raise SandboxError(f"trusted Windows PTY runner reported a runtime error: {detail}")
        raise SandboxError("Windows PTY event frame is invalid")

    def write(self, data: bytes) -> None:
        if not isinstance(data, bytes):
            raise TypeError("terminal input data must be bytes")
        if not data:
            return
        with self._write_lock:
            if self._closed:
                raise RuntimeError("Windows PTY session is closed")
            self._control.write(encode_frame(RuntimeFrameType.STDIN, data))

    def resize(self, size: TerminalSize) -> None:
        if not isinstance(size, TerminalSize):
            raise TypeError("size must be a TerminalSize")
        with self._write_lock:
            if self._closed:
                raise RuntimeError("Windows PTY session is closed")
            self._control.write(
                encode_frame(
                    RuntimeFrameType.RESIZE,
                    encode_json(
                        {
                            "version": PROTOCOL_VERSION,
                            "columns": size.columns,
                            "rows": size.rows,
                        }
                    ),
                )
            )
            self._size = size

    def send_signal(self, signal: TerminalSignal) -> None:
        if not isinstance(signal, TerminalSignal):
            raise TypeError("signal must be a TerminalSignal")
        if signal is TerminalSignal.INTERRUPT:
            self.write(b"\x03")
            return
        with self._write_lock:
            if self._closed:
                return
            self._control.write(encode_frame(RuntimeFrameType.TERMINATE))

    def poll_exit(self) -> int | None:
        return self._returncode

    def close(self) -> None:
        if not self._closed:
            with contextlib.suppress(BaseException):
                self.send_signal(TerminalSignal.TERMINATE)
            if not self._done.wait(5.0):
                self._controller_forced_runner_termination = True
                with self._runner_lock:
                    if self._runner_handle is not None:
                        _terminate_runner_process(self._runner_handle)
                with self._write_lock:
                    self._closed = True
                    self._control.close()
                self._events.close()
                self._done.wait(2.0)
        else:
            # The reader marks the session closed before it performs the
            # bounded runner wait.  Give that cleanup a chance to publish the
            # natural-exit diagnostic before returning to an acceptance caller.
            self._done.wait(3.0)
        self._reader.join(timeout=1.0)


class _WindowsNativeOwnedLocalProcess(OwnedLocalProcess):
    def __init__(
        self,
        *,
        transport: WindowsRuntimeControllerTransport,
        runner: RunnerLaunch,
        pid: int,
        request: SandboxedProcessRequest,
        decoder: RuntimeFrameDecoder | None = None,
        initial_frames: tuple[RuntimeFrame, ...] = (),
        security_attestation: dict[str, object] | None = None,
    ) -> None:
        self._control = transport.control
        self._events = transport.events
        self._runner = runner
        self._runner_handle: int | None = runner.process_handle
        self._runner_lock = threading.RLock()
        self._request = request
        self._loop = asyncio.get_running_loop()
        self._stdout = asyncio.StreamReader()
        self._stderr = (
            None
            if request.stdio_mode is LocalProcessStdioMode.MERGED_CAPTURE
            else asyncio.StreamReader()
        )
        self._returncode: int | None = None
        self._error: BaseException | None = None
        self._done = asyncio.Event()
        self._stdin_lock = asyncio.Lock()
        self._closed = False
        self._force_closed = False
        self._diagnostic: dict[str, object] | None = None
        self._cleanup_error: str | None = None
        self._decoder = decoder or RuntimeFrameDecoder()
        self._initial_frames = initial_frames
        self._security_attestation = dict(security_attestation or {})
        self._reader = threading.Thread(
            target=self._read_frames,
            name=f"neuro-code-windows-runtime-{pid}",
            daemon=True,
        )
        self._reader.start()
        self._process_id = pid

    @property
    def process_id(self) -> int:
        return self._process_id

    @property
    def lifecycle_capability(self) -> LocalProcessLifecycleCapability:
        return LocalProcessLifecycleCapability.STRONG_DESCENDANT_OWNERSHIP

    @property
    def stdout(self) -> LocalProcessOutput | None:
        return self._stdout

    @property
    def stderr(self) -> LocalProcessOutput | None:
        return self._stderr

    @property
    def returncode(self) -> int | None:
        return self._returncode

    def _read_frames(self) -> None:
        try:
            for frame in self._initial_frames:
                self._handle_frame(frame)
                if frame.kind is RuntimeFrameType.EXIT:
                    return
            self._initial_frames = ()
            while True:
                data = self._events.read()
                if not data:
                    if self._returncode is None:
                        self._diagnostic = self._pipe_eof_diagnostic()
                        with contextlib.suppress(BaseException):
                            self._decoder.finish()
                        raise SandboxError(
                            "trusted Windows runner disconnected before Exit "
                            + json.dumps(self._diagnostic, sort_keys=True)
                        )
                    self._decoder.finish()
                    break
                for frame in self._decoder.feed(data):
                    self._handle_frame(frame)
                    if frame.kind is RuntimeFrameType.EXIT:
                        return
        except BaseException as error:
            if not self._force_closed:
                self._error = error
                self._call(self._stdout.set_exception, error)
                if self._stderr is not None:
                    self._call(self._stderr.set_exception, error)
        finally:
            self._closed = True
            # Exit is an event from runner to controller.  Closing control
            # first is what releases the runner's blocking control ReadFile;
            # only after its bounded final wait do we close the event reader.
            self._control.close()
            runner_final: dict[str, object] | None = None
            with self._runner_lock:
                runner_handle = self._runner_handle
                if runner_handle is not None and os.name == "nt":
                    wait_runner = getattr(self._events, "wait_process", None)
                    if callable(wait_runner):
                        with contextlib.suppress(BaseException):
                            runner_final = wait_runner(
                                runner_handle,
                                timeout_seconds=2.0,
                                active_state="RUNNER_STILL_ACTIVE",
                                exited_state="RUNNER_EXITED",
                            )
                            if (
                                isinstance(runner_final, dict)
                                and runner_final.get("state") == "RUNNER_STILL_ACTIVE"
                            ):
                                _terminate_runner_process(runner_handle)
                                runner_final = wait_runner(
                                    runner_handle,
                                    timeout_seconds=1.0,
                                    active_state="RUNNER_STILL_ACTIVE",
                                    exited_state="RUNNER_EXITED",
                                )
                self._runner_handle = None
                if runner_handle is not None:
                    with contextlib.suppress(BaseException):
                        close_runner_process(runner_handle)
            if runner_final is not None:
                diagnostic = dict(self._diagnostic or {})
                diagnostic["runner"] = runner_final
                diagnostic["control_pipe"] = "CLOSED_AFTER_EXIT"
                diagnostic["event_pipe"] = "CLOSED_AFTER_RUNNER_EXIT"
                self._diagnostic = diagnostic
            self._events.close()
            self._call(self._done.set)

    def _observe_runner_locked(self) -> dict[str, object]:
        with self._runner_lock:
            runner_handle = self._runner_handle
            if runner_handle is None:
                return {"state": "WAIT_FAILED", "wait_error": "HANDLE_CLOSED"}
            return self._events.observe_process(
                runner_handle,
                active_state="RUNNER_STILL_ACTIVE",
                exited_state="RUNNER_EXITED",
            )

    def _pipe_eof_diagnostic(self) -> dict[str, object]:
        return {
            "pipe": "EVENT_PIPE_BROKEN",
            "pipe_error": self._events.last_read_error,
            "runner": self._observe_runner_locked(),
            "child": observe_process_id(self._process_id),
            "security_attestation": dict(self._security_attestation),
        }

    def diagnostic_snapshot(self) -> dict[str, object] | None:
        """Return the last safe native lifecycle diagnostic, if available."""

        if self._diagnostic is not None:
            return dict(self._diagnostic)
        runner: dict[str, object] | None = None
        with contextlib.suppress(BaseException):
            runner = self._observe_runner_locked()
        if runner is None:
            runner = {"state": "WAIT_FAILED", "wait_error": "HANDLE_CLOSED"}
        return {
            "pipe": "EVENT_PIPE_BROKEN" if self._closed and self._returncode is None else None,
            "runner": runner,
            "child": observe_process_id(self._process_id),
            "security_attestation": dict(self._security_attestation),
            "cleanup_error": self._cleanup_error,
        }

    def _handle_frame(self, frame: RuntimeFrame) -> None:
        if frame.kind is RuntimeFrameType.STDOUT:
            self._call(self._stdout.feed_data, frame.payload)
        elif frame.kind is RuntimeFrameType.STDERR:
            if self._stderr is not None:
                self._call(self._stderr.feed_data, frame.payload)
        elif frame.kind is RuntimeFrameType.PTY_OUTPUT:
            raise SandboxError("Windows W3 process received a PTY output frame")
        elif frame.kind is RuntimeFrameType.EXIT:
            payload = decode_json(frame.payload)
            if not isinstance(payload, dict) or not isinstance(payload.get("returncode"), int):
                raise SandboxError("Windows runtime Exit frame is invalid")
            self._returncode = int(payload["returncode"])
            child_diagnostic = payload.get("child")
            termination_observation = payload.get("termination_observation")
            bounded_lifecycle = _bounded_lifecycle_diagnostic(payload.get("lifecycle"))
            if (
                isinstance(child_diagnostic, dict)
                or isinstance(termination_observation, dict)
                or bounded_lifecycle
            ):
                self._diagnostic = {
                    "pipe": None,
                    "child": child_diagnostic,
                    "termination_observation": termination_observation,
                    "lifecycle": bounded_lifecycle,
                    "security_attestation": dict(self._security_attestation),
                }
            self._call(self._stdout.feed_eof)
            if self._stderr is not None:
                self._call(self._stderr.feed_eof)
        elif frame.kind is RuntimeFrameType.ERROR:
            payload = decode_json(frame.payload)
            if not isinstance(payload, dict):
                raise SandboxError("trusted Windows runner reported a runtime error")
            self._diagnostic = {
                "pipe": "EVENT_PIPE_BROKEN",
                "runner": {"state": "RUNNER_EXITED"},
                "child": payload.get("child"),
                "lifecycle": _bounded_lifecycle_diagnostic(payload.get("lifecycle")),
                "security_attestation": dict(self._security_attestation),
            }
            message = payload.get("message")
            detail = message[:512] if isinstance(message, str) and message else "runtime error"
            raise SandboxError(f"trusted Windows runner reported a runtime error: {detail}")

    def _call(self, callback: Callable[..., object], *args: object) -> None:
        with contextlib.suppress(RuntimeError):
            self._loop.call_soon_threadsafe(callback, *args)

    async def write_stdin(self, data: bytes) -> None:
        if not isinstance(data, bytes):
            raise TypeError("process stdin data must be bytes")
        if not data:
            return
        async with self._stdin_lock:
            if self._closed:
                raise RuntimeError("Windows runtime process is closed")
            await run_blocking(
                self._control.write,
                encode_frame(RuntimeFrameType.STDIN, data),
            )

    async def close_stdin(self) -> None:
        async with self._stdin_lock:
            if self._closed:
                return
            await run_blocking(
                self._control.write,
                encode_frame(RuntimeFrameType.CLOSE_STDIN),
            )

    async def wait(self) -> int:
        await self._done.wait()
        if self._error is not None:
            raise self._error
        if self._returncode is None:
            raise SandboxError("Windows runtime ended without an exit code")
        return self._returncode

    async def terminate(self, *, grace_seconds: float | None = None) -> None:
        if self._returncode is not None:
            return
        timeout = (
            self._request.lifecycle.termination_grace_seconds
            if grace_seconds is None
            else grace_seconds
        )
        # A synchronous named-pipe write can remain in a native ReadFile/WriteFile
        # call after the remote runner has stopped servicing the pipe.  Shield
        # the executor task so its cancellation cannot hold the event loop, then
        # use the runner's Job Object as the bounded force boundary below.
        send_task = asyncio.create_task(
            run_blocking(self._control.write, encode_frame(RuntimeFrameType.TERMINATE))
        )
        try:
            await asyncio.wait_for(asyncio.shield(send_task), timeout=max(0.1, timeout))
        except BaseException:
            pass
        finally:
            self._consume_send_task(send_task)
        try:
            await asyncio.wait_for(
                self.wait(), timeout=timeout + self._request.lifecycle.force_wait_seconds
            )
        except (TimeoutError, SandboxError):
            self._diagnostic = self.diagnostic_snapshot()
            with self._runner_lock:
                if self._runner_handle is not None:
                    _terminate_runner_process(self._runner_handle)
            self._events.close()
            self._control.close()
            try:
                await asyncio.wait_for(self.wait(), timeout=2.0)
            except (TimeoutError, SandboxError) as error:
                self._force_close(error)

    def _consume_send_task(self, task: asyncio.Task[object]) -> None:
        if not task.done():
            task.add_done_callback(self._consume_send_task)
            return
        try:
            task.result()
        except BaseException as error:
            self._cleanup_error = str(error)[:256]
            if self._diagnostic is not None:
                self._diagnostic["cleanup_error"] = self._cleanup_error
        else:
            self._cleanup_error = None

    def _force_close(self, error: BaseException | None = None) -> None:
        """Bound controller cancellation if a native pipe reader is stuck."""

        if self._done.is_set():
            return
        self._force_closed = True
        self._returncode = 1
        self._error = error
        self._closed = True
        self._call(self._stdout.feed_eof)
        if self._stderr is not None:
            self._call(self._stderr.feed_eof)
        self._events.close()
        self._control.close()
        self._call(self._done.set)


def _terminate_runner_process(handle: int) -> None:  # pragma: no cover - Windows native FFI
    if os.name != "nt":
        return
    loader = getattr(__import__("ctypes"), "WinDLL", None)
    if loader is None:
        return
    kernel32 = loader("kernel32.dll", use_last_error=True)
    terminate = kernel32.TerminateProcess
    terminate.argtypes = [__import__("ctypes").c_void_p, __import__("ctypes").c_uint32]
    terminate.restype = __import__("ctypes").c_int32
    terminate(handle, 1)


__all__ = [
    "DpapiWindowsRuntimeIdentityProvider",
    "WindowsNativeLocalProcessSandbox",
    "WindowsRuntimeControllerTransport",
    "WindowsRuntimeIdentity",
    "WindowsRuntimeIdentityProvider",
]
