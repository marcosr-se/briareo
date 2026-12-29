"""What waits until the page asks for it: the changes, the activity and the terminal output.

Leaving something here never waits for the page. Each kind has its own limit instead, so that
neither a page that is slow nor an agent that prints without stopping can hold a warning back.
"""

from __future__ import annotations

import re
import threading
from collections import deque
from itertools import count

MOST_LINES = 200  # of activity, for each agent
MOST_OUTPUT = 2_000_000  # bytes, for each terminal
PIECE = 128 * 1024  # what the page gets at a time, so that drawing it takes only a moment
GATHER = 0.005  # seconds from the first bytes to taking them: a program often draws in several writes
LULL = 0.3  # seconds of silence after which the output has stopped

# Sequences and characters never have these bytes inside, so one can start reading at them.
CLEAN_START = re.compile(rb"[\x1b\n]")
MODES = re.compile(rb"\x1b\[\?([0-9]{1,4}(?:;[0-9]{1,4}){0,15})([hl])")
# Ends any half-written sequence, and goes back to plain text without moving the cursor.
# This one only lasts while a program draws, and left on by itself it would stop the terminal.
PASSING = b"2026"
LONGEST_MODE = 100  # bytes, more than what one of those takes
PLAIN = b"\x18\x1b7\x1b[r\x1b8\x1b[m\x1b(B\x0f"


class Mailbox:
    """The changes and the activity for one load of the page.

    A change says all there is to know about its subject, so it replaces an older one that the
    page has not seen: none is lost, and a warning that is over does not show up late.
    Of the activity, only the oldest lines of each agent are dropped.
    """

    def __init__(self, page: int) -> None:
        self.page = page
        self._changes: dict[tuple, dict] = {}
        self._lines: dict[str, deque[tuple[int, dict]]] = {}
        self._dropped: dict[str, int] = {}
        self._order = count()
        self._closed = False
        self._news = threading.Condition()

    def put(self, message: dict) -> None:
        kind, subject = message["kind"], message.get("id") or message.get("agent", {}).get("id")
        with self._news:
            if self._closed:
                return
            # Taken out first, so that the new one goes to the end.
            for old in ("added", "agent", "removed") if kind == "removed" else (kind,):
                self._changes.pop((old, subject), None)
            self._changes[kind, subject] = message
            self._news.notify_all()

    def put_line(self, agent_id: str, line: dict) -> None:
        with self._news:
            if self._closed:
                return
            lines = self._lines.setdefault(agent_id, deque())
            lines.append((next(self._order), line))
            if len(lines) > MOST_LINES:
                lines.popleft()
                self._dropped[agent_id] = self._dropped.get(agent_id, 0) + 1
            self._news.notify_all()

    def take(self, timeout: float) -> list[dict]:
        """The changes, and after them the activity in a single message."""
        with self._news:
            self._news.wait_for(lambda: self._closed or self._changes or self._lines, timeout)
            for agent_id, dropped in self._dropped.items():
                place, line = self._lines[agent_id][0]
                note = f"{dropped} earlier actions are not shown: there were too many at once"
                self._lines[agent_id][0] = (place, {**line, "tool": "", "detail": note, "findings": []})
            lines = sorted((entry for lines in self._lines.values() for entry in lines), key=lambda entry: entry[0])
            taken = list(self._changes.values())
            if lines:
                taken.append({"kind": "activity", "lines": [line for _, line in lines]})
            self._changes, self._lines, self._dropped = {}, {}, {}
            return taken

    def close(self) -> None:
        with self._news:
            self._closed = True
            self._changes, self._lines, self._dropped = {}, {}, {}
            self._news.notify_all()


class Output:
    """What a program has printed for one terminal of the page. If it is too much, the oldest goes."""

    def __init__(self, modes: bytes = b"") -> None:
        """With the modes that the terminal had, if it is a new one for a program that is already running."""
        self._data = bytearray(modes)
        self._now: dict[bytes, bytes] = {}  # the modes at the end of all that has come
        self._tail = b""
        self._note(modes)
        self._gap = False  # whether something was dropped just before the data
        self._modes: dict[bytes, bytes] = {}
        self._lost = 0
        self._closed = False
        self._news = threading.Condition()

    def put(self, data: bytes) -> None:
        with self._news:
            if self._closed:
                return
            self._data += data
            self._note(data)
            if len(self._data) > MOST_OUTPUT:
                self._drop()
            self._news.notify_all()

    def _note(self, data: bytes) -> None:
        data = self._tail + data
        self._tail = data[-LONGEST_MODE:]
        for modes, value in MODES.findall(data):  # those of the tail are seen twice, in the same order
            for mode in modes.split(b";"):
                self._now.pop(mode, None)
                self._now[mode] = value

    def modes(self) -> bytes:
        """What sets a new terminal as this one is. The program will not repeat it."""
        with self._news:
            return b"".join(b"\x1b[?%s%s" % mode for mode in self._now.items() if mode[0] != PASSING)

    def _drop(self) -> None:
        end = len(self._data) - MOST_OUTPUT // 2
        if found := CLEAN_START.search(self._data, end):
            end = found.start()
        # The program will not repeat the modes it set, such as bracketed paste.
        for modes, value in MODES.findall(self._data[:end]):
            for mode in modes.split(b";"):
                self._modes.pop(mode, None)
                self._modes[mode] = value
        del self._data[:end]
        self._gap = True
        self._lost += end

    def take(self, timeout: float) -> bytes:
        """The next piece, or nothing if none arrives in time."""
        with self._news:
            if self._news.wait_for(lambda: self._closed or self._data, timeout):
                self._news.wait_for(lambda: self._closed or len(self._data) >= PIECE, GATHER)
            piece = bytes(self._data[:PIECE])
            del self._data[:PIECE]
            if piece and self._gap:
                modes = b"".join(b"\x1b[?%s%s" % mode for mode in self._modes.items())
                piece = PLAIN + modes + b"\r\n[Briareo skipped some output here]\r\n" + piece
                self._gap, self._modes = False, {}
            return piece

    def lost(self) -> int:
        """How many bytes were dropped. Told once, when all the rest is taken and nothing else comes."""
        with self._news:
            if not self._lost or self._news.wait_for(lambda: self._closed or self._data, LULL):
                return 0
            lost, self._lost = self._lost, 0
            return lost

    def close(self) -> None:
        with self._news:
            self._closed = True
            self._data.clear()
            self._news.notify_all()
