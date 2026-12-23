"""The power of the computer, as Windows says it."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

# From <minwinbase.h> and <winnt.h>.
SIMPLE_REASON, SYSTEM_REQUIRED = 0x1, 1
NONE = ctypes.c_void_p(-1).value


class _Status(ctypes.Structure):
    _fields_ = [("line", ctypes.c_ubyte), ("battery", ctypes.c_ubyte), ("percent", ctypes.c_ubyte), ("saver", ctypes.c_ubyte),
                ("left", wintypes.DWORD), ("full", wintypes.DWORD)]


class _Reason(ctypes.Structure):
    # The other way of giving a reason is longer, and the system may read all of its size.
    _fields_ = [("version", wintypes.ULONG), ("flags", wintypes.DWORD), ("text", wintypes.LPWSTR), ("rest", ctypes.c_void_p * 2)]


def _kernel() -> ctypes.WinDLL:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.PowerCreateRequest.restype, kernel.PowerCreateRequest.argtypes = wintypes.HANDLE, [ctypes.POINTER(_Reason)]
    kernel.PowerSetRequest.argtypes = kernel.PowerClearRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    return kernel


def plugged_in() -> bool:
    status = _Status()
    return bool(_kernel().GetSystemPowerStatus(ctypes.byref(status))) and status.line == 1


def hold() -> int | None:
    """Unlike SetThreadExecutionState, it does not belong to the thread that asks."""
    kernel = _kernel()
    held = kernel.PowerCreateRequest(ctypes.byref(_Reason(0, SIMPLE_REASON, "An agent is working")))
    if held in (None, NONE):
        return None
    if not kernel.PowerSetRequest(held, SYSTEM_REQUIRED):
        kernel.CloseHandle(held)
        return None
    return held


def release(held: int) -> None:
    kernel = _kernel()
    kernel.PowerClearRequest(held, SYSTEM_REQUIRED)
    kernel.CloseHandle(held)
