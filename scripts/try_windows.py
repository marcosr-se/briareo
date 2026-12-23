"""Use the packed Windows app as you would: open it, a terminal in it with the keyboard, and write there.

uv run python scripts/try_windows.py Briareo.zip pictures
"""

import ctypes
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import clr

clr.AddReference("System.Windows.Forms")
clr.AddReference("System.Drawing")
from System.Drawing import Bitmap, Graphics, Point
from System.Windows.Forms import Screen, SendKeys

user = ctypes.WinDLL("user32")
pictures = Path(sys.argv[2])
pictures.mkdir(exist_ok=True)
folder = Path(tempfile.mkdtemp())
zipfile.ZipFile(sys.argv[1]).extractall(folder)
app = folder / "Briareo"
for file in app.rglob("*"):  # as if it had been downloaded
    if file.is_file():
        Path(f"{file}:Zone.Identifier").write_text("[ZoneTransfer]\nZoneId=3\n")


def picture(name: str) -> None:
    size = Screen.PrimaryScreen.Bounds
    image = Bitmap(size.Width, size.Height)
    Graphics.FromImage(image).CopyFromScreen(Point(0, 0), Point(0, 0), size.Size)
    image.Save(str(pictures / f"{name}.png"))


def until(condition, what, timeout=60):
    end = time.monotonic() + timeout
    while not (found := condition()):
        if time.monotonic() > end:
            picture("failed")
            raise SystemExit(f"Timed out: {what}")
        time.sleep(0.2)
    return found


state = folder / "local"
state.mkdir()
briareo = subprocess.Popen([app / "Briareo.exe"], env=os.environ | {"LOCALAPPDATA": str(state)})
try:
    window = until(lambda: user.FindWindowW(None, "Briareo"), "the window")
    time.sleep(6)
    assert briareo.poll() is None, "it has closed"
    user.SetForegroundWindow(window)
    picture("open")
    SendKeys.SendWait("^+t")
    time.sleep(8)
    written = folder / "written.txt"
    SendKeys.SendWait(f"echo $env:PATH > '{written}'{{ENTER}}")
    until(written.exists, "what was written in the terminal")
    time.sleep(1)
    picture("terminal")
    path = written.read_text("utf-16" if written.read_bytes()[:2] == b"\xff\xfe" else "utf-8")
    assert "_internal" not in path, path
    SendKeys.SendWait("^+n")
    time.sleep(3)
    picture("new")
    SendKeys.SendWait("{ESC}")
    second = subprocess.run([app / "Briareo.exe"], env=os.environ | {"LOCALAPPDATA": str(state)}, timeout=60)
    assert second.returncode == 0 and briareo.poll() is None
    hook = subprocess.run([app / "briareo-hook.exe", "--hook", "claude", "4.1:briareo-none"], input=b"{}", capture_output=True, timeout=30)
    print(hook.returncode, hook.stdout, hook.stderr[-300:])
    assert hook.returncode or b"deny" in hook.stdout, "without Briareo it has to say no"
finally:
    briareo.kill()
print("It works")
