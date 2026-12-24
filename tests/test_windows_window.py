"""The real window on Windows, with its real page. The other systems skip it."""

import json
import os
import subprocess
import sys

import pytest

if sys.platform != "win32":
    pytest.skip("only for Windows", allow_module_level=True)

SCRIPT = r"""
import ctypes, faulthandler, json, os, sys, time, traceback
from pathlib import Path
from briareo import window
from briareo.windows import window as native

window.default_log_dir = lambda: Path(sys.argv[1])
faulthandler.enable()
faulthandler.dump_traceback_later(90, exit=True)  # if it hangs, it says where

class Said(dict):
    def __setitem__(self, name, value):
        super().__setitem__(name, value)
        print(name, repr(value)[:300], flush=True)

said = Said()
user = ctypes.WinDLL("user32")

def traced(name):
    real = getattr(native, name)
    def does(*args):
        try:
            print(name, "starts", flush=True)
            return real(*args)
        except BaseException:
            traceback.print_exc()
            raise
        finally:
            print(name, "ends", [(str(a.CloseReason), a.Cancel) for a in args if hasattr(a, "CloseReason")], flush=True)
    setattr(native, name, does)

for name in ("_closing", "_tell", "_badge", "_flash", "_bring", "leave"):
    traced(name)

def until(condition, timeout=20):
    end = time.monotonic() + timeout
    while not (found := condition()):
        if time.monotonic() > end:
            raise TimeoutError
        time.sleep(0.05)
    return found

def here(what):
    from System import Func, Object
    return native._it.form.Invoke(Func[Object](what))

def check(page, api):
    try:
        steps(page, api)
    except BaseException:
        said["error"] = traceback.format_exc()
    Path(sys.argv[2]).write_text(json.dumps(said), "utf-8")
    os._exit(0)

def steps(page, api):
    js = page.evaluate_js
    until(lambda: page.events.loaded.is_set() and js("connected"))
    until(lambda: native._it.tray is not None)
    said["summary"] = js("document.querySelector('#summary').textContent")
    said["build"] = js("WINDOWS")
    said["font"] = js("getComputedStyle(document.body).fontFamily")
    # Nothing takes the place of the page.
    js("location.href = 'https://example.com/'")
    js("window.open('https://example.com/')")
    js("const frame = document.createElement('iframe'); frame.src = 'https://example.com/'; document.body.append(frame)")
    js("location.reload()")
    time.sleep(1.5)
    said["still"] = js("connected")
    said["no code"] = js("window.pywebview.api.call('no', 'terminal', []); 1")
    from System.Windows.Forms import SendKeys
    js("window.keys = []; addEventListener('keydown', (e) => keys.push([e.key, e.code, e.ctrlKey, e.shiftKey]), true); window.addEventListener('focus', () => keys.push('focus'))")
    said["focus"] = [js("document.hasFocus()"), js("document.activeElement.tagName"), here(lambda: native._it.form.ContainsFocus), user.GetForegroundWindow() == here(native._handle)]
    SendKeys.SendWait("a")
    SendKeys.SendWait("^+j")
    time.sleep(1)
    said["keys"] = js("keys")
    # A terminal, from the page to the shell and back.
    js("openTerminal()")
    until(lambda: js("agents.size") == 1)
    text = lambda: js("(() => { const b = [...agents.values()][0].term.buffer.active; let t = ''; for (let i = 0; i < b.length; i++) t += b.getLine(i).translateToString(true) + '\\n'; return t; })()")
    until(lambda: ">" in text(), 40)
    js("[...agents.values()][0].term.paste('echo (6*7)\\r')")
    until(lambda: "\n42" in text(), 40)
    said["terminal"] = True
    # Files dropped on the terminal, as the browser would tell it.
    (dropped := Path(sys.argv[1]) / "it's ñ.txt").write_text("x")
    at = json.loads(js("(() => { const at = [...agents.values()][0].box.getBoundingClientRect(); return JSON.stringify([at.left + 200, at.top + 100]); })()"))
    for kind in ("dragEnter", "dragOver", "drop"):
        told = {"type": kind, "x": at[0], "y": at[1], "data": {"items": [], "files": [str(dropped)], "dragOperationsMask": 1}}
        here(lambda: page.native.browser.webview.CoreWebView2.CallDevToolsProtocolMethodAsync("Input.dispatchDragEvent", json.dumps(told)) and None)
        time.sleep(0.3)
    until(lambda: "ñ.txt" in text().replace("\n", ""))
    said["dropped"] = str(dropped) in text().replace("\n", "")
    said["still here"] = js("connected")
    # The process that draws it ends, and the page comes back with its terminal.
    old = js("window.old = 1")
    page.events.loaded.clear()
    here(lambda: page.native.browser.webview.CoreWebView2.CallDevToolsProtocolMethodAsync("Page.crash", "{}") and None)
    page.events.loaded.wait(20)
    until(lambda: js("typeof connected !== 'undefined' && connected && !window.old"))
    said["back"] = js("agents.size")
    # A danger, with the window put away.
    form = native._it.form
    user.PostMessageW(ctypes.c_void_p(here(native._handle)), 0x112, ctypes.c_void_p(0xF060), None)  # what its button does
    until(lambda: not here(native._visible))
    said["alive"] = js("connected")
    front = user.GetForegroundWindow()
    api._alarm(1, {"agent": "a", "why": "why"})
    until(lambda: here(native._visible))
    said["minimized"] = bool(user.IsIconic(ctypes.c_void_p(here(native._handle))))
    said["front is the same"] = user.GetForegroundWindow() == front
    said["tray"] = here(lambda: native._it.tray.Text)
    area = here(lambda: __import__("System.Windows.Forms", fromlist=["Screen"]).Screen.PrimaryScreen.WorkingArea)
    said["fits"] = here(lambda: form.RestoreBounds.Width <= area.Width and form.RestoreBounds.Height <= area.Height)
    said["badge"] = here(lambda: native._badge(native._handle(), native._icon("alert.ico").Handle.ToInt64()))
    api._alarm(0, None)
    until(lambda: here(lambda: native._it.tray.Text) == "Briareo")
    # Another Briareo only brings this one.
    said["another"] = native.another_is_open(Path(sys.argv[1]))
    until(lambda: not user.IsIconic(ctypes.c_void_p(here(native._handle))))
    api.copy_install("claude")
    time.sleep(0.5)
    from System.Windows.Forms import Clipboard
    said["copied"] = here(lambda: Clipboard.GetText())

window.run([], check)
"""


@pytest.fixture(scope="module")
def said(tmp_path_factory):
    folder = tmp_path_factory.mktemp("window")
    (folder / "state").mkdir()
    (folder / "it.py").write_text(SCRIPT, "utf-8")
    done = subprocess.run([sys.executable, "-X", "utf8", str(folder / "it.py"), str(folder / "state"), str(folder / "said.json")],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=150,
                          env=os.environ | {"WEBVIEW2_BROWSER_EXECUTABLE_FOLDER": "C:\\nothing"})
    print(done.returncode, done.stdout[-3000:], done.stderr[-9000:])
    said = json.loads((folder / "said.json").read_text("utf-8"))
    print(said)
    assert "The window:" not in done.stderr, done.stderr[-3000:]
    assert "error" not in said, said["error"]
    return said


def test_the_page_opens_and_nothing_takes_its_place(said):
    assert said["summary"] != "Connecting…" and said["still"] is True
    assert said["build"] == sys.getwindowsversion().build and "Segoe UI" in said["font"]


def test_a_terminal_works_from_the_page(said):
    assert said["terminal"]


def test_a_file_dropped_writes_where_it_is(said):
    assert said["dropped"] is True and said["still here"] is True


def test_a_page_that_falls_comes_back(said):
    assert said["back"] == 1


def test_it_fits_in_the_screen(said):
    assert said["fits"]


def test_closing_puts_it_away_and_a_danger_brings_its_button_back(said):
    assert said["alive"] is True and said["minimized"] is True and said["front is the same"]
    assert said["tray"] == "Briareo: something needs you" and said["badge"] is True


def test_there_is_only_one_and_it_copies(said):
    assert said["another"] is True
    assert said["copied"] == "irm https://claude.ai/install.ps1 | iex"


def test_the_keys_reach_the_page_without_a_click(said):
    keys = [key for key in said["keys"] if key != "focus"]
    assert [key[0].lower() for key in keys if key[0] not in ("Control", "Shift")] == ["a", "j"], (said["focus"], said["keys"])
    assert keys[-1][2:] == [True, True]
