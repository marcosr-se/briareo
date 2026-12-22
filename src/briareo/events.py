"""Puente entre Claude Code y la consola.

Cada agente arranca con sus propios hooks (``claude --settings``), así que la
configuración personal del usuario no se toca. El hook añade una línea JSON al
registro de ese agente y la consola la lee.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
import time
from pathlib import Path

from .rules import CRITICAL, assess, redact

HOOK_EVENTS = (
    "SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse",
    "PostToolUseFailure", "PermissionRequest", "PermissionDenied", "Notification",
    "Interrupt", "Stop", "SessionEnd",
)

WORKING, WAITING, IDLE, EXITED = "trabajando", "te espera", "en reposo", "cerrado"


def settings_for(log: Path) -> str:
    """Ajustes de sesión que conectan los hooks de un agente con su registro."""
    command = shlex.join([sys.executable, "-m", "briareo.events", str(log)])
    entry = [{"hooks": [{"type": "command", "command": command, "timeout": 10}]}]
    return json.dumps({"hooks": {name: entry for name in HOOK_EVENTS}})


def summarize(tool: str, tool_input: dict) -> str:
    for key in ("command", "file_path", "path", "url", "pattern", "query", "description"):
        if tool_input.get(key):
            return redact(str(tool_input[key]))[:2000]
    return ""


def build_event(payload: dict) -> dict:
    name = payload.get("hook_event_name", "")
    event = {"ts": time.time(), "event": name}
    if payload.get("tool_use_id"):
        event["id"] = payload["tool_use_id"]
    if name == "PreToolUse":
        tool, tool_input = payload.get("tool_name", ""), payload.get("tool_input") or {}
        event |= {
            "tool": tool,
            "detail": summarize(tool, tool_input),
            "findings": [vars(f) for f in assess(tool, tool_input)],
        }
    elif name == "Notification":
        event |= {"kind": payload.get("notification_type", ""), "detail": payload.get("message", "")}
    return event


def state_after(event: dict, current: str) -> str:
    match event.get("event"):
        case "UserPromptSubmit" | "PreToolUse" | "PostToolUse" | "PostToolUseFailure" | "PermissionDenied":
            return WORKING
        case "Stop" | "Interrupt" | "SessionStart":
            return IDLE
        case "PermissionRequest":
            return WAITING
        case "Notification" if event.get("kind") == "permission_prompt":
            return WAITING
        case "SessionEnd":
            return EXITED
    return current


def update_dangers(event: dict, dangers: dict[str, str]) -> bool:
    """Apunta los comandos críticos sin resolver. Devuelve True si hay uno nuevo."""
    match event.get("event"):
        case "PreToolUse":
            for finding in event.get("findings", []):
                if finding["level"] == CRITICAL:
                    dangers[event.get("id", "")] = finding["why"]
                    return True
        case "PostToolUse" | "PostToolUseFailure" | "PermissionDenied":
            dangers.pop(event.get("id", ""), None)
        case "UserPromptSubmit" | "Interrupt" | "Stop" | "SessionStart" | "SessionEnd":
            dangers.clear()
    return False


def append(log: Path, event: dict) -> None:
    fd = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as file:
        file.write(json.dumps(event, ensure_ascii=False) + "\n")


class LogReader:
    """Lee solo las líneas nuevas y completas de un registro."""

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


def hook_main() -> None:
    payload = json.load(sys.stdin)
    event = build_event(payload)
    append(Path(sys.argv[1]), event)
    critical = [f for f in event.get("findings", []) if f["level"] == CRITICAL]
    if critical:
        # "ask" obliga a que decida una persona; no aprueba ni bloquea por su cuenta.
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": " ".join(f["why"] for f in critical),
        }}, ensure_ascii=False))


if __name__ == "__main__":
    hook_main()
