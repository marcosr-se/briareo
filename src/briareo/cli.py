from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> None:
    if sys.platform == "win32":
        for one in (sys.stdin, sys.stdout, sys.stderr):
            if one is not None:  # the window has none
                one.reconfigure(encoding="utf-8")
    # The agents call this on every event, so it skips loading the window.
    if len(sys.argv) == 4 and sys.argv[1] == "--hook":
        from .agents import find

        find(sys.argv[2]).hook(sys.argv[3])
        return
    if len(sys.argv) >= 4 and sys.argv[1] == "--begin":
        from .agents import named
        from .agents.terminal import begin

        begin(named(sys.argv[2]), sys.argv[3], sys.argv[4:])
        return
    if len(sys.argv) >= 4 and sys.argv[1] == "--run":
        from .agents import named
        from .agents.terminal import run

        sys.exit(run(named(sys.argv[2]), sys.argv[3], sys.argv[4:]))
    if len(sys.argv) == 3 and sys.argv[1] == "--end":
        from .agents.terminal import end

        end(sys.argv[2])
        return
    if len(sys.argv) == 3 and sys.argv[1] == "--status":
        from .usage import status_main

        status_main(sys.argv[2])
        return
    if len(sys.argv) == 3 and sys.argv[1] == "--feed":
        from .channel import feed

        feed(sys.argv[2])
        return

    if len(sys.argv) == 3 and sys.argv[1] == "--replace":
        from .install import replace

        sys.exit(0 if replace(sys.argv[2]) else 1)

    parser = argparse.ArgumentParser(prog="briareo", description="Run several coding agents at once.")
    parser.add_argument("folders", nargs="*", type=Path, help="one folder per agent")
    folders = [folder.expanduser().resolve() for folder in parser.parse_args().folders]
    for folder in folders:
        if not folder.is_dir():
            parser.error(f"folder not found: {folder}")

    from .window import run

    run(folders)
