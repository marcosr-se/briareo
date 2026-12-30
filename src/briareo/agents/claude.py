"""Claude Code: how it is launched, watched and answered.

Every agent starts with its own hooks (``claude --settings``), so your personal
configuration is never touched. The hook tells Briareo each event and, before a critical
command, waits for your answer.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from ..channel import Line, Refused
from ..card import whole
from ..processes import QUIETLY
from ..events import MAX_DETAIL, UNANSWERED, critical_reason, default_log_dir, first_line, own_command, own_words, summarize
from ..rules import assess, redact
from ..yours import apply
from .base import Provider, find_program

# What a skill carries runs while it loads, without being a call of a tool, and it can only be blocked.
SKILL = "PreSkillShellCommand"
CHECKED = ("PreToolUse", SKILL)
HOOK_EVENTS = (
    "SessionStart", "UserPromptSubmit", "PreToolUse", SKILL, "PostToolUse",
    "PostToolUseFailure", "PermissionRequest", "PermissionDenied", "Notification",
    "Interrupt", "Stop", "StopFailure", "SubagentStop", "SessionEnd",
)

# The first version that lets a hook check the commands of the skills.
MINIMUM_VERSION = (2, 1, 332)
VERSION_TIMEOUT = 10
# If the hook ran out of time, Claude Code would block the command without asking. That
# is why it stops waiting earlier and hands the question over to Claude Code's prompt.
HOOK_TIMEOUT = 600
ANSWER_TIMEOUT = 540
MAX_ERROR = MAX_NAME = 300

# What you can do about the errors that end a turn. The rest are shown as Claude Code tells them.
FAILURES = {
    "authentication_failed": "Claude Code is not signed in, or its session has expired. Type /login in it.",
    "oauth_org_not_allowed": "Your organization does not allow this account. Type /login in it to use another.",
    "account_on_hold": "Your account is on hold. Check it at https://claude.ai.",
    "billing_error": "There is a problem with the payment of your account. Check it at https://claude.ai.",
    "rate_limit": "You have reached a usage limit. Wait until it resets and tell it to continue.",
    "server_error": "The service failed or is overloaded. Wait a moment and tell it to continue.",
    "model_not_found": "That model does not exist or you cannot use it. Type /model in it to choose another.",
    "max_output_tokens": "Its answer was too long. Tell it to continue in smaller steps.",
}

# Session ids end up among the arguments of claude, so nothing else is taken as one.
SESSION_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def valid_session(value: object) -> str:
    """The session id, or an empty string if it does not look exactly like one."""
    return value if isinstance(value, str) and SESSION_ID.fullmatch(value) else ""


# What decides how Claude Code behaves next time. Its memory and its conversations are in the same
# folder, and it has to go on writing them.
OWN_FILES = ("~/.claude/settings.json", "~/.claude/settings.local.json", "~/.claude/CLAUDE.md", "~/.claude.json")
OWN_FOLDERS = tuple(f"~/.claude/{name}" for name in ("agents", "commands", "hooks", "plugins", "rules", "skills"))


def safe_caches() -> Path:
    """Where what a safe agent installs is kept, apart from yours: what it left in yours, you would run."""
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "briareo"


def _safe() -> dict:
    """The sandbox of Claude Code, so that commands only write in the project.

    It limits the commands, but not the tools that edit files, so those have rules of their own.
    """
    caches = str(safe_caches())
    folders = [str(default_log_dir()), "/Applications/Briareo.app", *OWN_FOLDERS]
    # In these rules a path from the root begins with two bars.
    rules = [f"Edit({'/' if folder[0] == '/' else ''}{folder}/**)" for folder in folders]
    return {
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "autoAllowBashIfSandboxed": False,
            # It also makes Claude Code ignore what the project says to loosen the sandbox.
            "allowUnsandboxedCommands": False,
            "filesystem": {"allowWrite": [caches], "denyWrite": [*folders, *OWN_FILES]},
        },
        "permissions": {"disableBypassPermissionsMode": "disable", "deny": [*rules, *(f"Edit({file})" for file in OWN_FILES)]},
        "env": {"UV_CACHE_DIR": f"{caches}/uv", "PIP_CACHE_DIR": f"{caches}/pip", "npm_config_cache": f"{caches}/npm"},
    }


def _called(*args: str) -> dict:
    if sys.platform != "win32":
        return {"command": own_command(*args)}
    # Without a shell, because there it could be one or another, and each one reads the bars in its way.
    program, *args = own_words(*args)
    return {"command": program.replace("\\", "/"), "args": args}


def _status_command(address: str) -> str:
    if sys.platform != "win32":
        return own_command("--status", address)
    # This one always goes through a shell, and only what has no spaces is the same in both.
    from ..windows.processes import short_path

    program, *args = own_words("--status", address)
    return " ".join([short_path(program).replace("\\", "/"), *args])


def settings_for(address: str, copy: bool = False, safe: bool = False) -> str:
    """Session settings that connect an agent to Briareo: its hooks and its usage figures."""
    def entry(name: str) -> list:
        hook = {"type": "command", **_called("--hook", "claude", address), "timeout": 10}
        if name in CHECKED:
            # If the check itself fails, the tool does not run.
            hook |= {"timeout": HOOK_TIMEOUT, "onFailure": "block"}
        return [{"hooks": [hook]}]

    # An isolated copy starts from what is committed here. Otherwise it would start from the
    # main branch of the remote, which may lack your last commits.
    base = {"worktree": {"baseRef": "head"}} if copy else {}
    return json.dumps(base | (_safe() if safe else {}) | {
        # Stated here because these settings take precedence over the project's.
        "disableAllHooks": False,
        "hooks": {name: entry(name) for name in HOOK_EVENTS},
        "statusLine": {"type": "command", "command": _status_command(address)},
    })


def build_event(payload: dict) -> dict:
    name = payload.get("hook_event_name", "")
    event = {"event": "PreToolUse" if name == SKILL else name}
    if payload.get("tool_use_id") and name != SKILL:  # nothing says when that one ends
        event["id"] = payload["tool_use_id"]
    if session := valid_session(payload.get("session_id")):
        event["session"] = session
    if payload.get("agent_id"):
        event["subagent"] = payload["agent_id"]
    elif name != "SessionEnd" and isinstance(payload.get("cwd"), str):
        # When it ends in an isolated copy, Claude Code may have already left it.
        event["cwd"] = payload["cwd"]
    if name in CHECKED:
        tool, tool_input = str(payload.get("tool_name", ""))[:MAX_NAME], payload.get("tool_input") or {}
        # It can be working in a folder inside the project.
        here = payload["cwd"] if isinstance(payload.get("cwd"), str) else ""
        event |= {
            "tool": tool,
            "detail": summarize(tool_input),
            "findings": [vars(f) for f in assess({"workdir": here} | tool_input, os.environ.get("CLAUDE_PROJECT_DIR") or here, tool)],
        }
        if critical_reason(event):
            event["card"] = whole({"workdir": here} | tool_input, os.environ.get("CLAUDE_PROJECT_DIR") or here,
                                  unsandboxed=tool_input.get("dangerouslyDisableSandbox") is True, tool=tool)
    elif name == "PermissionRequest":
        # It comes without the id of the call, which has to be found by its contents.
        event |= {"tool": str(payload.get("tool_name", ""))[:MAX_NAME], "detail": summarize(payload.get("tool_input") or {})}
    elif name == "Stop":
        # The turn is over, but these go on, and Claude takes another turn when they end.
        event["running"] = [task.get("id") for task in payload.get("background_tasks") or []
                            if isinstance(task, dict) and (task.get("type"), task.get("status")) == ("subagent", "running") and isinstance(task.get("id"), str)]
    elif name == "StopFailure":
        event |= {"error": str(payload.get("error") or "")[:MAX_ERROR],
                  "detail": redact(str(payload.get("last_assistant_message") or payload.get("error_details") or ""))[:MAX_ERROR]}
    elif name == "UserPromptSubmit":
        event["prompt"] = first_line(payload.get("prompt"))
    elif name == "SessionStart":
        event["source"] = payload.get("source", "")
    elif name == "Notification":
        event |= {"kind": payload.get("notification_type", ""), "detail": str(payload.get("message", ""))[:MAX_DETAIL]}
    return event


def claude_problem(env: dict[str, str]) -> str | None:
    """Why agents cannot start with the installed Claude Code, or None if they can."""
    try:
        if (program := find_program("claude", env)) is None:
            raise FileNotFoundError
        # Outside the project, so that nothing in its folder takes part.
        done = subprocess.run([program, "--version"], env=env, cwd="/", stdin=subprocess.DEVNULL, **QUIETLY,
                              capture_output=True, text=True, errors="replace", timeout=VERSION_TIMEOUT)
    except FileNotFoundError:
        return "Claude Code was not found. Install it from https://code.claude.com/docs and open it again."
    except subprocess.TimeoutExpired:
        return "Claude Code did not answer in time when asked for its version. Open it again to retry."
    except OSError as error:
        return f"Claude Code could not be run: {error.strerror}."
    found = re.match(r"([0-9]+)\.([0-9]+)\.([0-9]+)\b", done.stdout)
    if done.returncode or not found:
        return 'Briareo could not read the version of Claude Code. Check what "claude --version" says in a terminal.'
    if tuple(map(int, found.groups())) < MINIMUM_VERSION:
        minimum = ".".join(map(str, MINIMUM_VERSION))
        return (f"Claude Code {found[0]} is too old: Briareo needs {minimum} or later. "
                'Run "claude update" in a terminal and open it again.')
    return None


def _print_decision(decision: str, reason: str) -> None:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
        "permissionDecisionReason": reason,
    }}))


def hook_main(address: str, timeout: float = ANSWER_TIMEOUT) -> None:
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
        with Line(address) as line:
            if payload["hook_event_name"] in CHECKED:
                here = payload["cwd"] if isinstance(payload.get("cwd"), str) else ""
                tool_input = payload.get("tool_input") or {}
                apply(line.yours, event, {"workdir": here} | tool_input, os.environ.get("CLAUDE_PROJECT_DIR") or here,
                      event["tool"], tool_input.get("dangerouslyDisableSandbox") is True)
            asked = line.tell(event)
            if not (reason := critical_reason(event)):
                return
            if not asked:
                raise Refused("Briareo did not ask about it.")
            decision = line.answer(timeout)
            if not decision and payload["hook_event_name"] == SKILL:
                raise Refused("Nobody answered in time.")  # and it has no prompt of its own
            if not decision:
                # Its own prompt takes over from here.
                line.give_up({"event": UNANSWERED})
        if decision == "deny":
            reason = f"The user rejected this command in Briareo. {reason}"
        _print_decision(decision or "ask", reason)
    except Refused as error:
        if payload.get("hook_event_name") not in CHECKED:
            print(error, file=sys.stderr)
            sys.exit(1)
        _print_decision("deny", f"Briareo could not check this, so it was not run. {error}")
    except Exception as error:
        # Never let a failure here turn into a silent approval.
        if payload.get("hook_event_name") not in CHECKED:
            raise
        _print_decision("ask", f"Briareo could not check this command: {error}")


class ClaudeCode(Provider):
    about = "Made by Anthropic. It needs an account."
    install = "irm https://claude.ai/install.ps1 | iex" if sys.platform == "win32" else "curl -fsSL https://claude.ai/install.sh | bash"
    website = "https://code.claude.com/docs"
    can_be_safe = sys.platform != "win32"  # it has no sandbox there
    watched = True
    copies = (".claude", "worktrees")
    usage = "plan"
    asks_too = True
    # What answers a permission in its prompt: Enter, or the number of an option.
    answers = frozenset({"\r", *"123456789"})

    def failure(self, error: str) -> str:
        return FAILURES.get(error, "")

    def problem(self, env: dict[str, str]) -> str | None:
        return claude_problem(env)

    def launch(self, address: str, session: str = "", copy: str = "", safe: bool = False) -> list[str]:
        if safe:
            safe_caches().mkdir(parents=True, exist_ok=True)  # from the sandbox it could not
        return ["claude", "--settings", settings_for(address, bool(copy), safe),
                *(["--worktree", copy] if copy else []), *(["--resume", session] if session else [])]

    def subject(self, title: str) -> str:
        # A mark of whether it is working, and then the subject, or its own name if there is none yet.
        mark, _, subject = title.partition(" ")
        return subject if len(mark) == 1 and not mark.isalnum() and subject != "Claude Code" else ""

    def valid_session(self, value: object) -> str:
        return valid_session(value)

    def hook(self, address: str) -> None:
        hook_main(address)


CLAUDE = ClaudeCode("claude", "Claude Code", ("claude",))
