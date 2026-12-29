"""The logs of the agents on the disk: who can read them and how long they are kept."""

from __future__ import annotations

import os
import re
import stat
import sys
import time
from collections.abc import Collection
from pathlib import Path

KEPT_DAYS = 30
KEPT_BYTES = 50_000_000
NAME = re.compile(r"\d{8}-\d{6}-[0-9a-z]+\.jsonl")


def listed(folder: Path) -> list[tuple[Path, os.stat_result]]:
    """The logs with their data, the oldest first. A link is not one, so what it points to is never touched."""
    found = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if NAME.fullmatch(entry.name) and entry.is_file(follow_symlinks=False):
                    found.append((Path(entry.path), entry.stat(follow_symlinks=False)))
    except OSError:
        pass  # whatever cannot be read now is tidied another time
    return sorted(found, key=lambda one: one[1].st_mtime)


def _remove(file: Path) -> bool:
    try:
        file.unlink()
    except OSError:
        return False
    return True


def make_private(folder: Path) -> None:
    """Leave the folder of Briareo, and the files that are in it, only for you."""
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if sys.platform == "win32":
        return  # it is among your data, where other users cannot enter
    for path, flags, mode in ((folder, os.O_DIRECTORY, 0o700), *((file, os.O_NOFOLLOW | os.O_NONBLOCK, 0o600) for file in folder.iterdir())):
        try:
            fd = os.open(path, os.O_RDONLY | flags)
        except OSError:
            continue  # a link, or something that is not a file
        try:
            seen = os.fstat(fd)
            # Its own folders look after themselves.
            if (path == folder or stat.S_ISREG(seen.st_mode)) and seen.st_uid == os.getuid() and stat.S_IMODE(seen.st_mode) & 0o077:
                os.fchmod(fd, mode)
        finally:
            os.close(fd)


def tidy(folder: Path, in_use: Collection[Path] = ()) -> None:
    """Remove the logs that are too old and, if they take too much, the oldest of the rest."""
    logs = [(file, seen) for file, seen in listed(folder) if file not in in_use]
    limit = time.time() - KEPT_DAYS * 24 * 3600
    total = sum(seen.st_size for _, seen in listed(folder))
    for file, seen in logs:
        if (seen.st_mtime < limit or total > KEPT_BYTES) and _remove(file):
            total -= seen.st_size


def size(folder: Path) -> int:
    return sum(seen.st_size for _, seen in listed(folder))


def delete_all(folder: Path) -> None:
    """Also those of the agents that are open, whose next event starts a new one."""
    for file, _ in listed(folder):
        _remove(file)
