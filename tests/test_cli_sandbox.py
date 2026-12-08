"""Unit tests for ``neuro sandbox status | setup | repair | cleanup``."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import cast
from unittest import mock

from neuro_code.application.ports.configuration import AppConfig
from neuro_code.application.ports.sandbox import SandboxAdminAction, SandboxAdminReport
from neuro_code.domain.sandbox import SandboxProfile
from neuro_code.infrastructure.sandbox.admin import run_sandbox_admin
from neuro_code.infrastructure.sandbox.windows_sandbox_accounts import (
    InMemoryWindowsSandboxAccountApi,
)
from neuro_code.infrastructure.sandbox.windows_sandbox_acl import InMemoryWindowsAclApi
from neuro_code.infrastructure.sandbox.windows_sandbox_firewall import (
    InMemoryWindowsFirewallApi,
    _NativeWindowsFirewallApi,
)
from neuro_code.infrastructure.sandbox.windows_sandbox_persistence import (
    WindowsDpapiCredentialStore,
    WindowsDpapiError,
)
from neuro_code.infrastructure.sandbox.windows_sandbox_setup import (
    WindowsNativeSandboxSetupAuthority,
)
from neuro_code.interfaces.cli.app import run
from neuro_code.interfaces.cli.contracts import CliServices
from neuro_code.shared.errors import SandboxError


class _FakeDpapi:
    def protect(self, plaintext: bytes) -> bytes:
        return b"protected:" + plaintext

    def unprotect(self, protected: bytes) -> bytes:
        if not protected.startswith(b"protected:"):
            raise WindowsDpapiError("invalid fake blob")
        return protected[len(b"protected:") :]


class _FakePrivilege:
    def __init__(self, admin: bool) -> None:
        self.admin = admin

    def is_administrator(self) -> bool:
        return self.admin


class _FakeFirewallProbe:
    def __init__(self, enabled: bool | None) -> None:
        self.enabled = enabled

    def profiles_enabled(self) -> bool | None:
        return self.enabled


class _StubSandboxCliServices:
    def __init__(self, config: AppConfig, report: SandboxAdminReport | BaseException) -> None:
        self._config = config
        self._report = report
        self.calls: list[tuple[SandboxAdminAction, bool]] = []

    def load_config(self, cwd: Path | None) -> AppConfig:
        del cwd
        return self._config

    def run_sandbox_admin(
        self,
        config: AppConfig,
        *,
        action: SandboxAdminAction,
        read_only: bool = False,
    ) -> SandboxAdminReport:
        del config
        self.calls.append((action, read_only))
        if isinstance(self._report, BaseException):
            raise self._report
        return self._report


class SandboxAdminServiceTests(unittest.TestCase):
    @staticmethod
    def _windows_authority(
        root: Path,
        *,
        admin: bool,
    ) -> tuple[WindowsNativeSandboxSetupAuthority, _FakePrivilege]:
        privilege = _FakePrivilege(admin)
        authority = WindowsNativeSandboxSetupAuthority(
            credential_store=WindowsDpapiCredentialStore(
                root / "state" / "windows-sandbox" / "credentials.dpapi",
                api=_FakeDpapi(),
            ),
            acl_api=InMemoryWindowsAclApi(),
            firewall_api=InMemoryWindowsFirewallApi(),
            account_api=InMemoryWindowsSandboxAccountApi(),
            privilege_api=privilege,
        )
        return authority, privilege

    def test_windows_lifecycle_status_setup_repair_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            state_dir = root / "state"
            workspace.mkdir()
            state_dir.mkdir()
            authority, privilege = self._windows_authority(root, admin=False)
            firewall_probe = _FakeFirewallProbe(True)

            # Before setup: non-admin status succeeds cleanly and explains next step.
            initial = run_sandbox_admin(
                action=SandboxAdminAction.STATUS,
                workspace=workspace,
                state_dir=state_dir,
                platform_name="win32",
                windows_authority=authority,
                windows_privilege_api=privilege,
                windows_firewall_probe=firewall_probe,
            )
            self.assertEqual(initial.state, "needs-setup")
            self.assertFalse(initial.ready)
            self.assertFalse(initial.is_administrator)
            self.assertTrue(initial.firewall_profiles_enabled)
            self.assertTrue(any("neuro sandbox setup" in step for step in initial.next_steps))

            # Non-admin setup fails closed with actionable error.
            with self.assertRaisesRegex(SandboxError, "Administrator"):
                run_sandbox_admin(
                    action=SandboxAdminAction.SETUP,
                    workspace=workspace,
                    state_dir=state_dir,
                    platform_name="win32",
                    windows_authority=authority,
                    windows_privilege_api=privilege,
                    windows_firewall_probe=firewall_probe,
                )

            # Admin setup succeeds and makes status READY.
            privilege.admin = True
            created = run_sandbox_admin(
                action=SandboxAdminAction.SETUP,
                workspace=workspace,
                state_dir=state_dir,
                platform_name="win32",
                windows_authority=authority,
                windows_privilege_api=privilege,
                windows_firewall_probe=firewall_probe,
            )
            self.assertEqual(created.state, "ready")
            self.assertTrue(created.ready)
            self.assertTrue(created.offline_firewall_enabled)
            self.assertGreater(created.managed_ace_count, 0)

            # Disabled Windows Defender Firewall profiles block readiness even when setup exists.
            disabled_fw = run_sandbox_admin(
                action=SandboxAdminAction.STATUS,
                workspace=workspace,
                state_dir=state_dir,
                platform_name="win32",
                windows_authority=authority,
                windows_privilege_api=privilege,
                windows_firewall_probe=_FakeFirewallProbe(False),
            )
            self.assertFalse(disabled_fw.ready)
            self.assertFalse(disabled_fw.firewall_profiles_enabled)
            self.assertTrue(any("Firewall" in step for step in disabled_fw.next_steps))

            # Repair succeeds idempotently.
            repaired = run_sandbox_admin(
                action=SandboxAdminAction.REPAIR,
                workspace=workspace,
                state_dir=state_dir,
                platform_name="win32",
                windows_authority=authority,
                windows_privilege_api=privilege,
                windows_firewall_probe=firewall_probe,
            )
            self.assertEqual(repaired.state, "ready")
            self.assertTrue(repaired.ready)

            # Cleanup returns cleanly to needs-setup.
            cleaned = run_sandbox_admin(
                action=SandboxAdminAction.CLEANUP,
                workspace=workspace,
                state_dir=state_dir,
                platform_name="win32",
                windows_authority=authority,
                windows_privilege_api=privilege,
                windows_firewall_probe=firewall_probe,
            )
            self.assertEqual(cleaned.state, "needs-setup")
            self.assertFalse(cleaned.ready)

    def test_linux_macos_and_unsupported_platforms(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            state_dir = root / "state"
            workspace.mkdir()
            state_dir.mkdir()

            fake_pidfd = mock.Mock()
            with (
                mock.patch(
                    "neuro_code.infrastructure.sandbox.admin.shutil.which",
                    return_value="/usr/bin/bwrap",
                ),
                mock.patch(
                    "neuro_code.infrastructure.sandbox.linux_pidfd.default_linux_pidfd_ops",
                    return_value=fake_pidfd,
                ),
            ):
                linux_status = run_sandbox_admin(
                    action=SandboxAdminAction.STATUS,
                    workspace=workspace,
                    state_dir=state_dir,
                    platform_name="linux",
                )
                linux_setup = run_sandbox_admin(
                    action=SandboxAdminAction.SETUP,
                    workspace=workspace,
                    state_dir=state_dir,
                    platform_name="linux",
                )
            self.assertEqual(linux_status.backend, "linux-bubblewrap")
            self.assertEqual(linux_status.state, "ready")
            self.assertTrue(linux_status.ready)
            self.assertEqual(linux_setup.state, "not-required")

            with (
                mock.patch(
                    "neuro_code.infrastructure.sandbox.admin.shutil.which",
                    return_value=None,
                ),
                mock.patch(
                    "neuro_code.infrastructure.sandbox.linux_pidfd.default_linux_pidfd_ops",
                    side_effect=OSError("no pidfd"),
                ),
            ):
                linux_missing = run_sandbox_admin(
                    action=SandboxAdminAction.STATUS,
                    workspace=workspace,
                    state_dir=state_dir,
                    platform_name="linux",
                )
            self.assertEqual(linux_missing.state, "unsupported")
            self.assertFalse(linux_missing.ready)

            with mock.patch.object(Path, "is_file", return_value=True):
                macos_status = run_sandbox_admin(
                    action=SandboxAdminAction.STATUS,
                    workspace=workspace,
                    state_dir=state_dir,
                    platform_name="darwin",
                )
                macos_cleanup = run_sandbox_admin(
                    action=SandboxAdminAction.CLEANUP,
                    workspace=workspace,
                    state_dir=state_dir,
                    platform_name="darwin",
                )
            self.assertEqual(macos_status.backend, "macos-seatbelt")
            self.assertTrue(macos_status.ready)
            self.assertEqual(macos_cleanup.state, "not-required")

            unsupported = run_sandbox_admin(
                action=SandboxAdminAction.STATUS,
                workspace=workspace,
                state_dir=state_dir,
                platform_name="freebsd14",
            )
            self.assertEqual(unsupported.state, "unsupported")
            self.assertFalse(unsupported.ready)

    def test_native_firewall_profiles_enabled_probe(self) -> None:
        api = object.__new__(_NativeWindowsFirewallApi)
        api._run = mock.Mock(  # type: ignore[method-assign]
            return_value=subprocess.CompletedProcess(
                args=["powershell"],
                returncode=0,
                stdout=json.dumps({"FirewallEnabled": True}),
                stderr="",
            )
        )
        self.assertTrue(api.profiles_enabled())
        api._run = mock.Mock(  # type: ignore[method-assign]
            return_value=subprocess.CompletedProcess(
                args=["powershell"],
                returncode=0,
                stdout=json.dumps({"FirewallEnabled": False}),
                stderr="",
            )
        )
        self.assertFalse(api.profiles_enabled())
        api._run = mock.Mock(  # type: ignore[method-assign]
            return_value=subprocess.CompletedProcess(
                args=["powershell"],
                returncode=1,
                stdout="",
                stderr="err",
            )
        )
        self.assertIsNone(api.profiles_enabled())


class SandboxCliCommandTests(unittest.TestCase):
    def test_cli_sandbox_status_plain_and_json_and_error_handling(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = AppConfig(
                cwd=root,
                state_dir=root / ".state",
                providers={},
                default_provider=None,
                selected_provider=None,
                sandbox_profile=SandboxProfile.OFF,
            )
            report = SandboxAdminReport(
                action=SandboxAdminAction.STATUS,
                platform="win32",
                backend="windows-native",
                state="needs-setup",
                ready=False,
                workspace=root,
                installation_root=root / ".state" / "windows-sandbox",
                is_administrator=False,
                requires_administrator=True,
                firewall_profiles_enabled=True,
                offline_firewall_enabled=False,
                managed_ace_count=0,
                details=("Windows native sandbox prerequisites are not initialized yet.",),
                next_steps=("Run 'neuro sandbox setup' from an elevated Administrator terminal.",),
            )
            services = _StubSandboxCliServices(config, report)

            plain_out = io.StringIO()
            with redirect_stdout(plain_out):
                code = run(
                    ["sandbox", "status", "--read-only"], services=cast(CliServices, services)
                )
            self.assertEqual(code, 0)
            self.assertEqual(services.calls[-1], (SandboxAdminAction.STATUS, True))
            self.assertIn("backend: windows-native", plain_out.getvalue())
            self.assertIn("state: needs-setup", plain_out.getvalue())
            self.assertIn("neuro sandbox setup", plain_out.getvalue())

            json_out = io.StringIO()
            with redirect_stdout(json_out):
                code = run(["sandbox", "status", "--json"], services=cast(CliServices, services))
            self.assertEqual(code, 0)
            parsed = json.loads(json_out.getvalue())
            self.assertEqual(parsed["backend"], "windows-native")
            self.assertEqual(parsed["state"], "needs-setup")
            self.assertFalse(parsed["ready"])

            failing = _StubSandboxCliServices(
                config,
                SandboxError("Windows sandbox setup requires an elevated Administrator terminal"),
            )
            err_out = io.StringIO()
            with redirect_stderr(err_out):
                code = run(["sandbox", "setup"], services=cast(CliServices, failing))
            self.assertEqual(code, 1)
            self.assertIn("Administrator", err_out.getvalue())


if __name__ == "__main__":
    unittest.main()
