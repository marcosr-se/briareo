"""The title that a program gives to its terminal. The agents write there what the conversation is about."""

from __future__ import annotations

import re

LONGEST = 1000  # bytes. What is longer is not a title
TITLE = re.compile(rb"\x1b\][02];([^\x00-\x1f\x7f]{0,%d})(?:\x07|\x1b\\)" % LONGEST)


class Titles:
    """Finds the titles in the output of one program, which comes in pieces that can cut one in two."""

    def __init__(self) -> None:
        self._half = b""

    def put(self, data: bytes) -> str | None:
        """The last title in this piece, or None if there is none."""
        data = self._half + data
        found, end = None, 0
        if b"\x1b]" in data:
            for match in TITLE.finditer(data):
                found, end = match[1], match.end()
        start = data.find(b"\x1b]", max(end, len(data) - LONGEST - 6))
        # A lone Esc at the end can be the start of one, or the end of the one that is half written.
        self._half = data[start:] if start >= 0 else b"\x1b" if data.endswith(b"\x1b") else b""
        return None if found is None else found.decode("utf-8", "replace")
