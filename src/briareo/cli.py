from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> None:
    # Claude Code calls this on every event, so it skips loading the window.
    if len(sys.argv) == 3 and sys.argv[1] == "--hook":
        from .events import hook_main

        hook_main(Path(sys.argv[2]))
        return
    if len(sys.argv) == 3 and sys.argv[1] == "--status":
        from .usage import status_main

        status_main(Path(sys.argv[2]))
        return

    parser = argparse.ArgumentParser(prog="briareo", description="Run several Claude Code agents at once.")
    parser.add_argument("folders", nargs="*", type=Path, help="one folder per agent")
    folders = [folder.expanduser().resolve() for folder in parser.parse_args().folders]
    for folder in folders:
        if not folder.is_dir():
            parser.error(f"folder not found: {folder}")

    from .window import run

    run(folders)
