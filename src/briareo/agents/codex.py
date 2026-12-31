"""Codex: how it is launched, watched and answered.

Every agent starts with hooks of its own, given among its arguments (``-c``), so your
configuration is never touched. Codex only runs the hooks that somebody has approved, and
knows them by a fingerprint. Briareo gives those of its own hooks in the same way, for that
session and nothing else: the ones of a project still have to be approved by you.

It says nothing until your first message, so until then Briareo cannot know that it hears it.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from collections.abc import Sequence

from ..card import whole
from ..channel import Line, Refused, say
from ..events import APART, APART_ANSWERED, RESUMED, critical_reason, first_line, own_command, own_words, summarize
from ..processes import QUIETLY
from ..rules import CRITICAL, assess, left_waiting, redact
from ..yours import apply
from .base import Provider, find_command

MINIMUM_VERSION = (0, 180, 0)  # the first one that Briareo has been tried with
VERSION_TIMEOUT = 10
# If the hook ran out of time the command would not run either, but nobody would know why.
HOOK_TIMEOUT, ANSWER_TIMEOUT = 600, 540
# What Codex gives at most to the last two.
TIMEOUTS = {"PreToolUse": HOOK_TIMEOUT, "Interrupt": 3, "SessionEnd": 3}
HOOK_EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PermissionRequest", "PostToolUse", "PreModelRequest", "PostModelRequest",
               "Interrupt", "Stop", "SubagentStop", "SessionEnd")
# It does not wait for this one, which is only about its reviews and comes before each request to its model.
UNHURRIED = {"PreModelRequest"}
MAX_ERROR = MAX_NAME = 300
SESSION_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
# Where it takes what is given in its arguments to be, which is part of the name of each hook.
SOURCE = "C:\\<session-flags>\\config.toml" if sys.platform == "win32" else "/<session-flags>/config.toml"
# With one of these it does something else, or in a place where Briareo cannot watch.
ELSEWHERE = {"agents", "exec", "e", "review", "login", "logout", "mcp", "plugin", "app-server", "remote-control", "app", "completion", "doctor",
             "sandbox", "debug", "execpolicy", "queue", "archive", "delete", "unarchive", "exec-server", "features", "cloud", "update",
             "--remote", "--cloud", "--help", "-h", "--version", "-V"}
# These are about the hooks, and could take away those of Briareo.
HOOKS = re.compile(r"^(?:-c|--config=)?\s*(?:hooks|features)\b.*=|^(?:--disable=)?(?:codex_)?hooks$")
# What you may type that has to do with its sandbox, so it is no longer the one of Briareo.
LOOSENS = re.compile(r"(?i)-s.*|-a.*|--sandbox|--ask-for-approval|--full-auto|--yolo|--not-so-yolo|--approve-for-me|--auto-review"
                     r"|--dangerously-.*|--profile(?:=.*)?|-p.*|--add-dir(?:=.*)?|-C.*|--cd(?:=.*)?|--enable|--disable|.*(?:sandbox|approval|permissions).*")


def _toml(value: object) -> str:
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_toml(name)} = {_toml(one)}" for name, one in value.items()) + "}"
    if isinstance(value, list):
        return f"[{', '.join(map(_toml, value))}]"
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def _label(event: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", event).lower()


def fingerprint(event: str, hook: dict) -> str:
    """What Codex knows a hook by: what it is, in JSON with its names in order."""
    said = json.dumps({"event_name": _label(event), "hooks": [hook]}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return f"sha256:{hashlib.sha256(said.encode()).hexdigest()}"


def _command(address: str) -> str:
    if sys.platform != "win32":
        return own_command("--hook", "codex", address)
    # It goes through cmd or PowerShell, and only what has no spaces is the same in both.
    from ..windows.processes import short_path

    program, *args = own_words("--hook", "codex", address)
    return " ".join([short_path(program), *args])


def in_arguments(settings: dict[str, object]) -> list[str]:
    return [word for name, value in settings.items() for word in ("-c", f"{name}={_toml(value)}")]


def settings_for(address: str, safe: bool = False) -> list[str]:
    """The arguments that connect it to Briareo."""
    settings, approved = {"features.hooks": True}, {}
    for event in HOOK_EVENTS:
        hook = {"type": "command", "command": _command(address), "timeout": TIMEOUTS.get(event, 10), "async": event in UNHURRIED}
        if event == "PreToolUse":
            hook["onFailure"] = "block"  # if the check itself fails, the tool does not run
        settings[f"hooks.{event}"] = [{"hooks": [hook]}]
        # Enabled too, because if you ever turned it off inside Codex it would still be off here.
        approved[f"{SOURCE}:{_label(event)}:0:0"] = {"enabled": True, "trusted_hash": fingerprint(event, hook)}
    settings["hooks.state"] = approved
    if safe:
        settings |= {"sandbox_mode": "workspace-write", "approval_policy": "on-request", "approvals_reviewer": "user",
                     "sandbox_workspace_write": {"network_access": False, "writable_roots": []}}
    return in_arguments(settings)


def codex_problem(env: dict[str, str]) -> str | None:
    try:
        if not (program := find_command("codex", env)):
            raise FileNotFoundError
        # Outside the project, so that nothing in its folder takes part.
        done = subprocess.run([*program, "--version"], env=env, cwd="/", stdin=subprocess.DEVNULL, **QUIETLY,
                              capture_output=True, text=True, errors="replace", timeout=VERSION_TIMEOUT)
    except FileNotFoundError:
        return "Codex was not found. Install it from https://learn.chatgpt.com/docs/codex/cli and open it again."
    except subprocess.TimeoutExpired:
        return "Codex did not answer in time when asked for its version. Open it again to retry."
    except OSError as error:
        return f"Codex could not be run: {error.strerror}."
    found = re.search(r"\b([0-9]+)\.([0-9]+)\.([0-9]+)\b", done.stdout)
    if done.returncode or not found:
        return 'Briareo could not read the version of Codex. Check what "codex --version" says in a terminal.'
    if tuple(map(int, found.groups())) < MINIMUM_VERSION:
        return (f"Codex {found[0]} is too old: Briareo needs {'.'.join(map(str, MINIMUM_VERSION))} or later. "
                'Run "codex update" in a terminal and open it again.')
    return None


def _checked(tool: str, tool_input: dict, folder: str) -> tuple[dict, str, list[dict]]:
    """What a tool carries, the tool it is for the rules, and what they find in it."""
    if tool == "apply_patch":
        tool_input = {"patch": str(tool_input.get("command") or "")}  # it comes as if it were a command
    # On Windows it says Bash too, whichever shell it uses.
    name = "shell" if tool == "Bash" and sys.platform == "win32" else tool
    findings = [vars(finding) for finding in assess(tool_input, folder, name)]
    if tool == "Bash" and (waits := left_waiting(tool_input, folder, name)):
        findings.insert(0, {"rule": "unseen", "level": CRITICAL,
                            "why": f"Opens {waits} and leaves it waiting. Briareo can't see what Codex types in it afterwards."})
    return tool_input, name, findings


def _apart(payload: dict) -> bool:
    """Whether it comes from a review, which has its own thread and is not a subagent."""
    thread = payload.get("thread_id")
    return bool(thread) and thread != payload.get("session_id") and not payload.get("agent_id") and payload.get("kind") == "sampling"


def _request(payload: dict) -> str:
    return f"{payload.get('request_id', '')}:{payload.get('attempt_number', '')}"[:MAX_NAME]


def build_event(payload: dict) -> dict | None:
    name = payload["hook_event_name"]
    event = {"event": name}
    if payload.get("tool_use_id"):
        event["id"] = payload["tool_use_id"]
    if isinstance(session := payload.get("session_id"), str) and SESSION_ID.fullmatch(session):
        event["session"] = session
    if payload.get("agent_id"):
        event["subagent"] = payload["agent_id"]
    elif isinstance(payload.get("cwd"), str) and name not in ("SessionEnd", "PreToolUse", "PostToolUse", "PermissionRequest"):
        event["cwd"] = payload["cwd"]  # in the others it is the one of the command
    if name in ("UserPromptSubmit", "PreModelRequest", "PostModelRequest") and isinstance(turn := payload.get("turn_id"), str):
        event["turn"] = turn[:100]
    if name in ("PreModelRequest", "PostModelRequest") and _apart(payload):
        event["id"] = _request(payload)
    tool, tool_input = str(payload.get("tool_name", ""))[:MAX_NAME], payload.get("tool_input")
    tool_input = tool_input if isinstance(tool_input, dict) else {"command": str(tool_input or "")}
    match name:
        case "PreToolUse":
            folder = payload["cwd"] if isinstance(payload.get("cwd"), str) else ""
            tool_input, language, findings = _checked(tool, tool_input, folder)
            # That one only asks you something, and in this way it is known by what it is.
            name = "AskUserQuestion" if tool == "request_user_input" else tool
            event |= {"tool": name, "detail": summarize(tool_input), "findings": findings}
            if critical_reason(event):
                event["card"] = whole(tool_input, folder, tool=language)
        case "PermissionRequest":
            event |= {"tool": tool, "detail": summarize(tool_input)}
        case "UserPromptSubmit":
            event["prompt"] = first_line(payload.get("prompt"))
        case "SessionStart" if payload.get("source") == "compact":
            return None  # it goes on with what it was doing
        case "SessionStart":
            event["source"] = str(payload.get("source") or "")
        case "PreModelRequest":
            return event | {"event": APART} if _apart(payload) else None
        case "PostModelRequest":
            if payload.get("kind") == "background_compaction":
                return None
            if not (error := payload.get("error")):
                return event | {"event": APART_ANSWERED if _apart(payload) and payload.get("status") == "completed" else RESUMED}
            text = error if isinstance(error, str) else error.get("message") if isinstance(error, dict) else ""
            return event | {"event": "StopFailure", "error": "", "detail": redact(str(text or "The model did not answer."))[:MAX_ERROR]}
    return event


def hook_main(address: str, timeout: float = ANSWER_TIMEOUT) -> None:
    """Runs at each event. A tool only runs if this ends with 0, and 2 is how a hook says no and why.

    Nothing is printed when it can go on, because Codex would take it as something for the model.
    """
    checks = True
    try:
        payload = json.load(sys.stdin)
        checks = payload["hook_event_name"] == "PreToolUse"
        event = build_event(payload)
        if not checks:
            if event:
                say(address, event)
            return
        with Line(address) as line:
            given = payload.get("tool_input")
            given = given if isinstance(given, dict) else {"command": str(given or "")}
            folder = payload["cwd"] if isinstance(payload.get("cwd"), str) else ""
            tool = str(payload.get("tool_name", ""))[:MAX_NAME]
            apply(line.yours, event, {"patch": str(given.get("command") or "")} if tool == "apply_patch" else given, folder, tool)
            asked = line.tell(event)
            if not (reason := critical_reason(event)):
                if event["tool"] == "AskUserQuestion":
                    say(address, {name: event[name] for name in event if name != "findings"} | {"event": "PermissionRequest"})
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
    print(why, file=sys.stderr)
    sys.exit(2 if checks else 1)


class Codex(Provider):
    about = "Made by OpenAI. It needs an account of ChatGPT or a key." + (" To install it you need Node.js." if sys.platform == "win32" else "")
    install = "npm install -g @openai/codex" if sys.platform == "win32" else "curl -fsSL https://chatgpt.com/codex/install.sh | sh"
    website = "https://learn.chatgpt.com/docs/codex/cli"
    watched = True
    speaks_first = subagents_wake = False
    tells_questions = False  # whether to go on with a plan, for one
    retries = True
    can_be_safe = sys.platform != "win32"  # there its sandbox has to be prepared first, as an administrator
    # What answers a permission in its prompt: Enter, or the number or the letter of an option. There
    # are others, but not in all of its prompts.
    answers = frozenset({"\r", "y", "a", "n", "r", *"123456789"})

    def problem(self, env: dict[str, str]) -> str | None:
        return codex_problem(env)

    def launch(self, address: str, session: str = "", copy: str = "", safe: bool = False) -> list[str]:
        # Without it, it could work in a server that its other windows share, out of this agent.
        return ["codex", *(["resume", session] if session else []), "--no-daemon", *settings_for(address, safe)]

    def typed(self, args: Sequence[str]) -> bool:
        return not any(arg.partition("=")[0] in ELSEWHERE or HOOKS.search(arg) for arg in args)

    def told(self, args: Sequence[str]) -> bool:
        # What comes after an option may be its value, and then this only waits for what you write.
        return any(arg[:1] != "-" and (at == 0 or args[at - 1][:1] != "-") for at, arg in enumerate(args)) and args[0] not in ("resume", "fork")

    def stays_safe(self, args: Sequence[str]) -> bool:
        return not any(LOOSENS.fullmatch(arg) for arg in args)

    def valid_session(self, value: object) -> str:
        return value if isinstance(value, str) and SESSION_ID.fullmatch(value) else ""

    def hook(self, address: str) -> None:
        hook_main(address)


CODEX = Codex("codex", "Codex", ("codex",))
