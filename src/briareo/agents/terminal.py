"""Your own terminal, and the agents that you open in it by typing their names.

Briareo neither checks nor keeps what you do in it. But when you type the name of an agent
that it knows, the shell tells Briareo, and that terminal is that agent until it ends. If it can be watched, it is launched with what Briareo needs for that.
"""

from __future__ import annotations

import os
import shlex
import signal
import subprocess
import sys
from collections.abc import Collection, Iterable, Sequence
from pathlib import Path

from ..channel import Line, Refused, say
from ..events import BEGIN, END, own_command, own_words
from .base import Provider, find_command

FILES = Path(__file__).parent.parent / "shell"


class Shell(Provider):
    agent = False

    def launch(self, address: str, session: str = "", copy: str = "", safe: bool = False) -> list[str]:
        shell = self.argv[0]
        if sys.platform == "win32":
            # After your own profile, which can have a function with one of these names. That one stays.
            return [shell, "-NoLogo", "-NoExit", "-Command", _for_powershell(self.argv[1:], address)] if notices(shell) else [shell]
        if os.path.basename(shell) == "bash":
            return [shell, "--init-file", str(FILES / "bashrc"), "-i"]
        return [shell, "-l"]

    def environment(self, address: str, env: dict[str, str]) -> dict[str, str]:
        # If Briareo was opened from another terminal, this is not that one. Apple's would keep its
        # sessions, with your history, in the folder of these files.
        env = {name: value for name, value in env.items()
               if name not in ("TERM_PROGRAM", "TERM_PROGRAM_VERSION", "TERM_SESSION_ID")}
        shell = os.path.basename(self.argv[0])
        if not notices(shell) or sys.platform == "win32":
            return env  # still a terminal, where agents are not noticed
        env = env | {"BRIAREO_RUN": own_command(), "BRIAREO_ADDRESS": address, "BRIAREO_AGENTS": " ".join(self.argv[1:])}
        if shell == "bash":
            return env | {"BRIAREO_SHELL": str(FILES)}
        return env | {"BRIAREO_ZDOTDIR": env.get("ZDOTDIR", ""), "ZDOTDIR": str(FILES)}


def notices(shell: str) -> bool:
    """Whether the agents that you open by name in a terminal with this shell are seen."""
    return os.path.basename(shell).lower() in (("pwsh.exe", "powershell.exe") if sys.platform == "win32" else ("zsh", "bash"))


def _for_powershell(names: Iterable[str], address: str) -> str:
    """Make each agent a function that opens it through Briareo."""
    def quoted(text: str) -> str:
        return "'" + text.replace("'", "''") + "'"

    program = " ".join(map(quoted, own_words("--run")))
    return "; ".join(f"if (-not (Get-Command {name} -CommandType Function,Alias -ErrorAction Ignore)) "
                     f"{{ function global:{name} {{ & {program} {name} {quoted(address)} @args }} }}" for name in names)


def terminal(env: dict[str, str], watched: Collection[str], others: Iterable[str]) -> Provider:
    if sys.platform == "win32":
        found = (find_command(name, env) for name in ("pwsh", "powershell", "cmd"))
        # The others can also be something that only the shell knows how to open.
        noticed = (name for name in (*watched, *others) if name in watched or find_command(name, env))
        return Shell("terminal", "Terminal", (*next(filter(None, found), ("cmd.exe",)), *noticed))
    shell = env.get("SHELL", "")
    usable = os.path.isabs(shell) and os.path.isfile(shell) and os.access(shell, os.X_OK)
    return Shell("terminal", "Terminal", (shell if usable else "/bin/sh", *watched, *others))


def _opening(provider: Provider, address: str, args: Sequence[str]) -> tuple[list[str], dict[str, str]]:
    """Say that an agent is about to open in a terminal.

    Gives how to run it so that it is watched, and with what environment, or nothing if it cannot be.
    """
    watched = provider.watched and provider.typed(args)
    env = dict(os.environ)
    problem = provider.problem(env) or provider.blinded(os.getcwd(), env) if watched else None
    safe = True
    try:
        with Line(address) as line:
            line.tell({"event": BEGIN, "provider": provider.id, "cwd": os.getcwd(), "watched": watched and not problem,
                       "safe": provider.stays_safe(args), "told": provider.told(args)})
            safe = line.safe
    except Refused as error:
        # It still opens with what Briareo needs, so if it cannot be watched it does not run anything.
        print(error, file=sys.stderr)
    if problem:
        print(f"Briareo can't watch it. {problem}", file=sys.stderr)
    elif watched:
        program, *rest = provider.launch(address, safe=safe and provider.can_be_safe and provider.stays_safe(args))
        # The one that was checked, not another one that the shell could find from this folder.
        return [*(find_command(program, env) or (program,)), *rest], provider.environment(address, env)
    return [], env


def begin(provider: Provider, address: str, args: Sequence[str] = ()) -> None:
    """Prints for the shell how to run the agent that you have typed, or nothing if it is as you typed it."""
    how, env = _opening(provider, address, args)
    if how:
        more = [f"{name}={value}" for name, value in env.items() if os.environ.get(name) != value]
        print(shlex.join([*(["env", *more] if more else []), *how]))


def run(provider: Provider, address: str, args: Sequence[str] = ()) -> int:
    """Open the agent that you have typed and stay until it ends. On Windows, where a shell could change what it is given."""
    for one in (signal.SIGINT, signal.SIGBREAK):
        signal.signal(one, signal.SIG_IGN)  # Ctrl+C is for the agent
    how, env = _opening(provider, address, args)
    how = how or find_command(provider.argv[0], env)
    try:
        if not how:
            print(f"{provider.name} was not found.", file=sys.stderr)
            return 1
        return subprocess.run([*how, *args], env=env).returncode
    except OSError as error:
        print(f"{provider.name} could not be opened: {error.strerror}.", file=sys.stderr)
        return 1
    finally:
        end(address)


def end(address: str) -> None:
    try:
        say(address, {"event": END})
    except Refused as error:
        print(error, file=sys.stderr)
