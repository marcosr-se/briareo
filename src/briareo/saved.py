"""What Briareo remembers from one run to the next: the conversations it can offer to resume
and whether Quiet is on.

Any program running under your user can write this file, agents included, so whatever is
wrong in it is ignored. Fields that this version does not know are ignored too.
"""

from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
from typing import NamedTuple

from .agents import CLAUDE, find
from .names import clean

MAX_SIZE = 1_000_000
MAX_CONVERSATIONS = 50


class Conversation(NamedTuple):
    folder: Path  # where it goes on, which is the copy if it was in an isolated one
    session: str  # nothing if the agent is not watched: then only the agent can be opened again
    name: str = ""  # the name of its agent, or nothing if it is not known
    provider: str = CLAUDE.id  # who makes the agent. Until 0.3 it could only be this one


def _conversations(agents: object) -> list[Conversation]:
    found = {}
    for entry in agents if isinstance(agents, list) else []:
        if isinstance(entry, dict):
            folder, provider = entry.get("folder"), find(entry.get("provider", CLAUDE.id))
            session = provider.valid_session(entry.get("session")) if provider else ""
            if (session or provider and not provider.watched) and isinstance(folder, str) and os.path.isabs(folder):
                found[folder, provider.id, session] = Conversation(Path(folder), session, clean(entry.get("name")), provider.id)
    return list(found.values())[-MAX_CONVERSATIONS:]


class Saved:
    """The file, which belongs to one running Briareo at a time.

    A second one would offer conversations that are still open in the first, and each
    would overwrite the other's changes. So the second one neither reads nor writes it:
    it starts with Quiet off, and what you choose there lasts until it ends.

    The file is read once, at the start. After that what counts is what is kept here, so
    saving one thing never loses the other.
    """

    def __init__(self, folder: Path) -> None:
        self.path = folder / "state.json"
        self._written: dict | None = None
        # The system lets go of this lock even if the app is killed.
        self._lock: int | None = os.open(folder, os.O_RDONLY)
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.close()
        found = self._read()
        self._conversations = _conversations(found.get("agents"))
        self._quiet = found.get("quiet") is True  # anything else leaves the warnings on

    def close(self) -> None:
        """Leave the file as it is from now on."""
        if self._lock is not None:
            os.close(self._lock)
            self._lock = None

    def conversations(self) -> list[Conversation]:
        """The most recent goes last."""
        return list(self._conversations)

    def quiet(self) -> bool:
        return self._quiet

    def _read(self) -> dict:
        try:
            # Opening something else, such as a pipe, could wait for ever.
            if self._lock is None or not self.path.is_file():
                return {}
            with self.path.open("rb") as file:
                data = json.loads(file.read(MAX_SIZE))
        except (OSError, ValueError, RecursionError):
            return {}
        return data if isinstance(data, dict) else {}

    def save(self, conversations: list[Conversation]) -> None:
        self._conversations = list(conversations)
        self._write()

    def save_quiet(self, quiet: bool) -> None:
        self._quiet = quiet
        self._write()

    def _write(self) -> None:
        agents = [one._asdict() | {"folder": str(one.folder)} for one in self._conversations]
        data = {"agents": agents, "quiet": self._quiet}
        if self._lock is None or data == self._written:
            return
        temporary = self.path.with_suffix(".tmp")
        try:
            temporary.unlink(missing_ok=True)
            with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
                file.write(json.dumps(data))
                file.flush()
                os.fsync(file.fileno())
            temporary.replace(self.path)
        except OSError:
            return  # the agents matter more than this file, and the next change tries again
        self._written = data
