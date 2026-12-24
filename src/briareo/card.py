"""The card that asks about a dangerous command: all that it carries, with nothing out of sight.

The hook sends the whole text, which only goes to the window: what is kept in the log has the
credentials hidden. The hub makes the rows, so that the page only has to draw them.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from collections.abc import Sequence

from .names import hidden
from .rules import command_of, critical_parts

MOST_TEXT = 100_000
MOST_LINES = 5_000
MOST_PATH = 5_000
# Fewer than these can be seen as they are.
BLANK_LINES = 3
SPACES = 40
# What goes with a command and does not change what it runs, or is shown in another place.
ASIDE = {"command", "description", "timeout", "run_in_background", "dangerouslyDisableSandbox", "workdir"}
_WIDE = re.compile(rf"[ \t]{{{SPACES},}}")


def _all_of(tool_input: dict) -> str:
    """What a tool that is not only a command carries."""
    found = []
    for name, value in tool_input.items():
        value = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
        found.append(f"{name}:\n{value}" if "\n" in value else f"{name}: {value}")
    return "\n".join(found)


def whole(tool_input: dict, folder: str | os.PathLike[str] | None, unsandboxed: bool = False, tool: str = "Bash",
          more: Sequence[tuple[int, int]] = ()) -> dict:
    """What a tool is about to do, in parts that say whether they are dangerous, and how much was left out."""
    command = command_of(tool_input)
    only = bool(command) and set(tool_input) <= ASIDE
    text = command if only else _all_of(tool_input)
    # The rest are not one text in which a place can be pointed at.
    spots = critical_parts(tool_input, folder, tool) if only and isinstance(tool_input["command"], str) else []
    lines = text.split("\n", MOST_LINES)
    end = min(MOST_TEXT, len(text) - len(lines[MOST_LINES]) if len(lines) > MOST_LINES else len(text))
    if text is command:
        spots = sorted([*spots, *more])
    parts, at = [], 0
    for start, stop in spots:
        start, stop = min(max(start, at), end), min(max(stop, at), end)
        parts += [[text[at:start], False], [text[start:stop], True]]
        at = stop
    parts.append([text[at:end], False])
    workdir = tool_input.get("workdir")
    place = os.path.join(folder or "", os.path.expanduser(workdir)) if isinstance(workdir, str) and workdir else folder
    return {"parts": [part for part in parts if part[0]], "cut": len(text) - end, "unsandboxed": unsandboxed,
            "folder": os.path.normpath(place)[:MOST_PATH] if place else ""}


def right(card: object) -> bool:
    """Whether it is made as it should be."""
    return (isinstance(card, dict) and set(card) == {"parts", "cut", "unsandboxed", "folder"}
            and isinstance(card["folder"], str) and len(card["folder"]) <= MOST_PATH
            and isinstance(card["unsandboxed"], bool) and type(card["cut"]) is int and card["cut"] >= 0
            and isinstance(card["parts"], list)
            and all(isinstance(part, list) and len(part) == 2 and isinstance(part[0], str) and isinstance(part[1], bool) for part in card["parts"])
            and sum(len(part[0]) + 1 for part in card["parts"]) <= 3 * MOST_TEXT)


def _odd(char: str) -> bool:
    """Not drawn, or drawn as an ordinary space without being one."""
    return char != "\t" and hidden(char) or unicodedata.category(char) == "Zs" and char != " "


def _drawn(text: str, kind: str) -> list[list[str]]:
    """A part of a line, with whatever would not be seen written with its name."""
    found, plain = [], ""
    at = 0
    while at < len(text):
        if wide := _WIDE.match(text, at):
            name, at = f"⟨{len(wide[0])} spaces⟩", wide.end()
        else:
            char, at = text[at], at + 1
            if not _odd(char):
                plain += char
                continue
            name = f"⟨U+{ord(char):04X}⟩"
        found += [[plain, kind], [name, "odd"]]
        plain = ""
    return [part for part in (*found, [plain, kind]) if part[0]]


def rows(card: dict) -> list[dict]:
    """The lines with their numbers. Several blank ones together are a single row that says how many."""
    lines: list[list[list]] = [[]]
    for text, dangerous in card["parts"]:
        first, *others = text.split("\n")
        lines[-1].append([first, dangerous])
        lines += [[[other, dangerous]] for other in others]
    found, at = [], 0
    while at < len(lines):
        end = at
        while end < len(lines) and not "".join(text for text, _ in lines[end]).strip(" \t"):
            end += 1
        if end - at >= BLANK_LINES:
            found.append({"line": at + 1, "blank": end - at, "parts": []})
            at = end
            continue
        found.append({"line": at + 1, "parts": [part for text, dangerous in lines[at] for part in _drawn(text, "bad" if dangerous else "")]})
        at += 1
    return found
