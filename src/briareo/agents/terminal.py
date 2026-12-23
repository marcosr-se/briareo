"""Your own terminal, and the agents that you open in it by typing their names.

Briareo neither checks nor keeps what you do in it. But when you type the name of an agent
that it knows, the shell tells Briareo, and that terminal is that agent until it ends. If it can be watched, it is launched with what Briareo needs for that.
"""

from __future__ import annotations

import os
import shlex
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

from ..channel import Line, Refused, say
from ..events import BEGIN, END, own_command
from .base import Provider, find_program

FILES = Path(__file__).parent.parent / "shell"


class Shell(Provider):
    agent = False

    def launch(self, address: str, session: str = "", copy: str = "", safe: bool = False) -> list[str]:
        shell = self.argv[0]
        if sys.platform == "win32":
            return [shell, *(["-NoLogo"] if os.path.basename(shell).lower() != "cmd.exe" else [])]
        if os.path.basename(shell) == "bash":
            return [shell, "--init-file", str(FILES / "bashrc"), "-i"]
        return [shell, "-l"]

    def environment(self, address: str, env: dict[str, str]) -> dict[str, str]:
        # If Briareo was opened from another terminal, this is not that one. Apple's would keep its
        # sessions, with your history, in the folder of these files.
        env = {name: value for name, value in env.items()
               if name not in ("TERM_PROGRAM", "TERM_PROGRAM_VERSION", "TERM_SESSION_ID")}
        shell = os.path.basename(self.argv[0])
        if not notices(shell):
            return env  # still a terminal, where agents are not noticed
        env = env | {"BRIAREO_RUN": own_command(), "BRIAREO_ADDRESS": address, "BRIAREO_AGENTS": " ".join(self.argv[1:])}
        if shell == "bash":
            return env | {"BRIAREO_SHELL": str(FILES)}
        return env | {"BRIAREO_ZDOTDIR": env.get("ZDOTDIR", ""), "ZDOTDIR": str(FILES)}


def notices(shell: str) -> bool:
    """Whether the agents that you open by name in a terminal with this shell are seen."""
    return os.path.basename(shell) in ("zsh", "bash")


def terminal(env: dict[str, str], programs: Iterable[str]) -> Provider:
    if sys.platform == "win32":
        found = (find_program(name, env) for name in ("pwsh", "powershell", "cmd"))
        return Shell("terminal", "Terminal", (next(filter(None, found), "cmd.exe"), *programs))
    shell = env.get("SHELL", "")
    usable = os.path.isabs(shell) and os.path.isfile(shell) and os.access(shell, os.X_OK)
    return Shell("terminal", "Terminal", (shell if usable else "/bin/sh", *programs))


def begin(provider: Provider, address: str, args: Sequence[str] = ()) -> None:
    """An agent is about to open in a terminal. Prints how to run it so that it is watched, if it can be."""
    watched = provider.watched and provider.typed(args)
    env = dict(os.environ)
    problem = provider.problem(env) if watched else None
    safe = True
    try:
        with Line(address) as line:
            line.tell({"event": BEGIN, "provider": provider.id, "cwd": os.getcwd(), "watched": watched and not problem})
            safe = line.safe
    except Refused as error:
        # It still opens with what Briareo needs, so if it cannot be watched it does not run anything.
        print(error, file=sys.stderr)
    if problem:
        print(f"Briareo can't watch it. {problem}", file=sys.stderr)
    elif watched:
        more = [f"{name}={value}" for name, value in provider.environment(address, env).items() if env.get(name) != value]
        program, *rest = provider.launch(address, safe=safe and provider.can_be_safe)
        # The one that was checked, not another one that the shell could find from this folder.
        print(shlex.join([*(["env", *more] if more else []), find_program(program, env) or program, *rest]))


def end(address: str) -> None:
    try:
        say(address, {"event": END})
    except Refused as error:
        print(error, file=sys.stderr)
