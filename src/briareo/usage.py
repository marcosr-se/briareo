"""How much of the Claude subscription is used, as Claude Code reports it.

Claude Code hands its status line the percentage used in the current 5-hour session
and in the week, and the effort it works with. Briareo sets a status line for its agents that
tells it so.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .channel import Refused, say
from .processes import QUIETLY

if sys.platform == "win32":
    from .windows.shell import as_claude_does
from .events import LIMITS
from .files import read_file, write_file

WINDOWS = {"five_hour": "session", "seven_day": "week"}
LEVELS = (80, 95)  # percentages that you are warned about
FURTHEST = 8 * 24 * 3600  # seconds until a reset that can be true
SAME_RESET = 60  # seconds that two mentions of the same reset can differ
LENGTH = {"session": 5 * 3600, "week": 7 * 24 * 3600}  # seconds from one reset to the next
MARGIN = 3600
RESET_DROP = 10  # points below a warning that only a reset explains
MAX_SIZE = 100_000  # bytes of the file
STATUS_PATIENCE = 1  # seconds. The next status line will say it again
# The name of a model: some plain letters, because it goes next to the state of the agent.
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .()+-]{0,59}")


def is_number(value: object) -> bool:
    """A number that can be counted with: JSON in Python also takes endless ones and Infinity."""
    return type(value) in (int, float) and abs(value) < 1e15


def usage_path(log_dir: Path) -> Path:
    return log_dir / "usage.json"


def read_usage(path: Path) -> dict:
    try:
        data = json.loads(read_file(path, MAX_SIZE))
    except (OSError, ValueError, RecursionError):
        return {}
    data = data if isinstance(data, dict) else {}
    return {name: {"used": data[name]["used"], "resets": data[name]["resets"]} for name in WINDOWS.values()
            if isinstance(data.get(name), dict) and all(is_number(data[name].get(key)) for key in ("used", "resets"))}


def told(limits: dict, now: float) -> dict:
    """The figures that an agent gives, without those that cannot be true. What it runs could also send them."""
    result = {}
    for key, name in WINDOWS.items():
        window = limits.get(key)
        if not isinstance(window, dict):
            continue
        used, resets = window.get("used_percentage"), window.get("resets_at")
        if type(used) not in (int, float) or type(resets) not in (int, float):
            continue
        if 0 <= used <= 1000 and 0 <= resets <= now + LENGTH[name] + MARGIN:
            result[name] = {"used": used, "resets": resets}
    return result


def merge(saved: dict, figures: dict, before: dict, now: float) -> dict:
    """Keep the most recent figure for each window.

    Every agent only knows the usage as of its own last reply, and repeats it until the next one.
    So what counts is a figure that differs from the one the same agent gave before. It can be
    lower than the saved one: a limit can be reset before its time, and still end at the same hour.
    """
    result = dict(saved)
    for name, window in figures.items():
        old = saved.get(name)
        if window == before.get(name) or old and window["resets"] <= now and window["resets"] < old["resets"]:
            continue
        result[name] = window
    return result


def still_warned(warned: dict[str, list[float]], usage: dict) -> dict[str, list[float]]:
    """The warnings that you have had, without those of a limit that was reset before its time."""
    return {name: pair for name, pair in warned.items() if name not in usage or usage[name]["used"] > pair[0] - RESET_DROP}


def save(path: Path, usage: dict) -> None:
    """Only for the next time that Briareo opens."""
    write_file(path, json.dumps(usage))


def spent(event: dict) -> dict | None:
    """What a conversation has cost so far, or None if the event does not say it properly."""
    tokens = event.get("tokens")
    if not isinstance(tokens, dict) or not isinstance(cache := tokens.get("cache", {}), dict):
        return None
    cost, read = event.get("cost", 0), cache.get("read", 0)
    counts = [tokens.get("input", 0), tokens.get("output", 0), tokens.get("reasoning", 0), cache.get("write", 0), read]
    if not all(type(number) in (int, float) and 0 <= number < 1e15 for number in (cost, *counts)):
        return None
    return {"cost": cost, "tokens": sum(counts), "cached": read}


def to_warn(usage: dict, warned: dict[str, list[float]], now: float) -> list[tuple[str, int, float]]:
    """The limits to warn about: which one, the level it has gone past and when it resets.

    Once for each level until the limit resets, also if Briareo has started again since.
    """
    found = []
    for name in WINDOWS.values():
        window = usage.get(name)
        if not isinstance(window, dict):
            continue
        used, resets = window.get("used"), window.get("resets")
        if type(used) not in (int, float) or type(resets) not in (int, float) or not now < resets < now + FURTHEST:
            continue
        level = max((level for level in LEVELS if used >= level), default=0)
        before, until = warned.get(name, (0, 0))
        if level > (before if abs(until - resets) <= SAME_RESET else 0):
            found.append((name, level, resets))
    return found


def own_status_line(raw: str) -> str:
    """Run the status line from the user's settings, if there is one, so it is not lost."""
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    try:
        command = json.loads((config / "settings.json").read_text(encoding="utf-8"))["statusLine"]["command"]
        how = as_claude_does(command) if sys.platform == "win32" else {"args": command, "shell": True}
        return subprocess.run(**how, input=raw, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5, **QUIETLY).stdout
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        return ""


def mind(said: dict) -> dict:
    """The model of a conversation and how full its context is, in percent. Only what is said, and as it should be."""
    found = {}
    model, context = said.get("model"), said.get("context_window")
    if isinstance(model, dict) and isinstance(name := model.get("display_name"), str) and MODEL.fullmatch(name):
        found["model"] = name
    if isinstance(context, dict) and type(used := context.get("used_percentage")) in (int, float) and 0 <= used < 1000:
        found["context"] = min(100, round(used))
    return found


def status_main(address: str) -> None:
    raw = sys.stdin.read()
    said = json.loads(raw)
    limits, effort = said.get("rate_limits"), said.get("effort")
    level = effort.get("level") if isinstance(effort, dict) else ""
    print(own_status_line(raw), end="", flush=True)
    try:
        say(address, {"event": LIMITS, "limits": limits or {}, "effort": str(level or "")[:20], **mind(said)}, STATUS_PATIENCE)
    except Refused:
        pass
