"""What Briareo knows of any watched agent, whoever makes it.

They reach Briareo through ``channel.py``, and Briareo keeps them in the log of each agent. The
names of the events and of their fields are those of Claude Code: whoever connects another
agent has to translate its events into these. Before a critical command, the agent also waits
for you to press Reject or Allow in the window.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from . import card
from .names import clean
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
# The same, in an agent that says nothing until your first message.
READY = "ready"
# A plain terminal, where there is no agent to follow.
OPEN = "open"
# What a terminal says when you open an agent in it and when it is back.
BEGIN, END = "TerminalAgentBegin", "TerminalAgentEnd"
# What a hook says when nobody answered it in time, and the agent asks by itself.
UNANSWERED = "Unanswered"
# What had stopped by an error has gone on by itself.
RESUMED = "Resumed"
# What works apart from the conversation, like a review, asks its model for something or has its answer. Nothing says that it is over,
# but after the last answer there is neither a tool nor another request.
APART, APART_ANSWERED = "Apart", "ApartAnswered"
# You have answered in the terminal what the agent asked there. Not every agent says it.
ANSWERED = "Answered"
# What you pressed in the card of a dangerous command. Only Briareo writes it: with its answer, ``checked`` does not take it from anybody.
DECIDED = "Decided"
# What watched the agent is no longer in it.
UNWATCHED = "Unwatched"
# How much of the subscription is used.
LIMITS = "Limits"

MAX_DETAIL = 20_000
MAX_PROMPT = 200


def default_log_dir() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Briareo"
    base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(base) / "briareo"


def own_program() -> str:
    """The program that agents and terminals run to talk to Briareo."""
    # The packaged app carries a small console twin, so hooks never touch the Dock.
    return str(Path(sys.executable).with_name("briareo-hook.exe" if sys.platform == "win32" else "briareo-hook")) if getattr(sys, "frozen", False) else sys.executable


def own_programs() -> tuple[str, ...]:
    """The program that calls Briareo back and, on Windows, the one that its Python opens in its place without the app."""
    if sys.platform == "win32" and not getattr(sys, "frozen", False):
        return sys._base_executable, own_program()
    return (own_program(),)


def own_words(*args: str | Path) -> list[str]:
    """How an agent calls Briareo back."""
    # Isolated (-I), so Python loads nothing from the project the agent works in.
    return [own_program(), *([] if getattr(sys, "frozen", False) else ["-I", "-m", "briareo"]), *map(str, args)]


def own_command(*args: str | Path) -> str:
    """The same, for a shell."""
    return shlex.join(own_words(*args))


def summarize(tool_input: dict) -> str:
    tool_input = tool_input | {"command": command_of(tool_input)}
    for key in ("command", "file_path", "path", "url", "pattern", "query", "description"):
        if tool_input.get(key):
            text = redact(str(tool_input[key]))
            if len(text) > MAX_DETAIL:
                text = f"{text[:MAX_DETAIL]}\n[{len(text) - MAX_DETAIL} more characters not shown]"
            return text
    return ""


def first_line(prompt: object) -> str:
    """How a message of yours begins, to know it again in the window. Nothing if it is not yours, but of a subagent that ends."""
    if not isinstance(prompt, str) or prompt.lstrip().startswith("<task-notification"):
        return ""
    line = next((line for line in prompt[:MAX_DETAIL].splitlines() if line.strip()), "")
    return clean(redact(line)[:MAX_PROMPT])


def critical_reason(event: dict) -> str:
    return " ".join(f["why"] for f in event.get("findings", []) if f["level"] == CRITICAL)


def state_after(event: dict, current: str) -> str:
    match event.get("event"):
        case "PreToolUse" if critical_reason(event):
            return WAITING
        case "UserPromptSubmit" | "Apart" | "PreToolUse" | "PostToolUse" | "PostToolUseFailure" | "PermissionDenied" | "Answered":
            return WORKING
        case "Resumed" if current == FAILED:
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

    It changes when you use /clear or /resume, and the last one counts. What the agent runs can
    also send events, so valid checks again that the session looks like one.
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


# What an event can say, and how long each text can be. What the agent runs can also send
# events, so anything else is not accepted.
TEXTS = {"event": 40, "id": 300, "session": 100, "subagent": 300, "cwd": 4096, "tool": 500, "detail": MAX_DETAIL + 100,
         "error": 300, "source": 40, "kind": 100, "provider": 40, "turn": 100, "effort": 20, "model": 60, "prompt": MAX_PROMPT}
MOST_ITEMS = 200


def checked(event: object) -> dict:
    """The event, if it is made as it should be. ValueError if not."""
    if not isinstance(event, dict) or not isinstance(event.get("event"), str):
        raise ValueError("not an event")
    found = {}
    for name, value in event.items():
        if name in TEXTS:
            right = isinstance(value, str) and len(value) <= TEXTS[name]
        elif name == "findings":
            right = isinstance(value, list) and len(value) <= MOST_ITEMS and all(
                isinstance(one, dict) and {"level", "why"} <= set(one) and all(isinstance(text, str) and len(text) <= 1000 for text in one.values())
                for one in value)
        elif name == "running":
            right = isinstance(value, list) and len(value) <= MOST_ITEMS and all(isinstance(one, str) for one in value)
        elif name == "card":
            right = card.right(value)
        elif name in ("tokens", "limits"):
            right = isinstance(value, dict)
        elif name == "context":
            right = type(value) is int and 0 <= value <= 100
        elif name == "cost":
            right = type(value) in (int, float)
        else:
            right = name in ("watched", "safe", "told") and isinstance(value, bool)
        if not right:
            raise ValueError(f"wrong {name[:40]}")
        found[name] = value
    if found["event"] == "PreToolUse" and not {"tool", "detail", "findings"} <= set(found):
        raise ValueError("incomplete")
    return found


_appending = threading.Lock()  # on Windows, two that write at the end at once can write over each other


def append(log: Path, event: dict) -> None:
    """Keep an event in the log of its agent. It is only a record: Briareo does not read it."""
    line = json.dumps(event, ensure_ascii=False) + "\n"
    with _appending:
        fd = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "a", encoding="utf-8", errors="backslashreplace") as file:
            file.write(line)
