"""What has changed in the folder of an agent, only to be read.

A project can choose programs that git runs just to look at its files: filters, `textconv`,
`diff.external`, `core.fsmonitor`. Looking for them first and leaving them out would give an
agent time to put another one in between. So git works here from a folder of Briareo's own,
with settings of its own, and of those of the project only a few plain values are taken.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .copies import INERT, _bare, _git, _root, main_of, project_of
from .files import read_file
from .names import visible
from .processes import QUIETLY

TIMEOUT = 20
MOST_FILES = 2000
MOST_LINES = 5000  # of a file, to be shown
LONGEST_LINE = 2000
MOST_INDEX = 200_000_000
MOST_EXCLUDED = 1_000_000
NOT_TEXT = "5m"  # from here on git only says that it is different
EMPTY = {"sha1": "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
         "sha256": "473a0f4c3be8a93681a267e3b1e9a7dcda1185436fe141f7749120a303721813"}
# How the files of this disk are compared with those of git. None of these can name a program.
PLAIN = {"core.autocrlf": ("true", "false", "input"), "core.eol": ("lf", "crlf", "native"),
         **{f"core.{name}": ("true", "false") for name in ("filemode", "symlinks", "ignorecase", "precomposeunicode", "longpaths")}}
LOOK = ("diff", "--no-ext-diff", "--no-textconv", "--no-color", "--ignore-submodules=all", "-M")
KINDS = {"A": "new", "D": "deleted", "R": "moved"}
_COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_HUNK = re.compile(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@ ?(.*)", re.DOTALL)


def _run(git: str, env: dict[str, str], *args: str, given: bytes = b"") -> bytes:
    try:
        done = subprocess.run([git, *args], env=env, cwd="/", **QUIETLY, input=given, capture_output=True, timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("Git did not finish.") from None
    if done.returncode:
        raise ValueError("Git could not read this repository.")
    return done.stdout


def _text(said: bytes) -> str:
    return said.decode(errors="surrogateescape")


class _Desk:
    """Where git works: the files and the commits of the project, and nothing else of it."""

    def __init__(self, folder: Path, env: dict[str, str], place: Path):
        root = _root(Path(os.path.realpath(folder)))
        if root is None:
            raise ValueError("This folder is not in a git repository.")
        try:
            self.git = _git(env)
        except FileNotFoundError:
            raise ValueError("Git was not found.") from None
        self.root, theirs = root, _bare(env, INERT)

        def ask(*args: str) -> str:
            return _text(_run(self.git, theirs, "-C", str(root), *args)).removesuffix("\n")

        own, common = Path(root, ask("rev-parse", "--git-dir")), Path(root, ask("rev-parse", "--git-common-dir"))
        kind = ask("rev-parse", "--show-object-format")
        if kind not in EMPTY or "\n" in str(common):
            raise ValueError("Git could not read this repository.")
        self.empty = EMPTY[kind]
        try:
            self.head = ask("rev-parse", "--quiet", "--verify", "HEAD^{commit}")
        except ValueError:
            raise ValueError("This repository has no commits yet.") from None

        said = dict(pair.partition("\n")[::2] for pair in ask("config", "--null", "--list").split("\0"))  # the last one counts
        settings = INERT | {"core.bigFileThreshold": NOT_TEXT, "core.untrackedCache": "false"}
        settings |= {name: value for name, allowed in PLAIN.items() if (value := said.get(name, "").lower()) in allowed}

        for name in ("objects/info", "refs", "info"):
            (place / name).mkdir(parents=True)
        (place / "HEAD").write_text(self.head + "\n")
        extra = "\trepositoryformatversion = 1\n[extensions]\n\tobjectformat = sha256\n" if kind == "sha256" else "\trepositoryformatversion = 0\n"
        (place / "config").write_text("[core]\n\tbare = false\n" + extra)
        (place / "objects" / "info" / "alternates").write_bytes(os.fsencode(os.path.realpath(common / "objects")) + b"\n")
        for source, name, most in ((common / "info" / "exclude", "info/exclude", MOST_EXCLUDED), (common / "shallow", "shallow", MOST_EXCLUDED),
                                   (own / "index", "index", MOST_INDEX)):
            try:
                (place / name).write_bytes(read_file(source, most))
            except (OSError, ValueError):
                pass
        try:  # git looks again at what changed at the same time as its list, so it has to know from when it is
            when = os.stat(own / "index").st_mtime_ns
            os.utime(place / "index", ns=(when, when))
        except OSError:
            pass
        self.env = _bare(env, settings) | {"GIT_DIR": str(place), "GIT_WORK_TREE": str(root), "GIT_CONFIG_GLOBAL": os.devnull,
                                           "GIT_CONFIG_SYSTEM": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_LITERAL_PATHSPECS": "1",
                                           "GIT_ATTR_NOSYSTEM": "1"}
        try:  # it says which files are as they were, so that they are not read again
            self.run("ls-files", "--error-unmatch", "-z", "--", ".")
        except ValueError:  # there is none, or a part of it is somewhere else
            (place / "index").unlink(missing_ok=True)
            self.run("read-tree", self.head)

    def run(self, *args: str, given: bytes = b"") -> bytes:
        return _run(self.git, self.env, "-C", str(self.root), *args, given=given)

    def add_new(self) -> bool:
        """Count also the files that git does not have yet. Whether there were too many."""
        found = [name for name in self.run("ls-files", "--others", "--exclude-standard", "-z").split(b"\0")
                 if name and not name.endswith(b"/")]  # that would be another repository
        lines = b"".join(b"100644 %s 0\t%s\0" % (self.empty.encode(), name) for name in found[:MOST_FILES])
        if lines:
            self.run("update-index", "--add", "--replace", "-z", "--index-info", given=lines)
        return len(found) > MOST_FILES

    def since(self, commit: str) -> str:
        """The commit to compare with: the one asked for, if it is still there, or the last one."""
        if _COMMIT.fullmatch(commit):
            try:
                return _text(self.run("rev-parse", "--quiet", "--verify", commit + "^{commit}")).strip()
            except ValueError:
                pass
        return self.head


@contextmanager
def _desk(folder: Path, env: dict[str, str], place: Path) -> Iterator[_Desk]:
    """`place` has to be where no agent can write."""
    try:
        place.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="changes-", dir=place, ignore_cleanup_errors=True) as made:
            yield _Desk(folder, env, Path(made))
    except OSError:
        raise ValueError("The changes could not be read.") from None


def head_of(folder: Path, env: dict[str, str]) -> str:
    """The last commit of a folder, or an empty string."""
    try:
        said = _text(_run(_git(env), _bare(env, INERT), "-C", os.path.abspath(folder), "rev-parse", "--quiet", "--verify", "HEAD^{commit}"))
    except (ValueError, OSError):
        return ""
    return said.strip() if _COMMIT.fullmatch(said.strip()) else ""


def start_of(folder: Path, env: dict[str, str]) -> str:
    """For an isolated copy, the commit where it left the project. For the rest, an empty string."""
    folder = Path(os.path.realpath(folder))
    if (project := project_of(folder)) is None or main_of(folder) == folder:
        return ""
    if not (theirs := head_of(project, env)):
        return ""
    try:
        said = _text(_run(_git(env), _bare(env, INERT), "-C", str(folder), "merge-base", "HEAD", theirs)).strip()
    except (ValueError, OSError):
        return ""
    return said if _COMMIT.fullmatch(said) else ""


def _files(said: bytes) -> list[dict]:
    parts, found, counts = iter(said.split(b"\0")), [], {}
    for part in parts:
        if part.startswith(b":"):
            letter = part.rsplit(b" ", 1)[1][:1].decode()
            old = next(parts)
            path = next(parts) if letter in "RC" else old
            found.append((letter, path, old))
        elif part:
            added, removed, path = part.split(b"\t", 2)
            if not path:
                next(parts)
                path = next(parts)
            counts[path] = None if added == b"-" else (int(added), int(removed))
    return [{"path": _text(path), "old": _text(old) if old != path else "", "kind": KINDS.get(letter, "changed"), "lines": counts.get(path)}
            for letter, path, old in found]


def changed(folder: Path, env: dict[str, str], place: Path, since: str = "") -> dict:
    """The files that are not as they were in a commit, which is the last one if it is not said.

    Raises ValueError, with something to show, if it cannot be known.
    """
    with _desk(folder, env, place) as desk:
        too_many = desk.add_new()
        files = _files(desk.run(*LOOK, "--raw", "--numstat", "-z", desk.since(since), "--"))
    return {"files": files[:MOST_FILES], "more": too_many or len(files) > MOST_FILES}


def _shown(line: str) -> str:
    """What is in a line, with what cannot be seen made visible: it could make it read as another thing."""
    line = line.removesuffix("\r")
    return "\t".join(visible(part) for part in line[:LONGEST_LINE].split("\t")) + ("…" if len(line) > LONGEST_LINE else "")


def lines_of(folder: Path, env: dict[str, str], place: Path, path: str, old: str = "", since: str = "") -> dict:
    """What has changed inside one of those files: its lines, whether some are missing and whether it is not text."""
    with _desk(folder, env, place) as desk:
        desk.add_new()
        said = desk.run(*LOOK, "--unified=3", desk.since(since), "--", path, *([old] if old else []))
    found, before, after, inside = [], 0, 0, False
    whole = said.decode(errors="replace").split("\n")
    for line in whole:
        if match := _HUNK.fullmatch(line):
            before, after, inside = int(match[1]), int(match[2]), True
            found.append({"kind": "gap", "text": _shown(match[3])})
        elif line.startswith("diff --git "):
            inside = False
        elif inside and line[:1] in ("+", "-", " "):
            kind = {"+": "added", "-": "removed", " ": "same"}[line[0]]
            found.append({"kind": kind, "text": _shown(line[1:]), "before": before if kind != "added" else None,
                          "after": after if kind != "removed" else None})
            before, after = before + (kind != "added"), after + (kind != "removed")
        if len(found) > MOST_LINES:
            break
    return {"lines": found[:MOST_LINES], "more": len(found) > MOST_LINES,
            "binary": not found and any(line.startswith("Binary files ") for line in whole)}
