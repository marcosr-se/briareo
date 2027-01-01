"""Grok Build, which was Cursor's agent for the terminal: how it is launched, watched and answered.

Every agent starts with a plugin of Briareo, given among its arguments (``--plugin-dir``), so
your configuration is never touched. The plugin only has hooks, which call Briareo.

If a hook fails or takes too long Grok runs the tool, unless the hook says that a failure is a no
(``failClosed``), and the one that checks does. The name of the plugin is another one each time
that Briareo opens, so that a project can't have it turned off beforehand.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path

from ..card import whole
from ..channel import Line, Refused, say
from ..events import MAX_DETAIL, critical_reason, default_log_dir, first_line, own_command, own_words, summarize
from ..processes import QUIETLY
from ..rules import assess, redact
from ..yours import apply
from .base import Provider, find_command
from .plugin import leave

MINIMUM_VERSION = (2, 0, 31)  # the first one that Briareo has been tried with. Before the 2 there was no failClosed
VERSION_TIMEOUT = 10
HOOK_TIMEOUT, ANSWER_TIMEOUT = 600, 540
HOOK_EVENTS = ("SessionStart", "SessionEnd", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionDenied",
               "Stop", "StopFailure", "StopCancelled", "SubagentStop", "Notification")
NAMES = {name.lower(): name for name in HOOK_EVENTS}
MAX_ERROR = MAX_NAME = 300
MOST_SETTINGS = 1_000_000
SESSION_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
# With one of these it does something else, or in a place where Briareo cannot watch.
ELSEWHERE = {"agent", "clone", "cloud", "completions", "dashboard", "export", "help", "import", "inspect", "login", "logout", "mcp", "memory", "models",
             "plugin", "sessions", "setup", "update", "version", "worktree", "wrap", "--leader", "--help", "-h", "--version", "-v", "-V"}
# Only the hooks of an organisation run, or the tools do in a process that other sessions share.
BLIND = {"allow_managed_hooks_only": (), "allowManagedHooksOnly": (), "use_leader": ("cli",)}


def grok_problem(env: dict[str, str]) -> str | None:
    try:
        if not (program := find_command("grok", env)):
            raise FileNotFoundError
        # Outside the project, so that nothing in its folder takes part.
        done = subprocess.run([*program, "--version"], env=env, cwd="/", stdin=subprocess.DEVNULL, **QUIETLY,
                              capture_output=True, text=True, errors="replace", timeout=VERSION_TIMEOUT)
    except FileNotFoundError:
        return "Grok Build was not found. Install it from https://docs.grok.com/build/overview and open it again."
    except subprocess.TimeoutExpired:
        return "Grok Build did not answer in time when asked for its version. Open it again to retry."
    except OSError as error:
        return f"Grok Build could not be run: {error.strerror}."
    found = re.search(r"\b([0-9]+)\.([0-9]+)\.([0-9]+)\b", done.stdout)
    if done.returncode or not found:
        return 'Briareo could not read the version of Grok Build. Check what "grok --version" says in a terminal.'
    if tuple(map(int, found.groups())) < MINIMUM_VERSION:
        return (f"Grok Build {found[0]} is too old: Briareo needs {'.'.join(map(str, MINIMUM_VERSION))} or later. "
                'Run "grok update --channel unified" in a terminal and open it again.')
    return None


def setting_that_blinds(env: dict[str, str]) -> tuple[Path, str] | None:
    """The file and the setting that would leave Briareo without its hooks, if there is one. A project can't say any of these."""
    home = Path(env.get("GROK_HOME") or Path.home() / ".grok")
    for file in (*(home / f"{name}.toml" for name in ("config", "managed_config", "requirements")),
                 Path("/etc/grok/managed_config.toml"), Path("/etc/grok/requirements.toml")):
        try:
            with open(file, encoding="utf-8-sig", errors="replace") as opened:
                said = tomllib.loads(opened.read(MOST_SETTINGS))
        except (OSError, ValueError, RecursionError):
            continue  # Grok doesn't understand it either. Without hooks it ends up as not watched
        for name, inside in BLIND.items():
            place = said
            for one in inside:
                place = place.get(one) if isinstance(place, dict) else None
            if isinstance(place, dict) and place.get(name, False) is not False:
                return file, name
    return None


def _command(address: str) -> str:
    if sys.platform != "win32":
        return own_command("--hook", "grok", address)
    # It goes through PowerShell or cmd, and only what has no spaces is the same in both.
    from ..windows.processes import short_path

    program, *args = own_words("--hook", "grok", address)
    return " ".join([short_path(program), *args])


def _files(address: str) -> dict[str, str]:
    command = _command(address)

    def hook(event: str) -> list[dict]:
        one = {"type": "command", "command": command, "timeout": HOOK_TIMEOUT if event == "PreToolUse" else 10}
        return [{"hooks": [one | ({"failClosed": True} if event == "PreToolUse" else {})]}]

    name = f"briareo-{hashlib.sha256(command.encode()).hexdigest()[:12]}"
    return {"plugin.json": json.dumps({"name": name, "description": "Tells Briareo what this agent does", "version": "1.0.0"}),
            "hooks/hooks.json": json.dumps({"hooks": {event: hook(event) for event in HOOK_EVENTS}})}


def plugin_for(address: str) -> Path:
    return leave(default_log_dir() / "grok", _files(address))


def _said(payload: dict, name: str) -> object:
    """A field, which comes written in one way, in the other or in both."""
    return payload[name] if name in payload else payload.get(re.sub(r"(?=[A-Z])", "_", name).lower())


def _text(payload: dict, name: str, most: int = MAX_NAME) -> str:
    return value[:most] if isinstance(value := _said(payload, name), str) else ""


def _name(payload: dict) -> str:
    return NAMES[_text(payload, "hookEventName").replace("_", "").lower()]


def _given(payload: dict) -> tuple[str, dict]:
    """The tool and what it carries."""
    given = _said(payload, "toolInput")
    if _said(payload, "toolInputTruncated") is True or isinstance(given, str):
        # What is missing could be the worst of it.
        raise Refused("It is too long, and Grok Build only says how it begins. Do it in shorter parts.")
    return _text(payload, "toolName"), given if isinstance(given, dict) else {}


def build_event(payload: dict) -> dict | None:
    name = _name(payload)
    event, folder, session = {"event": name}, _text(payload, "cwd", 4096), _text(payload, "sessionId")
    if _text(payload, "subagentType") or name == "SubagentStop":
        # It has its own session. It also says how it begins and ends, which for you is nothing.
        if name in ("UserPromptSubmit", "SessionEnd", "SessionStart", "Stop"):
            return None
        event["subagent"] = session
        if name == "StopCancelled":
            return event | {"event": "SubagentStop"}
    elif name != "SessionEnd":
        event |= ({"session": session} if SESSION_ID.fullmatch(session) else {}) | ({"cwd": folder} if folder else {})
    if call := _text(payload, "toolUseId"):
        event["id"] = call
    match name:
        case "PreToolUse":
            tool, given = _given(payload)
            event |= {"tool": tool, "detail": summarize(given), "findings": [vars(one) for one in assess(given, folder, tool)]}
            if critical_reason(event):
                event["card"] = whole(given, folder, tool=tool)
        case "SessionStart":
            event["source"] = _text(payload, "source", 40)
        case "UserPromptSubmit":
            event["prompt"] = first_line(payload.get("prompt"))
        case "Stop":
            if _text(payload, "reason") not in ("", "end_turn"):
                return None  # it is closing
            tasks = _said(payload, "backgroundTasks")
            event["running"] = [task["id"] for task in (tasks if isinstance(tasks, list) else [])[:200]
                                if isinstance(task, dict) and (task.get("type"), task.get("status")) == ("subagent", "running") and isinstance(task.get("id"), str)]
        case "StopCancelled":
            event["event"] = "Interrupt"
        case "StopFailure":
            detail = _text(payload, "lastAssistantMessage", 5000) or _text(payload, "errorDetails", 5000)
            event |= {"error": _text(payload, "error"), "detail": redact(detail)[:MAX_ERROR]}
        case "Notification":
            if _text(payload, "notificationType") != "permission_prompt":
                return None
            event |= {"kind": "permission_prompt", "detail": redact(_text(payload, "message", 5000))[:MAX_DETAIL]}
    return event


def _answer(decision: str, **more: str) -> None:
    print(json.dumps({"decision": decision, **more}))
    sys.stdout.flush()


def hook_main(address: str, timeout: float = ANSWER_TIMEOUT) -> None:
    """Runs at each event. To allow only means that Briareo doesn't stop it: the permissions of Grok come after."""
    checks = True
    try:
        payload = json.load(sys.stdin)
        checks = _name(payload) == "PreToolUse"
        event = build_event(payload)
        if not checks:
            if event:
                say(address, event)
            return
        tool, given = _given(payload)
        with Line(address) as line:
            apply(line.yours, event, given, _text(payload, "cwd", 4096), tool)
            asked = line.tell(event)
            if not (reason := critical_reason(event)):
                return _answer("allow")
            if not asked:
                raise Refused("Briareo did not ask about it.")
            decision = line.answer(timeout)
            if not decision:
                line.give_up({"event": "PermissionDenied"})
        if decision == "allow":
            return _answer("allow")
        why = f"{'The user rejected this command' if decision else 'Nobody answered'} in Briareo. {reason}"
    except Refused as error:
        why = f"Briareo could not check this, so it was not run. {error}"
    except Exception as error:
        # Never let a failure here turn into a silent approval.
        why = f"Briareo could not check this, so it was not run: {type(error).__name__}."
    if checks:
        # Both ways of saying no, because with the second one it is a no even if the first is not understood.
        _answer("deny", reason=why)
        sys.exit(2)
    print(why, file=sys.stderr)
    sys.exit(1)


class GrokBuild(Provider):
    about = "The agent of Cursor for the terminal, with its new name. It needs an account."
    install = "irm https://x.ai/cli/unified/install.ps1 | iex" if sys.platform == "win32" else "curl -fsSL https://x.ai/cli/unified/install.sh | bash"
    website = "https://docs.grok.com/build/overview"
    watched = True
    speaks_first = False  # its session begins with your first message
    tells_questions = False
    # What answers a permission in its prompt: Enter, or the number of an option.
    answers = frozenset({"\r", *"123456789"})

    def problem(self, env: dict[str, str]) -> str | None:
        return grok_problem(env)

    def blinded(self, folder: str | os.PathLike[str], env: dict[str, str]) -> str | None:
        if found := setting_that_blinds(env):
            return f'{found[0]} has "{found[1]}", so Briareo could neither see nor stop the commands of Grok Build. Take it out and open it again.'
        return None

    def launch(self, address: str, session: str = "", copy: str = "", safe: bool = False) -> list[str]:
        return ["grok", "--plugin-dir", str(plugin_for(address)), *(["--resume", session] if session else [])]

    def typed(self, args: Sequence[str]) -> bool:
        return not any(arg.partition("=")[0] in ELSEWHERE for arg in args if arg[:1] == "-") and not (args and args[0] in ELSEWHERE)

    def told(self, args: Sequence[str]) -> bool:
        return any(arg.partition("=")[0] in ("-p", "--print", "--prompt") for arg in args)

    def failure(self, error: str) -> str:
        return 'Run "grok login" in a terminal.' if error == "authentication_failed" else ""

    def valid_session(self, value: object) -> str:
        return value if isinstance(value, str) and SESSION_ID.fullmatch(value) else ""

    def hook(self, address: str) -> None:
        hook_main(address)


GROK = GrokBuild("grok", "Grok Build", ("grok",))
