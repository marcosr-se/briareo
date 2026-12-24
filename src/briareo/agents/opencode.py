"""OpenCode: how it is launched, watched and answered.

Every agent starts with a plugin of Briareo, named in an environment variable, so your
configuration is never touched. The plugin (``briareo/opencode``) runs inside OpenCode and
tells Briareo through ``briareo-hook``: a single one for what happens, that goes on all the
time, and another before each tool, to ask whether it can run.

OpenCode usually works in a server that all its windows share. The ones that Briareo opens
have a server of their own, or what is said of one agent could be from another.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from ..channel import Line, Refused, say
from ..card import whole
from ..events import critical_reason, own_words, summarize
from ..processes import QUIETLY
from ..rules import assess, redact
from ..yours import apply
from .base import Provider, find_program

PLUGIN = Path(__file__).parent.parent / "opencode"
CONFIG = "OPENCODE_CONFIG_CONTENT"
MINIMUM_VERSION = (2, 6, 7)  # the first one that Briareo has been tried with
VERSION_TIMEOUT = 10
# OpenCode waits as long as the plugin does. Without an answer the command does not run.
ANSWER_TIMEOUT = 540
MAX_ERROR = MAX_NAME = 300
SESSION_ID = re.compile(r"ses_[0-9A-Za-z]{10,40}")
# With one of these it does something else, or in a place where Briareo cannot watch.
ELSEWHERE = {"upgrade", "update", "uninstall", "acp", "api", "debug", "auth", "mcp", "plugin", "models", "stats", "mini", "run",
             "session", "service", "reload", "machine", "pair", "serve", "--server", "--help", "-h", "--version", "-v"}


def opencode_problem(env: dict[str, str]) -> str | None:
    try:
        if (program := find_program("opencode", env)) is None:
            raise FileNotFoundError
        # Outside the project, so that nothing in its folder takes part.
        done = subprocess.run([program, "--version"], env=env, cwd="/", stdin=subprocess.DEVNULL, **QUIETLY,
                              capture_output=True, text=True, errors="replace", timeout=VERSION_TIMEOUT)
    except FileNotFoundError:
        return "OpenCode was not found. Install it from https://opencode.ai and open it again."
    except subprocess.TimeoutExpired:
        return "OpenCode did not answer in time when asked for its version. Open it again to retry."
    except OSError as error:
        return f"OpenCode could not be run: {error.strerror}."
    found = re.search(r"\bv?([0-9]+)\.([0-9]+)\.([0-9]+)\b", done.stdout)
    if done.returncode or not found:
        return 'Briareo could not read the version of OpenCode. Check what "opencode --version" says in a terminal.'
    if tuple(map(int, found.groups())) < MINIMUM_VERSION:
        # Version 1 does not go to version 2 by itself.
        how = 'Run "opencode upgrade" in a terminal' if int(found[1]) == MINIMUM_VERSION[0] else "Install it again from https://opencode.ai"
        return (f"OpenCode {'.'.join(found.groups())} is too old: Briareo needs {'.'.join(map(str, MINIMUM_VERSION))} or later. "
                f"{how} and open it again.")
    return None


def config_for(address: str, yours: str) -> str:
    """What the variable has to say, with what you already had in it. ValueError if that cannot be read."""
    config = json.loads(yours) if yours.strip() else {}
    if not isinstance(config, dict) or not isinstance(config.setdefault("plugins", []), list):
        raise ValueError(CONFIG)
    options = {"address": address, "hook": own_words("--hook", "opencode", address),
               "feed": own_words("--feed", address)}
    # The last one sees what the others have changed.
    return json.dumps(config | {"plugins": [*config["plugins"], {"package": str(PLUGIN), "options": options}]})


def _answer(decision: str, reason: str) -> None:
    print(json.dumps({"decision": decision, "reason": reason}))


def hook_main(address: str, timeout: float = ANSWER_TIMEOUT) -> None:
    """What the plugin asks. If this fails in any way, it takes it as a no."""
    payload = json.load(sys.stdin)
    event = {key: payload[key] for key in ("id", "session", "subagent", "cwd") if isinstance(payload.get(key), str)}
    if payload["kind"] == "failed":
        say(address, event | {"event": "StopFailure", "error": str(payload.get("type") or "")[:MAX_ERROR],
                              "detail": redact(str(payload.get("message") or ""))[:MAX_ERROR]})
        return
    tool_input = payload.get("input")
    tool_input = tool_input if isinstance(tool_input, dict) else {"command": str(tool_input or "")}
    event |= {"event": "PreToolUse", "tool": str(payload["tool"])[:MAX_NAME], "detail": summarize(tool_input),
              "findings": [vars(finding) for finding in assess(tool_input, payload.get("folder"), str(payload.get("tool")))]}
    if critical_reason(event):
        event["card"] = whole(tool_input, payload.get("folder"), tool=str(payload.get("tool")))
    try:
        with Line(address) as line:
            apply(line.yours, event, tool_input, payload.get("folder"), str(payload.get("tool")))
            asked = line.tell(event)
            if not (reason := critical_reason(event)):
                _answer("allow", "")
                return
            if not asked:
                raise Refused("Briareo did not ask about it.")
            decision = line.answer(timeout)
            if not decision:
                line.give_up({"event": "PermissionDenied"})
    except Refused as error:
        _answer("deny", f"Briareo could not check this, so it was not run. {error}")
        return
    if decision == "allow":
        _answer("allow", "")
    else:
        _answer("deny", f"{'The user rejected this command' if decision else 'Nobody answered'} in Briareo. {reason}")


class OpenCode(Provider):
    about = "Open source, and works with models of many makers." + (" To install it you need Node.js." if sys.platform == "win32" else "")
    install = "npm install -g @opencode/cli" if sys.platform == "win32" else "curl -fsSL https://opencode.ai/v2/install | bash"
    website = "https://opencode.ai"
    watched = True
    usage = "conversation"

    def problem(self, env: dict[str, str]) -> str | None:
        if problem := opencode_problem(env):
            return problem
        try:
            config_for("", env.get(CONFIG, ""))
        except ValueError:
            return f"Briareo could not read what you have in {CONFIG}, where it has to add its own."
        return None

    def launch(self, address: str, session: str = "", copy: str = "", safe: bool = False) -> list[str]:
        return ["opencode", "--standalone", *(["--session", session] if session else [])]

    def environment(self, address: str, env: dict[str, str]) -> dict[str, str]:
        return env | {CONFIG: config_for(address, env.get(CONFIG, ""))}

    def typed(self, args: Sequence[str]) -> bool:
        return not any(arg.partition("=")[0] in ELSEWHERE for arg in args)

    def subject(self, title: str) -> str:
        return title.removeprefix("OC | ") if title.startswith("OC | ") else ""

    def valid_session(self, value: object) -> str:
        return value if isinstance(value, str) and SESSION_ID.fullmatch(value) else ""

    def hook(self, address: str) -> None:
        hook_main(address)


OPENCODE = OpenCode("opencode", "OpenCode", ("opencode",))
