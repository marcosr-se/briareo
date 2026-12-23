"""A program running in its own pseudo-terminal."""

from __future__ import annotations

import errno
import fcntl
import os
import pty
import select
import signal
import struct
import termios
import threading
import time
import warnings
from collections.abc import Callable

from .processes import Process, find, left_by, signal_to

REDRAW_PAUSE = 0.2
GRACE = 3  # seconds that a program has to save its things and end by itself
LAST_GRACE = 1  # and those that it leaves behind
MARK = "BRIAREO_AGENT"
WRITE_PAUSE = 0.2  # seconds between looks at whether a program that is not reading has ended


class PtyProcess:
    def __init__(self, argv: list[str], cwd: str, env: dict[str, str], cols: int, rows: int,
                 on_output: Callable[[bytes], None], on_exit: Callable[[int], None], mark: str = "") -> None:
        """With a mark, closing it also ends what it left running."""
        self._on_output, self._on_exit = on_output, on_exit
        self._lock = threading.Lock()
        self._mark = f"{MARK}={mark}" if mark else ""
        self._ended = threading.Event()
        self._cleaning: threading.Thread | None = None
        if mark:
            env = env | {MARK: mark}
        with warnings.catch_warnings():
            # The child calls exec straight away, so forking with threads is fine here.
            warnings.simplefilter("ignore", DeprecationWarning)
            self.pid, fd = pty.fork()
        if self.pid == 0:
            try:
                os.chdir(cwd)
                os.execvpe(argv[0], argv, env)
            except OSError as error:
                os.write(2, f"Could not start {argv[0]}: {error}\r\n".encode())
            os._exit(127)
        # Known before anybody waits for it, so its number cannot be of another one yet.
        self.root = find(self.pid)
        # Writing to a program that is not reading must not leave a thread stuck for ever.
        os.set_blocking(fd, False)
        self._fd: int | None = fd
        self._closing = False
        self.resize(cols, rows)
        threading.Thread(target=self._read_loop, args=(fd,), daemon=True).start()

    def _read_loop(self, fd: int) -> None:
        while True:
            try:
                select.select([fd], [], [])
                data = os.read(fd, 65536)
            except BlockingIOError:
                continue
            except OSError as error:
                if error.errno != errno.EIO:
                    raise
                data = b""
            if not data:
                break
            self._on_output(data)
        with self._lock:
            self._fd = None
            os.close(fd)
        _, status = os.waitpid(self.pid, 0)
        self._ended.set()
        self._on_exit(os.waitstatus_to_exitcode(status))

    def resize(self, cols: int, rows: int) -> None:
        with self._lock:
            if self._fd is not None:
                fcntl.ioctl(self._fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def redraw(self, cols: int, rows: int) -> None:
        """Make the program paint its screen again, for a terminal that has just been created."""
        # Programs only repaint if the size is different when they look at it, so the
        # change has to last long enough for them to see it.
        self.resize(cols, max(rows - 1, 1))
        time.sleep(REDRAW_PAUSE)
        self.resize(cols, rows)

    def write(self, data: bytes) -> None:
        """Returns when the program has room for all of it, or when it is being closed."""
        while data:
            with self._lock:  # so that the descriptor is still this terminal's
                fd = self._fd
                if fd is None or self._closing:
                    return
                try:
                    data = data[os.write(fd, data):]
                    continue
                except BlockingIOError:
                    pass
                except OSError:
                    return
            try:
                select.select([], [fd], [], WRITE_PAUSE)
            except (OSError, ValueError):
                pass  # closed in the meantime, which the next turn will see

    def holds(self, process: Process) -> bool:
        """Whether that is the program that was launched. All that comes from it has it among its ancestors."""
        return process == self.root

    def at_the_shell(self) -> bool:
        """Whether what you type goes to the program that was launched, and not to one that it runs."""
        with self._lock:
            try:
                return self._fd is None or os.tcgetpgrp(self._fd) == self.pid
            except OSError:
                return True

    def terminate(self) -> None:
        """Ask it to end, and see to what it leaves in the background."""
        with self._lock:
            if self._closing:
                return
            self._closing = True
        # Before it ends: later nothing would tell which were its own.
        left = left_by(self.root, self._mark) if self._mark else set()
        with self._lock:
            if self._fd is not None:
                try:
                    os.killpg(self.pid, signal.SIGHUP)
                except (ProcessLookupError, PermissionError):
                    pass
        if self._mark:
            # Closing an agent does not wait for it. Quitting does, with wait_closed().
            self._cleaning = threading.Thread(target=self._clean, args=(left,), daemon=True)
            self._cleaning.start()

    def _clean(self, left: set[Process]) -> None:
        self._ended.wait(GRACE)
        left |= left_by(self.root, self._mark)
        for process in left:
            signal_to(process, signal.SIGTERM)
        end = time.monotonic() + LAST_GRACE
        while (left := {process for process in left if find(process.pid) == process}) and time.monotonic() < end:
            time.sleep(0.05)
        for process in left:
            signal_to(process, signal.SIGKILL)

    def wait_closed(self) -> None:
        """Until nothing of it is left, after terminate()."""
        if self._cleaning:
            self._cleaning.join(GRACE + LAST_GRACE + 1)
