"""The names of the agents.

A name comes from a folder, from you or from a file that any program can write, and it ends
up in the card that asks about a dangerous command and in the notifications. So it cannot
hide anything, reorder the text around it, fill the screen or be empty.
"""

from __future__ import annotations

import re
import sys
import unicodedata
from collections.abc import Iterable

MAX_NAME = 80
# Characters that are drawn as nothing although Unicode does not class them as controls.
BLANK = {0x34F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0,
         *range(0x180B, 0x1810), *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)}


def hidden(char: str) -> bool:
    # Cc controls, Cf invisible and direction marks, Cs and Co and Cn without a drawing, Zl and Zp new lines.
    return ord(char) in BLANK or unicodedata.category(char) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")


def visible(text: str) -> str:
    """The same text, with a mark in place of whatever would not be seen. For paths."""
    return "".join("\N{REPLACEMENT CHARACTER}" if hidden(char) else char for char in text)


def readable(text: str) -> str:
    """The same, for a text of several lines that a terminal has shown.

    With nothing left that a program could take for a key, whoever gets it sees what you see.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(visible(line.expandtabs(4)).rstrip() for line in lines).strip("\n")


def as_dropped(path: str, windows: bool = sys.platform == "win32") -> str:
    """A path as the terminals write one that is dropped on them. Nothing if its name has something that a terminal would obey."""
    if any(unicodedata.category(char) in ("Cc", "Cs", "Zl", "Zp") for char in path):
        return ""
    if not windows:  # letters of any language stay as they are, and so do the odd spaces of the screenshots
        return "".join(f"\\{char}" if char.isascii() and not re.match(r"[\w@%+=:,./-]", char) else char for char in path)
    if re.fullmatch(r"[\w@+=:./\\-]+", path):
        return path
    # Between double quotes PowerShell would still look for these. It takes the curly quotes for the plain ones.
    return "'" + re.sub(r"(['\u2018-\u201b])", r"\1\1", path) + "'" if re.search(r"[$`\u201c-\u201f]", path) else f'"{path}"'


def clean(text: object) -> str:
    """The text as a name, or an empty string if nothing of it can be seen."""
    if not isinstance(text, str):
        return ""
    # Cut before too, so that a huge text costs nothing.
    kept = "".join(" " if char in "\t\r\n" else "" if hidden(char) else char for char in text[:MAX_NAME * 10])
    name = " ".join(unicodedata.normalize("NFC", kept).split())[:MAX_NAME].strip()
    return name if any(unicodedata.category(char)[0] in "LNPS" for char in name) else ""


def unique(name: str, taken: Iterable[str]) -> str:
    """The name, with a number after it if another agent has it already."""
    taken = {other.casefold() for other in taken}
    found, number = name, 1
    while found.casefold() in taken:
        number += 1
        found = f"{name[:MAX_NAME - len(str(number)) - 1].rstrip()} {number}"
    return found
