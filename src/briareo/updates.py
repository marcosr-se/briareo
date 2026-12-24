"""Whether there is a newer Briareo, and getting it when you ask for it.

It asks GitHub which one is the last. GitHub gets what any visit to a page has, which is the address
of your connection, and that it is Briareo who asks. Nothing is downloaded until you press Update.
"""

from __future__ import annotations

import hashlib
import http.client
import re
import ssl
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from . import VERSION, install, signed
from .install import Problem

PAGE = "https://github.com/marcosr-se/briareo/releases/latest"
FILES = "https://github.com/marcosr-se/briareo/releases/download"
EVERY = 24 * 3600
SOON = 5  # seconds after opening, when there is no hurry for anything else
PIECE = 256 * 1024
_TAG = re.compile(rf"/releases/tag/v({signed.VERSION.pattern})")
NOT_GOT = "It could not be downloaded. Check your connection and try again."


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args) -> None:
        return None  # where it leads is the answer


class _Safely(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, answer, code, message, headers, address):
        if not address.startswith("https://"):
            raise urllib.error.URLError("It leads out of https.")
        return super().redirect_request(request, answer, code, message, headers, address)


def _open(address: str, redirects: type, method: str = "GET"):
    # The certificates of macOS, wherever Python was made to look for them.
    trust = ssl.create_default_context(cafile="/etc/ssl/cert.pem" if sys.platform == "darwin" else None)
    opener = urllib.request.build_opener(redirects, urllib.request.HTTPSHandler(context=trust))
    return opener.open(urllib.request.Request(address, method=method, headers={"User-Agent": "Briareo"}), timeout=20)


def last(page: str = PAGE) -> str:
    """The last version, or nothing if it cannot be known. That page leads to the one of its tag."""
    try:
        with _open(page, _Stay, "HEAD"):
            return ""
    except urllib.error.HTTPError as answer:
        found = _TAG.fullmatch((answer.headers.get("Location") or "").removeprefix("https://github.com/marcosr-se/briareo")) if 300 <= answer.code < 400 else None
        answer.close()
        return found[1] if found else ""  # only numbers, so whoever answers cannot write anything else in the window
    except (OSError, ValueError, http.client.HTTPException):
        return ""  # without internet, for example. It asks again another day


def download(address: str, most: int, told: Callable[[int], None] = lambda size: None, stop: Callable[[], bool] = lambda: False) -> bytes:
    """All of it, in memory: until it is known to be good, nothing of it is written anywhere."""
    data = bytearray()
    with _open(address, _Safely) as answer:
        while piece := answer.read(min(PIECE, most + 1 - len(data))):
            data += piece
            if len(data) > most or stop():
                raise ValueError("Too long, or not wanted any more.")
            told(len(data))
    return bytes(data)


class Updates:
    """Asks soon after opening and once a day, while the setting is on. The rest, only when you press it."""

    def __init__(self, wanted: Callable[[], bool], tell: Callable[[dict], None], state: Path, ask: Callable[[], str] = last) -> None:
        self._wanted, self._tell, self._state, self._ask = wanted, tell, state, ask
        self._ended, self._stop = threading.Event(), threading.Event()
        self._lock = threading.Lock()
        self._now = {"version": "", "stage": "", "text": "", "percent": 0}
        self._data = self._whole = b""  # the download, once it is known to be good, and what was signed

    def start(self, soon: float = SOON, every: float = EVERY) -> None:
        def go() -> None:
            wait = soon
            while not self._ended.wait(wait):
                wait = every
                if self._wanted():
                    self.look()

        threading.Thread(target=go, daemon=True).start()

    def end(self) -> None:
        self._ended.set()
        self._stop.set()

    def _say(self, stage: str, text: str = "", percent: int = 0, version: str = "") -> None:
        self._now = {"version": version or self._now["version"], "stage": stage, "text": text, "percent": percent}
        self._tell(self._now)

    def went_back(self, version: str) -> None:
        """The last time you asked for it, it did not work and the one before was put back."""
        self._say("problem", f"{version} did not open here, so this is again {VERSION}.", version=version)

    def look(self) -> None:
        version = self._ask()
        with self._lock:
            if not version or signed.numbers(version) <= signed.numbers(VERSION) or self._now["stage"] in ("loading", "ready", "installing"):
                return
            if self._now["stage"] == "problem" and self._now["version"] == version:
                return  # you already know
            try:
                install.place()
                self._say("out", version=version)
            except Problem as problem:
                self._say("by hand", str(problem), version=version)

    def get(self) -> None:
        """Download the one that you have been told of, and check that the author signed it."""
        with self._lock:
            if self._now["stage"] not in ("out", "problem") or not self._now["version"]:
                return
            self._stop.clear()
            self._say("loading")
        version = self._now["version"]
        try:
            data = self._download(version)
        except (OSError, ValueError, http.client.HTTPException):
            data, problem = b"", NOT_GOT
        except Problem as error:
            data, problem = b"", str(error)
        with self._lock:
            if self._stop.is_set():
                self._say("out")
            elif data:
                self._data = data
                self._say("ready")
            else:
                self._say("problem", problem)

    def _download(self, version: str) -> bytes:
        place, kind = f"{FILES}/v{version}", install.kind()
        try:
            whole = download(f"{place}/update.json", signed.MOST_TEXT, stop=self._stop.is_set)
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            raise Problem("This one can only be installed by hand.") from None
        said = signed.read(whole, version, kind)
        if said is None:
            raise Problem("It is not signed by the author of Briareo, so it was not installed.")
        self._whole = whole
        size, sha256 = said
        percent = 0

        def told(got: int) -> None:
            nonlocal percent
            if (now := got * 100 // size) != percent:
                percent = now
                self._say("loading", percent=percent)

        data = download(f"{place}/Briareo-v{version}-{kind}.zip", size, told, self._stop.is_set)
        if len(data) != size:
            raise ValueError("It was cut.")
        if hashlib.sha256(data).hexdigest() != sha256:
            raise Problem("What was downloaded is not what the author signed, so it was not installed.")
        return data

    def cancel(self) -> None:
        self._stop.set()

    def put(self) -> bool:
        """Leave it ready to take the place of this one as soon as this one ends. Whether it has to end now."""
        with self._lock:
            if self._now["stage"] != "ready":
                return False
            version = self._now["version"]
            self._say("installing")
            try:
                install.prepare(self._data, self._whole, version, self._state)
                return True
            except (Problem, OSError) as error:
                self._data = b""
                self._say("problem", str(error) if isinstance(error, Problem) else f"It could not be installed: {error.strerror or error}.")
                return False
