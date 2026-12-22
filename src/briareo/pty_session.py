"""Un proceso dentro de una pseudoterminal, con su pantalla emulada por pyte."""

from __future__ import annotations

import asyncio
import errno
import fcntl
import os
import pty
import re
import signal
import struct
import termios
from collections.abc import Callable

import pyte

# Secuencias modernas que pyte 0.8 interpreta mal (teclado kitty, modifyOtherKeys...).
_UNSUPPORTED = re.compile(rb"\x1b\[[<>=][0-9;:]*[ -/]*[@-~]|\x1b\[\?[0-9;]*[mu]")
_ALT_SCREEN = re.compile(rb"\x1b\[\?(?:1049|1047|47)[hl]")
_COLON_SGR = re.compile(rb"\x1b\[[0-9;]*:[0-9;:]*m")
_PARTIAL = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*)?$")


def _fix_colons(match: re.Match[bytes]) -> bytes:
    params = []
    for param in match[0][2:-1].split(b";"):
        parts = param.split(b":")
        if parts[0] in (b"38", b"48"):
            if len(parts) >= 6 and parts[1] == b"2":
                del parts[2]  # identificador del espacio de color
            params.append(b";".join(p or b"0" for p in parts))
        elif parts[0] == b"4" and len(parts) > 1:
            params.append(b"24" if parts[1] == b"0" else b"4")
        elif parts[0] != b"58":
            params.append(parts[0])
    return b"\x1b[" + b";".join(params) + b"m" if params else b""


class _Screen(pyte.HistoryScreen):
    reply: Callable[[bytes], None] = staticmethod(lambda data: None)

    def write_process_input(self, data: str) -> None:
        self.reply(data.encode())


class PtySession:
    def __init__(self, argv: list[str], cwd: str, cols: int = 80, rows: int = 24,
                 env: dict[str, str] | None = None) -> None:
        self.argv, self.cwd, self.env = argv, cwd, env or {}
        self.screen = _Screen(cols, rows, history=5000, ratio=0.5)
        self.screen.reply = self.write
        self.stream = pyte.ByteStream(self.screen)
        self.pid: int | None = None
        self.fd: int | None = None
        self.exit_code: int | None = None
        self.on_output: Callable[[], None] = lambda: None
        self.on_exit: Callable[[], None] = lambda: None
        self._pending = b""

    @property
    def alive(self) -> bool:
        return self.fd is not None

    def start(self) -> None:
        env = {**os.environ, "TERM": "xterm-256color", "COLORTERM": "truecolor", **self.env}
        pid, fd = pty.fork()
        if pid == 0:
            try:
                os.chdir(self.cwd)
                os.execvpe(self.argv[0], self.argv, env)
            except OSError as error:
                os.write(2, f"No se pudo arrancar {self.argv[0]}: {error}\r\n".encode())
            os._exit(127)
        self.pid, self.fd = pid, fd
        os.set_blocking(fd, False)
        self._set_size()
        asyncio.get_running_loop().add_reader(fd, self._read)

    def _set_size(self) -> None:
        size = struct.pack("HHHH", self.screen.lines, self.screen.columns, 0, 0)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, size)

    def resize(self, cols: int, rows: int) -> None:
        if cols < 2 or rows < 2 or (cols, rows) == (self.screen.columns, self.screen.lines):
            return
        self.screen.resize(rows, cols)
        if self.alive:
            self._set_size()

    def feed(self, data: bytes) -> None:
        data = self._pending + data
        self._pending = b""
        if partial := _PARTIAL.search(data):
            data, self._pending = data[:partial.start()], data[partial.start():]
        data = _UNSUPPORTED.sub(b"", data)
        data = _COLON_SGR.sub(_fix_colons, data)
        data = _ALT_SCREEN.sub(b"\x1b[2J\x1b[H", data)
        self.stream.feed(data)

    def _read(self) -> None:
        try:
            data = os.read(self.fd, 65536)
        except BlockingIOError:
            return
        except OSError as error:
            if error.errno != errno.EIO:
                raise
            data = b""
        if data:
            self.feed(data)
            self.on_output()
        else:
            self._close()

    def _close(self) -> None:
        if self.fd is None:
            return
        fd, self.fd = self.fd, None
        asyncio.get_running_loop().remove_reader(fd)
        os.close(fd)
        asyncio.get_running_loop().create_task(self._reap())

    async def _reap(self) -> None:
        _, status = await asyncio.to_thread(os.waitpid, self.pid, 0)
        self.exit_code = os.waitstatus_to_exitcode(status)
        self.on_exit()

    def write(self, data: bytes) -> None:
        while data and self.fd is not None:
            try:
                data = data[os.write(self.fd, data):]
            except BlockingIOError:
                asyncio.get_running_loop().call_later(0.02, self.write, data)
                return
            except OSError:
                return

    def terminate(self) -> None:
        """Cierra solo este proceso: es el que arrancamos nosotros."""
        if self.alive:
            try:
                os.killpg(self.pid, signal.SIGHUP)
            except (ProcessLookupError, PermissionError):
                pass
