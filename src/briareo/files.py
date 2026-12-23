"""Reading and writing the small files that others can also change.

Whoever can write in their folder could have left there something that is not a file, such as a
pipe, which would make Briareo wait for ever, or a link to a file of yours.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path


def read_file(path: Path, most: int) -> bytes:
    """The start of a file, up to that many bytes. OSError if it is not one."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{path} is not a file.")
        return file.read(most)


def write_file(path: Path, text: str) -> None:
    """All of it or nothing, without following any link."""
    temporary = path.with_suffix(".tmp")
    temporary.unlink(missing_ok=True)
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)
