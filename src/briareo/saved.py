"""What Briareo remembers from one run to the next: the conversations it can offer to resume.

Any program running under your user can write this file, agents included, so whatever is
wrong in it is ignored. Fields that this version does not know are ignored too.
"""

from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path

from .events import valid_session

MAX_SIZE = 1_000_000
MAX_CONVERSATIONS = 50


class Saved:
    """The file, which belongs to one running Briareo at a time.

    A second one would offer conversations that are still open in the first, and each
    would overwrite the other's list. So the second one neither reads nor writes it.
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

    def close(self) -> None:
        """Leave the file as it is from now on."""
        if self._lock is not None:
            os.close(self._lock)
            self._lock = None

    def conversations(self) -> list[tuple[Path, str]]:
        """The folder and the session of each conversation, the most recent last."""
        agents = self._read().get("agents")
        found = {}
        for entry in agents if isinstance(agents, list) else []:
            if isinstance(entry, dict):
                folder, session = entry.get("folder"), valid_session(entry.get("session"))
                if session and isinstance(folder, str) and os.path.isabs(folder):
                    found[Path(folder), session] = None
        return list(found)[-MAX_CONVERSATIONS:]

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

    def save(self, conversations: list[tuple[Path, str]]) -> None:
        data = {"agents": [{"folder": str(folder), "session": session} for folder, session in conversations]}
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
            return  # the agents matter more than this list, and the next change tries again
        self._written = data
