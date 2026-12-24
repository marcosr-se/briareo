"""Isolated copies: git worktrees, each in its place in the repository and with its own branch.

Some agents make them for themselves, and Briareo makes them for the rest. It never deletes
a copy where an agent has worked, nor its branch.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .agents import WATCHED, find_program
from .files import read_file
from .names import visible
from .processes import QUIETLY

GIT_TIMEOUT = 5
COPY_TIMEOUT = 120  # for all the files of a large project
OURS = (".briareo", "worktrees")
# Git may download what a repository lacks, with programs that the repository chooses. The
# first tells it not to, but old versions ignore it. The second leaves it without any way to
# connect, whatever the configuration says.
NO_FETCH = {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""}
# Nor may it run what a repository chooses to run when files are written.
INERT = {"core.hooksPath": os.devnull, "core.fsmonitor": "false", "submodule.recurse": "false", "core.protectHFS": "true",
         "core.protectNTFS": "true"}


MOST_LINK = 4096  # characters of the file where git says where the rest is


def project_of(folder: Path) -> Path | None:
    """The project that a copy belongs to, or None if the path is not that of a copy."""
    for place in (OURS, *(one.copies for one in WATCHED if one.copies)):
        if folder.parts[-1 - len(place):-1] == place:
            return folder.parents[len(place)]
    return None


def _link(file: Path) -> str:
    """What git wrote in one of the files that say where something is."""
    return read_file(file, MOST_LINK).decode(errors="surrogateescape").strip()


def is_there(folder: Path) -> bool:
    """Whether an agent can be opened in this folder and would work there, not somewhere else.

    A copy has to be where its path says and still be a worktree. In a folder that was left
    behind without being one, git and the agent would use the files of the project.
    """
    project = project_of(folder)
    if project is None or not os.path.isdir(folder):
        return os.path.isdir(folder)
    if os.path.realpath(folder) != os.path.join(os.path.realpath(project), folder.relative_to(project)):
        return False
    try:
        kind, _, place = _link(folder / ".git").partition(": ")
    except OSError:
        return False
    return kind == "gitdir" and os.path.isdir(os.path.join(folder, place))


def _root(folder: Path) -> Path | None:
    """The top of the git repository or worktree that a folder is in."""
    return next((place for place in (folder, *folder.parents) if os.path.lexists(place / ".git")), None)


def root_of(folder: Path) -> str:
    """The path of the project that a folder is in, the same for all its folders and copies."""
    folder = Path(os.path.realpath(project_of(folder) or folder))
    return str(_root(folder) or folder)


def main_of(folder: Path) -> Path:
    """The main folder of the repository, when this one is in another worktree of it.

    Both have to name each other, as git leaves them, or a project could pass for part of another.
    """
    root = _root(folder)
    if root is None or (root / ".git").is_dir():
        return root or folder
    try:
        kept = Path(root, _link(root / ".git").removeprefix("gitdir:").strip())
        named = Path(kept, _link(kept / "gitdir"))
        if kept.parts[-3:-1] == (".git", "worktrees") and os.path.samefile(named, root / ".git"):
            return kept.parents[2]
    except (OSError, ValueError):
        pass
    return root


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


def _bare(env: dict[str, str], settings: dict[str, str] | None = None) -> dict[str, str]:
    """An environment for git with these settings over any other, and nothing else said about git.

    Its variables could make it look at another repository.
    """
    settings = settings or {}
    pairs = {f"GIT_CONFIG_{kind}_{i}": text for i, pair in enumerate(settings.items()) for kind, text in zip(("KEY", "VALUE"), pair)}
    return ({name: value for name, value in env.items() if not name.startswith("GIT_")}
            | NO_FETCH | {"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": str(len(settings))} | pairs)


def _git(env: dict[str, str]) -> str:
    """Where git is. Looking for it by its name, Windows would begin by the folder that Briareo was opened from."""
    if (git := find_program("git", env)) is None:
        raise FileNotFoundError
    return git


def _run(folder: Path, env: dict[str, str], settings: dict[str, str], *args: str) -> str:
    try:
        done = subprocess.run([_git(env), "-C", str(folder), *args], env=_bare(env, settings), cwd="/", **QUIETLY, stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=COPY_TIMEOUT)
    except FileNotFoundError:
        raise ValueError("Git was not found.") from None
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("Git did not finish.") from None
    if done.returncode:
        said = [visible(line) for line in done.stderr.decode(errors="replace").splitlines() if line.strip()]
        raise ValueError(f"Git said: {said[-1][:300]}" if said else "Git could not make it.")
    return done.stdout.decode(errors="surrogateescape")


def _disarmed(names: list[str]) -> dict[str, str]:
    """The settings that leave without effect every program among these ones."""
    found = dict(INERT)
    for name in names:
        kind, _, rest = name.partition(".")
        which, named, _ = rest.rpartition(".")  # its name can also be empty
        if kind == "filter" and named:
            found |= {f"filter.{which}.{key}": "" for key in ("smudge", "clean", "process")} | {f"filter.{which}.required": "false"}
        elif kind == "hook" and named:
            found[f"hook.{which}.enabled"] = "false"
    return found


def make_copy(folder: Path, name: str, env: dict[str, str]) -> Path:
    """A new isolated copy of the project of a folder, on a new branch from its last commit.

    You may not trust the project yet, so nothing that it chooses runs. Its settings are read
    from inside the copy, before any file is in it, because some can be only for that branch.
    Raises ValueError, with something to show, if it cannot be made.
    """
    root = _root(Path(os.path.realpath(folder)))
    if root is None:
        raise ValueError("This folder is not in a git repository.")
    copy = root.joinpath(*OURS, name)
    try:
        for place in (copy.parent.parent, copy.parent):
            place.mkdir(exist_ok=True)
            if place.is_symlink() or place.is_junction():
                raise ValueError(f"{visible(str(place))} is a link to somewhere else.")
        try:
            with (copy.parent.parent / ".gitignore").open("x") as file:
                file.write("*\n")  # so that the project does not list the copies as its files
        except FileExistsError:
            pass
    except OSError as error:
        raise ValueError(f"The folder for it could not be made: {error.strerror}.") from None

    def settings(place: Path) -> dict[str, str]:
        return _disarmed(_run(place, env, INERT, "config", "--list", "--name-only", "--null").split("\0"))

    _run(root, env, settings(root), "worktree", "add", "--quiet", "--no-checkout", "-b", name, str(copy), "HEAD")
    try:
        if not is_there(copy):
            raise ValueError("It was not made where it should.")
        _run(copy, env, settings(copy), "reset", "--quiet", "--hard")
    except ValueError:
        # Nobody has worked in it yet.
        for undo in (("worktree", "remove", "--force", str(copy)), ("branch", "--quiet", "-D", name)):
            try:
                _run(root, env, INERT, *undo)
            except ValueError:
                pass
        raise
    return copy


def why_no_copy(folder: Path, env: dict[str, str]) -> str:
    """Why there cannot be an isolated copy of this folder, or an empty string if there can.

    You may not trust the project yet, so nothing that it configures can run here.
    """
    if _root(Path(os.path.realpath(folder))) is None:
        return "this folder is not in a git repository"
    env = _bare(env)

    def fails(what: str) -> int:
        return subprocess.run([_git(env), "-C", os.path.abspath(folder), "rev-parse", "--quiet", "--verify", what],
                              env=env, cwd="/", **QUIETLY, stdin=subprocess.DEVNULL, capture_output=True, timeout=GIT_TIMEOUT).returncode

    try:
        # The first looks for the commit itself, and the second only for a mention of it.
        found = fails("HEAD^{commit}")
        if found == 1:
            return "this repository has no commits yet" if fails("HEAD") else "its last commit is missing from the repository"
    except FileNotFoundError:
        return "git was not found"
    except (OSError, subprocess.TimeoutExpired):
        return "git did not answer"
    return "git could not read this repository" if found else ""
