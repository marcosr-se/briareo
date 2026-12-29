"""What Briareo stopped and what you answered, read from the logs of the agents.

The logs are only a record: whatever runs as you can write in them. So nothing here decides
anything, and what is not as it should be is left out.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from pathlib import Path

from .card import rows
from .events import DECIDED, UNANSWERED, critical_reason
from .logs import KEPT_BYTES, listed

HARMLESS = "Harmless"  # you say that it was a false alarm, or that it was not after all
MOST = 200  # the newest ones
LONGEST = 200_000  # characters of a line that is worth reading
OF_INTEREST = re.compile(rb'"critical"|"event": "(?:Decided|Unanswered|Harmless)"')
ANSWERS = ("allow", "deny")


def _events(log: Path) -> Iterator[dict]:
    """Only those that matter here, without understanding the rest of what can be a long file."""
    try:
        fd = os.open(log, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    except OSError:
        return
    with os.fdopen(fd, "rb") as file:
        try:
            for line in file:
                if len(line) > LONGEST or not OF_INTEREST.search(line):
                    continue
                try:
                    event = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(event, dict) and type(event.get("ts")) in (int, float):
                    yield event
        except OSError:
            return


def _text(event: dict, name: str) -> str:
    return value if isinstance(value := event.get(name), str) else ""


def _stopped(log: Path) -> list[dict]:
    found: list[dict] = []
    for event in _events(log):
        name, call, detail = event.get("event"), _text(event, "id"), _text(event, "detail")
        if name == "PreToolUse":
            try:
                why = critical_reason(event)
            except (KeyError, TypeError, AttributeError):
                continue
            if why:
                found.append({"id": f"{log.name}/{event['ts']!r}", "ts": event["ts"], "call": call, "detail": detail, "why": why,
                              "folder": _text(event, "cwd"), "answer": "", "waited": None, "harmless": False})
        elif name == HARMLESS:
            for one in found:
                if one["ts"] == event.get("of"):
                    one["harmless"] = event.get("harmless") is True
        elif name in (DECIDED, UNANSWERED):
            answer = event.get("answer") if name == DECIDED else "none"
            if name == DECIDED and answer not in ANSWERS:
                continue
            for one in found:
                if not one["answer"] and one["call"] == call and (name == UNANSWERED or one["detail"] == detail):
                    waited = event.get("waited")
                    one["answer"], one["waited"] = answer, waited if type(waited) in (int, float) else None
                    break
    return found


def stopped(folder: Path) -> list[dict]:
    """The commands that waited for you, the newest first."""
    found: list[dict] = []
    room = 2 * KEPT_BYTES  # those in use can take more than what is kept
    for log, seen in reversed(listed(folder)):
        if (room := room - seen.st_size) < 0:
            break
        found += [one | {"log": log} for one in _stopped(log)]
    return sorted(found, key=lambda one: one["ts"], reverse=True)[:MOST]


def shown(one: dict, agent: str, folder: str) -> dict:
    """One of them for the page, with whatever would not be seen written with its name."""
    card = {"parts": [[one["detail"], False]], "cut": 0, "unsandboxed": False, "folder": ""}
    return {name: one[name] for name in ("id", "ts", "why", "answer", "waited", "harmless")} | {
        "agent": agent, "folder": folder, "rows": rows(card), "line": " ".join(one["detail"].split())[:200]}


def mark(folder: Path, id: str, harmless: bool) -> bool:
    """Write down what you say of one of them, next to it. Returns whether it is still there."""
    name, _, ts = id.partition("/")
    for log, seen in listed(folder):
        if log.name != name:
            continue
        for one in _stopped(log):
            if repr(one["ts"]) == ts:
                try:
                    # Never made again if it has just been deleted.
                    fd = os.open(log, os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
                    with os.fdopen(fd, "ab") as file:
                        file.write(json.dumps({"event": HARMLESS, "of": one["ts"], "harmless": harmless, "ts": one["ts"]}).encode() + b"\n")
                    os.utime(log, ns=(seen.st_atime_ns, seen.st_mtime_ns))  # so that it goes when it had to
                except OSError:
                    return False
                return True
    return False
