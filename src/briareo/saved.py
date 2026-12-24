"""What Briareo remembers from one run to the next: the conversations it can offer to resume,
your settings and which warnings about the usage you have had.

Any program running under your user can write this file, agents included, so whatever is
wrong in it is ignored. Fields that this version does not know are ignored too.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import NamedTuple

from .agents import CLAUDE, find
from .files import read_file, take, write_file
from .names import clean
from .usage import is_number
from .yours import MOST_RULES, valid

MAX_SIZE = 1_000_000
MAX_CONVERSATIONS = 50
MAX_STANDARD = 500
# What you can choose, with what is right for each one. The first value is where it starts.
SETTINGS = {"font": (13, *range(10, 25)), "warn_usage": (True, False), "awake": (True, False), "updates": (True, False)}
# How several agents share the window. "yours" is whether you have moved them, and "rows" the heights
# of those on the right, for each number of them that you have changed.
LAYOUT = {"all": True, "yours": False, "big": 0.56, "rows": []}
MOST_PLACES = 4


def is_setting(name: object, value: object) -> bool:
    # Python takes True for a 1, so the type counts too.
    return isinstance(name, str) and name in SETTINGS and any(value == one and type(value) is type(one) for one in SETTINGS[name])


def is_layout(value: object) -> bool:
    if not isinstance(value, dict) or value.keys() != LAYOUT.keys() or type(value["all"]) is not bool or type(value["yours"]) is not bool:
        return False
    rows = value["rows"]
    return (is_number(value["big"]) and 0.2 <= value["big"] <= 0.8 and isinstance(rows, list) and len(rows) < MOST_PLACES - 1
            and all(isinstance(those, list) and 2 <= len(those) < MOST_PLACES and all(is_number(one) and 0.01 <= one <= 1 for one in those)
                    and abs(sum(those) - 1) < 0.01 for those in rows))


class Conversation(NamedTuple):
    folder: Path  # where it goes on, which is the copy if it was in an isolated one
    session: str  # nothing if the agent is not watched: then only the agent can be opened again
    name: str = ""  # the name of its agent, or nothing if it is not known
    provider: str = CLAUDE.id  # who makes the agent. Until 0.3 it could only be this one
    place: int = -1  # where you left it in the window, if you moved the agents
    named: bool | None = None  # whether you chose its name, or None if it is not known


def valid_place(place: object) -> int:
    return place if type(place) is int and 0 <= place < MOST_PLACES else -1


def _conversations(agents: object) -> list[Conversation]:
    found = {}
    for entry in agents if isinstance(agents, list) else []:
        if isinstance(entry, dict):
            folder, provider = entry.get("folder"), find(entry.get("provider", CLAUDE.id))
            session = provider.valid_session(entry.get("session")) if provider else ""
            if (session or provider and not provider.watched) and isinstance(folder, str) and os.path.isabs(folder):
                found[folder, provider.id, session] = Conversation(
                    Path(folder), session, clean(entry.get("name")), provider.id, valid_place(entry.get("place")),
                    named if isinstance(named := entry.get("named"), bool) else None)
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
        self._lock = take(folder)
        found = self._read()
        self._conversations = _conversations(found.get("agents"))
        self._quiet = found.get("quiet") is True  # anything else leaves the warnings on
        chosen = found.get("settings")
        self._settings = {name: values[0] for name, values in SETTINGS.items()}
        self._settings |= {name: value for name, value in chosen.items() if is_setting(name, value)} if isinstance(chosen, dict) else {}
        # The projects whose agents are not safe. What is wrong in it leaves them safe.
        standard = found.get("standard")
        self._standard = [one for one in standard if isinstance(one, str) and os.path.isabs(one)][-MAX_STANDARD:] if isinstance(standard, list) else []
        yours = found.get("yours")
        self._yours = list(dict.fromkeys(rule for one in yours if (rule := valid(one))))[:MOST_RULES] if isinstance(yours, list) else []
        layout = found.get("layout")
        self._layout = layout if is_layout(layout) else LAYOUT
        warned = found.get("warned")
        self._warned = {name: [float(number) for number in pair] for name, pair in warned.items()
                        if isinstance(pair, list) and len(pair) == 2 and all(is_number(number) for number in pair)
                        } if isinstance(warned, dict) else {}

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

    def settings(self) -> dict:
        return dict(self._settings)

    def warned(self) -> dict[str, list[float]]:
        """The highest warning you have had about each limit, and when that limit resets."""
        return dict(self._warned)

    def standard(self) -> list[str]:
        """The projects where you have turned safe mode off."""
        return list(self._standard)

    def save_standard(self, projects: list[str]) -> None:
        self._standard = list(projects)[-MAX_STANDARD:]
        self._write()

    def yours(self) -> list[str]:
        """What you want to be asked about, apart from what Briareo stops by itself."""
        return list(self._yours)

    def save_yours(self, rules: list[str]) -> None:
        self._yours = list(rules)
        self._write()

    def layout(self) -> dict:
        return dict(self._layout)

    def save_layout(self, layout: dict) -> None:
        self._layout = layout
        self._write()

    def _read(self) -> dict:
        try:
            data = json.loads(read_file(self.path, MAX_SIZE)) if self._lock is not None else {}
        except (OSError, ValueError, RecursionError):
            return {}
        return data if isinstance(data, dict) else {}

    def save(self, conversations: list[Conversation]) -> None:
        self._conversations = list(conversations)
        self._write()

    def save_quiet(self, quiet: bool) -> None:
        self._quiet = quiet
        self._write()

    def save_setting(self, name: str, value: object) -> None:
        self._settings[name] = value
        self._write()

    def save_warned(self, warned: dict[str, list[float]]) -> None:
        self._warned = dict(warned)
        self._write()

    def _write(self) -> None:
        agents = [one._asdict() | {"folder": str(one.folder)} for one in self._conversations]
        data = {"agents": agents, "quiet": self._quiet, "settings": self._settings, "warned": self._warned, "standard": self._standard, "layout": self._layout, "yours": self._yours}
        if self._lock is None or data == self._written:
            return
        try:
            write_file(self.path, json.dumps(data))
        except OSError:
            return  # the agents matter more than this file, and the next change tries again
        self._written = data
