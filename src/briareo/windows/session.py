"""Your session, as Windows says it."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

# From <wtsapi32.h>.
CURRENT, INFO_EX, LOCKED = 0xFFFFFFFF, 25, 0


class _Info(ctypes.Structure):
    # The start of WTSINFOEXW. What comes after is aligned to eight bytes.
    _fields_ = [("level", wintypes.DWORD), ("_", wintypes.DWORD), ("session", wintypes.ULONG), ("state", ctypes.c_int), ("flags", wintypes.LONG)]


def locked() -> bool:
    wts = ctypes.WinDLL("wtsapi32", use_last_error=True)
    ask = wts.WTSQuerySessionInformationW
    ask.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD)]
    wts.WTSFreeMemory.argtypes = [ctypes.c_void_p]
    found, size = ctypes.c_void_p(), wintypes.DWORD()
    if not ask(None, CURRENT, INFO_EX, ctypes.byref(found), ctypes.byref(size)):
        return False
    try:
        if size.value < ctypes.sizeof(_Info):
            return False
        info = ctypes.cast(found, ctypes.POINTER(_Info)).contents
        return info.level == 1 and info.flags == LOCKED
    finally:
        wts.WTSFreeMemory(found)
