"""Use the packed Windows app as you would: open it, a terminal in it with the keyboard, and write there.

uv run python scripts/try_windows.py Briareo.zip pictures
"""

import ctypes
import ctypes.wintypes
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


def green(window: int) -> bool:
    """Whether the page is there, with its logo."""
    area = ctypes.wintypes.RECT()
    user.GetWindowRect(window, ctypes.byref(area))
    screen = user.GetDC(None)
    try:
        return any(ctypes.WinDLL("gdi32").GetPixel(screen, x, y) == 0x6FD42B
                   for x in range(area.left, area.left + 100, 3) for y in range(area.top + 30, area.top + 130, 3))
    finally:
        user.ReleaseDC(None, screen)


state = folder / "local"
state.mkdir()
briareo = subprocess.Popen([app / "Briareo.exe"], env=os.environ | {"LOCALAPPDATA": str(state)})
try:
    window = until(lambda: user.FindWindowW(None, "Briareo"), "the window")
    until(lambda: green(window), "the page")
    time.sleep(1)
    assert briareo.poll() is None, "it has closed"
    area = ctypes.wintypes.RECT()
    user.GetWindowRect(window, ctypes.byref(area))
    print("in front:", user.GetForegroundWindow() == window)
    user.SetCursorPos(area.left + 300, area.top + 15)  # its title
    for what in (2, 4):  # press and release
        user.mouse_event(what, 0, 0, 0, 0)
    time.sleep(1)
    print("in front after a click:", user.GetForegroundWindow() == window)
    picture("open")
    SendKeys.SendWait("^+t")
    time.sleep(8)
    written = Path.home() / "briareo-written.txt"  # where a terminal opens
    SendKeys.SendWait(f"echo $env:PATH > {written.name}{{ENTER}}")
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
    time.sleep(3)  # the second one ends before the first has come to the front, which would show the window that this closes
    SendKeys.SendWait("%{F4}")
    until(lambda: not user.IsWindowVisible(window), "putting it away")
    assert briareo.poll() is None, "closing the window has closed Briareo"
    time.sleep(2)
    picture("closed")
    subprocess.run([app / "Briareo.exe"], env=os.environ | {"LOCALAPPDATA": str(state)}, timeout=60)
    until(lambda: user.IsWindowVisible(window), "bringing it back")
    time.sleep(1)
    picture("back")
    hook = subprocess.run([app / "briareo-hook.exe", "--hook", "claude", "4.1:briareo-none"], input=b"{}", capture_output=True, timeout=30)
    print(hook.returncode, hook.stdout, hook.stderr[-300:])
    assert hook.returncode or b"deny" in hook.stdout, "without Briareo it has to say no"
finally:
    briareo.kill()
print("It works")
