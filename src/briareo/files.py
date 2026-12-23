"""Reading and writing the small files that others can also change.

Whoever can write in their folder could have left there something that is not a file, such as a
pipe, which would make Briareo wait for ever, or a link to a file of yours.
"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

# Windows has no pipes among its files, and changes the ends of the lines unless it is told not to.
READ = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)


def read_file(path: Path, most: int) -> bytes:
    """The start of a file, up to that many bytes. OSError if it is not one."""
    fd = os.open(path, READ)
    with os.fdopen(fd, "rb") as file:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{path} is not a file.")
        return file.read(most)


def write_file(path: Path, text: str) -> None:
    """All of it or nothing, without following any link."""
    temporary = path.with_suffix(".tmp")
    temporary.unlink(missing_ok=True)
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)


def take(folder: Path) -> int | None:
    """Make a folder of this Briareo, unless another one has it. The system frees it even if the app is killed.

    Closing what it returns frees it too.
    """
    fd = os.open(folder / "lock", os.O_RDWR | os.O_CREAT, 0o600) if sys.platform == "win32" else os.open(folder, os.O_RDONLY)
    try:
        if sys.platform == "win32":
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd
