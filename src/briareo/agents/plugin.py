"""The plugin of Briareo, for the agents that take one only for the session that opens with it."""

from __future__ import annotations

import hashlib
import os
import shutil
import time
from pathlib import Path

OLD = 30 * 24 * 3600  # seconds


def leave(base: Path, files: dict[str, str]) -> Path:
    """Leave it written there, where Briareo keeps its things, and say in which folder."""
    place = base / hashlib.sha256("".join(files.values()).encode()).hexdigest()[:16]
    for name, text in files.items():
        file = place / name
        file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        new = file.with_name(f"{file.name}.{os.getpid()}")
        new.write_text(text, "utf-8")
        os.replace(new, file)  # never half written, because another one can be opening
    for one in base.iterdir():  # those of other times that Briareo was open
        try:
            if one != place and time.time() - one.stat().st_mtime > OLD:
                shutil.rmtree(one, ignore_errors=True)
        except OSError:
            pass
    return place
