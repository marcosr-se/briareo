"""Who is who among the running processes.

The kernel says it, so no program can pass for another. The rest of Briareo only uses these
names, because each system has its own way to know. This one is for macOS.
"""

from __future__ import annotations

import ctypes
import functools
import os
import socket
import struct
from dataclasses import dataclass

# From <sys/un.h> and <sys/proc_info.h>.
SOL_LOCAL, LOCAL_PEERPID = 0, 2
PROC_PIDTBSDINFO, BSDINFO_SIZE, PPID_AT, STARTED_AT = 3, 136, 16, 120
PATH_SIZE = 4096
MOST_ANCESTORS = 64


@dataclass(frozen=True)
class Process:
    """Numbers are used again when a process ends, so when it started tells it from the next one."""

    pid: int
    started: int  # microseconds, in the clock of the computer

    def __str__(self) -> str:
        return f"{self.pid}.{self.started}"

    @classmethod
    def read(cls, text: str) -> Process:
        """The opposite of str(). ValueError if it is not one."""
        pid, started = text.split(".")
        return cls(int(pid), int(started))


@functools.cache
def _system() -> ctypes.CDLL:
    return ctypes.CDLL(None)


def _look(pid: int) -> tuple[Process, int] | None:
    """A process of yours and the number of its parent."""
    data = ctypes.create_string_buffer(BSDINFO_SIZE)
    if _system().proc_pidinfo(ctypes.c_int(pid), PROC_PIDTBSDINFO, ctypes.c_uint64(0), data, BSDINFO_SIZE) != BSDINFO_SIZE:
        return None
    seconds, micros = struct.unpack_from("QQ", data, STARTED_AT)
    return Process(pid, seconds * 1_000_000 + micros), struct.unpack_from("I", data, PPID_AT)[0]


def find(pid: int) -> Process | None:
    found = _look(pid)
    return found[0] if found else None


def speaker(connection: socket.socket) -> Process | None:
    """The process that last did something with the other end of a local connection, if it is still there.

    A process can hand its end to another one, so it only counts right after the other end has
    said something that it could not have said before.
    """
    try:
        return find(connection.getsockopt(SOL_LOCAL, LOCAL_PEERPID))
    except OSError:
        return None


def lineage(process: Process | None) -> list[Process]:
    """A process, its parent, and so on, as far as this user can see. Empty if it is no longer there.

    When a parent ends, its children are given to the system, so whoever is still named as the
    parent after looking at it has been there all along, and its number has not been used again.
    """
    found: list[Process] = []
    here = _look(process.pid) if process else None
    if here is None or here[0] != process:
        return found
    while len(found) < MOST_ANCESTORS:
        found.append(here[0])
        above = _look(here[1]) if here[1] > 1 else None
        if above is None or _look(here[0].pid) != here:
            break
        here = above
    return found


def program(process: Process) -> str:
    """The file that a process runs, or an empty string."""
    path = ctypes.create_string_buffer(PATH_SIZE)
    size = _system().proc_pidpath(ctypes.c_int(process.pid), path, ctypes.c_uint32(PATH_SIZE))
    return os.fsdecode(path.raw[:size]) if size > 0 and find(process.pid) == process else ""
