"""How an agent talks to the Briareo that opened it.

What Briareo leaves inside an agent connects for each event, and waits there for your answer
if there is something to decide. Both ends ask the system who is at the other one: Briareo
only listens to what descends from its agents, and an agent only takes an answer from the
Briareo it descends from. A program that the agent runs cannot be that.

This is the end of the agent, which runs on every event, so it loads very little. The other
one is in ``listener.py``. Each end sends lines of JSON: Briareo a word that cannot be known
before, the agent that word and its event, and Briareo what it makes of it.
"""

from __future__ import annotations

import json
import os
import select
import socket
import sys
import time

from .processes import Process, find, lineage, speaker

if sys.platform == "win32":
    from .windows import pipe

PATIENCE = 6  # seconds to be listened to, also while many others are talking
RETRY_PAUSE = 0.002  # short, to find a place among many others
LOOK_PAUSE = 1.0  # seconds between looks at whether the agent is still there
MOST_BYTES = 1024 * 1024  # of a line


class Refused(Exception):
    """There is nobody to ask, or it is not who it should be. It never means yes."""


def address_of(path: str, briareo: Process) -> str:
    return f"{briareo}:{path}"


def _inside(briareo: Process) -> bool:
    """Whether this runs in an agent of that Briareo, as far as it can be known from here."""
    if sys.platform == "win32":
        # The shells there can break the line of ancestors. Nothing of an agent goes on without its
        # Briareo, and whether it is one of its own, Briareo knows better.
        return find(briareo.pid) == briareo
    return briareo in lineage(find(os.getpid()))[1:]


def _connect(path: str, timeout: float) -> socket.socket:
    """OSError if there is nobody, or too many are talking."""
    if sys.platform == "win32":
        made = pipe.Connection(path)
        made.settimeout(timeout)
        return made
    made = socket.socket(socket.AF_UNIX)
    try:
        made.settimeout(timeout)
        made.connect(path)
    except OSError:
        made.close()
        raise
    return made


def _who(connection: socket.socket) -> Process | None:
    return find(connection.server()) if sys.platform == "win32" else speaker(connection)


def _something_said(connection: socket.socket, seconds: float) -> bool:
    if sys.platform == "win32":
        return connection.ready(seconds)
    return bool(select.select([connection], [], [], seconds)[0])


class Line:
    """An open conversation with Briareo, about one event."""

    def __init__(self, address: str, patience: float | None = None) -> None:
        self.yours: list[str] = []  # your own rules, which nobody else could say here
        self.safe = True  # how Briareo says that an agent has to open, once it has been told of one
        who, _, path = address.partition(":")
        try:
            self._briareo = Process.read(who)
        except ValueError:
            raise Refused("Briareo gave no address that can be used.") from None
        if not _inside(self._briareo):
            raise Refused("This agent no longer runs inside Briareo: it was sent to the background, or Briareo has "
                          "ended. Open it again from Briareo to go on.")
        deadline, problem = time.monotonic() + (PATIENCE if patience is None else patience), "Briareo does not answer."
        self._parent = find(os.getppid())
        while True:
            self._socket, self._read = None, b""
            try:
                self._socket = _connect(path, max(deadline - time.monotonic(), 0.01))
                said = self._listen(deadline)
                if _who(self._socket) != self._briareo:
                    problem = "Another program has taken the place of Briareo."
                elif "why" not in said:
                    # From here on that end is always Briareo's, because it gives it to nobody.
                    self._word, self.yours = said["word"], list(said.get("yours", []))
                    return
                else:
                    problem, deadline = str(said["why"]), 0
            except (OSError, ValueError, KeyError, TypeError):
                pass  # too many are talking, or Briareo is putting its end back in place
            if self._socket:
                self._socket.close()
            if find(self._briareo.pid) != self._briareo:
                raise Refused("Briareo has ended.")
            if time.monotonic() >= deadline:
                raise Refused(problem)
            time.sleep(RETRY_PAUSE)

    def __enter__(self) -> Line:
        return self

    def __exit__(self, *_: object) -> None:
        self._socket.close()

    def _listen(self, deadline: float) -> dict:
        """The next line. OSError if there is none in time or it cannot be one."""
        while b"\n" not in self._read:
            self._socket.settimeout(max(deadline - time.monotonic(), 0.01))
            data = self._socket.recv(65536)
            if not data or len(self._read) > MOST_BYTES:
                raise ConnectionError
            self._read += data
        line, _, self._read = self._read.partition(b"\n")
        said = json.loads(line)
        if not isinstance(said, dict):
            raise ConnectionError
        return said

    def _send(self, said: dict) -> None:
        self._socket.settimeout(PATIENCE)
        self._socket.sendall(json.dumps(said).encode() + b"\n")

    def tell(self, event: dict) -> bool:
        """Briareo has to know this. Returns whether it is asking you, and there will be an answer."""
        try:
            self._send({"word": self._word, "event": event})
            said = self._listen(time.monotonic() + PATIENCE)
        except (OSError, ValueError):
            raise Refused("Briareo did not listen.") from None
        if said.get("said") not in ("noted", "asking"):
            raise Refused(str(said.get("why") or "Briareo did not accept it."))
        self.safe = said.get("safe") is not False
        return said["said"] == "asking"

    def _waited_for(self) -> bool:
        """Whether who ran this is still there."""
        if sys.platform == "win32":
            return self._parent is None or find(self._parent.pid) == self._parent
        return os.getppid() != 1

    def answer(self, timeout: float) -> str:
        """Returns "allow" or "deny", or "" when you have not answered in time or are not there."""
        deadline = time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0 and self._waited_for():
            try:
                if not self._read and not _something_said(self._socket, min(left, LOOK_PAUSE)):
                    continue
                said = self._listen(time.monotonic() + PATIENCE).get("answer")
            except (OSError, ValueError):
                said = None
            if said == "later":
                return ""
            if said not in ("allow", "deny"):
                raise Refused("Briareo ended without an answer.")
            return said
        return ""

    def give_up(self, event: dict) -> None:
        """An answer would no longer reach anybody."""
        try:
            self._send({"event": event})
        except OSError:
            pass  # it notices anyway, because this ends


def say(address: str, event: dict, patience: float | None = None) -> None:
    with Line(address, patience) as line:
        line.tell(event)


def feed(address: str) -> None:
    """Tell Briareo each event that comes in a line, for an agent that has many to say and in order."""
    for text in sys.stdin.buffer:
        try:
            say(address, json.loads(text))
        except ValueError:
            continue
        except Refused as error:
            print(error, file=sys.stderr)
            sys.exit(1)
