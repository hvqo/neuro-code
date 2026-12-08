from __future__ import annotations

import errno
import os
import signal
import sys
import unittest
from typing import cast
from unittest import mock

from neuro_code.infrastructure.sandbox import linux_pidfd
from neuro_code.infrastructure.sandbox.linux_pidfd import LinuxPidfdOps
from neuro_code.shared.errors import SandboxError


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux pidfd operations")
class LinuxPidfdOpsTests(unittest.TestCase):
    def test_default_operations_probe_the_running_kernel(self) -> None:
        operations = linux_pidfd.default_linux_pidfd_ops()
        operations.probe()

        pidfd = operations.open(os.getpid())
        try:
            operations.send_signal(pidfd, 0)
            self.assertFalse(os.get_inheritable(pidfd))
        finally:
            os.close(pidfd)

    def test_missing_stdlib_open_uses_libc_fallback(self) -> None:
        # Python 3.14 builds may not expose the attribute at all; both an
        # absent wrapper and an explicit ``None`` must exercise the fallback.
        with mock.patch.object(linux_pidfd.os, "pidfd_open", None, create=True):
            operations = linux_pidfd.default_linux_pidfd_ops()

        self.assertIsInstance(operations, linux_pidfd._LibcLinuxPidfdOps)
        operations.probe()

    def test_libc_syscall_fallback_probes_supported_architecture(self) -> None:
        library_name = linux_pidfd.ctypes.util.find_library("c")
        self.assertIsNotNone(library_name)
        libc = linux_pidfd.ctypes.CDLL(library_name, use_errno=True)

        class SyscallOnly:
            syscall = libc.syscall

        operations = linux_pidfd._LibcLinuxPidfdOps(SyscallOnly())
        operations.probe()

    def test_missing_libc_symbols_fail_closed(self) -> None:
        fake_libc = object()
        with (
            mock.patch.object(linux_pidfd.os, "pidfd_open", None, create=True),
            mock.patch.object(linux_pidfd.ctypes.util, "find_library", return_value="c"),
            mock.patch.object(linux_pidfd.ctypes, "CDLL", return_value=fake_libc),
            self.assertRaisesRegex(OSError, "pidfd wrappers are unavailable"),
        ):
            linux_pidfd.default_linux_pidfd_ops()

    def test_pidfd_send_signal_errno_is_preserved(self) -> None:
        class FailingFunction:
            argtypes: object
            restype: object

            def __init__(self, result: int) -> None:
                self._result = result

            def __call__(self, *args: object) -> int:
                del args
                return self._result

        class FailingLibc:
            pidfd_open = FailingFunction(-1)
            pidfd_send_signal = FailingFunction(-1)

        with mock.patch.object(linux_pidfd.ctypes, "get_errno", return_value=signal.SIGPIPE):
            operations = linux_pidfd._LibcLinuxPidfdOps(
                cast(linux_pidfd.ctypes.CDLL, FailingLibc())
            )
            with self.assertRaises(OSError) as context:
                operations.open(os.getpid())
        self.assertEqual(context.exception.errno, signal.SIGPIPE)

    def test_kernel_or_native_capability_failure_is_fail_closed(self) -> None:
        class Unsupported:
            def probe(self) -> None:
                raise OSError(errno.ENOSYS, "pidfd is not supported")

        with self.assertRaisesRegex(SandboxError, "requires pidfd lifecycle ownership"):
            from neuro_code.infrastructure.sandbox.linux_local_process import (
                LinuxBubblewrapLocalProcessSandbox,
            )

            LinuxBubblewrapLocalProcessSandbox._validate_pidfd_support(
                cast(LinuxPidfdOps, Unsupported())
            )


class LinuxPidfdSyscallAbiTests(unittest.TestCase):
    def test_variadic_syscall_passes_explicit_c_long_and_c_void_p_arguments(self) -> None:
        calls: list[tuple[object, ...]] = []

        class RecordingSyscall:
            restype: object = None

            def __call__(self, *args: object) -> int:
                calls.append(args)
                return 17 if len(args) == 3 else 0

        class SyscallOnlyLibc:
            syscall = RecordingSyscall()

        with (
            mock.patch.object(linux_pidfd.platform, "machine", return_value="x86_64"),
            mock.patch.object(linux_pidfd, "_make_close_on_exec"),
        ):
            operations = linux_pidfd._LibcLinuxPidfdOps(SyscallOnlyLibc())
            fd = operations.open(4242)
            operations.send_signal(fd, signal.SIGTERM)

        self.assertEqual(fd, 17)
        self.assertEqual(len(calls), 2)
        open_args, signal_args = calls
        self.assertTrue(all(isinstance(arg, linux_pidfd.ctypes.c_long) for arg in open_args))
        self.assertEqual([arg.value for arg in open_args], [434, 4242, 0])  # type: ignore[attr-defined]
        self.assertIsInstance(signal_args[0], linux_pidfd.ctypes.c_long)
        self.assertIsInstance(signal_args[1], linux_pidfd.ctypes.c_long)
        self.assertIsInstance(signal_args[2], linux_pidfd.ctypes.c_long)
        self.assertIsInstance(signal_args[3], linux_pidfd.ctypes.c_void_p)
        self.assertIsInstance(signal_args[4], linux_pidfd.ctypes.c_long)
        self.assertEqual(signal_args[0].value, 424)  # type: ignore[attr-defined]
        self.assertEqual(signal_args[1].value, 17)  # type: ignore[attr-defined]
        self.assertEqual(signal_args[2].value, int(signal.SIGTERM))  # type: ignore[attr-defined]
        self.assertIsNone(signal_args[3].value)  # type: ignore[attr-defined]
        self.assertEqual(signal_args[4].value, 0)  # type: ignore[attr-defined]


if __name__ == "__main__":
    unittest.main()
