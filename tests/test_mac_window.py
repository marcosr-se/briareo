"""The real window on a Mac, with its real page. Only on GitHub, because it would get in the way of whoever is there."""

import json
import os
import subprocess
import sys

import pytest

if sys.platform != "darwin" or not os.environ.get("GITHUB_ACTIONS"):
    pytest.skip("it opens a window", allow_module_level=True)

SCRIPT = r"""
import faulthandler, json, os, signal, sys, time, traceback
from pathlib import Path
from briareo import window

window.default_log_dir = lambda: Path(sys.argv[1])
faulthandler.dump_traceback_later(100, exit=True)  # if it hangs, it says where

def until(condition, timeout=30):
    end = time.monotonic() + timeout
    while not (found := condition()):
        if time.monotonic() > end:
            raise TimeoutError
        time.sleep(0.05)
    return found

def steps(page, api):
    from PyObjCTools import AppHelper
    from webview.platforms.cocoa import BrowserView

    js = page.evaluate_js
    until(lambda: page.events.loaded.is_set() and js("connected"))
    view = BrowserView.instances[page.uid].webview
    until(lambda: view.configuration().preferences().tabFocusesLinks())
    js("openTerminal()")
    until(lambda: js("agents.size") == 1)
    text = "(() => { const b = [...agents.values()][0].term.buffer.active; let t = ''; for (let i = 0; i < b.length; i++) t += b.getLine(i).translateToString(true) + '\\n'; return t; })()"
    js("[...agents.values()][0].term.paste('echo $((6*7))\\r')")
    until(lambda: "\n42" in js(text))
    js("location.reload()")
    js("window.old = 1")
    page.events.loaded.clear()
    AppHelper.callAfter(lambda: os.kill(BrowserView.instances[page.uid].webview._webProcessIdentifier(), signal.SIGKILL))
    until(page.events.loaded.is_set)
    until(lambda: js("typeof connected !== 'undefined' && connected && !window.old"))
    size = js("agents.size")
    js("[...agents.values()][0].term.paste('echo $((6*9))\\r')")
    until(lambda: "\n54" in js(text))
    return {"back": size}

def check(page, api):
    try:
        said = steps(page, api)
    except BaseException:
        said = {"error": traceback.format_exc()}
    Path(sys.argv[2]).write_text(json.dumps(said), "utf-8")
    api._hub.close_all()
    os._exit(0)

window.run([], check)
"""


def test_a_page_that_falls_comes_back_with_its_terminals(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "it.py").write_text(SCRIPT, "utf-8")
    done = subprocess.run([sys.executable, str(tmp_path / "it.py"), str(tmp_path / "state"), str(tmp_path / "said.json")],
                          capture_output=True, text=True, errors="replace", timeout=150)
    print(done.returncode, done.stdout[-2000:], done.stderr[-6000:])
    assert json.loads((tmp_path / "said.json").read_text("utf-8")) == {"back": 1}
