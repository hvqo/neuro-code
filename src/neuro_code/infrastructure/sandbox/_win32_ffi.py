"""Shared Win32 ctypes FFI loader and common kernel32/advapi32 structures.

Windows 沙箱与进程管理模块共用的 ctypes FFI 加载器与常用 Win32 结构体定义.
"""

from __future__ import annotations

import ctypes
from typing import Protocol, cast


class CFunction(Protocol):
    """Typed ctypes foreign-function handle with explicit argtypes/restype."""

    argtypes: list[object]
    restype: object

    def __call__(self, *args: object) -> object: ...


def load_function(
    library: object,
    name: str,
    argtypes: list[object],
    restype: object,
) -> CFunction:
    """Bind one Win32 DLL entry point with explicit argument and return types."""

    function = cast(CFunction, getattr(library, name))
    function.argtypes = argtypes
    function.restype = restype
    return function


class Coord(ctypes.Structure):
    _fields_ = [("X", ctypes.c_int16), ("Y", ctypes.c_int16)]


class SecurityAttributes(ctypes.Structure):
    _fields_ = [
        ("nLength", ctypes.c_uint32),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", ctypes.c_int32),
    ]


class StartupInfoW(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("lpReserved", ctypes.c_wchar_p),
        ("lpDesktop", ctypes.c_wchar_p),
        ("lpTitle", ctypes.c_wchar_p),
        ("dwX", ctypes.c_uint32),
        ("dwY", ctypes.c_uint32),
        ("dwXSize", ctypes.c_uint32),
        ("dwYSize", ctypes.c_uint32),
        ("dwXCountChars", ctypes.c_uint32),
        ("dwYCountChars", ctypes.c_uint32),
        ("dwFillAttribute", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("wShowWindow", ctypes.c_uint16),
        ("cbReserved2", ctypes.c_uint16),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", ctypes.c_void_p),
        ("hStdOutput", ctypes.c_void_p),
        ("hStdError", ctypes.c_void_p),
    ]


class StartupInfoExW(ctypes.Structure):
    _fields_ = [
        ("StartupInfo", StartupInfoW),
        ("lpAttributeList", ctypes.c_void_p),
    ]


class ProcessInformation(ctypes.Structure):
    _fields_ = [
        ("hProcess", ctypes.c_void_p),
        ("hThread", ctypes.c_void_p),
        ("dwProcessId", ctypes.c_uint32),
        ("dwThreadId", ctypes.c_uint32),
    ]


class SidAndAttributes(ctypes.Structure):
    _fields_ = [
        ("Sid", ctypes.c_void_p),
        ("Attributes", ctypes.c_uint32),
    ]


class TokenGroupsOne(ctypes.Structure):
    """Header plus the first entry returned for ``TokenLogonSid`` / ``TOKEN_GROUPS``."""

    _fields_ = [
        ("GroupCount", ctypes.c_uint32),
        ("Groups", SidAndAttributes * 1),
    ]


class TrusteeW(ctypes.Structure):
    _fields_ = [
        ("pMultipleTrustee", ctypes.c_void_p),
        ("MultipleTrusteeOperation", ctypes.c_uint32),
        ("TrusteeForm", ctypes.c_uint32),
        ("TrusteeType", ctypes.c_uint32),
        ("ptstrName", ctypes.c_void_p),
    ]


class ExplicitAccessW(ctypes.Structure):
    _fields_ = [
        ("grfAccessPermissions", ctypes.c_uint32),
        ("grfAccessMode", ctypes.c_uint32),
        ("grfInheritance", ctypes.c_uint32),
        ("Trustee", TrusteeW),
    ]


__all__ = [
    "CFunction",
    "Coord",
    "ExplicitAccessW",
    "ProcessInformation",
    "SecurityAttributes",
    "SidAndAttributes",
    "StartupInfoExW",
    "StartupInfoW",
    "TokenGroupsOne",
    "TrusteeW",
    "load_function",
]
