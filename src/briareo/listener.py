"""Where Briareo listens to its agents and answers them. The other end is ``channel.py``.

Whoever connects can be any program of yours, also one that an agent runs, so nothing that it
says is believed about who it is: the system says it. It cannot be slow, big or many enough to
make the others wait. And an answer only goes to the connection that asked for it.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import socket
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from .channel import MOST_BYTES, Refused, address_of
from .processes import Process, find, lineage, speaker

if sys.platform == "win32":
    from .windows import pipe

LONGEST_PATH = 100  # bytes. macOS allows 104, with the final zero
TALK_TIME = 5  # seconds to say everything, once connected
MOST_TALKING = 16  # connections of the same agent that have not said all yet
BACKLOG = 16  # connections not looked at yet. The rest are told to try again
CHECK_PAUSE = 1.0  # seconds between looks at whether the socket is still ours


class Question:
    """A connection that waits for your answer. Nothing else can be answered through it."""

    def __init__(self, loop: asyncio.AbstractEventLoop, asker: list[Process]) -> None:
        self.id = secrets.token_hex(8)
        self.asker = asker  # who asks and its ancestors
        self.safe: bool | None = None  # how the agent that is about to open has to do it
        self._loop, self._answer = loop, loop.create_future()

    def answer(self, allow: bool | None) -> None:
        """From any thread. Only the first one counts."""
        def give() -> None:
            if not self._answer.done():
                self._answer.set_result(allow)
        try:
            self._loop.call_soon_threadsafe(give)
        except RuntimeError:
            pass  # Briareo is ending, and a connection that is cut is not a yes

    def leave(self) -> None:
        """You are not there to answer. Whoever asks does it in its own way, if it has one, and it is never a yes."""
        self.answer(None)


def _private(folder: str | Path) -> bool:
    try:
        seen = os.lstat(folder)
    except OSError:
        return False
    return stat.S_ISDIR(seen.st_mode) and seen.st_uid == os.getuid() and stat.S_IMODE(seen.st_mode) == 0o700


def _make_private(folder: str | Path) -> None:
    os.makedirs(folder, mode=0o700, exist_ok=True)
    if not _private(folder) and not os.path.islink(folder):
        os.chmod(folder, 0o700)
    if not _private(folder):
        raise OSError(f"{folder} is not a private folder.")


def _place(folder: Path) -> str:
    """Where to put the socket: in this folder, unless its path is too long for one."""
    if sys.platform == "win32":
        return f"briareo-{secrets.token_hex(16)}"  # a pipe, which is in no folder
    path = str(folder / f"{os.getpid()}-{secrets.token_hex(3)}")
    if len(os.fsencode(path)) <= LONGEST_PATH:
        try:
            _make_private(folder)
            _sweep(folder)
            return path
        except OSError:
            pass  # somebody left something else there, and another place is as good
    for base in (None, "/tmp"):
        path = os.path.join(tempfile.mkdtemp(prefix="briareo-", dir=base), "s")
        if len(os.fsencode(path)) <= LONGEST_PATH:
            return path
        os.rmdir(os.path.dirname(path))
    raise OSError("There is no place for the socket of Briareo.")


def _sweep(folder: Path) -> None:
    """Remove what other runs left behind when they were killed."""
    for left in folder.iterdir():
        pid = left.name.partition("-")[0]
        if pid.isascii() and pid.isdigit() and len(pid) < 10 and find(int(pid)) is None:
            try:
                left.unlink()
            except OSError:
                pass  # it is not one of ours


class Listener:
    def __init__(self, folder: Path, owner: Callable[[list[Process]], str | None],
                 hear: Callable[[str, dict, Question], bool],
                 ended: Callable[[str, Question, dict | None], None], cut: Callable[[], None],
                 yours: Callable[[], list[str]] = list) -> None:
        """What it needs to know, always in a thread of its own.

        owner says which agent is in a line of ancestors. hear takes an event, and returns whether
        its question waits for you. ended says that it no longer does, and the last thing it said.
        cut says that for a moment nobody could connect. yours gives your own rules, which the
        agent has to know before it says anything: only its end sees the whole command.
        """
        self._owner, self._hear, self._ended, self._cut = owner, hear, ended, cut
        self._yours = yours
        self._path = _place(folder)
        self.address = address_of(self._path, find(os.getpid()))
        self._talking: dict[str, list[asyncio.Task]] = {}
        self._closed = False
        self._loop = asyncio.new_event_loop()
        self._socket = self._bind() if sys.platform != "win32" else None
        threading.Thread(target=self._run, daemon=True).start()

    def close(self) -> None:
        """Stop listening. Whoever was waiting is left without an answer."""
        if self._closed:
            return  # a second stop would cut short what the first one leaves to do
        self._closed = True
        if sys.platform != "win32" and self._is_ours():
            os.unlink(self._path)
        if os.path.basename(self._path) == "s":
            try:
                os.rmdir(os.path.dirname(self._path))
            except OSError:
                pass  # there is something else in it
        try:
            self._loop.call_soon_threadsafe(self._loop.stop)
        except RuntimeError:
            return  # already closed

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.create_task(self._listen())
            self._loop.run_forever()
            for task in (tasks := asyncio.all_tasks(self._loop)):
                task.cancel()
            self._loop.run_until_complete(asyncio.gather(*tasks, return_exceptions=True))
        finally:
            if self._socket:
                self._socket.close()
            self._loop.close()

    def _bind(self) -> socket.socket:
        _make_private(os.path.dirname(self._path))
        try:
            os.unlink(self._path)
        except FileNotFoundError:
            pass
        made = socket.socket(socket.AF_UNIX)
        try:
            made.bind(self._path)
            os.chmod(self._path, 0o600)
        except OSError:
            made.close()
            raise
        self._mark = self._look()
        return made

    def _look(self) -> tuple[int, int, int] | None:
        try:
            seen = os.lstat(self._path)
        except OSError:
            return None
        return seen.st_dev, seen.st_ino, seen.st_mode

    def _is_ours(self) -> bool:
        return self._mark is not None and self._look() == self._mark

    async def _listen(self) -> None:
        """Go on listening, also if somebody removes the socket or puts another one there."""
        if sys.platform == "win32":
            self._server = await pipe.serve(self._path, self._serve, MOST_BYTES)
            return

        def start() -> Awaitable[asyncio.Server]:
            return asyncio.start_unix_server(self._serve, sock=self._socket, limit=MOST_BYTES, backlog=BACKLOG)

        server = await start()
        while True:
            await asyncio.sleep(CHECK_PAUSE)
            if self._closed or self._is_ours() and _private(os.path.dirname(self._path)):
                continue
            self._cut()
            try:
                self._socket = self._bind()
            except OSError:
                self._mark = None  # nobody can connect, so nothing is approved, and it tries again
                continue
            server.close()
            server = await start()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await self._attend(reader, writer)
        except (OSError, ValueError, KeyError, TypeError, RecursionError, TimeoutError, asyncio.CancelledError):
            pass  # it said nothing that can be understood, or it left
        finally:
            writer.close()

    async def _attend(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        def who() -> Process | None:
            if sys.platform == "win32":
                return find(pipe.client_of(writer.get_extra_info("pipe")))
            return speaker(writer.get_extra_info("socket"))

        def say(**said: object) -> None:
            writer.write(json.dumps(said).encode() + b"\n")

        owner = self._owner(lineage(who()))
        if owner is None:
            say(why="Briareo does not know this agent. Open it again from Briareo to go on.")
            return
        talking, task = self._talking.setdefault(owner, []), asyncio.current_task()
        if len(talking) >= MOST_TALKING:
            talking[0].cancel()  # the one that has been longest without finishing
            del talking[0]
        talking.append(task)
        try:
            async with asyncio.timeout(TALK_TIME):
                word, now = secrets.token_hex(16), time.time_ns() // 1000
                say(word=word, yours=self._yours())
                said = json.loads(await reader.readline(), parse_constant=_no_number)
            # It has said the word, so whoever did was there after now. If it started before, it is
            # still the same process, and not another one that got its number.
            asker = lineage(who())
            if said["word"] != word or not asker or asker[0].started >= now or self._owner(asker) != owner:
                say(why="Briareo could not tell who is asking.")
                return
            question = Question(self._loop, asker)
            try:
                waits = self._hear(owner, said["event"], question)
            except Refused as error:
                say(why=str(error))
                return
            say(said="asking" if waits else "noted", **({} if question.safe is None else {"safe": question.safe}))
        finally:
            if task in talking:
                talking.remove(task)
        if waits:
            await self._wait(owner, question, reader, say)

    async def _wait(self, owner: str, question: Question, reader: asyncio.StreamReader, say: Callable) -> None:
        last = None
        leaving = asyncio.ensure_future(reader.readline())
        try:
            await asyncio.wait({leaving, question._answer}, return_when=asyncio.FIRST_COMPLETED)
            if question._answer.done():
                allow = question._answer.result()
                say(answer="later" if allow is None else "allow" if allow else "deny")
                if allow is None:  # it says that it gives up, as when it gets tired of waiting
                    await asyncio.wait({leaving}, timeout=TALK_TIME)
                    last = json.loads(leaving.result(), parse_constant=_no_number)["event"] if leaving.done() else None
            else:
                last = json.loads(leaving.result(), parse_constant=_no_number)["event"]
        finally:
            leaving.cancel()
            self._ended(owner, question, last)


def _no_number(text: str) -> None:
    raise ValueError(text)
