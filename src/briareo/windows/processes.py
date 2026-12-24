"""Who is who among the running processes, as Windows says it."""

from __future__ import annotations

import ctypes
import functools
import os
import struct
import winreg
from ctypes import wintypes

# From <winnt.h>, <winbase.h> and <winternl.h>.
PROCESS_TERMINATE, PROCESS_QUERY_LIMITED_INFORMATION, SYNCHRONIZE = 0x1, 0x1000, 0x100000
WAIT_TIMEOUT = 0x102  # it has not ended yet
BASIC_INFORMATION, BASIC_SIZE, PARENT_AT = 0, 48, 40
PATH_SIZE = 32768
SINCE_1601 = 11_644_473_600_000_000  # microseconds until 1970, where the other clocks start


@functools.cache
def _kernel() -> ctypes.WinDLL:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    times = ctypes.POINTER(wintypes.FILETIME)
    for name, result, *arguments in (
        ("OpenProcess", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD),
        ("CloseHandle", wintypes.BOOL, wintypes.HANDLE),
        ("WaitForSingleObject", wintypes.DWORD, wintypes.HANDLE, wintypes.DWORD),
        ("GetProcessTimes", wintypes.BOOL, wintypes.HANDLE, times, times, times, times),
        ("TerminateProcess", wintypes.BOOL, wintypes.HANDLE, wintypes.UINT),
        ("QueryFullProcessImageNameW", wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
         ctypes.POINTER(wintypes.DWORD)),
    ):
        function = getattr(kernel, name)
        function.restype, function.argtypes = result, arguments
    return kernel


@functools.cache
def _query() -> ctypes._NamedFuncPointer:
    query = ctypes.WinDLL("ntdll").NtQueryInformationProcess
    query.restype = wintypes.LONG
    query.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p]
    return query


class Handle:
    """A process, held so that nobody gets its number in the meantime. Empty if it has ended."""

    def __init__(self, pid: int, access: int = 0) -> None:
        self.value = _kernel().OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE | access, False, pid) if pid > 0 else None

    def __enter__(self) -> int | None:
        # While somebody holds one that has ended, the system still tells of it.
        return self.value if self.value and _kernel().WaitForSingleObject(self.value, 0) == WAIT_TIMEOUT else None

    def __exit__(self, *_: object) -> None:
        if self.value:
            _kernel().CloseHandle(self.value)


def started(process: int) -> int | None:
    """When a process started, in microseconds since 1970."""
    made, *others = (wintypes.FILETIME() for _ in range(4))
    if not _kernel().GetProcessTimes(process, made, *others):
        return None
    return (made.dwHighDateTime << 32 | made.dwLowDateTime) // 10 - SINCE_1601


def look(pid: int) -> tuple[int, int] | None:
    """When a process started and the number of its parent, or 0 if that one is no longer there.

    The number of a parent that has ended can be given to another process. But that one started
    after the child, which the parent never did.
    """
    with Handle(pid) as process:
        since = started(process) if process else None
        if since is None:
            return None
        data = ctypes.create_string_buffer(BASIC_SIZE)
        if _query()(process, BASIC_INFORMATION, data, BASIC_SIZE, None) != 0:
            return since, 0
        parent = struct.unpack_from("Q", data, PARENT_AT)[0]
    with Handle(parent) as process:
        before = started(process) if process else None
    return since, parent if before is not None and before <= since else 0


def program(pid: int) -> str:
    """The file that a process runs, or an empty string."""
    with Handle(pid) as process:
        path, size = ctypes.create_unicode_buffer(PATH_SIZE), wintypes.DWORD(PATH_SIZE)
        found = process and _kernel().QueryFullProcessImageNameW(process, 0, path, size)
        return path.value if found else ""


def short_path(path: str) -> str:
    """The same file without spaces in its name, if the disk keeps such names. If not, as it was."""
    if " " not in path:
        return path
    short = ctypes.create_unicode_buffer(PATH_SIZE)
    return short.value if ctypes.WinDLL("kernel32").GetShortPathNameW(ctypes.c_wchar_p(path), short, PATH_SIZE) else path


def end(pid: int, since: int) -> None:
    """End that process, and not another one that has got its number since."""
    with Handle(pid, PROCESS_TERMINATE) as process:
        if process and started(process) == since:
            _kernel().TerminateProcess(process, 1)


def path_now() -> str:
    """The PATH that a program opened now would get. What was installed after Briareo was opened is only in it."""
    found = []
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"), (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(root, key) as place:
                found.append(os.path.expandvars(str(winreg.QueryValueEx(place, "Path")[0])))
        except OSError:
            pass  # not everybody has one of their own
    return os.pathsep.join(found)
