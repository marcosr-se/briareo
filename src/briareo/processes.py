"""Who is who among the running processes.

The kernel says it, so no program can pass for another. The rest of Briareo only uses these
names, because each system has its own way to know. Here is that of macOS, and that of Windows
is in its folder.
"""

from __future__ import annotations

import ctypes
import functools
import os
import socket
import struct
import sys
from dataclasses import dataclass

if sys.platform == "win32":
    from .windows import processes as windows

# From <sys/un.h> and <sys/proc_info.h>.
SOL_LOCAL, LOCAL_PEERPID = 0, 2
PROC_PIDTBSDINFO, BSDINFO_SIZE, PPID_AT, STARTED_AT = 3, 136, 16, 120
PATH_SIZE = 4096
CTL_KERN, KERN_PROCARGS2, ARGS_SIZE = 1, 49, 1 << 20  # from <sys/sysctl.h>
SYSTEM = 1  # the first process, whose session is that of the apps
MOST_ANCESTORS = 64
# For the programs that Briareo runs to ask them something. On Windows they would open a window.
QUIETLY = {"creationflags": 0x08000000} if sys.platform == "win32" else {}  # CREATE_NO_WINDOW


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
    if sys.platform == "win32":
        seen = windows.look(pid)
        return (Process(pid, seen[0]), seen[1]) if seen else None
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
    if sys.platform == "win32":
        path = windows.program(process.pid)
        return path if find(process.pid) == process else ""
    path = ctypes.create_string_buffer(PATH_SIZE)
    size = _system().proc_pidpath(ctypes.c_int(process.pid), path, ctypes.c_uint32(PATH_SIZE))
    return os.fsdecode(path.raw[:size]) if size > 0 and find(process.pid) == process else ""


def _all() -> dict[int, tuple[Process, int]]:
    """Every process of yours, with the number of its parent."""
    room = _system().proc_listallpids(None, 0) + 64  # some can start in the meantime
    pids = (ctypes.c_int * room)()
    count = _system().proc_listallpids(pids, ctypes.sizeof(pids))
    return {pid: found for pid in pids[:max(count, 0)] if pid > 0 and (found := _look(pid))}


def _session(pid: int) -> int:
    try:
        return os.getsid(pid)
    except OSError:
        return SYSTEM


def _carries(pid: int, mark: str, buffer: ctypes.Array) -> bool:
    """Whether a program started with this in its environment. The system doesn't tell it of its own programs."""
    size = ctypes.c_size_t(len(buffer))
    names = (ctypes.c_int * 3)(CTL_KERN, KERN_PROCARGS2, pid)
    if _system().sysctl(names, 3, buffer, ctypes.byref(size), None, ctypes.c_size_t(0)) != 0:
        return False
    return b"\0" + mark.encode() + b"\0" in ctypes.string_at(buffer, size.value)


def left_by(root: Process | None, mark: str) -> set[Process]:
    """A program, what it started, and what that left behind, which it recognises by a mark in its environment.

    An app that it opened has the mark too, but it is yours: it belongs to the session of the
    system, and neither it nor anything started from it counts.
    """
    running = _all()
    children: dict[int, list[int]] = {}
    for pid, (_, parent) in running.items():
        children.setdefault(parent, []).append(pid)
    found: set[int] = set()

    def take(pid: int) -> None:
        waiting = [pid]
        while waiting:
            one = waiting.pop()
            if one not in found and one != os.getpid() and _session(one) != SYSTEM:
                found.add(one)
                waiting.extend(children.get(one, []))

    if root and running.get(root.pid, (None,))[0] == root:
        take(root.pid)
    # Without a parent, a process is given to the system.
    alone = [pid for pid in children.get(SYSTEM, []) if pid not in found and _session(pid) != SYSTEM]
    buffer = ctypes.create_string_buffer(ARGS_SIZE)
    for pid in alone:
        if _carries(pid, mark, buffer):
            take(pid)
    sessions = {_session(pid) for pid in found} - {SYSTEM, _session(os.getpid())}
    for pid in alone:
        if _session(pid) in sessions:
            take(pid)
    return {running[pid][0] for pid in found}


def signal_to(process: Process, number: int) -> None:
    """Only to that process, not to another one that has got its number since."""
    if find(process.pid) == process:
        try:
            os.kill(process.pid, number)
        except (ProcessLookupError, PermissionError):
            pass
