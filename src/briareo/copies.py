"""Isolated copies: the git worktrees that ``claude --worktree`` makes for one agent.

Claude Code creates them in ``.claude/worktrees`` of the repository, each on its own branch.
Briareo only asks for them and looks at them. It never deletes a copy or a branch.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

GIT_TIMEOUT = 5


def project_of(folder: Path) -> Path | None:
    """The project that a copy belongs to, or None if the path is not that of a copy."""
    return folder.parents[2] if folder.parts[-3:-1] == (".claude", "worktrees") else None


def is_there(folder: Path) -> bool:
    """Whether an agent can be opened in this folder and would work there, not somewhere else.

    A copy has to be where its path says and still be a worktree. In a folder that was left
    behind without being one, git and the agent would use the files of the project.
    """
    project = project_of(folder)
    if project is None or not os.path.isdir(folder):
        return os.path.isdir(folder)
    if os.path.realpath(folder) != os.path.join(os.path.realpath(project), *folder.parts[-3:]):
        return False
    try:
        with (folder / ".git").open("rb") as file:
            kind, _, place = file.read(5000).decode(errors="surrogateescape").strip().partition(": ")
    except OSError:
        return False
    return kind == "gitdir" and os.path.isdir(os.path.join(folder, place))


def _root(folder: Path) -> Path | None:
    """The top of the git repository or worktree that a folder is in."""
    return next((place for place in (folder, *folder.parents) if os.path.lexists(place / ".git")), None)


def territory(folder: Path) -> object:
    """Two agents can overwrite each other's work if this is the same for both.

    It is the whole repository, because an agent in a subfolder can also change the rest, and
    git keeps one branch for all of it. A copy is a territory of its own. Outside git it is
    just the folder. The disk identifies it, so links and upper case make no difference.
    """
    folder = Path(os.path.realpath(folder))
    place = _root(folder) or folder
    try:
        found = os.stat(place)
    except OSError:
        return str(place)
    return found.st_dev, found.st_ino


def why_no_copy(folder: Path, env: dict[str, str]) -> str:
    """Why there cannot be an isolated copy of this folder, or an empty string if there can."""
    if _root(Path(os.path.realpath(folder))) is None:
        return "this folder is not in a git repository"
    try:
        # It only looks up a commit, which runs nothing that the project may have configured.
        done = subprocess.run(["git", "-C", os.path.abspath(folder), "rev-parse", "--quiet", "--verify", "HEAD^{commit}"],
                              env=env, cwd="/", stdin=subprocess.DEVNULL, capture_output=True, timeout=GIT_TIMEOUT)
    except FileNotFoundError:
        return "git was not found"
    except (OSError, subprocess.TimeoutExpired):
        return "git did not answer"
    if done.returncode == 1:
        return "this repository has no commits yet"
    return "git could not read this repository" if done.returncode else ""
