"""The real page, in a web view that is never shown, with a stand-in for Briareo."""

import json
import sys

import pytest

from briareo import window

if sys.platform != "darwin":
    pytest.skip("macOS", allow_module_level=True)

import AppKit
import WebKit
from Foundation import NSDate, NSMakeRect, NSRunLoop

STANDIN = """
window.requestAnimationFrame = (then) => setTimeout(then, 0);  // there are no frames out of sight
Document.prototype.hasFocus = () => true;
Object.defineProperty(Document.prototype, "hidden", { get: () => false });
window.calls = []; window.failures = []; window.waiting = [];
window.addEventListener("error", (event) => failures.push(event.message));
console.error = (...what) => failures.push(what.map(String).join(" "));
let deliver = null;
window.receive = (message) => { waiting.push(message); deliver?.(); };
const answers = {
  snapshot: async () => (START),
  poll: async () => { if (!waiting.length) await new Promise((then) => { deliver = then; }); return waiting.splice(0); },
  output: () => new Promise(() => {}),
};
window.pywebview = { api: new Proxy({}, { get: (_, name) => answers[name] ?? (async (...args) => { calls.push([name, ...args]); }) }) };
"""


def info(id, **more):
    return {"id": id, "name": id, "provider": "Claude Code", "watched": True, "terminal": False, "folder": f"~/{id}",
            "state": "idle", "copy": "", "notice": None, "dangers": []} | more


def spin(done, seconds=10):
    end = NSDate.dateWithTimeIntervalSinceNow_(seconds)
    while not done():
        assert NSDate.date().compare_(end) < 0, "timed out"
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.01))


class Page:
    def __init__(self, *agents, size=(1240, 780), **start):
        start = {"page": 1, "agents": agents, "usage": {}, "offers": [], "choices": [], "quiet": False} | start
        AppKit.NSApplication.sharedApplication().setActivationPolicy_(2)  # neither a window nor an icon
        self.view = WebKit.WKWebView.alloc().initWithFrame_(NSMakeRect(0, 0, *size))
        self.view.loadHTMLString_baseURL_(window.page(), None)
        self.until("typeof listen === 'function' && document.readyState === 'complete'")
        # The page does not call Briareo until it is told that it can.
        self.js(f"void (0, eval)({json.dumps(STANDIN.replace('START', json.dumps(start)))})")
        self.js("window.dispatchEvent(new Event('pywebviewready'))")
        self.until("connected")

    def js(self, code):
        """What the code gives, which has to be something that JSON can carry."""
        got = []
        self.view.evaluateJavaScript_completionHandler_(
            f"JSON.stringify((() => {{ const it = ({code}); return it === undefined ? null : it; }})())",
            lambda value, error: got.append((value, error)))
        spin(lambda: got)
        assert not got[0][1], got[0][1].userInfo()["WKJavaScriptExceptionMessage"]
        return json.loads(got[0][0])

    def until(self, code):
        spin(lambda: self.js(f"Boolean({code})"))

    def receive(self, kind, **message):
        self.js(f"void receive({json.dumps({'kind': kind} | message)})")
        self.until("!waiting.length")
        self.js("void 0")

    def click(self, selector):
        self.js(f"void document.querySelector({selector!r}).click()")

    def text(self, selector):
        return self.js(f"document.querySelector({selector!r}).textContent")

    def shown(self, selector):
        return self.js(f"document.querySelector({selector!r}).checkVisibility({{visibilityProperty: true}})")

    def calls(self, name):
        return [call[1:] for call in self.js("calls") if call[0] == name]


@pytest.fixture
def page():
    made = []

    def make(*agents, **start):
        made.append(Page(*agents, **start))
        return made[-1]

    yield make
    for one in made:
        assert one.js("failures") == []


def test_it_starts_empty_and_shows_what_comes(page):
    it = page()
    assert it.shown("#empty") and not it.shown("#work") and it.text("#summary") == "No agents yet"
    it.receive("added", agent=info("api"))
    assert it.shown("#work") and it.text("#summary") == "1 agent, all good"
    assert [call[0] for call in it.calls("start")] == ["api"]
    it.receive("removed", id="api")
    assert it.shown("#empty")


def test_a_danger_is_shown_whole_and_answered(page):
    it = page(info("api"), info("web"))
    danger = {"id": "1", "agent": "api", "subagent": "", "detail": "rm -rf ~ <b>", "why": "Deletes it all."}
    it.receive("agent", agent=info("api", state="dangerous command", dangers=[danger]))
    assert it.text("#summary") == "1 warning" and it.text("#danger-command") == "rm -rf ~ <b>"
    assert it.js("$('allow').disabled")  # a moment, so that no click approves it by accident
    it.click("#reject")
    it.until("calls.some(([name]) => name === 'decide')")
    assert it.calls("decide") == [["api", "1", False]]


def test_quiet_is_shown_and_asked_for(page):
    it = page(quiet=True)
    assert it.js("$('quiet').getAttribute('aria-checked')") == "true"
    it.click("#quiet")
    assert it.calls("quiet") == [[False]]


def test_minimizing_does_not_close(page):
    it = page(info("api"), info("web"))
    it.click("#agents .side")
    assert it.text("#minimized b") == "api" and it.calls("close") == []
    it.click("#minimized .side")
    assert it.calls("close") == [["api"]]


def test_an_error_offers_to_open_it_again(page):
    it = page(info("api", state="exited", notice={"title": "Ended.", "text": "Why.", "button": "Open again"}))
    assert it.js("document.body.innerText.includes('Ended. Why. Open again')")
    it.js("void [...document.querySelectorAll('button')].find((one) => one.textContent === 'Open again').click()")
    assert it.calls("reopen") == [["api"]]


def test_the_picker_asks_and_keeps_what_you_type(page):
    choice = {"id": "c", "folder": "~/api", "others": None, "provider": "", "problem": "", "error": "",
              "providers": [{"id": "claude", "name": "Claude Code", "watched": True}]}
    it = page(info("api"), choices=[choice])
    assert it.shown("#picker") and it.js("$('work').inert")
    it.js("void ($('picker-list').children[1].click(), $('picker-command').value = 'mine')")
    it.receive("choices", choices=[choice | {"error": "mine was not found."}])
    assert it.text("#picker-error") == "mine was not found." and it.js("$('picker-command').value") == "mine"
    it.click("#picker-list button")
    assert it.calls("pick") == [["c", "claude"]]
