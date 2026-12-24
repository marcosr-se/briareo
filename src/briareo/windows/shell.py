"""The shell of a text that has to go through one."""

from __future__ import annotations

import os

from ..agents.base import find_program


def as_claude_does(command: str) -> dict:
    """How to run what your settings say: with the Bash of git if it is there and, if not, with PowerShell.

    Never with cmd.exe, which begins looking for each program in the folder of the project.
    """
    env = dict(os.environ)
    bash = env.get("CLAUDE_CODE_GIT_BASH_PATH", "")
    if not os.path.isfile(bash) and (git := find_program("git", env)):
        bash = os.path.join(os.path.dirname(os.path.dirname(git)), "bin", "bash.exe")
    if os.path.isfile(bash):
        return {"args": [bash, "-c", command]}
    if not (shell := find_program("powershell", env)):
        raise FileNotFoundError
    return {"args": [shell, "-NoProfile", "-Command", command]}
