"""Put a newer Briareo in the place of this one, and this one back if the new one does not open.

A program cannot change itself while it runs, so a copy of this one does it from outside. It
waits until this one has ended, makes the change, opens the new one and waits for it to say
that its window works. That copy stays with what Briareo keeps, as the version before.
"""

from __future__ import annotations

import io
import json
import os
import platform
import plistlib
import posixpath
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

from .files import read_file, take, write_file
from .signed import VERSION as A_VERSION

WINDOWS = sys.platform == "win32"
TOP = "Briareo" if WINDOWS else "Briareo.app"  # what is inside the download
PROGRAM = Path("Briareo.exe") if WINDOWS else Path("Contents", "MacOS", "Briareo")
OURS = {"Briareo.exe", "Briareo.exe.config", "briareo-hook.exe", "_internal"}  # all that its folder has on Windows
MARK = ".briareo-update-"  # how the folders for this start, next to the app
MOST_OPEN = 1_500_000_000  # bytes, once out of the zip
LEAVING, MOVING, OPENING = 60, 30, 90  # seconds
OPENED, WENT_BACK = "opened", "went-back"  # files: the version that has opened, and the one that did not


class Problem(Exception):
    """Why it cannot be done, as it is told to you."""


def kind() -> str:
    """Which of the downloads is for this one."""
    return "windows" if WINDOWS else "apple" if platform.machine() == "arm64" else "intel"


def place() -> Path:
    """The app, if another one can take its place."""
    if not getattr(sys, "frozen", False):
        raise Problem("This Briareo runs from its code, so it can't be changed from here.")
    app = Path(sys.executable).resolve()
    for _ in PROGRAM.parts:
        app = app.parent
    if "AppTranslocation" in app.parts:
        raise Problem("To update from here, move Briareo to your Applications folder and open it from there.")
    if not WINDOWS and app.suffix != ".app" or WINDOWS and not set(os.listdir(app)) <= OURS:
        raise Problem("Its folder has other things, which could be lost. Install this one by hand.")
    try:
        os.rmdir(tempfile.mkdtemp(prefix=MARK, dir=app.parent))
        if not os.access(app, os.W_OK):
            raise PermissionError
    except OSError:
        raise Problem("Briareo has no permission to change its folder. Install this one by hand.") from None
    return app


def extract(data: bytes, folder: Path) -> Path:
    """Take the app out of the zip, with its links and nothing out of its place."""
    links = []
    with zipfile.ZipFile(io.BytesIO(data)) as whole:
        entries = whole.infolist()
        if sum(entry.file_size for entry in entries) > MOST_OPEN:
            raise Problem("What was downloaded is too big, so it was not installed.")
        for entry in entries:
            parts = entry.filename.rstrip("/").split("/")
            if parts[0] != TOP or any(part in ("", ".", "..") or re.search(r'[\\:\0]', part) for part in parts):
                raise Problem("What was downloaded is not a Briareo, so it was not installed.")
            target, mode = folder.joinpath(*parts), entry.external_attr >> 16
            if entry.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if stat.S_ISLNK(mode):
                links.append((target, "/".join(parts[:-1]), whole.read(entry).decode()))
                continue
            with open(target, "xb") as file:
                shutil.copyfileobj(whole.open(entry), file)
            target.chmod(0o755 if mode & 0o111 else 0o644)
    for target, inside, to in links:  # at the end, so that nothing is written through one
        if to.startswith("/") or posixpath.normpath(f"{inside}/{to}").split("/")[0] != TOP:
            raise Problem("What was downloaded is not a Briareo, so it was not installed.")
        os.symlink(to, target)
    return folder / TOP


def check(app: Path, version: str) -> None:
    """That it is whole and the one that it says. Who made it is already known."""
    right = (app / PROGRAM).is_file()
    if right and WINDOWS:
        right = set(os.listdir(app)) <= OURS
    elif right:
        try:
            right = plistlib.loads((app / "Contents" / "Info.plist").read_bytes()).get("CFBundleShortVersionString") == version
        except (OSError, ValueError):
            right = False
        right = right and subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], capture_output=True, timeout=120).returncode == 0
    if not right:
        raise Problem("What was downloaded is not whole, so it was not installed.")


def prepare(data: bytes, version: str, state: Path) -> None:
    """Leave the new one next to this one, and somebody waiting to change them when this one ends."""
    app = place()
    if not WINDOWS and len(_running(app)) > 1:
        raise Problem("Another Briareo is open. Quit it and try again.")
    for old in app.parent.glob(f"{MARK}*"):  # of a time that did not end
        shutil.rmtree(old, ignore_errors=True)
    staging = Path(tempfile.mkdtemp(prefix=MARK, dir=app.parent))
    try:
        check(extract(data, staging), version)
        before = state / "previous"  # without ".app", so that macOS does not take it for another one to open
        if before.exists():
            shutil.rmtree(before)
        shutil.copytree(app, before, symlinks=True)
        plan = {"app": str(app), "staging": str(staging), "state": str(state), "version": version}
        _start([str(before / PROGRAM), "--replace", json.dumps(plan)], state)
    except BaseException as error:
        shutil.rmtree(staging, ignore_errors=True)
        if isinstance(error, (zipfile.BadZipFile, UnicodeDecodeError, RuntimeError, subprocess.SubprocessError)):
            raise Problem("What was downloaded is not whole, so it was not installed.") from None
        raise


def _start(command: list[str], folder: Path) -> subprocess.Popen:
    """On its own, so that it does not end with who starts it."""
    apart = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"start_new_session": True}
    # What PyInstaller leaves for the processes of an app is not for another app.
    env = {name: value for name, value in os.environ.items() if not name.startswith("_PYI")} | {"PYINSTALLER_RESET_ENVIRONMENT": "1"}
    return subprocess.Popen(command, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **apart)


def _open(app: Path, state: Path) -> subprocess.Popen:
    return _start([str(app / PROGRAM)] if WINDOWS else ["/usr/bin/open", "-n", str(app)], state)


def _running(app: Path) -> list[int]:
    """The windows of that app on a Mac."""
    listed = subprocess.run(["/bin/ps", "-axo", "pid=,comm="], capture_output=True, text=True, errors="replace", timeout=20).stdout
    lines = (line.strip().split(" ", 1) for line in listed.splitlines())
    return [int(line[0]) for line in lines if len(line) == 2 and line[1].strip() == str(app / PROGRAM)]


def _until(what: Callable[[], object], seconds: float) -> object:
    end = time.monotonic() + seconds
    while not (found := what()) and time.monotonic() < end:
        time.sleep(0.2)
    return found


def _move(one: Path, there: Path) -> bool:
    """Windows does not let go of the files of a program until a while after it ends."""
    def moved() -> bool:
        try:
            os.rename(one, there)
        except OSError:
            return False
        return True

    return bool(_until(moved, MOVING))


def _close(app: Path, process: subprocess.Popen) -> None:
    if WINDOWS:
        process.kill()
        process.wait(10)
        return
    for how in (signal.SIGTERM, signal.SIGKILL):
        for pid in _running(app):
            try:
                os.kill(pid, how)
            except ProcessLookupError:
                pass
        if _until(lambda: not _running(app), 5):
            return


def said_open(state: Path) -> str:
    try:
        return read_file(state / OPENED, 100).decode()
    except (OSError, ValueError):
        return ""


def replace(plan: str, open_app: Callable[[Path, Path], subprocess.Popen] = _open) -> bool:
    """What the copy does. Whether the new one is there and works."""
    said = json.loads(plan)
    app, staging, state, version = Path(said["app"]), Path(said["staging"]), Path(said["state"]), said["version"]
    new, old = staging / TOP, staging / "old"
    lock = _until(lambda: take(state), LEAVING)  # Briareo has it until it ends
    if lock is None:
        shutil.rmtree(staging, ignore_errors=True)
        return False
    (state / OPENED).unlink(missing_ok=True)
    works = False
    if _move(app, old):
        if _move(new, app):
            os.close(lock)
            lock = None
            process = open_app(app, state)
            _until(lambda: said_open(state) == version or WINDOWS and process.poll() is not None, OPENING)
            works = said_open(state) == version
            if not works:
                _close(app, process)
                lock = _until(lambda: take(state), LEAVING)
                _move(app, staging / "bad")
        if not works:
            _move(old, app)
    if not works:
        write_file(state / WENT_BACK, version)
        if lock is not None:
            os.close(lock)
        open_app(app, state)
    if app.exists():  # or what is there would be the only one left
        shutil.rmtree(staging, ignore_errors=True)
    return works


def went_back(state: Path) -> str:
    """The version that could not take the place of this one, told once."""
    path = state / WENT_BACK
    try:
        version = read_file(path, 100).decode()
        path.unlink()
    except (OSError, ValueError):
        return ""
    return version if A_VERSION.fullmatch(version) else ""
