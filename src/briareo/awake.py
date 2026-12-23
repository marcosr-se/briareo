"""Keep the computer from going to sleep by itself while an agent works.

Only when it is plugged in. Closing the lid, or telling it to sleep, still does it.
"""

from __future__ import annotations

import ctypes
import sys
import time

if sys.platform == "win32":
    from .windows import power

CHECK_PAUSE = 15  # seconds between looks at the power, which you may unplug at any moment


def plugged_in() -> bool:
    """Whether it runs on mains power. If it is not known, no."""
    if sys.platform == "win32":
        return power.plugged_in()
    if sys.platform != "darwin":
        return False
    try:
        power = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
        core = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        power.IOPSCopyPowerSourcesInfo.restype = ctypes.c_void_p
        power.IOPSGetProvidingPowerSourceType.restype = ctypes.c_void_p
        power.IOPSGetProvidingPowerSourceType.argtypes = [ctypes.c_void_p]
        core.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        core.CFRelease.argtypes = [ctypes.c_void_p]
        info = power.IOPSCopyPowerSourcesInfo()
        if not info:
            return False
        try:
            text = ctypes.create_string_buffer(64)
            kind = power.IOPSGetProvidingPowerSourceType(info)  # it belongs to info
            return bool(kind) and bool(core.CFStringGetCString(kind, text, 64, 0x08000100)) and text.value == b"AC Power"
        finally:
            core.CFRelease(info)
    except (OSError, AttributeError):
        return False


def hold() -> object:
    """Ask the system not to sleep, until what this returns is given to release()."""
    if sys.platform == "win32":
        return power.hold()
    from Foundation import NSActivityIdleSystemSleepDisabled, NSProcessInfo

    return NSProcessInfo.processInfo().beginActivityWithOptions_reason_(NSActivityIdleSystemSleepDisabled, "An agent is working")


def release(held: object) -> None:
    if sys.platform == "win32":
        power.release(held)
        return
    from Foundation import NSProcessInfo

    NSProcessInfo.processInfo().endActivity_(held)


class Awake:
    """Told often whether it is wanted, it asks the system only when something changes."""

    def __init__(self) -> None:
        self._held: object | None = None
        self._plugged = False
        self._checked = float("-inf")

    def update(self, wanted: bool) -> None:
        if wanted and time.monotonic() - self._checked >= CHECK_PAUSE:
            self._checked, self._plugged = time.monotonic(), plugged_in()
        if wanted and self._plugged:
            self._held = self._held or hold()
        elif self._held:
            held, self._held = self._held, None
            release(held)
