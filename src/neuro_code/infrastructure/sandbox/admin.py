"""Platform sandbox administration service for ``neuro sandbox``.

Provides user-facing status diagnostics plus explicit Windows setup, repair,
and cleanup orchestration without elevating normal runtime turns.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Protocol

from neuro_code.application.ports.sandbox import SandboxAdminAction, SandboxAdminReport
from neuro_code.application.ports.windows_sandbox import (
    WindowsSandboxSetupAuthority,
    WindowsSandboxSetupRequest,
    WindowsSandboxSetupSnapshot,
    WindowsSandboxSetupState,
)
from neuro_code.infrastructure.sandbox.windows_sandbox_firewall import (
    _NativeWindowsFirewallApi,
)
from neuro_code.infrastructure.sandbox.windows_sandbox_setup import (
    WindowsNativeSandboxSetupAuthority,
    WindowsSandboxSetupPrivilegeError,
    WindowsSetupPrivilegeApi,
    _NativeWindowsSetupPrivilegeApi,
)
from neuro_code.shared.errors import SandboxError


class _FirewallProfileProbe(Protocol):
    def profiles_enabled(self) -> bool | None: ...


def _windows_request(
    *,
    workspace: Path,
    state_dir: Path,
    read_only: bool,
) -> WindowsSandboxSetupRequest:
    canonical_workspace = workspace.expanduser().resolve(strict=False)
    installation_root = (state_dir / "windows-sandbox").expanduser().resolve(strict=False)
    return WindowsSandboxSetupRequest(
        installation_root=installation_root,
        read_roots=(canonical_workspace,),
        writable_roots=() if read_only else (canonical_workspace,),
        sensitive_read_paths=(),
    )


def _probe_is_admin(privilege_api: WindowsSetupPrivilegeApi) -> bool | None:
    try:
        return bool(privilege_api.is_administrator())
    except BaseException:
        return None


def _probe_firewall_profiles(firewall_probe: _FirewallProfileProbe | None) -> bool | None:
    if firewall_probe is None:
        return None
    try:
        return firewall_probe.profiles_enabled()
    except BaseException:
        return None


def _run_windows_sandbox_admin(
    *,
    action: SandboxAdminAction,
    workspace: Path,
    state_dir: Path,
    read_only: bool,
    authority: WindowsSandboxSetupAuthority | None = None,
    privilege_api: WindowsSetupPrivilegeApi | None = None,
    firewall_probe: _FirewallProfileProbe | None = None,
) -> SandboxAdminReport:
    request = _windows_request(workspace=workspace, state_dir=state_dir, read_only=read_only)
    resolved_privilege = privilege_api or _NativeWindowsSetupPrivilegeApi()
    resolved_firewall = firewall_probe
    if resolved_firewall is None and sys.platform == "win32":
        resolved_firewall = _NativeWindowsFirewallApi()
    resolved_authority = authority or WindowsNativeSandboxSetupAuthority(
        privilege_api=resolved_privilege,
    )
    is_admin = _probe_is_admin(resolved_privilege)
    firewall_profiles_enabled = _probe_firewall_profiles(resolved_firewall)

    snapshot: WindowsSandboxSetupSnapshot
    try:
        if action is SandboxAdminAction.STATUS:
            snapshot = resolved_authority.inspect(request)
        elif action is SandboxAdminAction.SETUP:
            snapshot = resolved_authority.setup(request)
        elif action is SandboxAdminAction.REPAIR:
            snapshot = resolved_authority.repair(request)
        else:
            snapshot = resolved_authority.cleanup(request)
    except WindowsSandboxSetupPrivilegeError as error:
        raise SandboxError(
            f"Windows sandbox {action.value} requires an elevated Administrator terminal; "
            f"re-run 'neuro sandbox {action.value}' as Administrator."
        ) from error

    details: list[str] = []
    next_steps: list[str] = []
    if is_admin is False:
        details.append("Current process is not elevated (standard user).")
    elif is_admin is True:
        details.append("Current process has administrator privileges.")

    if firewall_profiles_enabled is False:
        details.append(
            "Windows Defender Firewall has at least one disabled profile; "
            "offline network isolation requires all firewall profiles enabled."
        )
        next_steps.append(
            "Enable all Windows Defender Firewall profiles (Domain, Private, Public)."
        )
    elif firewall_profiles_enabled is True:
        details.append("Windows Defender Firewall profiles are enabled.")
    else:
        details.append("Windows Defender Firewall profile status could not be verified.")

    if action is SandboxAdminAction.CLEANUP:
        if snapshot.state is WindowsSandboxSetupState.NEEDS_SETUP:
            details.append(
                "Managed Windows sandbox accounts, ACLs, and firewall rule were cleaned up."
            )
            next_steps.append(
                "Run 'neuro sandbox setup' as Administrator to re-enable isolated profiles."
            )
    elif snapshot.state is WindowsSandboxSetupState.READY:
        if firewall_profiles_enabled is False:
            details.append(
                "Setup state is present, but disabled firewall profiles block full readiness."
            )
        else:
            details.append(
                "Windows native sandbox is ready for non-administrator runtime sessions."
            )
    elif snapshot.state is WindowsSandboxSetupState.NEEDS_SETUP:
        details.append("Windows native sandbox prerequisites are not initialized yet.")
        next_steps.append("Run 'neuro sandbox setup' from an elevated Administrator terminal.")
    elif snapshot.state is WindowsSandboxSetupState.NEEDS_REPAIR:
        details.append("Windows native sandbox prerequisites have drifted or need repair.")
        next_steps.append("Run 'neuro sandbox repair' from an elevated Administrator terminal.")
    else:
        details.append("Windows native sandbox prerequisites are unsupported on this host.")

    ready = (
        snapshot.state is WindowsSandboxSetupState.READY and firewall_profiles_enabled is not False
    )
    return SandboxAdminReport(
        action=action,
        platform="win32",
        backend="windows-native",
        state=snapshot.state.value,
        ready=ready,
        workspace=request.read_roots[0],
        installation_root=request.installation_root,
        is_administrator=is_admin,
        requires_administrator=snapshot.privilege_boundary.setup_requires_administrator,
        firewall_profiles_enabled=firewall_profiles_enabled,
        offline_firewall_enabled=snapshot.offline_firewall_enabled,
        managed_ace_count=snapshot.managed_ace_count,
        details=tuple(details),
        next_steps=tuple(next_steps),
    )


def _run_linux_sandbox_admin(
    *,
    action: SandboxAdminAction,
    workspace: Path,
) -> SandboxAdminReport:
    bwrap_path = shutil.which("bwrap")
    pidfd_ok = False
    pidfd_error: str | None = None
    try:
        from neuro_code.infrastructure.sandbox.linux_pidfd import default_linux_pidfd_ops

        default_linux_pidfd_ops().probe()
        pidfd_ok = True
    except OSError as error:
        pidfd_error = str(error)

    ready = bool(bwrap_path and pidfd_ok)
    details: list[str] = []
    next_steps: list[str] = []
    if bwrap_path:
        details.append(f"Bubblewrap binary found: {bwrap_path}")
    else:
        details.append("Bubblewrap (bwrap) was not found on PATH.")
        next_steps.append("Install bubblewrap (e.g. 'sudo apt install bubblewrap').")
    if pidfd_ok:
        details.append("Linux kernel pidfd lifecycle ownership is available.")
    else:
        details.append(
            f"Linux pidfd lifecycle ownership is unavailable: {pidfd_error or 'unsupported'}"
        )
    if action is not SandboxAdminAction.STATUS:
        details.append(
            "Linux Bubblewrap sandboxes are ephemeral per child process and require no persistent setup."
        )
    state = (
        "not-required"
        if action is not SandboxAdminAction.STATUS
        else ("ready" if ready else "unsupported")
    )
    return SandboxAdminReport(
        action=action,
        platform="linux",
        backend="linux-bubblewrap",
        state=state,
        ready=ready,
        workspace=workspace.expanduser().resolve(strict=False),
        details=tuple(details),
        next_steps=tuple(next_steps),
    )


def _run_macos_sandbox_admin(
    *,
    action: SandboxAdminAction,
    workspace: Path,
) -> SandboxAdminReport:
    sandbox_exec = Path("/usr/bin/sandbox-exec")
    ready = sandbox_exec.is_file()
    details = [
        (
            "macOS Seatbelt binary found: /usr/bin/sandbox-exec"
            if ready
            else "macOS Seatbelt binary (/usr/bin/sandbox-exec) is unavailable."
        )
    ]
    if action is not SandboxAdminAction.STATUS:
        details.append(
            "macOS Seatbelt sandboxes are ephemeral per child process and require no persistent setup."
        )
    state = (
        "not-required"
        if action is not SandboxAdminAction.STATUS
        else ("ready" if ready else "unsupported")
    )
    return SandboxAdminReport(
        action=action,
        platform="darwin",
        backend="macos-seatbelt",
        state=state,
        ready=ready,
        workspace=workspace.expanduser().resolve(strict=False),
        details=tuple(details),
    )


def run_sandbox_admin(
    *,
    action: SandboxAdminAction,
    workspace: Path,
    state_dir: Path,
    read_only: bool = False,
    platform_name: str | None = None,
    windows_authority: WindowsSandboxSetupAuthority | None = None,
    windows_privilege_api: WindowsSetupPrivilegeApi | None = None,
    windows_firewall_probe: _FirewallProfileProbe | None = None,
) -> SandboxAdminReport:
    """Execute one ``neuro sandbox`` administration command for the active platform."""

    target_platform = sys.platform if platform_name is None else platform_name
    if target_platform == "win32":
        return _run_windows_sandbox_admin(
            action=action,
            workspace=workspace,
            state_dir=state_dir,
            read_only=read_only,
            authority=windows_authority,
            privilege_api=windows_privilege_api,
            firewall_probe=windows_firewall_probe,
        )
    if target_platform.startswith("linux"):
        return _run_linux_sandbox_admin(action=action, workspace=workspace)
    if target_platform == "darwin":
        return _run_macos_sandbox_admin(action=action, workspace=workspace)
    return SandboxAdminReport(
        action=action,
        platform=target_platform,
        backend="unsupported",
        state="unsupported",
        ready=False,
        workspace=workspace.expanduser().resolve(strict=False),
        details=(f"No native OS sandbox backend is supported on platform {target_platform!r}.",),
    )


__all__ = ["run_sandbox_admin"]
