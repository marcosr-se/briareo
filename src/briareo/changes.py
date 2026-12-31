"""What each message to an agent has changed in its folder, only to be read.

Briareo takes a photo of the folder, which is a tree of git, when you send a message and when the
agent ends. What is different between two of them is what that message changed.

A project can choose programs that git runs just to look at its files: filters, `textconv`,
`diff.external`, `core.fsmonitor`. Looking for them first and leaving them out would give an
agent time to put another one in between. So git works here from a folder of Briareo's own,
with settings of its own, and of those of the project only a few plain values are taken.
"""

from __future__ import annotations

import os
import queue
import re
import shutil
import stat
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from .copies import INERT, _bare, _git, _root
from .files import read_file, take
from .names import visible
from .processes import QUIETLY

TIMEOUT = 20
MOST_FILES = 2000
MOST_LINES = 5000  # of a file, to be shown
LONGEST_LINE = 2000
MOST_INDEX = 200_000_000
MOST_COPY = 5_000_000  # bytes of a file. Of a larger one only its size and its date are kept
MOST_COPIES = 50_000_000  # of all the files of a photo
MOST_KEPT = 300_000_000  # of all the photos of an agent. After that it starts again
MOST_LARGE = 50
MOST_MESSAGES = 200
TOO_SLOW = 10  # seconds. A folder that takes longer is not looked at again
MOST_EXCLUDED = 1_000_000
NOT_TEXT = "5m"  # from here on git only says that it is different
# How the files of this disk are compared with those of git. None of these can name a program.
PLAIN = {"core.autocrlf": ("true", "false", "input"), "core.eol": ("lf", "crlf", "native"),
         **{f"core.{name}": ("true", "false") for name in ("filemode", "symlinks", "ignorecase", "precomposeunicode", "longpaths")}}
LOOK = ("diff", "--no-ext-diff", "--no-textconv", "--no-color", "--ignore-submodules=all", "-M")
LARGE = "This folder is too large to say what changes in it."
KINDS = {"A": "new", "D": "deleted", "R": "moved"}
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
    """Where git works: the files and the commits of the project, and nothing else of it.

    `place` has to be where no agent can write.
    """

    def __init__(self, root: Path, env: dict[str, str], place: Path):
        try:
            self.git = _git(env)
        except FileNotFoundError:
            raise ValueError("Git was not found.") from None
        self.root, self.place, theirs = root, place, _bare(env, INERT)
        # What did not fit in a photo has to be the same in the next ones, or it would pass for a change.
        self._left: set[bytes] = set()  # the files that are in none
        self._noted: dict[bytes, bytes] = {}  # those of which only the size and the date are

        def ask(*args: str) -> str:
            return _text(_run(self.git, theirs, "-C", str(root), *args)).removesuffix("\n")

        own, common = Path(root, ask("rev-parse", "--git-dir")), Path(root, ask("rev-parse", "--git-common-dir"))
        kind = ask("rev-parse", "--show-object-format")
        if kind not in ("sha1", "sha256") or "\n" in str(common):
            raise ValueError("Git could not read this repository.")
        self.none = b"0" * (40 if kind == "sha1" else 64)
        try:
            head = ask("rev-parse", "--quiet", "--verify", "HEAD^{commit}")
        except ValueError:
            head = ""  # it has no commits yet

        said = dict(pair.partition("\n")[::2] for pair in ask("config", "--null", "--list").split("\0"))  # the last one counts
        settings = INERT | {"core.bigFileThreshold": NOT_TEXT, "core.untrackedCache": "false"}
        settings |= {name: value for name, allowed in PLAIN.items() if (value := said.get(name, "").lower()) in allowed}

        for name in ("objects/info", "refs", "info"):
            (place / name).mkdir(parents=True)
        (place / "HEAD").write_text("ref: refs/heads/none\n")
        extra = "\trepositoryformatversion = 1\n[extensions]\n\tobjectformat = sha256\n" if kind == "sha256" else "\trepositoryformatversion = 0\n"
        (place / "config").write_text("[core]\n\tbare = false\n" + extra)
        (place / "objects" / "info" / "alternates").write_bytes(os.fsencode(os.path.realpath(common / "objects")) + b"\n")
        for source, name, most in ((common / "info" / "exclude", "info/exclude", MOST_EXCLUDED), (own / "index", "index", MOST_INDEX)):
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
            self.run("ls-files", "-z")
        except ValueError:  # a part of it is somewhere else
            (place / "index").unlink(missing_ok=True)
        if head and not (place / "index").exists():
            self.run("read-tree", head)

    def run(self, *args: str, given: bytes = b"") -> bytes:
        return _run(self.git, self.env, "-C", str(self.root), *args, given=given)

    def photo(self) -> tuple[str, bool]:
        """The folder as it is now, as a tree of git, and whether something had to be left out."""
        # None of these goes into another repository that is inside this one.
        said = self.run("diff-files", "--ignore-submodules=all", "--name-status", "-z").split(b"\0")
        names, gone = [], []
        for letter, name in zip(said[::2], said[1::2]):
            (gone if letter == b"D" else names).append(name)
        if gone:  # one by one, because what is in their place could be a link to another folder
            self.run("update-index", "-z", "--index-info", given=b"".join(b"0 %s 0\t%s\0" % (self.none, name) for name in gone))
        new = [name for name in self.run("ls-files", "--others", "--exclude-standard", "-z").split(b"\0") if name and not name.endswith(b"/")]
        new = [name for name in new if name not in self._left]
        names = [name for name in names if name not in self._left] + new[:MOST_FILES]
        self._left.update(new[MOST_FILES:])
        copied, large, left = [], [], MOST_COPIES
        for name in dict.fromkeys(names):
            try:
                seen = os.lstat(self.root / os.fsdecode(name))
            except (OSError, ValueError):
                copied.append(name)  # it is gone, and git takes it away
                continue
            note = b"\0%d %d" % (seen.st_size, seen.st_mtime_ns)
            if stat.S_ISREG(seen.st_mode) and (seen.st_size > min(MOST_COPY, left) or self._noted.get(name) == note
                                               or not os.access(self.root / os.fsdecode(name), os.R_OK)):
                large.append((name, note))
            elif stat.S_ISREG(seen.st_mode) or stat.S_ISLNK(seen.st_mode) or stat.S_ISDIR(seen.st_mode):
                left -= seen.st_size if stat.S_ISREG(seen.st_mode) else 0
                copied.append(name)
        if copied:
            self.run("update-index", "--add", "--remove", "--replace", "-z", "--stdin", given=b"\0".join(copied) + b"\0")
        self._left.update(name for name, _ in large[MOST_LARGE:])
        self._noted = dict(large[:MOST_LARGE])
        if large:
            notes = [self.run("hash-object", "-w", "--stdin", given=note).strip() for note in self._noted.values()]
            self.run("update-index", "--add", "--replace", "-z", "--index-info",
                     given=b"".join(b"100644 %s 0\t%s\0" % (note, name) for (name, _), note in zip(large, notes)))
        return _text(self.run("write-tree")).strip(), bool(self._left)

    def size(self) -> int:
        total = 0
        for folder, _, names in os.walk(self.place / "objects"):
            for name in names:
                try:
                    total += os.lstat(os.path.join(folder, name)).st_size
                except OSError:
                    pass
        return total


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


def _shown(line: str) -> str:
    """What is in a line, with what cannot be seen made visible: it could make it read as another thing."""
    line = line.removesuffix("\r")
    return "\t".join(visible(part) for part in line[:LONGEST_LINE].split("\t")) + ("…" if len(line) > LONGEST_LINE else "")


def _lines(said: bytes) -> dict:
    """What has changed inside a file: its lines, whether some are missing and whether it is not text."""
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


def _delete(folder: Path) -> None:
    def again(remove: Callable, path: str, error: BaseException) -> None:
        try:
            os.chmod(path, 0o700)  # git leaves its files so that nobody writes in them, and Windows does not delete those
            remove(path)
        except OSError:
            pass

    shutil.rmtree(folder, onexc=again)


class Album:
    """The folder where a Briareo has the photos of its agents. They go with it."""

    def __init__(self, base: Path) -> None:
        self.place, self._fd = base / uuid.uuid4().hex, None
        try:
            base.mkdir(mode=0o700, parents=True, exist_ok=True)
            for other in list(base.iterdir()):  # what one that was killed left there
                if other.is_symlink() or not other.is_dir() or (fd := take(other)) is None:
                    continue
                os.close(fd)
                _delete(other)
            self.place.mkdir(mode=0o700)
            self._fd = take(self.place)
        except OSError:
            pass  # then there are no photos, and the rest goes on

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
        _delete(self.place)


class Message:
    def __init__(self, text: str, before: str, at: float) -> None:
        self.id, self.text, self.at = uuid.uuid4().hex[:8], text, at
        self.before, self.after, self.over = before, before, False


class Changes:
    """What the messages of an agent have changed. The photos are taken one after another, in a thread of its own."""

    def __init__(self, place: Path, env: Callable[[], dict[str, str]]) -> None:
        self.place, self._env = place, env
        self._lock = threading.RLock()  # of all that is below
        self._desk: _Desk | None = None
        self._folder: Path | None = None
        self._first, self._opened = "", 0.0
        self.messages: list[Message] = []
        self._seen: dict[str, list[dict]] = {}  # the files that are different between two photos
        self.problem, self._more, self._closed = "", False, False
        self._work: queue.SimpleQueue = queue.SimpleQueue()
        self._thread: threading.Thread | None = None

    def _later(self, what: Callable, *args: object) -> None:
        if self._closed:
            return
        self._work.put((what, args))
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while (one := self._work.get()) is not None:
            what, args = one
            with self._lock:
                if self._closed:
                    return
                try:
                    what(*args)
                except Exception as error:
                    self._stop(str(error) if isinstance(error, ValueError) else "The changes could not be read.")

    def _stop(self, problem: str) -> None:
        self.problem = problem
        self.messages, self._seen, self._first, self._desk = [], {}, "", None
        _delete(self.place)

    # What the hub says. None of these waits.
    def opened(self, folder: Path) -> None:
        self._later(self._open, folder, time.time())

    def asked(self, folder: Path, text: str) -> None:
        self._later(self._ask, folder, text, time.time())

    def ended(self, over: bool = True) -> None:
        self._later(self._end, over)

    def forget(self) -> None:
        """Another agent begins in the same terminal."""
        self._later(self._stop, "")
        self._later(setattr, self, "_folder", None)

    def close(self) -> None:
        self._closed = True
        self._work.put(None)

        def end() -> None:
            with self._lock:
                self._stop("")

        threading.Thread(target=end, daemon=True).start()

    # What is done in the thread, with the lock.
    def _open(self, folder: Path, at: float) -> None:
        if folder == self._folder and (self._desk or self.problem):
            return
        self._folder = folder
        self._stop("")
        root = _root(Path(os.path.realpath(folder)))
        if root is None:
            raise ValueError("Briareo can only say what changes in a folder that is in a git repository.")
        self._more = False
        try:
            self.place.mkdir(mode=0o700, parents=True)
            self._desk = _Desk(root, self._env(), self.place)
        except OSError:
            raise ValueError("The changes could not be read.") from None
        self._first, self._opened = self._photo(), at

    def _photo(self) -> str:
        began = time.monotonic()
        try:
            tree, more = self._desk.photo()
        except ValueError:  # a file can go while git reads it
            tree, more = self._desk.photo()
        self._more = self._more or more
        if time.monotonic() - began > TOO_SLOW:
            raise ValueError(LARGE)
        return tree

    def _ask(self, folder: Path, text: str, at: float) -> None:
        last = self.messages[-1] if self.messages else None
        if not text and last and not last.over and folder == self._folder:
            return  # it goes on with the same one
        if self._desk and self._desk.size() > MOST_KEPT or self.problem and self.problem != LARGE:
            self._folder = None  # from the start
        self._open(folder, at)
        if self._desk is None:
            return
        now = self._photo()
        if last and not last.over:
            last.after, last.over = now, True
        self.messages = [*self.messages, Message(text, now, at)][-MOST_MESSAGES:]

    def _end(self, over: bool) -> None:
        if self._desk and self.messages and not (self.messages[-1].over and over):
            self.messages[-1].after = self._photo()
            self.messages[-1].over = over

    def _between(self, before: str, after: str) -> tuple[str, list[dict]]:
        key = f"{before}-{after}"
        if key not in self._seen:
            if len(self._seen) > 2 * MOST_MESSAGES:
                del self._seen[next(iter(self._seen))]
            self._seen[key] = [] if before == after else _files(self._desk.run(*LOOK, "--raw", "--numstat", "-z", before, after, "--"))
        return key, self._seen[key]

    # What the window asks for.
    def told(self) -> dict:
        """Everything that has changed, and what each message has, the newest first."""
        with self._lock:
            try:
                if self.problem or self._desk is None:
                    return {"problem": self.problem, "messages": [], "more": False}
                now = self._photo()
                if self.messages and not self.messages[-1].over:
                    self.messages[-1].after = now
                found = [("all", "", self._opened, True, *self._between(self._first, now))]
                found += [(one.id, one.text, one.at, one.over, *self._between(one.before, one.after)) for one in reversed(self.messages)]
            except ValueError as error:
                self._stop(str(error))
                return {"problem": self.problem, "messages": [], "more": False}
            return {"problem": "", "more": self._more, "messages": [
                {"id": id, "text": text, "ts": at, "over": over, "key": key, "added": sum(one["lines"][0] for one in files if one["lines"]),
                 "removed": sum(one["lines"][1] for one in files if one["lines"]), "count": len(files),
                 "files": [one | {"path": visible(one["path"]), "old": visible(one["old"])} for one in files[:MOST_FILES]]}
                for id, text, at, over, key, files in found]}

    def lines(self, key: object, number: object) -> dict | None:
        """What has changed inside one of the files that `told` said, or None if it is not known any more."""
        with self._lock:
            if self._desk is None or not isinstance(key, str) or type(number) is not int or not 0 <= number < len(files := self._seen.get(key, [])):
                return None
            one, (before, after) = files[number], key.split("-")
            try:
                # The file itself, because its name would also be that of a folder in its place, with all that is in it.
                empty = _text(self._desk.run("hash-object", "-w", "--stdin")).strip()
                old = empty if one["kind"] == "new" else f"{before}:{one['old'] or one['path']}"
                new = empty if one["kind"] == "deleted" else f"{after}:{one['path']}"
                return _lines(self._desk.run(*LOOK, "--unified=3", old, new, "--"))
            except ValueError:
                return None
