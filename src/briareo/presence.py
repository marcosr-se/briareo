"""Whether you can be in front of the computer: with the screen locked or off, you can't.

Only the window asks. What an agent runs can lock the screen, but not say that it is so.
"""

from __future__ import annotations

import sys


def away() -> bool:
    """If it is not known, no."""
    try:
        if sys.platform == "win32":
            from .windows import session

            return session.locked()
        if sys.platform != "darwin":
            return False
        import Quartz

        now = Quartz.CGSessionCopyCurrentDictionary()
        if now is None:
            return False
        if now.get("CGSSessionScreenIsLocked"):
            return True
        error, screens, _ = Quartz.CGGetActiveDisplayList(16, None, None)
        return not error and all(Quartz.CGDisplayIsAsleep(screen) for screen in screens)
    except (ImportError, OSError, AttributeError, TypeError, ValueError):
        return False
