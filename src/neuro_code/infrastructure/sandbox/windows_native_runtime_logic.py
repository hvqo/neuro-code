"""Pure cross-platform policy, command-line, environment, and state logic for the Windows native sandbox.

This module intentionally contains no Win32 FFI calls so that every security
invariant (SID policy, explicit ``lpApplicationName`` resolution, ``cmd.exe``
quoting, case-insensitive environment deduplication, token attestation, setup
scope validation, and runner EOF classification) is tested and coverage-gated
on all platforms.
"""

from __future__ import annotations

import enum
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from neuro_code.application.ports.sandbox import (
    LocalProcessEnvironmentPolicy,
    LocalProcessFilesystemPolicy,
    LocalProcessSecurityCapabilities,
    LocalProcessSecurityStrength,
    LocalWorkspaceAccessMode,
    SandboxedProcessRequest,
)
from neuro_code.application.ports.windows_sandbox import (
    WindowsSandboxIdentityKind,
    WindowsSandboxSetupRequest,
)
from neuro_code.domain.sandbox.models import SandboxProfile
from neuro_code.infrastructure.sandbox.windows_sandbox_accounts import WindowsAccountSid
from neuro_code.infrastructure.sandbox.windows_sandbox_identity import SyntheticWindowsSid
from neuro_code.shared.errors import SandboxError

WORLD_SID = "S-1-1-0"
COORD_MAX = (1 << 15) - 1

RUNNER_ENVIRONMENT_KEYS = frozenset({"SystemRoot", "SystemDrive", "PATH", "PATHEXT"})
WINDOWS_CHILD_CORE_ENVIRONMENT = frozenset(
    {
        "COMSPEC",
        "WINDIR",
        "USERNAME",
        "USERDOMAIN",
        "HOMEDRIVE",
        "HOMEPATH",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "PROGRAMW6432",
        "COMMONPROGRAMFILES",
        "COMMONPROGRAMFILES(X86)",
        "COMMONPROGRAMW6432",
        "PROGRAMDATA",
        "ALLUSERSPROFILE",
        "PUBLIC",
        "OS",
        "PSMODULEPATH",
        "PSHOME",
        "LOCALAPPDATA",
        "APPDATA",
        "POWERSHELL",
        "PWSH",
    }
)
_WINDOWS_SID_TEXT = re.compile(r"^S-1-(?:\d+)(?:-\d+)+$")
_WINDOWS_LOGON_SID_TEXT = re.compile(r"^S-1-5-5-\d+-\d+$")
_WINDOWS_ABSOLUTE_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_WINDOWS_DRIVE_RELATIVE_RE = re.compile(r"^[A-Za-z]:(?![\\/])")
_DEFAULT_PATHEXT = (".COM", ".EXE", ".BAT", ".CMD")


@dataclass(frozen=True, slots=True)
class RunnerLaunch:
    """Process handle owned by the controller until runner shutdown."""

    process_handle: int
    process_id: int
    thread_handle: int | None = None


class _WindowsNativeDesktopMode(enum.StrEnum):
    """Internal diagnostic launch surface; never exposed to requests."""

    PRIVATE_DESKTOP = "private"
    INHERIT_DESKTOP = "inherit"


@dataclass(frozen=True, slots=True)
class WindowsChildSidPolicy:
    """Exact SID sets applied to one restricted Windows sandbox child.

    ``restricting_sids`` keeps ``WORLD_SID`` so Windows' second access check
    remains compatible with standard runtime objects while workspace write
    ACLs only authorize ``write_sid``.  ``default_dacl_sids`` and
    ``private_desktop_sids`` intentionally exclude ``WORLD_SID`` so an offline
    sandbox process can never open or inject into an online sandbox process
    (or vice versa) through ``TokenDefaultDacl`` or the private desktop.
    """

    restricting_sids: tuple[str, ...]
    default_dacl_sids: tuple[str, ...]
    private_desktop_sids: tuple[str, ...]


def build_windows_child_sid_policy(
    *,
    write_sid: SyntheticWindowsSid,
    runner_sid: str,
    runner_logon_sid: str,
) -> WindowsChildSidPolicy:
    """Construct the exact restricting, default-DACL, and private-desktop SIDs."""

    if not isinstance(write_sid, SyntheticWindowsSid):
        raise TypeError("write_sid must be a SyntheticWindowsSid")
    validated_runner_sid = _validated_text(runner_sid, "runner SID")
    validated_logon_sid = _validated_text(runner_logon_sid, "runner logon SID")
    if _WINDOWS_SID_TEXT.fullmatch(validated_runner_sid) is None:
        raise SandboxError("Windows runtime runner SID is invalid")
    if _WINDOWS_SID_TEXT.fullmatch(validated_logon_sid) is None:
        raise SandboxError("Windows runtime logon SID is invalid")
    return WindowsChildSidPolicy(
        restricting_sids=(
            write_sid.value,
            validated_runner_sid,
            validated_logon_sid,
            WORLD_SID,
        ),
        default_dacl_sids=(
            validated_runner_sid,
            validated_logon_sid,
            write_sid.value,
        ),
        private_desktop_sids=(
            validated_runner_sid,
            validated_logon_sid,
            write_sid.value,
        ),
    )


def normalize_windows_environment(
    environment: Mapping[str, str],
    *,
    allow_drive_entries: bool = False,
) -> dict[str, str]:
    """Validate and case-insensitively deduplicate a Windows environment mapping.

    Windows environment variables are case-insensitive (``Path`` and ``PATH``
    are the same variable).  Later entries win so explicit overrides replace
    inherited entries cleanly instead of crashing child creation.
    """

    deduped: dict[str, tuple[str, str]] = {}
    for name, value in environment.items():
        if not isinstance(name, str) or not isinstance(value, str):
            raise TypeError("environment names and values must be strings")
        special_drive_name = allow_drive_entries and name.startswith("=") and "=" not in name[1:]
        if (
            not name
            or ("=" in name and not special_drive_name)
            or "\x00" in name
            or "\x00" in value
        ):
            raise ValueError("Windows runner environment contains an invalid value")
        deduped[name.casefold()] = (name, value)
    return {name: value for _, (name, value) in sorted(deduped.items(), key=lambda item: item[0])}


def build_windows_environment_block_text(
    environment: Mapping[str, str],
    *,
    allow_drive_entries: bool = False,
) -> str:
    """Build a sorted, case-insensitively deduplicated double-NUL Unicode block."""

    normalized = normalize_windows_environment(
        environment,
        allow_drive_entries=allow_drive_entries,
    )
    if not normalized:
        return "\x00\x00"
    return "".join(f"{name}={value}\x00" for name, value in normalized.items()) + "\x00"


def _validated_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise SandboxError(f"Windows runtime {label} is invalid")
    return value


def _valid_console_size(columns: object, rows: object) -> bool:
    return (
        isinstance(columns, int)
        and not isinstance(columns, bool)
        and isinstance(rows, int)
        and not isinstance(rows, bool)
        and 1 <= columns <= COORD_MAX
        and 1 <= rows <= COORD_MAX
    )


def format_cmd_shell_command_line(shell_executable: str, command: str) -> str:
    """Format a ``cmd.exe /d /s /c`` command line using cmd.exe quoting rules.

    Unlike MSVC CRT ``subprocess.list2cmdline``, ``cmd.exe`` does not unescape
    ``\\"``.  With ``/s /c "..."``, ``cmd.exe`` strips only the outermost
    leading and trailing double quotes and preserves internal quotes verbatim.
    """

    validated_shell = _validated_text(shell_executable, "shell executable")
    if '"' in validated_shell:
        raise SandboxError("Windows runtime shell executable must not contain quotes")
    validated_command = _validated_text(command, "shell command")
    if "\r" in validated_command or "\n" in validated_command:
        raise SandboxError("Windows runtime shell command must not contain raw newlines")
    return f'"{validated_shell}" /d /s /c "{validated_command}"'


def _is_windows_absolute(path_text: str) -> bool:
    return (
        bool(_WINDOWS_ABSOLUTE_DRIVE_RE.match(path_text))
        or path_text.startswith(("\\\\", "//"))
        or Path(path_text).is_absolute()
    )


def _lookup_env_case_insensitive(environment: Mapping[str, str], target: str) -> str | None:
    folded = target.casefold()
    found: str | None = None
    for name, value in environment.items():
        if name.casefold() == folded:
            found = value
    return found


def resolve_windows_application_name(
    executable: str,
    environment: Mapping[str, str],
    *,
    cwd: Path | None = None,
) -> str:
    """Resolve an explicit ``lpApplicationName`` without searching model-writable CWD.

    Passing ``None`` as ``lpApplicationName`` to ``CreateProcessAsUserW`` lets
    Windows search the child's current working directory before ``PATH``.
    Bare executable names are therefore resolved exclusively from absolute
    directories in ``PATH`` (skipping ``.`` and relative entries).
    """

    validated = _validated_text(executable, "executable")
    if _WINDOWS_DRIVE_RELATIVE_RE.match(validated):
        raise SandboxError("Windows runtime executable must not be drive-relative")
    if _is_windows_absolute(validated):
        return validated
    if "/" in validated or "\\" in validated:
        if cwd is None:
            raise SandboxError("Windows runtime relative executable requires cwd")
        return str((cwd / validated).resolve(strict=False))

    raw_path = _lookup_env_case_insensitive(environment, "PATH") or ""
    raw_pathext = _lookup_env_case_insensitive(environment, "PATHEXT")
    extensions = (
        tuple(
            ext if ext.startswith(".") else f".{ext}"
            for ext in (part.strip() for part in raw_pathext.split(";"))
            if ext
        )
        if raw_pathext
        else _DEFAULT_PATHEXT
    )
    has_extension = bool(Path(validated).suffix)
    candidate_names: list[str] = []
    if has_extension:
        candidate_names.append(validated)
    for ext in extensions:
        candidate_names.append(f"{validated}{ext}")
    if not has_extension:
        candidate_names.append(validated)

    for raw_entry in raw_path.split(";"):
        entry = raw_entry.strip().strip('"')
        if not entry or entry in {".", ".\\"} or not _is_windows_absolute(entry):
            continue
        directory = Path(entry)
        for name in candidate_names:
            candidate = directory / name
            if candidate.is_file():
                return str(candidate)
    raise SandboxError(f"Windows runtime executable was not found on PATH: {validated}")


def build_windows_child_command(
    *,
    executable: object,
    arguments: object,
    shell_command: object,
    environment: Mapping[str, str],
    system_root: str | None,
    cwd: Path | None = None,
) -> tuple[str, str]:
    """Build explicit ``(lpApplicationName, lpCommandLine)`` for ``CreateProcessAsUserW``."""

    if shell_command is not None:
        command = _validated_text(shell_command, "shell command")
        root = _validated_text(system_root, "SystemRoot")
        shell = str(Path(root) / "System32" / "cmd.exe")
        return shell, format_cmd_shell_command_line(shell, command)
    raw_executable = _validated_text(executable, "executable")
    if not isinstance(arguments, list) or any(
        not isinstance(argument, str) or "\x00" in argument for argument in arguments
    ):
        raise SandboxError("Windows runtime child arguments are invalid")
    application_name = resolve_windows_application_name(
        raw_executable,
        environment,
        cwd=cwd,
    )
    command_line = subprocess.list2cmdline([application_name, *arguments])
    return application_name, command_line


class _ControlEofChild(Protocol):
    @property
    def event_failed(self) -> bool: ...

    @property
    def exit_sent(self) -> bool: ...

    @property
    def owned_scope_quiesced(self) -> bool: ...

    def fail_closed(self) -> None: ...


def _control_eof_is_harmless(child: _ControlEofChild) -> bool:
    """Classify control EOF from actual runner state, never elapsed time."""

    try:
        if child.event_failed:
            return False
        return child.exit_sent or child.owned_scope_quiesced
    except BaseException:
        return False


def _handle_control_eof(child: _ControlEofChild) -> bool:
    """Apply the state-based EOF contract and report clean runner shutdown."""

    if _control_eof_is_harmless(child):
        return True
    child.fail_closed()
    return False


def _validated_child_token_attestation(
    value: object,
    *,
    expected_write_sid: SyntheticWindowsSid,
    expected_user_sid: str | None = None,
) -> dict[str, object]:
    """Validate SpawnReady facts, including the complete restricting SID model."""

    if not isinstance(value, dict):
        raise SandboxError("Windows runner omitted final-child token attestation")
    user_sid = value.get("user_sid")
    restricted_sids = value.get("restricted_sids")
    is_restricted = value.get("is_restricted")
    change_notify = value.get("change_notify_privilege_enabled")
    unexpected = value.get("unexpected_enabled_privilege_count")
    if not isinstance(user_sid, str) or _WINDOWS_SID_TEXT.fullmatch(user_sid) is None:
        raise SandboxError("Windows runner returned an invalid final-child TokenUser")
    if expected_user_sid is not None and user_sid != expected_user_sid:
        raise SandboxError("Windows runner returned an unexpected final-child TokenUser")
    if (
        not isinstance(restricted_sids, list)
        or len(restricted_sids) > 64
        or any(
            not isinstance(sid, str) or _WINDOWS_SID_TEXT.fullmatch(sid) is None
            for sid in restricted_sids
        )
    ):
        raise SandboxError("Windows runner returned invalid final-child restricting SIDs")
    restricting = tuple(restricted_sids)
    if expected_user_sid is not None:
        if (
            len(restricting) != 4
            or restricting[0] != expected_write_sid.value
            or restricting[1] != expected_user_sid
            or not _WINDOWS_LOGON_SID_TEXT.fullmatch(restricting[2])
            or restricting[3] != WORLD_SID
        ):
            raise SandboxError("Windows runner returned an unexpected restricting SID set")
    elif restricting != (expected_write_sid.value,):
        raise SandboxError("Windows runner returned an unexpected restricting SID set")
    if type(is_restricted) is not bool or type(change_notify) is not bool:
        raise SandboxError("Windows runner returned invalid final-child token flags")
    if type(unexpected) is not int or unexpected < 0 or unexpected > 64:
        raise SandboxError("Windows runner returned invalid final-child privilege facts")
    return {
        "user_sid": user_sid,
        "is_restricted": is_restricted,
        "restricted_sids": restricting,
        "change_notify_privilege_enabled": change_notify,
        "unexpected_enabled_privilege_count": unexpected,
    }


def _bounded_lifecycle_diagnostic(value: object) -> dict[str, object] | None:
    """Project runner lifecycle facts without exposing native handles."""

    if not isinstance(value, dict):
        return None
    result: dict[str, object] = {}
    for key, item in value.items():
        if (
            key.startswith(("job_active_processes_", "relay_threads_"))
            and isinstance(item, int)
            and 0 <= item <= 1_000_000
        ) or (
            key == "job_active_processes_query_error" and isinstance(item, str) and len(item) <= 64
        ):
            result[key] = item
    return result or None


@dataclass(frozen=True, slots=True)
class WindowsRuntimeIdentity:
    """The minimum W2 facts needed to launch one child; password is transient."""

    kind: WindowsSandboxIdentityKind
    username: str
    password: str
    user_sid: WindowsAccountSid
    write_sid: SyntheticWindowsSid


@dataclass(frozen=True, slots=True)
class WindowsTrustedRunnerProvenance:
    """Resolved trusted runner code facts checked before child creation."""

    interpreter: Path
    package_root: Path
    runner_module: Path
    dependency_root: Path

    @staticmethod
    def _canonical(path: Path) -> Path:
        if not isinstance(path, Path) or not path.is_absolute():
            raise SandboxError("trusted runner provenance path is not absolute")
        try:
            resolved = path.expanduser().resolve(strict=False)
        except (OSError, RuntimeError) as error:
            raise SandboxError("trusted runner provenance path cannot be resolved") from error
        return Path(os.path.normcase(os.path.normpath(os.fspath(resolved))))

    @classmethod
    def resolve(cls) -> WindowsTrustedRunnerProvenance:
        runner_module = cls._canonical(Path(__file__).with_name("windows_native_runner.py"))
        package_root = cls._canonical(runner_module.parents[2])
        interpreter = cls._canonical(Path(sys.executable))
        dependency_root = package_root
        candidates = (interpreter, package_root, runner_module, dependency_root)
        if any(not candidate.exists() for candidate in candidates):
            raise SandboxError("trusted runner provenance is unavailable")
        if not runner_module.is_file() or not interpreter.is_file():
            raise SandboxError("trusted runner provenance is not backed by files")
        return cls(
            interpreter=interpreter,
            package_root=package_root,
            runner_module=runner_module,
            dependency_root=dependency_root,
        )

    @property
    def trusted_paths(self) -> tuple[Path, ...]:
        return (self.interpreter, self.package_root, self.runner_module, self.dependency_root)

    def assert_disjoint(self, writable_roots: tuple[Path, ...]) -> None:
        canonical_roots = tuple(self._canonical(root) for root in writable_roots)
        for trusted in self.trusted_paths:
            for writable in canonical_roots:
                try:
                    trusted.relative_to(writable)
                    overlaps = True
                except ValueError:
                    try:
                        writable.relative_to(trusted)
                        overlaps = True
                    except ValueError:
                        overlaps = False
                if overlaps:
                    raise SandboxError(
                        "trusted runner provenance overlaps model-writable authority"
                    )


def _required_capabilities(profile: SandboxProfile) -> LocalProcessSecurityCapabilities:
    if profile is SandboxProfile.WORKSPACE:
        return LocalProcessSecurityCapabilities(
            read_isolation=LocalProcessSecurityStrength.LIMITED,
            write_isolation=LocalProcessSecurityStrength.STRONG,
        )
    if profile is SandboxProfile.READ_ONLY:
        return LocalProcessSecurityCapabilities(
            read_isolation=LocalProcessSecurityStrength.LIMITED,
            write_isolation=LocalProcessSecurityStrength.STRONG,
            network_isolation=LocalProcessSecurityStrength.STRONG,
        )
    if profile is SandboxProfile.STRICT:
        return LocalProcessSecurityCapabilities(
            read_isolation=LocalProcessSecurityStrength.STRONG,
            write_isolation=LocalProcessSecurityStrength.STRONG,
            network_isolation=LocalProcessSecurityStrength.STRONG,
        )
    return LocalProcessSecurityCapabilities()


def _default_setup_request(
    *, state_dir: Path, filesystem_policy: LocalProcessFilesystemPolicy
) -> WindowsSandboxSetupRequest:
    roots = tuple(root.path for root in filesystem_policy.workspace_roots)
    writable = tuple(
        root.path for root in filesystem_policy.workspace_roots if root.mode.value == "read-write"
    )
    return WindowsSandboxSetupRequest(
        installation_root=(state_dir / "windows-sandbox").resolve(strict=False),
        read_roots=roots,
        writable_roots=writable,
        sensitive_read_paths=(),
    )


def _is_within(path: Path, roots: tuple[Path, ...]) -> bool:
    return any(path == root or path.is_relative_to(root) for root in roots)


def validate_windows_setup_scope(
    request: SandboxedProcessRequest,
    setup_request: WindowsSandboxSetupRequest,
) -> None:
    """Ensure runtime roots are covered by the prepared W2 authority."""

    if not isinstance(setup_request, WindowsSandboxSetupRequest):
        raise SandboxError("Windows sandbox setup request is not canonical")
    requested_roots = tuple(root.path for root in request.filesystem_policy.workspace_roots)
    if not all(_is_within(root, setup_request.read_roots) for root in requested_roots):
        raise SandboxError("Windows runtime root is outside the prepared read authority")
    writable_roots = tuple(
        root.path
        for root in request.filesystem_policy.workspace_roots
        if root.mode is LocalWorkspaceAccessMode.READ_WRITE
    )
    if not all(_is_within(root, setup_request.writable_roots) for root in writable_roots):
        raise SandboxError("Windows runtime writable root is outside the prepared write authority")
    if not _is_within(request.cwd, setup_request.read_roots):
        raise SandboxError("Windows runtime cwd is outside the prepared read authority")


def build_windows_runner_environment(
    host_environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Construct the minimal trusted runner process environment."""

    source = os.environ if host_environ is None else host_environ
    values: dict[str, str] = {}
    for canonical in RUNNER_ENVIRONMENT_KEYS:
        for name, value in source.items():
            if name.casefold() == canonical.casefold():
                values[canonical] = value
                break
    if "SystemRoot" not in values:
        raise SandboxError("trusted Windows runner requires SystemRoot")
    values["PYTHONNOUSERSITE"] = "1"
    values["PYTHONUTF8"] = "1"
    values.pop("PYTHONPATH", None)
    return values


def build_windows_child_environment(
    policy: LocalProcessEnvironmentPolicy,
    *,
    host_environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build the explicit final-child environment allowlist."""

    source = os.environ if host_environ is None else host_environ
    values = normalize_windows_environment(policy.variables)
    forbidden = {"pythonpath", "pythonhome", "pythonuserbase"}
    values = {name: value for name, value in values.items() if name.casefold() not in forbidden}
    for canonical in (
        "SystemRoot",
        "SystemDrive",
        "PATH",
        "PATHEXT",
        *WINDOWS_CHILD_CORE_ENVIRONMENT,
    ):
        matching = next(
            (
                (name, value)
                for name, value in values.items()
                if name.casefold() == canonical.casefold()
            ),
            None,
        )
        if matching is not None:
            if matching[0] != canonical:
                values.pop(matching[0])
            values[canonical] = matching[1]
            continue
        for name, value in source.items():
            if name.casefold() == canonical.casefold():
                values[canonical] = value
                break
    if "SystemRoot" not in values:
        raise SandboxError("Windows native child requires SystemRoot")
    values.setdefault("WINDIR", values["SystemRoot"])
    system_drive = values.get("SystemDrive")
    if system_drive:
        values.setdefault("COMSPEC", str(Path(values["SystemRoot"]) / "System32" / "cmd.exe"))
        values.setdefault("PROGRAMFILES", f"{system_drive}\\Program Files")
        values.setdefault("PROGRAMW6432", values["PROGRAMFILES"])
        values.setdefault("PROGRAMFILES(X86)", f"{system_drive}\\Program Files (x86)")
        values.setdefault("COMMONPROGRAMFILES", f"{values['PROGRAMFILES']}\\Common Files")
        values.setdefault("COMMONPROGRAMW6432", values["COMMONPROGRAMFILES"])
        values.setdefault(
            "COMMONPROGRAMFILES(X86)",
            f"{values['PROGRAMFILES(X86)']}\\Common Files",
        )
        values.setdefault("PROGRAMDATA", f"{system_drive}\\ProgramData")
        values.setdefault("ALLUSERSPROFILE", values["PROGRAMDATA"])
        values.setdefault("PUBLIC", f"{system_drive}\\Users\\Public")
        values.setdefault("OS", "Windows_NT")
        windir = values["WINDIR"].rstrip("\\/")
        values.setdefault(
            "PSMODULEPATH",
            ";".join(
                (
                    f"{values['PROGRAMFILES']}\\WindowsPowerShell\\Modules",
                    f"{windir}\\System32\\WindowsPowerShell\\v1.0\\Modules",
                )
            ),
        )
        values.setdefault("PSHOME", f"{windir}\\System32\\WindowsPowerShell\\v1.0")
    values["PYTHONNOUSERSITE"] = "1"
    return values


__all__ = [
    "COORD_MAX",
    "RUNNER_ENVIRONMENT_KEYS",
    "WINDOWS_CHILD_CORE_ENVIRONMENT",
    "WORLD_SID",
    "RunnerLaunch",
    "WindowsChildSidPolicy",
    "WindowsRuntimeIdentity",
    "WindowsTrustedRunnerProvenance",
    "_WindowsNativeDesktopMode",
    "_bounded_lifecycle_diagnostic",
    "_control_eof_is_harmless",
    "_default_setup_request",
    "_handle_control_eof",
    "_is_within",
    "_required_capabilities",
    "_valid_console_size",
    "_validated_child_token_attestation",
    "_validated_text",
    "build_windows_child_command",
    "build_windows_child_environment",
    "build_windows_child_sid_policy",
    "build_windows_environment_block_text",
    "build_windows_runner_environment",
    "format_cmd_shell_command_line",
    "normalize_windows_environment",
    "resolve_windows_application_name",
    "validate_windows_setup_scope",
]
