"""The bridge between Claude Code and Briareo.

Every agent starts with its own hooks (``claude --settings``), so your personal
configuration is never touched. The hook appends one JSON line per event to that
agent's log, and Briareo reads it. Before a critical command, the hook also waits
for you to press Reject or Allow in the window.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

from .rules import CRITICAL, assess, redact
from .usage import usage_path

HOOK_EVENTS = (
    "SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse",
    "PostToolUseFailure", "PermissionRequest", "PermissionDenied", "Notification",
    "Interrupt", "Stop", "SubagentStop", "SessionEnd",
)

WORKING, IDLE, EXITED = "working", "idle", "exited"
# WAITING is for the critical commands Briareo stops, and ASKING for whatever Claude Code
# asks in the terminal: a permission, a question or a plan to approve.
WAITING, ASKING = "dangerous command", "waiting for you"
# How the window shows an idle agent whose last turn ended while you were not looking.
FINISHED = "finished"
# Before its first event, and when Briareo gets none or cannot read them.
STARTING, NOT_WATCHED = "starting", "not watched"

# If the hook ran out of time, Claude Code would block the command without asking. That
# is why it stops waiting earlier and hands the question over to Claude Code's prompt.
HOOK_TIMEOUT = 600
ANSWER_TIMEOUT = 540
MAX_DETAIL = 20_000

# Session ids end up among the arguments of claude, so nothing else is taken as one.
SESSION_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def valid_session(value: object) -> str:
    """The session id, or an empty string if it does not look exactly like one."""
    return value if isinstance(value, str) and SESSION_ID.fullmatch(value) else ""


def own_command(flag: str, path: Path) -> str:
    """The shell command that makes Claude Code call Briareo back."""
    if getattr(sys, "frozen", False):
        # The packaged app carries a small console twin, so hooks never touch the Dock.
        return shlex.join([str(Path(sys.executable).with_name("briareo-hook")), flag, str(path)])
    # Isolated (-I), so Python loads nothing from the project the agent works in.
    return shlex.join([sys.executable, "-I", "-m", "briareo", flag, str(path)])


def settings_for(log: Path, copy: bool = False) -> str:
    """Session settings that connect an agent to Briareo: its hooks and its usage figures."""
    def entry(name: str) -> list:
        hook = {"type": "command", "command": own_command("--hook", log), "timeout": 10}
        if name == "PreToolUse":
            # If the check itself fails, the tool does not run.
            hook |= {"timeout": HOOK_TIMEOUT, "onFailure": "block"}
        return [{"hooks": [hook]}]

    # An isolated copy starts from what is committed here. Otherwise it would start from the
    # main branch of the remote, which may lack your last commits.
    base = {"worktree": {"baseRef": "head"}} if copy else {}
    return json.dumps(base | {
        # Stated here because these settings take precedence over the project's.
        "disableAllHooks": False,
        "hooks": {name: entry(name) for name in HOOK_EVENTS},
        "statusLine": {"type": "command", "command": own_command("--status", usage_path(log.parent))},
    })


def summarize(tool_input: dict) -> str:
    for key in ("command", "file_path", "path", "url", "pattern", "query", "description"):
        if tool_input.get(key):
            text = redact(str(tool_input[key]))
            if len(text) > MAX_DETAIL:
                text = f"{text[:MAX_DETAIL]}\n[{len(text) - MAX_DETAIL} more characters not shown]"
            return text
    return ""


def build_event(payload: dict) -> dict:
    name = payload.get("hook_event_name", "")
    event = {"ts": time.time(), "event": name}
    if payload.get("tool_use_id"):
        event["id"] = payload["tool_use_id"]
    if session := valid_session(payload.get("session_id")):
        event["session"] = session
    if payload.get("agent_id"):
        event["subagent"] = payload["agent_id"]
    elif name != "SessionEnd" and isinstance(payload.get("cwd"), str):
        # When it ends in an isolated copy, Claude Code may have already left it.
        event["cwd"] = payload["cwd"]
    if name == "PreToolUse":
        tool, tool_input = payload.get("tool_name", ""), payload.get("tool_input") or {}
        event |= {
            "tool": tool,
            "detail": summarize(tool_input),
            "findings": [vars(f) for f in assess(tool, tool_input)],
        }
    elif name == "PermissionRequest":
        # It comes without the id of the call, which has to be found by its contents.
        event |= {"tool": payload.get("tool_name", ""), "detail": summarize(payload.get("tool_input") or {})}
    elif name == "Stop":
        # The turn is over, but these go on, and Claude takes another turn when they end.
        event["running"] = [task.get("id") for task in payload.get("background_tasks") or []
                            if isinstance(task, dict) and (task.get("type"), task.get("status")) == ("subagent", "running")]
    elif name == "SessionStart":
        event["source"] = payload.get("source", "")
    elif name == "Notification":
        event |= {"kind": payload.get("notification_type", ""), "detail": payload.get("message", "")}
    return event


def critical_reason(event: dict) -> str:
    return " ".join(f["why"] for f in event.get("findings", []) if f["level"] == CRITICAL)


def state_after(event: dict, current: str) -> str:
    match event.get("event"):
        case "PreToolUse" if critical_reason(event):
            return WAITING
        case "UserPromptSubmit" | "PreToolUse" | "PostToolUse" | "PostToolUseFailure" | "PermissionDenied":
            return WORKING
        case "Stop" if event.get("running"):
            return WORKING
        case "Stop" | "Interrupt" | "SessionStart":
            return IDLE
        case "PermissionRequest":
            return ASKING
        case "Notification" if event.get("kind") == "permission_prompt":
            return ASKING
    return current


def conversation_after(event: dict, current: str) -> str:
    """The session that could be resumed after an event, or an empty string if there is none.

    It changes when you use /clear or /resume, and the last one counts.
    """
    if not (session := valid_session(event.get("session"))):
        return current
    match event.get("event"):
        case "SessionStart" if event.get("source") in ("startup", "clear"):
            # Claude Code keeps nothing of a session until something is written in it.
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


def _print_decision(decision: str, reason: str) -> None:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
        "permissionDecisionReason": reason,
    }}))


def hook_main(log: Path, timeout: float = ANSWER_TIMEOUT) -> None:
    try:
        payload = json.load(sys.stdin)
    except (ValueError, RecursionError):
        payload = None
    if not isinstance(payload, dict):
        # Exit code 2 is how a hook tells Claude Code to block the action.
        print("Briareo could not read what Claude Code sent.", file=sys.stderr)
        sys.exit(2)
    try:
        event = build_event(payload)
        append(log, event)
        if reason := critical_reason(event):
            decision = wait_for_answer(log, event.get("id", ""), timeout)
            if decision == "deny":
                reason = f"The user rejected this command in Briareo. {reason}"
            _print_decision(decision, reason)
    except Exception as error:
        # Never let a failure here turn into a silent approval.
        if payload.get("hook_event_name") != "PreToolUse":
            raise
        _print_decision("ask", f"Briareo could not check this command: {error}")
