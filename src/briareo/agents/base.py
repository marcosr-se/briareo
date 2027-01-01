"""An agent of any maker, as Briareo needs to know it.

This one is not watched: Briareo opens its program in a terminal and nothing else. An agent
that can be watched is a subclass, in its own file, and nothing outside this folder has to
know which one it is.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass


def find_program(name: str, env: dict[str, str]) -> str | None:
    """Where a program is. Never in the folder of a project, so relative places are skipped."""
    found = find_command(name, env)
    return found[0] if found else None


def find_command(name: str, env: dict[str, str]) -> tuple[str, ...]:
    """What to run for a program, or nothing if it is not there. On Windows it can be another one that runs it."""
    places = [place for place in env.get("PATH", "").split(os.pathsep) if os.path.isabs(place)]
    if sys.platform == "win32":
        return _on_windows(name, places)
    found = shutil.which(name, path=os.pathsep.join(places)) if places else None
    return (found,) if found else ()


def _on_windows(name: str, places: list[str]) -> tuple[str, ...]:
    """Always a real program. What npm leaves is a script for cmd.exe, which would read the arguments again.

    It says there which one it runs, or which file it gives to Node.
    """
    if os.path.isabs(name):
        return (name,) if name.lower().endswith(".exe") and os.path.isfile(name) else ()
    for place in places:
        base = os.path.join(place, name)
        for file in (base, f"{base}.exe"):
            if file.lower().endswith(".exe") and os.path.isfile(file):
                return (file,)
        try:
            with open(f"{base}.cmd", encoding="utf-8", errors="replace") as script:
                inside = re.search(r"%(?:~dp0|dp0%)\\?([^\"%\n]{1,300}\.(?:exe|[cm]?js))\"\s+%\*", script.read(10_000))
        except OSError:
            continue
        if not inside or not os.path.isfile(real := os.path.normpath(os.path.join(place, inside[1]))):
            continue
        if real.lower().endswith(".exe"):
            return (real,)
        if node := _on_windows("node.exe", [place, *places]):
            return (*node, real)
    return ()


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    argv: tuple[str, ...]  # the program and what you may have written after it

    # These belong to each kind of agent, so they are not fields.
    # Whether it is an agent. Your own terminal is not: it is yours, so nothing is said about it.
    agent = True
    # Whether Briareo sees what it runs and can stop it.
    watched = False
    # Whether it can keep its commands from writing out of the project.
    can_be_safe = False
    # Whether it says something as soon as it opens. If not, until your first message nothing is known of it.
    speaks_first = True
    # Whether it takes another turn when a subagent ends, and whether it says all that it asks you.
    subagents_wake = tells_questions = True
    # Whether an error that it tells may be followed by another try.
    retries = False
    # Where it keeps its isolated copies inside a project, if it makes them itself. If not, Briareo does.
    copies = ()
    # What you type in its terminal to answer when it asks for permission.
    answers = frozenset()

    # For who has no agent yet: what it is, how its maker says to install it, and where to read more.
    about = install = website = ""

    # What it tells of its usage: "plan", how much of a subscription is used, "conversation",
    # what the one it is in has spent, or nothing.
    usage = ""
    # Whether it can ask you by itself when Briareo gives up on your answer.
    asks_too = False

    def problem(self, env: dict[str, str]) -> str | None:
        """Why it cannot start, or None if it can."""
        if not os.path.isabs(self.argv[0]):
            # Looking for it from the folder of the project could find one of the project's.
            return f"{self.name} was not found. Install it and open it again."
        return None if os.path.isfile(self.argv[0]) else f"{self.name} is no longer in {self.argv[0]}."

    def blinded(self, folder: str | os.PathLike[str], env: dict[str, str]) -> str | None:
        """Why it could not be watched in that folder, or None if it can."""
        return None

    def launch(self, address: str, session: str = "", copy: str = "", safe: bool = False) -> list[str]:
        """The command that starts it, resumes a session or works in a new copy with that name.

        The address is where what Briareo leaves inside it has to call.
        """
        return list(self.argv)

    def subject(self, title: str) -> str:
        """What its conversation is about, from the title that it gives to its terminal. Nothing if it does not say."""
        return ""

    def failure(self, error: str) -> str:
        """What to do about an error that ended its turn, or nothing if it is not known."""
        return ""

    def environment(self, address: str, env: dict[str, str]) -> dict[str, str]:
        return env

    def typed(self, args: Sequence[str]) -> bool:
        """Whether it can be watched when you open it in a terminal with these arguments."""
        return True

    def told(self, args: Sequence[str]) -> bool:
        """Whether these arguments already have your first message."""
        return False

    def stays_safe(self, args: Sequence[str]) -> bool:
        """Whether what Briareo does to keep it safe still counts with these arguments of yours."""
        return True

    def valid_session(self, value: object) -> str:
        """The session id, or an empty string if it does not look exactly like one."""
        return ""

    def hook(self, address: str) -> None:
        """Runs inside the agent each time something happens in it."""
        raise NotImplementedError
