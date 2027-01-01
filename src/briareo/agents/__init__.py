"""The agents that Briareo can open."""

from __future__ import annotations

import os
import re
import shlex
import sys

from ..names import clean
from .base import Provider, find_command, find_program
from .claude import CLAUDE
from .codex import CODEX
from .copilot import COPILOT
from .grok import GROK
from .local import KINDS, Local, find_local, with_local_models
from .opencode import OPENCODE
from .terminal import notices, terminal

WATCHED: tuple[Provider, ...] = (CLAUDE, OPENCODE, CODEX, COPILOT, GROK)
# These open like any other program. Briareo only knows their names, to offer those you have.
OTHERS = {
    "agy": "Antigravity CLI", "aider": "Aider", "amp": "Amp",
    "cursor-agent": "Cursor CLI", "gemini": "Gemini CLI", "qwen": "Qwen Code",
}


def named(program: object) -> Provider | None:
    """The agent that opens when you type this in a terminal."""
    if one := next((one for one in WATCHED if one.argv[0] == program), None):
        return one
    return Provider(program, OTHERS[program], (program,)) if isinstance(program, str) and program in OTHERS else None


def shell(env: dict[str, str]) -> Provider:
    """A plain terminal with your shell."""
    return terminal(env, [one.argv[0] for one in WATCHED], OTHERS)


def notices_agents(env: dict[str, str]) -> bool:
    """Whether that terminal sees the agents that you open in it."""
    return notices(shell(env).argv[0])


def find(provider_id: object) -> Provider | None:
    """An agent by its id. Those that are not watched still have to be looked for among the installed."""
    return next((one for one in WATCHED if one.id == provider_id), None) or find_local(provider_id) or named(provider_id)


def installed(env: dict[str, str]) -> list[Provider]:
    """The agents that are on this computer, with the watched ones first."""
    watched = [one for one in WATCHED if find_program(one.argv[0], env)]
    others = [Provider(program, name, found) for program, name in OTHERS.items() if (found := find_command(program, env))]
    return watched + sorted(others, key=lambda one: one.name.casefold())


def _split(command: str) -> list[str]:
    if sys.platform != "win32":
        return shlex.split(command)
    return [re.sub(r"^([\"'])(.*)\1$", r"\2", word) for word in shlex.split(command, posix=False)]  # where a bar is only a bar


def custom(command: object, env: dict[str, str]) -> Provider:
    """Any other program, as you typed it. No shell reads it. ValueError says what is wrong."""
    try:
        words = _split(command) if isinstance(command, str) else []
    except ValueError:
        raise ValueError("There is a quote without its pair.") from None
    if not words or not words[0]:
        raise ValueError("Type the name of a program.")
    if any("\0" in word for word in words):
        raise ValueError("That is not the name of a program.")
    program = os.path.expanduser(words[0])
    if os.path.isabs(program):
        found = (program,) if os.path.isfile(program) and os.access(program, os.X_OK) else ()
    elif os.sep in program:
        # It would depend on the folder of the project, which could put its own program there.
        raise ValueError("Type the full path of the program, or only its name.")
    else:
        found = find_command(program, env)
    if not found:
        raise ValueError(f"{clean(words[0]) or 'That program'} was not found.")
    return Provider("other", clean(os.path.basename(program)) or "Other command", (*found, *words[1:]))
