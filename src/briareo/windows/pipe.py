"""The way from an agent to Briareo on Windows: a named pipe that only you can use.

Pipes are not files, so there is nothing that somebody could remove or put in its place. Their
names are free to everybody, so this one cannot be guessed and has to be new.
"""

from __future__ import annotations

import _winapi
import asyncio
import ctypes
import functools
import time
from asyncio import windows_events, windows_utils
from collections.abc import Awaitable, Callable
from ctypes import wintypes

PLACE = "\\\\.\\pipe\\"
# From <winbase.h>, <winnt.h> and <sddl.h>.
REJECT_REMOTE = 0x8
ONLY_KNOW_WHO = 0x100000 | 0x10000  # whoever is at the other end can know who you are, but not act as you
TOKEN_QUERY, TOKEN_USER, SDDL_VERSION = 0x8, 1, 1
SIZE = 65536


class _Security(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", wintypes.BOOL)]


@functools.cache
def _libraries() -> tuple[ctypes.WinDLL, ctypes.WinDLL]:
    kernel, security = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("advapi32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.GetNamedPipeClientProcessId.argtypes = kernel.GetNamedPipeServerProcessId.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    security.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p]
    security.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
    security.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    security.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
    return kernel, security


def _right(done: int) -> None:
    if not done:
        raise ctypes.WinError(ctypes.get_last_error())


def _you() -> str:
    """Your user, as the system writes it."""
    kernel, security = _libraries()
    token, data, size, text = wintypes.HANDLE(), ctypes.create_string_buffer(256), wintypes.DWORD(), wintypes.LPWSTR()
    _right(security.OpenProcessToken(kernel.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)))
    try:
        _right(security.GetTokenInformation(token, TOKEN_USER, data, len(data), ctypes.byref(size)))
    finally:
        kernel.CloseHandle(token)
    _right(security.ConvertSidToStringSidW(ctypes.c_void_p.from_buffer(data).value, ctypes.byref(text)))
    try:
        return text.value
    finally:
        kernel.LocalFree(text)


@functools.cache
def _only_you() -> _Security:
    """Without this, any user could read it."""
    you, descriptor = _you(), ctypes.c_void_p()
    _right(_libraries()[1].ConvertStringSecurityDescriptorToSecurityDescriptorW(
        f"O:{you}D:P(A;;GA;;;{you})", SDDL_VERSION, ctypes.byref(descriptor), None))
    return _Security(ctypes.sizeof(_Security), descriptor.value, False)  # it is used until Briareo ends


class _Server(windows_events.PipeServer):
    """That of Python lets other users and other computers in."""

    def _server_pipe_handle(self, first: bool) -> windows_utils.PipeHandle | None:
        if self.closed():
            return None
        flags = _winapi.PIPE_ACCESS_DUPLEX | _winapi.FILE_FLAG_OVERLAPPED | (_winapi.FILE_FLAG_FIRST_PIPE_INSTANCE if first else 0)
        pipe = windows_utils.PipeHandle(_winapi.CreateNamedPipe(
            self._address, flags, REJECT_REMOTE, _winapi.PIPE_UNLIMITED_INSTANCES, SIZE, SIZE, 0, ctypes.addressof(_only_you())))
        self._free_instances.add(pipe)
        return pipe


async def serve(name: str, attend: Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]], most: int) -> object:
    """Listen in a pipe, until what this returns is closed."""
    loop = asyncio.get_running_loop()

    def talk() -> asyncio.StreamReaderProtocol:
        return asyncio.StreamReaderProtocol(asyncio.StreamReader(limit=most, loop=loop), attend, loop=loop)

    # Python has no other way to say which server it has to use.
    usual, windows_events.PipeServer = windows_events.PipeServer, _Server
    try:
        (server,) = await loop.start_serving_pipe(talk, PLACE + name)
    finally:
        windows_events.PipeServer = usual
    return server


def client_of(pipe: windows_utils.PipeHandle) -> int:
    """The number of the process that opened the other end, or 0."""
    pid = wintypes.DWORD()
    try:
        return pid.value if _libraries()[0].GetNamedPipeClientProcessId(pipe.handle, ctypes.byref(pid)) else 0
    except (ValueError, ctypes.ArgumentError):
        return 0  # it is closed


class Connection:
    """The end of the agent. It has what is used of a socket, and OSError is all that can go wrong."""

    def __init__(self, name: str) -> None:
        self._time: float | None = None
        self._reading: _winapi.Overlapped | None = None  # what has been asked for and has not come yet
        self._pipe: int | None = _winapi.CreateFile(PLACE + name, _winapi.GENERIC_READ | _winapi.GENERIC_WRITE, 0, _winapi.NULL,
                                                    _winapi.OPEN_EXISTING, _winapi.FILE_FLAG_OVERLAPPED | ONLY_KNOW_WHO, _winapi.NULL)

    def server(self) -> int:
        """The number of the process that made the pipe, or 0."""
        pid = wintypes.DWORD()
        return pid.value if self._pipe and _libraries()[0].GetNamedPipeServerProcessId(self._pipe, ctypes.byref(pid)) else 0

    def settimeout(self, seconds: float) -> None:
        self._time = seconds

    def _wait(self, doing: _winapi.Overlapped, seconds: float) -> bool:
        return _winapi.WaitForSingleObject(doing.event, max(int(seconds * 1000), 0)) == _winapi.WAIT_OBJECT_0

    def ready(self, seconds: float) -> bool:
        """Whether there is something to read, or the end, before that time."""
        if self._pipe is None:
            raise ConnectionError
        if self._reading is None:
            self._reading, _ = _winapi.ReadFile(self._pipe, SIZE, overlapped=True)
        return self._wait(self._reading, seconds)

    def recv(self, _: int) -> bytes:
        if not self.ready(self._time):
            raise TimeoutError
        done, self._reading = self._reading, None
        done.GetOverlappedResult(True)
        return bytes(done.getbuffer())

    def sendall(self, data: bytes) -> None:
        end = time.monotonic() + self._time
        while data:
            if self._pipe is None:
                raise ConnectionError
            doing, _ = _winapi.WriteFile(self._pipe, data, overlapped=True)
            if not self._wait(doing, end - time.monotonic()):
                doing.cancel()
                raise TimeoutError
            data = data[doing.GetOverlappedResult(True)[0]:]

    def close(self) -> None:
        pipe, self._pipe = self._pipe, None
        if self._reading is not None:
            self._reading.cancel()
            self._reading = None
        if pipe is not None:
            _winapi.CloseHandle(pipe)
