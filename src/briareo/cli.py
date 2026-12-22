from __future__ import annotations

import argparse
import shlex
import shutil
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Maneja varios agentes a la vez y vigila lo que ejecutan.")
    parser.add_argument("carpetas", nargs="*", type=Path, default=[Path.cwd()],
                        help="una carpeta por agente (por defecto, la actual)")
    parser.add_argument("--comando", help="programa que lanzar en vez de claude (sin registro de actividad)")
    args = parser.parse_args()

    folders = [folder.expanduser().resolve() for folder in args.carpetas]
    for folder in folders:
        if not folder.is_dir():
            parser.error(f"no existe la carpeta {folder}")
    command = shlex.split(args.comando) if args.comando else None
    program = command[0] if command else "claude"
    if shutil.which(program) is None:
        parser.error(f"no encuentro «{program}» en el PATH")

    from .app import Console, default_log_dir

    Console(folders, default_log_dir(), command).run()
