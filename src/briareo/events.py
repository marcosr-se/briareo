"""What Briareo knows of any watched agent, whoever makes it.

Each agent has a log, with one JSON line per event, that Briareo reads. The names of the
events and of their fields are those of Claude Code: whoever connects another agent has to
translate its events into these. Before a critical command, the agent also waits for you to
press Reject or Allow in the window.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
import time
from collections.abc import Callable
from pathlib import Path

from .rules import CRITICAL, command_of, redact

WORKING, IDLE, EXITED = "working", "idle", "exited"
# WAITING is for the critical commands Briareo stops, and ASKING for whatever the agent
# asks in the terminal: a permission, a question or a plan to approve.
WAITING, ASKING = "dangerous command", "waiting for you"
# How the window shows an idle agent whose last turn ended while you were not looking.
FINISHED = "finished"
# Its turn ended because of an error, not because it was done.
FAILED = "stopped by an error"
# Before its first event, and when Briareo gets none or cannot read them.
STARTING, NOT_WATCHED = "starting", "not watched"
# A plain terminal, where there is no agent to follow.
OPEN = "open"
# What a terminal says when you open an agent in it and when it is back.
BEGIN, END = "TerminalAgentBegin", "TerminalAgentEnd"
# What a hook says when nobody answered it in time, and the agent asks by itself.
UNANSWERED = "Unanswered"
# You have answered in the terminal what the agent asked there. Not every agent says it.
ANSWERED = "Answered"
# What watched the agent is no longer in it.
UNWATCHED = "Unwatched"

MAX_DETAIL = 20_000

def own_command(*args: str | Path) -> str:
    """The shell command that makes an agent call Briareo back."""
    args = [str(arg) for arg in args]
    if getattr(sys, "frozen", False):
        # The packaged app carries a small console twin, so hooks never touch the Dock.
        return shlex.join([str(Path(sys.executable).with_name("briareo-hook")), *args])
    # Isolated (-I), so Python loads nothing from the project the agent works in.
    return shlex.join([sys.executable, "-I", "-m", "briareo", *args])


def summarize(tool_input: dict) -> str:
    tool_input = tool_input | {"command": command_of(tool_input)}
    for key in ("command", "file_path", "path", "url", "pattern", "query", "description"):
        if tool_input.get(key):
            text = redact(str(tool_input[key]))
            if len(text) > MAX_DETAIL:
                text = f"{text[:MAX_DETAIL]}\n[{len(text) - MAX_DETAIL} more characters not shown]"
            return text
    return ""


def critical_reason(event: dict) -> str:
    return " ".join(f["why"] for f in event.get("findings", []) if f["level"] == CRITICAL)


def state_after(event: dict, current: str) -> str:
    match event.get("event"):
        case "PreToolUse" if critical_reason(event):
            return WAITING
        case "UserPromptSubmit" | "PreToolUse" | "PostToolUse" | "PostToolUseFailure" | "PermissionDenied" | "Answered":
            return WORKING
        case "Unwatched":
            return NOT_WATCHED
        case "Stop" if event.get("running"):
            return WORKING
        case "Stop" | "Interrupt" | "SessionStart":
            return IDLE
        case "StopFailure" if not event.get("subagent"):
            return FAILED
        case "PermissionRequest":
            return ASKING
        case "Notification" if event.get("kind") == "permission_prompt":
            return ASKING
    return current


def conversation_after(event: dict, current: str, valid: Callable[[object], str]) -> str:
    """The session that could be resumed after an event, or an empty string if there is none.

    It changes when you use /clear or /resume, and the last one counts. The log can be
    written by others, so valid checks again that the session looks like one.
    """
    if not (session := valid(event.get("session"))):
        return current
    match event.get("event"):
        case "SessionStart" if event.get("source") in ("startup", "clear"):
            # There is nothing to go back to until something is written in it.
            return ""
        case "SessionStart" | "UserPromptSubmit" | "PreToolUse" | "Stop":
            return session
    return current


def append(log: Path, event: dict) -> None:
    fd = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as file:
        file.write(json.dumps(event, ensure_ascii=False) + "\n")


class LogReader:
    """Reads only the new, complete lines of a log."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._offset = 0

    def read_new(self) -> list[dict]:
        try:
            with self.path.open("rb") as file:
                file.seek(self._offset)
                data = file.read()
        except FileNotFoundError:
            return []
        end = data.rfind(b"\n") + 1
        self._offset += end
        events = []
        for line in data[:end].splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
        return events


def answer_path(log: Path, tool_use_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", tool_use_id) or "unknown"
    return log.with_suffix(".answers") / safe


def write_answer(log: Path, tool_use_id: str, allow: bool) -> None:
    path = answer_path(log, tool_use_id)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text("allow" if allow else "deny")
    temporary.replace(path)


def wait_for_answer(log: Path, tool_use_id: str, timeout: float) -> str:
    """Returns "allow" or "deny", or "ask" when nobody answered in time."""
    path = answer_path(log, tool_use_id)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and os.getppid() != 1:
        try:
            answer = path.read_text()
            path.unlink()
            return answer if answer in ("allow", "deny") else "ask"
        except FileNotFoundError:
            time.sleep(0.1)
    return "ask"
