"""Your own rules: what you want to be asked about before any agent does it.

A rule is some words, such as "git push" or "notes.md". It counts when all of them are in the same
command and in that order, whatever there is between them, or in the path or the address that a tool
is given. It only ever adds a question. Like the other rules, it reads what is written: who wants to
hide a command can get past it.
"""

from __future__ import annotations

import re

from .card import whole
from .names import clean
from .rules import CRITICAL, places

MOST_RULES = 50
_END = re.compile(r"[\n;|&]+")


def valid(rule: object) -> str:
    """The rule as it is kept, or nothing if it cannot be one. A single letter would stop almost everything."""
    rule = clean(rule)
    return rule if sum(char.isalnum() for char in rule) >= 2 else ""


def _words(rule: str) -> list[re.Pattern[str]]:
    return [re.compile((r"(?<!\w)" if word[0].isalnum() else "") + re.escape(word) + (r"(?!\w)" if word[-1].isalnum() else ""), re.IGNORECASE)
            for word in rule.split()]


def find(rule: str, text: str) -> tuple[int, int] | None:
    """From where to where it is in the text, the first time."""
    words, start = _words(rule), 0
    text = text.replace("\\\r\n", "   ").replace("\\\n", "  ")  # a command that goes on in the next line
    while start < len(text):
        end = found.start() if (found := _END.search(text, start)) else len(text)
        at, first = start, None
        for word in words:
            if not (match := word.search(text, at, end)):
                break
            at, first = match.end(), match.start() if first is None else first
        else:
            return first, at
        start = found.end() if found else len(text)
    return None


def apply(rules: list[str], event: dict, tool_input: dict, folder: str | None, tool: str, unsandboxed: bool = False) -> None:
    """Turn the event into one that waits for you, if some rule of yours counts for it."""
    command = tool_input.get("command")
    texts = [tool, *places(tool_input)]
    broken = [rule for rule in rules if any(find(rule, text) for text in texts)]
    if not broken:
        return
    named = ", ".join(f"“{rule}”" for rule in broken[:3]) + (f" and {len(broken) - 3} more" if len(broken) > 3 else "")
    event["findings"] = [*event["findings"], {"rule": "yours", "level": CRITICAL, "why": f"You asked Briareo to stop here: {named}."}]
    spots = [spot for rule in broken if (spot := find(rule, command))] if isinstance(command, str) else []
    event["card"] = whole(tool_input, folder, unsandboxed, tool, spots)
