"""Update a packed Briareo with its own buttons, to a version that works and to one that does not open.

uv run python scripts/try_update.py

It opens windows. The old one is this same code with another version, the key of the tests and a
server of this computer in place of GitHub, and its page presses the buttons by itself.
"""

import functools
import http.server
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from signing import key, sign

import briareo
from briareo import install, signed

WINDOWS = sys.platform == "win32"
folder = Path(tempfile.mkdtemp()).resolve()
served, code = folder / "served", folder / "code"


class Server(http.server.SimpleHTTPRequestHandler):
    def do_HEAD(self):
        self.send_response(302)
        self.send_header("Location", f"https://github.com/marcosr-se/briareo/releases/tag/v{briareo.VERSION}")
        self.end_headers()


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Server, directory=str(served)))
threading.Thread(target=server.serve_forever, daemon=True).start()
here = f"http://127.0.0.1:{server.server_port}"


def change(name: str, *pairs: tuple[str, str]) -> None:
    path = code / name
    text = path.read_text("utf-8")
    for pattern, new in pairs:
        text, times = re.subn(pattern, lambda _: new, text, count=1, flags=re.S | re.M)
        assert times == 1, (name, pattern)
    path.write_text(text, "utf-8")


def build(where: Path) -> Path:
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "ERROR", "--distpath", str(where / "dist"),
                    "--workpath", str(where / "work"), "Briareo.spec"], cwd=where, check=True)
    return where / "dist" / install.TOP


def pack(app: Path) -> None:
    target = served / f"v{briareo.VERSION}" / f"Briareo-v{briareo.VERSION}-{install.kind()}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    if WINDOWS:
        subprocess.run([sys.executable, str(ROOT / "scripts" / "pack_windows.py"), str(app), str(target)], check=True)
    else:
        subprocess.run(["ditto", "-c", "-k", "--keepParent", str(app), str(target)], check=True)
    (target.parent / "update.json").write_bytes(sign(signed.write(briareo.VERSION, {install.kind(): target.read_bytes()})))


def until(what, about: str, seconds: float = 150):
    end = time.monotonic() + seconds
    while not (found := what()):
        if time.monotonic() > end:
            print([str(path.relative_to(folder)) for path in (folder / "apps").glob("*/*")], os.listdir(state), install.said_open(state), running())
            raise SystemExit(f"Timed out: {about}")
        time.sleep(0.5)
    return found


for name in ("src", "assets"):
    shutil.copytree(ROOT / name, code / name)
for name in ("Briareo.spec", "pyproject.toml", "LICENSE"):
    shutil.copy(ROOT / name, code)
change("pyproject.toml", (r'^version = "[^"]*"', 'version = "0.9.0"'))
change("src/briareo/__init__.py", (r'VERSION = "[^"]*"', 'VERSION = "0.9.0"'))
change("src/briareo/signed.py", (r"^KEY = int\(.*?, 16\)", f"KEY = {key()[0]}"))
change("src/briareo/updates.py", (r'^PAGE = "[^"]*"', f'PAGE = "{here}/latest"'), (r'^FILES = "[^"]*"', f'FILES = "{here}"'), (r"^SOON = 5", "SOON = 1"))
change("src/briareo/install.py", (r"OPENING = 30, 60, 30, 90", "OPENING = 30, 60, 30, 30"))
with open(code / "src/briareo/web/app.js", "a", encoding="utf-8") as page:
    page.write('\nsetInterval(() => { if (["out", "ready"].includes(newer.said.stage)) $("update-go").click(); }, 1000);\n')

builds = [threading.Thread(target=build, args=(where,)) for where in (code, ROOT)]
[one.start() for one in builds]
[one.join() for one in builds]
old, new = code / "dist" / install.TOP, ROOT / "dist" / install.TOP
broken = folder / "broken" / install.TOP
shutil.copytree(new, broken, symlinks=True)
if WINDOWS:
    shutil.copy(Path(os.environ["SystemRoot"], "System32", "where.exe"), broken / install.PROGRAM)
else:
    shutil.copy("/usr/bin/true", broken / install.PROGRAM)
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(broken)], check=True)

local = folder / "local"
local.mkdir()
state = local / "Briareo" if WINDOWS else Path.home() / ".local" / "state" / "briareo"
app = folder / "apps" / install.TOP


def running() -> bool:
    if WINDOWS:
        listed = subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-Process Briareo -ErrorAction SilentlyContinue).Path"], capture_output=True, text=True).stdout
        return str(app).lower() in listed.lower()
    return bool(install._running(app))


def stop() -> None:
    if WINDOWS:
        subprocess.run(["taskkill", "/F", "/IM", "Briareo.exe"], capture_output=True)
    else:
        for pid in install._running(app):
            os.kill(pid, 9)
    until(lambda: not running(), "ending it")


def try_with(what: Path, ends_with: str) -> None:
    pack(what)
    shutil.rmtree(app.parent, ignore_errors=True)
    shutil.copytree(old, app, symlinks=True)
    (state / install.OPENED).unlink(missing_ok=True)
    os.environ["LOCALAPPDATA"] = str(local)
    install._open(app, folder)
    until(lambda: install.said_open(state) == "0.9.0", "opening the old one", 60)
    before = (app / install.PROGRAM).stat().st_mtime_ns, (app / install.PROGRAM).stat().st_ino
    if ends_with == "0.9.0":
        until(lambda: (state / install.WENT_BACK).exists() or not app.exists() or (app / install.PROGRAM).read_bytes() == (broken / install.PROGRAM).read_bytes(), "putting the broken one")
    until(lambda: install.said_open(state) == ends_with and running(), f"opening {ends_with}")
    until(lambda: os.listdir(app.parent) == [app.name], "tidying up", 60)
    assert ((app / install.PROGRAM).stat().st_mtime_ns, (app / install.PROGRAM).stat().st_ino) == before if ends_with == "0.9.0" else (app / install.PROGRAM).read_bytes() == (new / install.PROGRAM).read_bytes()
    assert not (state / install.WENT_BACK).exists() and (state / "previous" / install.TOP / install.PROGRAM).read_bytes() == (old / install.PROGRAM).read_bytes()
    time.sleep(3)
    assert running() and install.said_open(state) == ends_with
    stop()
    print(f"It ends with {ends_with}, as it should")


try:
    try_with(new, briareo.VERSION)
    try_with(broken, "0.9.0")
finally:
    stop()
print("It works")
