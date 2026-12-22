"""A program running in its own pseudo-terminal."""

from __future__ import annotations

import errno
import fcntl
import os
import pty
import signal
import struct
import termios
import threading
import warnings
from collections.abc import Callable


class PtyProcess:
    def __init__(self, argv: list[str], cwd: str, env: dict[str, str], cols: int, rows: int,
                 on_output: Callable[[bytes], None], on_exit: Callable[[int], None]) -> None:
        self._on_output, self._on_exit = on_output, on_exit
        self._lock = threading.Lock()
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
        self._fd: int | None = fd
        self.resize(cols, rows)
        threading.Thread(target=self._read_loop, args=(fd,), daemon=True).start()

    def _read_loop(self, fd: int) -> None:
        while True:
            try:
                data = os.read(fd, 65536)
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
        self._on_exit(os.waitstatus_to_exitcode(status))

    def resize(self, cols: int, rows: int) -> None:
        with self._lock:
            if self._fd is not None:
                fcntl.ioctl(self._fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def write(self, data: bytes) -> None:
        fd = self._fd
        while data and fd is not None:
            try:
                data = data[os.write(fd, data):]
            except OSError:
                return

    def terminate(self) -> None:
        """Close this process only: it is the one we started."""
        with self._lock:
            if self._fd is not None:
                try:
                    os.killpg(self.pid, signal.SIGHUP)
                except (ProcessLookupError, PermissionError):
                    pass
