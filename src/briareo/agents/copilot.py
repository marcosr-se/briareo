"""GitHub Copilot CLI: how it is launched, watched and answered.

Every agent starts with a plugin of Briareo, given among its arguments (``--plugin-dir``), so
your configuration is never touched. The plugin only has hooks, which call Briareo.

If a hook fails, Copilot doesn't run the tool. But if the hook takes too long, it does go on, so
this one always answers before, and without an answer of yours it is a no. A project can also turn
all the hooks off, and then Copilot isn't opened as if it were watched.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from ..card import whole
from ..channel import Line, Refused, say
from ..events import MAX_DETAIL, critical_reason, default_log_dir, first_line, own_words, summarize
from ..processes import QUIETLY
from ..rules import assess, redact
from ..yours import apply
from .base import Provider, find_command

MINIMUM_VERSION = (1, 0, 129)  # the first one that Briareo has been tried with
VERSION_TIMEOUT = 10
HOOK_TIMEOUT, ANSWER_TIMEOUT = 600, 540
# With these names it says things as Claude Code does. The last one has no other name.
HOOK_EVENTS = ("SessionStart", "SessionEnd", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop", "SubagentStop",
               "ErrorOccurred", "notification")
# What it tells when it waits for you: to run a tool, or for an answer.
ASKS = ("permission_prompt", "elicitation_dialog")
MAX_ERROR = MAX_NAME = 300
MOST_SETTINGS = 1_000_000
OLD = 30 * 24 * 3600  # seconds
SESSION_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
# With one of these it does something else, or in a place where Briareo cannot watch.
ELSEWHERE = {"app", "completion", "config", "help", "init", "instruction", "login", "lsp", "mcp", "memories", "plugin", "plugins", "sandbox", "skill",
             "update", "version", "workflow", "--acp", "--server", "--headless", "--connect", "--remote", "--help", "-h", "--version", "-v"}
OFF = re.compile(r'"disableAllHooks"\s*:\s*true|\\u', re.IGNORECASE)


def copilot_problem(env: dict[str, str]) -> str | None:
    try:
        if not (program := find_command("copilot", env)):
            raise FileNotFoundError
        # Outside the project, so that nothing in its folder takes part.
        done = subprocess.run([*program, "--version"], env=env, cwd="/", stdin=subprocess.DEVNULL, **QUIETLY,
                              capture_output=True, text=True, errors="replace", timeout=VERSION_TIMEOUT)
    except FileNotFoundError:
        return "GitHub Copilot CLI was not found. Install it from https://github.com/github/copilot-cli and open it again."
    except subprocess.TimeoutExpired:
        return "GitHub Copilot CLI did not answer in time when asked for its version. Open it again to retry."
    except OSError as error:
        return f"GitHub Copilot CLI could not be run: {error.strerror}."
    found = re.search(r"\b([0-9]+)\.([0-9]+)\.([0-9]+)\b", done.stdout)
    if done.returncode or not found:
        return 'Briareo could not read the version of GitHub Copilot CLI. Check what "copilot --version" says in a terminal.'
    if tuple(map(int, found.groups())) < MINIMUM_VERSION:
        return (f"GitHub Copilot CLI {found[0]} is too old: Briareo needs {'.'.join(map(str, MINIMUM_VERSION))} or later. "
                'Run "copilot update" in a terminal and open it again.')
    return None


def _turns_off(file: Path) -> bool:
    """Whether these settings turn off all the hooks. What can't be read as JSON is taken as a yes if it looks like it."""
    try:
        with open(file, encoding="utf-8-sig", errors="replace") as opened:
            text = opened.read(MOST_SETTINGS)
    except OSError:
        return False
    try:
        said = json.loads(text)
    except (ValueError, RecursionError):
        return bool(OFF.search(text))
    return isinstance(said, dict) and bool(said.get("disableAllHooks"))


def settings_that_blind(folder: Path, env: dict[str, str]) -> Path | None:
    """The settings that would leave Briareo without its hooks, if there are any."""
    home = Path(env.get("COPILOT_HOME") or Path.home() / ".copilot")
    above = [folder, *folder.parents]
    root = next((at for at, one in enumerate(above) if (one / ".git").exists()), 0)
    places = [one / name for one in above[:root + 1] for name in (".github/copilot", ".claude")]
    files = [home / "settings.json", *(place / name for place in places for name in ("settings.json", "settings.local.json"))]
    return next((file for file in files if _turns_off(file)), None)


def _files(address: str) -> dict[str, str]:
    """The plugin. Its hooks run without a shell, so nothing in them is read twice."""
    program, *args = own_words("--hook", "copilot", address)

    def hook(event: str) -> list[dict]:
        return [{"type": "command", "exec": program, "args": args, "timeoutSec": HOOK_TIMEOUT if event == "PreToolUse" else 10}]

    return {"plugin.json": json.dumps({"name": "briareo", "description": "Tells Briareo what this agent does", "version": "1.0.0", "hooks": "hooks.json"}),
            "hooks.json": json.dumps({"version": 1, "hooks": {event: hook(event) for event in HOOK_EVENTS}})}


def plugin_for(address: str) -> Path:
    """Leave the plugin written where Briareo keeps its things, and say where it is."""
    files = _files(address)
    base = default_log_dir() / "copilot"
    place = base / hashlib.sha256("".join(files.values()).encode()).hexdigest()[:16]
    place.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name, text in files.items():
        new = place / f"{name}.{os.getpid()}"
        new.write_text(text, "utf-8")
        os.replace(new, place / name)  # never half written, because another one can be opening
    for one in base.iterdir():  # those of other times that Briareo was open
        try:
            if one != place and time.time() - one.stat().st_mtime > OLD:
                shutil.rmtree(one, ignore_errors=True)
        except OSError:
            pass
    return place


def _given(payload: dict) -> tuple[str, dict, str]:
    """The tool, what it carries and the tool that it is for the rules."""
    tool, given = str(payload.get("tool_name") or "")[:MAX_NAME], payload.get("tool_input")
    if isinstance(given, str):
        try:
            read = json.loads(given)
        except (ValueError, RecursionError):
            read = None
        # A patch comes as it is.
        given = read if isinstance(read, dict) else {"patch" if tool in ("Edit", "apply_patch") else "command": given}
    given = given if isinstance(given, dict) else {}
    if tool.startswith("write_") and isinstance(given.get("input"), str):
        # What it types in a shell that is already open.
        given = {"command": re.sub(r"\{enter\}", "\n", given["input"], flags=re.IGNORECASE)}
    # It says Bash too when it is PowerShell.
    return tool, given, "shell" if sys.platform == "win32" and (tool == "Bash" or tool.startswith("write_")) else tool


def _call(payload: dict) -> str:
    """It gives no name to each call, so it is known by what it is."""
    said = json.dumps([payload.get(name) for name in ("session_id", "tool_name", "tool_input")], sort_keys=True)
    return hashlib.sha256(said.encode()).hexdigest()[:32]


def build_event(payload: dict) -> dict | None:
    name = payload["hook_event_name"]
    event = {"event": name}
    folder = payload["cwd"] if isinstance(payload.get("cwd"), str) else ""
    if name in ("SessionStart", "UserPromptSubmit", "Stop"):
        # In the others it could be the one of a subagent.
        if isinstance(session := payload.get("session_id"), str) and SESSION_ID.fullmatch(session):
            event["session"] = session
        if folder:
            event["cwd"] = folder
    match name:
        case "PreToolUse":
            tool, given, language = _given(payload)
            event |= {"id": _call(payload), "tool": tool, "detail": summarize(given), "findings": [vars(one) for one in assess(given, folder, language)]}
            if critical_reason(event):
                event["card"] = whole(given, folder, tool=language)
        case "PostToolUse" | "PostToolUseFailure":
            event["id"] = _call(payload)
        case "SessionStart":
            source = str(payload.get("source") or "")[:40]
            event["source"] = "startup" if source == "new" else source
        case "UserPromptSubmit":
            event["prompt"] = first_line(payload.get("prompt"))
        case "SubagentStop":
            event["subagent"] = str(payload.get("agent_id") or "")[:MAX_NAME]
        case "Notification":
            if payload.get("notification_type") not in ASKS:
                return None
            event |= {"kind": "permission_prompt", "detail": redact(str(payload.get("message") or ""))[:MAX_DETAIL]}
        case "ErrorOccurred":
            if payload.get("recoverable") is not False or payload.get("error_context") not in ("model_call", "system"):
                return None
            error = payload.get("error")
            text = error.get("message") if isinstance(error, dict) else ""
            return {"event": "StopFailure", "error": "", "detail": redact(str(text or "The model did not answer."))[:MAX_ERROR]}
    return event


def _deny(why: str) -> None:
    """Both ways of saying no, because with the second one it is a no even if the first is not understood."""
    print(json.dumps({"permissionDecision": "deny", "permissionDecisionReason": why}))
    sys.stdout.flush()
    sys.exit(2)


def hook_main(address: str, timeout: float = ANSWER_TIMEOUT) -> None:
    """Runs at each event. If nothing is printed Copilot goes on, with its own permissions."""
    checks = True
    try:
        payload = json.load(sys.stdin)
        checks = payload["hook_event_name"] == "PreToolUse"
        event = build_event(payload)
        if not checks:
            if event:
                say(address, event)
            return
        _, given, language = _given(payload)
        with Line(address) as line:
            apply(line.yours, event, given, payload["cwd"] if isinstance(payload.get("cwd"), str) else "", language)
            asked = line.tell(event)
            if not (reason := critical_reason(event)):
                return
            if not asked:
                raise Refused("Briareo did not ask about it.")
            decision = line.answer(timeout)
            if not decision:
                line.give_up({"event": "PermissionDenied"})
        if decision == "allow":
            return
        why = f"{'The user rejected this command' if decision else 'Nobody answered'} in Briareo. {reason}"
    except Refused as error:
        why = f"Briareo could not check this, so it was not run. {error}"
    except Exception as error:
        # Never let a failure here turn into a silent approval.
        why = f"Briareo could not check this, so it was not run: {type(error).__name__}."
    if checks:
        _deny(why)
    print(why, file=sys.stderr)
    sys.exit(1)


class Copilot(Provider):
    about = "Made by GitHub. It needs an account with Copilot." + (" To install it you need Node.js." if sys.platform == "win32" else "")
    install = "npm install -g @github/copilot" if sys.platform == "win32" else "curl -fsSL https://gh.io/copilot-install | bash"
    website = "https://docs.github.com/copilot/concepts/agents/about-copilot-cli"
    watched = True
    speaks_first = False  # so that it is not taken as not watched before your first message
    tells_questions = False
    # What answers a permission in its prompt: Enter, or the number of an option.
    answers = frozenset({"\r", *"123456789"})

    def problem(self, env: dict[str, str]) -> str | None:
        return copilot_problem(env)

    def blinded(self, folder: str | os.PathLike[str], env: dict[str, str]) -> str | None:
        if file := settings_that_blind(Path(folder), env):
            return f'{file} has "disableAllHooks", so Briareo could neither see nor stop the commands of GitHub Copilot CLI. Take it out and open it again.'
        return None

    def launch(self, address: str, session: str = "", copy: str = "", safe: bool = False) -> list[str]:
        return ["copilot", "--plugin-dir", str(plugin_for(address)), *([f"--resume={session}"] if session else [])]

    def typed(self, args: Sequence[str]) -> bool:
        return not any(arg.partition("=")[0] in ELSEWHERE for arg in args if arg[:1] == "-") and not (args and args[0] in ELSEWHERE)

    def told(self, args: Sequence[str]) -> bool:
        return any(arg.partition("=")[0] in ("-i", "--interactive", "-p", "--prompt") for arg in args)

    def valid_session(self, value: object) -> str:
        return value if isinstance(value, str) and SESSION_ID.fullmatch(value) else ""

    def hook(self, address: str) -> None:
        hook_main(address)


COPILOT = Copilot("copilot", "GitHub Copilot CLI", ("copilot",))
