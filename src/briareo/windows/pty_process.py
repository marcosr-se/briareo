"""A program running in its own pseudo-console.

It does nothing until it is in a job, an object of Windows that keeps together a program and all
that comes from it. That is how closing it leaves nothing behind, also if Briareo is killed.
"""

from __future__ import annotations

import ctypes
import functools
import os
import subprocess
import threading
import time
from collections.abc import Callable
from ctypes import wintypes

from ..processes import Process, find
from .processes import Handle, end as end_process, started

REDRAW_PAUSE = 0.2
GRACE = 3  # seconds that a program has to save its things and end by itself
LAST_GRACE = 1  # and those that it leaves behind
MARK = "BRIAREO_AGENT"

# From <winbase.h>, <winnt.h> and <processthreadsapi.h>.
SUSPENDED, UNICODE_ENVIRONMENT, EXTENDED_STARTUPINFO, USE_STD_HANDLES = 0x4, 0x400, 0x80000, 0x100
IN_PSEUDOCONSOLE = 0x20016
JOB_PIDS, JOB_LIMITS, KILL_ON_CLOSE = 3, 9, 0x2000
FOREVER = 0xFFFFFFFF
MOST_PIDS = 4096


class _Coord(ctypes.Structure):
    _fields_ = [("x", ctypes.c_short), ("y", ctypes.c_short)]


class _Startup(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("reserved", wintypes.LPWSTR), ("desktop", wintypes.LPWSTR), ("title", wintypes.LPWSTR),
                *((name, wintypes.DWORD) for name in ("x", "y", "width", "height", "columns", "rows", "fill", "flags")),
                ("show", wintypes.WORD), ("more", wintypes.WORD), ("data", ctypes.c_void_p),
                ("stdin", wintypes.HANDLE), ("stdout", wintypes.HANDLE), ("stderr", wintypes.HANDLE), ("attributes", ctypes.c_void_p)]


class _Made(ctypes.Structure):
    _fields_ = [("process", wintypes.HANDLE), ("thread", wintypes.HANDLE), ("pid", wintypes.DWORD), ("tid", wintypes.DWORD)]


class _Limits(ctypes.Structure):
    _fields_ = [("times", ctypes.c_int64 * 2), ("flags", wintypes.DWORD), ("least", ctypes.c_size_t), ("most", ctypes.c_size_t),
                ("active", wintypes.DWORD), ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD),
                ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]


class _Pids(ctypes.Structure):
    _fields_ = [("assigned", wintypes.DWORD), ("count", wintypes.DWORD), ("pids", ctypes.c_size_t * MOST_PIDS)]


@functools.cache
def _kernel() -> ctypes.WinDLL:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle, number, yes, pointer = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, ctypes.c_void_p
    for name, result, *arguments in (
        ("CreatePipe", yes, pointer, pointer, pointer, number),
        ("CreatePseudoConsole", ctypes.c_long, _Coord, handle, handle, number, pointer),
        ("ResizePseudoConsole", ctypes.c_long, handle, _Coord),
        ("ClosePseudoConsole", None, handle),
        ("CreateJobObjectW", handle, pointer, wintypes.LPCWSTR),
        ("SetInformationJobObject", yes, handle, ctypes.c_int, pointer, number),
        ("QueryInformationJobObject", yes, handle, ctypes.c_int, pointer, number, pointer),
        ("IsProcessInJob", yes, handle, handle, pointer),
        ("AssignProcessToJobObject", yes, handle, handle),
        ("TerminateJobObject", yes, handle, wintypes.UINT),
        ("TerminateProcess", yes, handle, wintypes.UINT),
        ("ResumeThread", number, handle),
        ("InitializeProcThreadAttributeList", yes, pointer, number, number, pointer),
        ("UpdateProcThreadAttribute", yes, pointer, number, ctypes.c_size_t, pointer, ctypes.c_size_t, pointer, pointer),
        ("DeleteProcThreadAttributeList", None, pointer),
        ("CreateProcessW", yes, wintypes.LPCWSTR, pointer, pointer, pointer, yes, number, pointer, wintypes.LPCWSTR, pointer, pointer),
        ("ReadFile", yes, handle, pointer, number, pointer, pointer),
        ("WriteFile", yes, handle, pointer, number, pointer, pointer),
        ("WaitForSingleObject", number, handle, number),
        ("GetExitCodeProcess", yes, handle, pointer),
        ("CloseHandle", yes, handle),
    ):
        function = getattr(kernel, name)
        function.restype, function.argtypes = result, arguments
    return kernel


def _right(done: object) -> None:
    if not done:
        raise ctypes.WinError(ctypes.get_last_error())


def _pipe() -> tuple[int, int]:
    """The end to read from and the end to write to."""
    read, write = wintypes.HANDLE(), wintypes.HANDLE()
    _right(_kernel().CreatePipe(ctypes.byref(read), ctypes.byref(write), None, 0))
    return read.value, write.value


def _job() -> int:
    job = _kernel().CreateJobObjectW(None, None)
    _right(job)
    limits = _Limits(flags=KILL_ON_CLOSE)
    if not _kernel().SetInformationJobObject(job, JOB_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)):
        error = ctypes.WinError(ctypes.get_last_error())
        _kernel().CloseHandle(job)
        raise error
    return job


def _block(env: dict[str, str]) -> ctypes.Array:
    """The environment as the system wants it: sorted, with zeros between and after them."""
    pairs = sorted(((name, value) for name, value in env.items() if name and "\0" not in name + value), key=lambda pair: pair[0].upper())
    return ctypes.create_unicode_buffer("".join(f"{name}={value}\0" for name, value in pairs) + "\0")


class PtyProcess:
    def __init__(self, argv: list[str], cwd: str, env: dict[str, str], cols: int, rows: int,
                 on_output: Callable[[bytes], None], on_exit: Callable[[int], None], mark: str = "") -> None:
        """With a mark, closing it also ends what it left running. The program has to be a whole path. OSError if it cannot start."""
        if os.path.splitext(argv[0])[1].lower() != ".exe":
            # The system would give a script to cmd.exe, which reads some letters of the arguments as orders.
            raise OSError(0, "It is not a program", argv[0])
        self._on_output, self._on_exit = on_output, on_exit
        self._lock = threading.Lock()  # of the console
        self._writing = threading.Lock()
        self._ended = threading.Event()
        self._cleaning: threading.Thread | None = None
        self._closing, self._all_goes = False, bool(mark)
        kernel, opened = _kernel(), []
        self._console: int | None = None
        try:
            theirs_in, self._input = _pipe()
            opened += [theirs_in, self._input]
            self._output, theirs_out = _pipe()
            opened += [self._output, theirs_out]
            console = wintypes.HANDLE()
            if kernel.CreatePseudoConsole(_Coord(cols, rows), theirs_in, theirs_out, 0, ctypes.byref(console)) != 0:
                raise OSError(0, "Windows could not make a terminal")
            self._console = console.value
            self._job = _job()
            opened.append(self._job)
            self.pid, self._process = self._start(argv, cwd, env | {MARK: mark} if mark else env)
        except OSError:
            for one in opened:
                kernel.CloseHandle(one)
            if self._console:
                kernel.ClosePseudoConsole(self._console)
            raise
        # The console has its own copies. With these open, the end of the output would never come.
        kernel.CloseHandle(theirs_in)
        kernel.CloseHandle(theirs_out)
        # Its number cannot be of another one while the process is held.
        self.root = find(self.pid)
        threading.Thread(target=self._read_loop, daemon=True).start()
        threading.Thread(target=self._wait, daemon=True).start()

    def _start(self, argv: list[str], cwd: str, env: dict[str, str]) -> tuple[int, int]:
        kernel, size = _kernel(), ctypes.c_size_t()
        kernel.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        attributes, made = ctypes.create_string_buffer(size.value), _Made()
        _right(kernel.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)))
        try:
            _right(kernel.UpdateProcThreadAttribute(attributes, 0, IN_PSEUDOCONSOLE, self._console, ctypes.sizeof(wintypes.HANDLE), None, None))
            # With no handles of its own, or it could get those of Briareo instead of the console's.
            startup = _Startup(size=ctypes.sizeof(_Startup), flags=USE_STD_HANDLES, attributes=ctypes.addressof(attributes))
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
            _right(kernel.CreateProcessW(argv[0], line, None, None, False, SUSPENDED | UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO,
                                         _block(env), cwd, ctypes.byref(startup), ctypes.byref(made)))
        finally:
            kernel.DeleteProcThreadAttributeList(attributes)
        # Not when it is made, because then Windows does not open some programs of its store.
        try:
            _right(kernel.AssignProcessToJobObject(self._job, made.process))
            kernel.ResumeThread(made.thread)
        except OSError:
            kernel.TerminateProcess(made.process, 1)
            kernel.CloseHandle(made.process)
            raise
        finally:
            kernel.CloseHandle(made.thread)
        return made.pid, made.process

    def _wait(self) -> None:
        _kernel().WaitForSingleObject(self._process, FOREVER)
        self._close_console()  # which gives what was left to say, and then the end

    def _close_console(self) -> None:
        with self._lock:
            console, self._console = self._console, None
        if console:
            # It can wait for the programs in it to end, and for somebody to read, so it is not under the lock.
            _kernel().ClosePseudoConsole(console)

    def _read_loop(self) -> None:
        kernel, data, count = _kernel(), ctypes.create_string_buffer(65536), wintypes.DWORD()
        while kernel.ReadFile(self._output, data, len(data), ctypes.byref(count), None):
            if count.value:
                self._on_output(data.raw[:count.value])
        kernel.WaitForSingleObject(self._process, FOREVER)
        code = wintypes.DWORD()
        kernel.GetExitCodeProcess(self._process, ctypes.byref(code))
        with self._writing:
            kernel.CloseHandle(self._input)
            self._input = None
        kernel.CloseHandle(self._output)
        kernel.CloseHandle(self._process)
        self._ended.set()
        self._on_exit(code.value)

    def resize(self, cols: int, rows: int) -> None:
        with self._lock:
            if self._console:
                _kernel().ResizePseudoConsole(self._console, _Coord(cols, rows))

    def redraw(self, cols: int, rows: int) -> None:
        """Make the program paint its screen again, for a terminal that has just been created."""
        self.resize(cols, max(rows - 1, 1))
        time.sleep(REDRAW_PAUSE)
        self.resize(cols, rows)

    def write(self, data: bytes) -> None:
        """Returns when the console has all of it, or when it is being closed."""
        with self._writing:
            count = wintypes.DWORD()
            while data and self._input and not self._closing:
                if not _kernel().WriteFile(self._input, data, len(data), ctypes.byref(count), None):
                    return
                data = data[count.value:]

    def _pids(self) -> list[int]:
        """The processes that are running in the job."""
        found = _Pids()
        with self._lock:
            if self._job is None:
                return []
            # With too many of them it fails, but it tells of all those that fit.
            _kernel().QueryInformationJobObject(self._job, JOB_PIDS, ctypes.byref(found), ctypes.sizeof(found), None)
        return list(found.pids[:found.count])

    def holds(self, process: Process) -> bool:
        """Whether that is in the job, and so comes from the program that was launched."""
        inside = wintypes.BOOL()
        with Handle(process.pid) as handle, self._lock:
            return bool(handle and self._job and started(handle) == process.started
                        and _kernel().IsProcessInJob(handle, self._job, ctypes.byref(inside)) and inside.value)

    def at_the_shell(self) -> bool:
        """Whether what you type goes to the program that was launched, as far as can be known: it has nothing else running."""
        return not set(self._pids()) - {self.pid}

    def terminate(self) -> None:
        """Ask it to end, and see to what it leaves in the background."""
        with self._lock:
            if self._closing:
                return
            self._closing = True
        # Closing an agent does not wait for it. Quitting does, with wait_closed().
        threading.Thread(target=self._close_console, daemon=True).start()  # as when you close a window
        self._cleaning = threading.Thread(target=self._clean, daemon=True)
        self._cleaning.start()

    def _clean(self) -> None:
        end = time.monotonic() + GRACE
        while not self._ended.is_set() and time.monotonic() < end:
            self._ended.wait(0.05)
        left = {process for pid in self._pids() if (process := find(pid)) and (self._all_goes or pid == self.pid)}
        if self._all_goes:
            _kernel().TerminateJobObject(self._job, 1)
        else:
            # What you leave running in your own terminal goes on when the job is closed.
            _kernel().SetInformationJobObject(self._job, JOB_LIMITS, ctypes.byref(_Limits()), ctypes.sizeof(_Limits))
            if self.root:
                end_process(self.root.pid, self.root.started)
        end = time.monotonic() + LAST_GRACE
        while (left := {process for process in left if find(process.pid) == process}) and time.monotonic() < end:
            time.sleep(0.02)
        with self._lock:
            job, self._job = self._job, None
        _kernel().CloseHandle(job)

    def wait_closed(self) -> None:
        """Until nothing of it is left, after terminate()."""
        if self._cleaning:
            self._cleaning.join(GRACE + LAST_GRACE + 1)
