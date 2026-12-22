"""How much of the Claude subscription is used, as Claude Code reports it.

Claude Code hands its status line the percentage used in the current 5-hour session
and in the week. Briareo sets a status line for its agents that saves those numbers.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

WINDOWS = {"five_hour": "session", "seven_day": "week"}
LEVELS = (80, 95)  # percentages that you are warned about
FURTHEST = 8 * 24 * 3600  # seconds until a reset that can be true
SAME_RESET = 60  # seconds that two mentions of the same reset can differ


def usage_path(log_dir: Path) -> Path:
    return log_dir / "usage.json"


def read_usage(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def merge(saved: dict, limits: dict) -> dict:
    """Keep the most recent figure for each window.

    Every agent only knows the usage as of its own last reply. Usage never goes down
    within a window, so the higher figure is the newer one, unless the window is new.
    """
    result = dict(saved)
    for key, name in WINDOWS.items():
        window = limits.get(key) or {}
        used, resets = window.get("used_percentage"), window.get("resets_at")
        if not isinstance(used, (int, float)) or not isinstance(resets, (int, float)):
            continue
        old = saved.get(name)
        if old and (resets < old["resets"] - SAME_RESET or (resets <= old["resets"] + SAME_RESET and used <= old["used"])):
            continue
        result[name] = {"used": used, "resets": resets}
    return result


def save(path: Path, limits: dict) -> None:
    saved = read_usage(path)
    merged = merge(saved, limits)
    if merged != saved:
        temporary = path.with_suffix(f".{os.getpid()}.tmp")
        temporary.write_text(json.dumps(merged))
        temporary.replace(path)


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
        command = json.loads((config / "settings.json").read_text())["statusLine"]["command"]
        return subprocess.run(command, shell=True, input=raw, capture_output=True, text=True, timeout=5).stdout
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        return ""


def status_main(path: Path) -> None:
    raw = sys.stdin.read()
    save(path, json.loads(raw).get("rate_limits") or {})
    print(own_status_line(raw), end="")
