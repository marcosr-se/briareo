"""Whether there is a newer Briareo. It asks GitHub which one is the last, and installs nothing.

GitHub gets what any visit to a page has, which is the address of your connection, and nothing else.
"""

from __future__ import annotations

import http.client
import re
import ssl
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Callable

from . import VERSION

PAGE = "https://github.com/marcosr-se/briareo/releases/latest"
EVERY = 24 * 3600
SOON = 5  # seconds after opening, when there is no hurry for anything else
_TAG = re.compile(r"/releases/tag/v([0-9]{1,4})\.([0-9]{1,4})\.([0-9]{1,4})")


def _numbers(version: str) -> tuple[int, ...]:
    return tuple(int(number) for number in version.split("."))


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args) -> None:
        return None  # where it leads is the answer


def last(page: str = PAGE) -> str:
    """The last version, or nothing if it cannot be known. That page leads to the one of its tag."""
    # The certificates of macOS, wherever Python was made to look for them.
    trust = ssl.create_default_context(cafile="/etc/ssl/cert.pem" if sys.platform == "darwin" else None)
    opener = urllib.request.build_opener(_Stay, urllib.request.HTTPSHandler(context=trust))
    try:
        with opener.open(urllib.request.Request(page, method="HEAD", headers={"User-Agent": "Briareo"}), timeout=10):
            return ""
    except urllib.error.HTTPError as answer:
        found = _TAG.search(answer.headers.get("Location") or "") if 300 <= answer.code < 400 else None
        answer.close()
        # Only numbers, so whoever answers cannot write anything else in the window.
        return ".".join(str(int(number)) for number in found.groups()) if found else ""
    except (OSError, ValueError, http.client.HTTPException):
        return ""  # without internet, for example. It asks again another day


class Updates:
    """Asks soon after opening and once a day, while the setting is on."""

    def __init__(self, wanted: Callable[[], bool], found: Callable[[str], None], ask: Callable[[], str] = last) -> None:
        self._wanted, self._found, self._ask = wanted, found, ask
        self._stop = threading.Event()

    def start(self, soon: float = SOON, every: float = EVERY) -> None:
        def go() -> None:
            wait = soon
            while not self._stop.wait(wait):
                wait = every
                if self._wanted():
                    self.look()

        threading.Thread(target=go, daemon=True).start()

    def look(self) -> None:
        version = self._ask()
        if version and _numbers(version) > _numbers(VERSION):
            self._found(version)

    def stop(self) -> None:
        self._stop.set()
