"""The real page, in a web view that is never shown, with a stand-in for Briareo."""

import json
import os
import signal
import sys

import pytest

from briareo import card, window

if sys.platform != "darwin":
    pytest.skip("macOS", allow_module_level=True)

import AppKit
from Foundation import NSDate, NSMakeRect, NSRunLoop
from webview.dom import _dnd_state as dropped_files
from webview.platforms.cocoa import BrowserView

STANDIN = """
window.requestAnimationFrame = (then) => setTimeout(then, 0);  // there are no frames out of sight
Document.prototype.hasFocus = () => true;
Object.defineProperty(Document.prototype, "hidden", { get: () => false });
Element.prototype.setPointerCapture = () => {};  // these pointers are not real
window.calls = []; window.failures = []; window.waiting = [];
window.addEventListener("error", (event) => failures.push(event.message));
console.error = (...what) => failures.push(what.map(String).join(" "));
let deliver = null;
window.receive = (message) => { waiting.push(message); deliver?.(); };
const answers = {
  snapshot: async () => (START),
  poll: async () => { if (!waiting.length) await new Promise((then) => { deliver = then; }); return waiting.splice(0); },
  output: () => new Promise(() => {}),
  quote: async (id, text) => `From ${id}:\\n\\n${text.trim()}`,
  screen_reader: async () => window.reader ?? false,
  dropped: async () => { calls.push(["dropped"]); return window.paths ?? ""; },
  add_rule: async (text) => { calls.push(["add_rule", text]); return text === "a" ? "Too short." : ""; },
  history: async () => 2_400_000,
  open_link: async (address) => { calls.push(["open_link", address]); return true; },
  stopped: async () => window.halted ?? [],
  changes: async () => window.changed ?? { name: "a", folder: "~/a", problem: "", more: false, messages: [] },
  changed_lines: async (...args) => { calls.push(["changed_lines", ...args]); return window.lines ?? null; },
  mark_harmless: async (...args) => { calls.push(["mark_harmless", ...args]); return true; },
  delete_history: async () => { calls.push(["delete_history"]); return 0; },
  hand_over: async (...args) => { calls.push(["hand_over", ...args]); return window.refusal ?? ""; },
};
window.pywebview = { api: { call: async (code, name, args) => {
  if (code !== "the-code") throw new Error(`${name} without the code`);
  if (answers[name]) return answers[name](...args);
  calls.push([name, ...args]);
} } };
"""


def info(id, **more):
    return {"id": id, "name": id, "provider": "Claude Code", "watched": True, "terminal": False, "folder": f"~/{id}",
            "state": "idle", "copy": "", "mode": "", "project": "", "notice": None, "dangers": [], "usage": "plan", "unsaid": False, "spent": None, "effort": "", "model": "", "context": None} | more


def a_danger(agent, command, **more):
    shown = card.whole({"command": command}, "/Users/me/project")
    return {"id": "1", "agent": agent, "subagent": "", "detail": "", "why": "Deletes it all.", "rows": card.rows(shown),
            "lines": command.count("\n") + 1, "cut": shown["cut"], "unsandboxed": False, "safe": False, "folder": "~/project"} | more


def spin(done, seconds=10):
    end = NSDate.dateWithTimeIntervalSinceNow_(seconds)
    while not done():
        assert NSDate.date().compare_(end) < 0, "timed out"
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.01))


class Page:
    def __init__(self, *agents, size=(1240, 780), windows=0, **start):
        start = {"page": 1, "agents": agents, "usage": {}, "offers": [], "choices": [], "quiet": False, "yours": [],
                 "settings": {"font": 13, "warn_usage": True, "awake": True, "updates": True},
                 "update": {}, "layout": {"all": True, "yours": False, "big": 0.56, "rows": []}} | start
        self.start = start
        AppKit.NSApplication.sharedApplication().setActivationPolicy_(2)  # neither a window nor an icon
        self.view = BrowserView.WebKitHost.alloc().initWithFrame_(NSMakeRect(0, 0, *size))
        window._keep_the_page(window.page("the-code", windows))
        self.guard = BrowserView.BrowserDelegate.alloc().init()
        self.view.setNavigationDelegate_(self.guard)
        self.view.setUIDelegate_(self.guard)
        self.view.loadHTMLString_baseURL_(window.page("the-code", windows), None)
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

    def wait(self, seconds):
        end = NSDate.dateWithTimeIntervalSinceNow_(seconds)
        spin(lambda: NSDate.date().compare_(end) > 0)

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


@pytest.mark.parametrize("go", [
    "location.href = 'FILE'", "location.replace('FILE')", "location.reload()", "location.href = 'about:blank'",
    "location.href = 'data:text/html,x'", "window.open('FILE')", "window.open('FILE', '_self')",
    "document.body.append(Object.assign(document.createElement('a'), { id: 'link', href: 'FILE' })), document.getElementById('link').click()",
    "document.body.append(Object.assign(document.createElement('a'), { id: 'link', href: 'FILE', target: '_blank' })), document.getElementById('link').click()",
    "document.body.append(Object.assign(document.createElement('a'), { id: 'link', href: 'FILE', download: 'x' })), document.getElementById('link').click()",
    "document.body.append(Object.assign(document.createElement('form'), { id: 'form', action: 'FILE' })), document.getElementById('form').submit()",
])
def test_no_other_page_takes_its_place(page, tmp_path, monkeypatch, go):
    monkeypatch.setattr("webbrowser.open", lambda *args: pytest.fail("it left Briareo"))
    other = tmp_path / "other.html"
    other.write_text("<title>other</title>")
    it = page(info("api"))
    it.js(f"void ({go.replace('FILE', other.as_uri())})")
    it.wait(0.3)
    assert it.js("document.title") == "Briareo" and it.js("agents.size") == 1


def test_nothing_from_outside_runs_or_loads_in_it(page):
    it = page()
    it.js("""void (window.blocked = [], document.addEventListener("securitypolicyviolation", (event) => blocked.push(event.effectiveDirective)),
      document.body.insertAdjacentHTML("beforeend", `<img src="x:" onerror="window.ran = 1"><iframe src="https://example.invalid/"></iframe><base href="https://example.invalid/">`),
      document.body.append(Object.assign(document.createElement("script"), { textContent: "window.ran = 2" })),
      fetch("https://example.invalid/").catch(() => {}), new Image().src = "https://example.invalid/a.png")""")
    it.until("blocked.length >= 5")
    assert it.js("window.ran") is None
    assert {"connect-src", "img-src", "frame-src", "base-uri"} <= set(it.js("blocked"))
    assert it.js("blocked.some((one) => one.startsWith('script-src'))")


@pytest.mark.parametrize("kind", ["dragenter", "dragover", "drop"])
def test_a_file_dropped_on_it_is_not_opened(page, kind):
    it = page(info("api"))
    for place in ("document.body", "document.querySelector('.xterm textarea')"):
        assert it.js(f"!{place}.dispatchEvent(new DragEvent('{kind}', {{ bubbles: true, cancelable: true }}))")


def test_files_are_written_in_the_terminal_where_they_fall(page, tmp_path):
    from dragging import drop

    it = page(info("a"), info("b"))
    hidden = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(((0, 0), (1240, 780)), 0, AppKit.NSBackingStoreBuffered, False)
    hidden.setReleasedWhenClosed_(False)
    hidden.setContentView_(it.view)
    files = [tmp_path / "one ñ.png", tmp_path / "folder"]
    files[0].write_text("x")
    files[1].mkdir()
    it.js("void (window.paths = '/one /two ')")
    where = {id: it.js(f"(() => {{ const at = agents.get('{id}').box.getBoundingClientRect(); return [at.left + at.width / 2, 780 - at.top - at.height / 2]; }})()") for id in "ab"}
    assert it.js("active") == "b"
    assert drop(it.view, files, where["a"], lambda: it.wait(0.2))
    it.until("calls.some(([name]) => name === 'write')")
    assert it.calls("write") == [["a", "/one /two "]] and it.js("active") == "a"
    assert [os.path.samefile(path, file) for (_, path), file in zip(dropped_files["paths"], files, strict=True)] == [True, True]
    dropped_files["paths"] = []
    assert it.js("document.querySelectorAll('.over').length") == 0
    # Neither on the list nor on what covers the terminals.
    assert not drop(it.view, files, (60, 400), lambda: it.wait(0.2))
    it.click("#settings")
    assert not drop(it.view, files, where["a"], lambda: it.wait(0.2))
    assert len(it.calls("write")) == len(it.calls("dropped")) == 1 and dropped_files["paths"] == []
    assert it.js("document.title") == "Briareo"


LINK = "void agents.get('api').term.options.linkHandler.activate(new MouseEvent('mouseup'%s), %s)"


def test_a_link_opens_only_after_seeing_where_it_goes(page):
    it = page(info("api"))
    it.js("void (window.asked = [], window.confirm = (what) => asked.push(what), window.open = (what) => asked.push(what))")
    it.js(LINK % ("", json.dumps("https://\u0430pple.com/a?b=c#d")))  # the first letter is Cyrillic
    assert it.shown("#link") and it.js("$('work').inert") and it.calls("open_link") == []
    assert it.text("#link-address") == "https://xn--pple-43d.com/a?b=c#d" and it.text("#link-address b") == "xn--pple-43d.com"
    assert it.js("document.activeElement === $('link-cancel')")
    it.click("#link-cancel")
    assert not it.shown("#link") and not it.js("$('work').inert") and it.calls("open_link") == []
    it.js(LINK % ("", "'http://localhost:3000/'"))
    it.js("void ($('link-go').click(), $('link-go').click())")
    it.until("$('link').hidden")
    assert it.calls("open_link") == [["http://localhost:3000/"]] and it.js("asked") == []


@pytest.mark.parametrize("address", ["file:///etc/passwd", "javascript:alert(1)", "https://google.com@evil.example/", "https://", "x-apple:run", "https://a.b/" + "x" * 5000])
def test_what_is_not_a_plain_address_of_the_web_does_not_open(page, address):
    it = page(info("api"))
    it.js(LINK % ("", json.dumps(address)))
    assert it.shown("#link") and not it.shown("#link-go")
    it.js("void $('link-go').click()")
    it.wait(0.1)
    assert it.calls("open_link") == []


def test_a_link_is_not_asked_about_by_mistake(page):
    it = page(info("api"))
    it.js(LINK % (", { button: 2 }", "'https://example.invalid/'"))
    assert not it.shown("#link")
    it.js("void agents.get('api').term.write('hello')")
    it.wait(0.1)
    it.js("void agents.get('api').term.selectAll()")
    it.js(LINK % ("", "'https://example.invalid/'"))
    assert not it.shown("#link")
    it.js("void agents.get('api').term.clearSelection()")
    it.js(LINK % ("", "'https://example.invalid/'"))
    it.receive("agent", agent=info("api", state="dangerous command", dangers=[a_danger("api", "rm -rf ~")]))
    assert it.shown("#danger") and not it.shown("#link")
    it.receive("agent", agent=info("api"))
    assert it.shown("#link") and it.js("document.activeElement === $('link-cancel')")


@pytest.mark.parametrize("text, found", [
    ("see https://a.dev/x, or (http://b.dev/y).", ["https://a.dev/x", "http://b.dev/y"]),
    ("https://en.wikipedia.org/wiki/Mercury_(planet)", ["https://en.wikipedia.org/wiki/Mercury_(planet)"]),
    ("[docs](https://a.dev/b) **https://c.dev** 'https://d.dev'", ["https://a.dev/b", "https://c.dev", "https://d.dev"]),
    ("file:///etc ftp://a.dev a.dev", [])])
def test_the_addresses_of_a_text(page, text, found):
    assert page().js(f"addressesIn({json.dumps(text)}).map(({{ address }}) => address)") == found


def test_an_address_of_several_rows_is_one(page):
    it = page(info("api"))
    it.js("void (window.term = agents.get('api').term, term.resize(20, 10))")
    it.js("void term.write('\u6f22 https://a.dev/' + '1234567890'.repeat(3) + ' end')")
    it.until("linksOf(term, 1).length")
    link = {"text": "https://a.dev/" + "1234567890" * 3, "range": {"start": {"x": 4, "y": 1}, "end": {"x": 7, "y": 3}}}
    assert [it.js(f"linksOf(term, {row})") for row in (1, 2, 3, 4)] == [[link], [link], [link], []]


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
    danger = a_danger("api", "rm -rf ~ <b>")
    it.receive("agent", agent=info("api", state="dangerous command", dangers=[danger]))
    assert it.text("#summary") == "1 warning" and it.text("#danger-command") == "1rm -rf ~ <b>"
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
    assert it.calls("close") == [["api", False]]


def test_the_agent_of_a_notification_comes_to_the_front(page):
    it = page(info("api"), info("web"))
    it.click("#agents .side")
    it.receive("show", id="gone")
    assert it.text("#minimized b") == "api"
    it.receive("show", id="api")
    assert it.js("active") == "api" and not it.js("agents.get('api').minimized")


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


ORDER = "inSight().map((id) => agents.get(id).info.name)"


def drag(it, selector, to, at=0):
    """Take something by its middle, to a point of the terminals given as fractions."""
    it.js(f"""(() => {{
      const thing = document.querySelectorAll({selector!r})[{at}], from = thing.getBoundingClientRect(), all = $("terminals").getBoundingClientRect();
      const send = (type, x, y) => thing.dispatchEvent(new PointerEvent(type, {{ bubbles: true, clientX: x, clientY: y, pointerId: 1 }}));
      const start = [from.left + from.width / 2, from.top + from.height / 2];
      const end = [all.left + all.width * {to[0]}, all.top + all.height * {to[1]}];
      send("pointerdown", ...start); send("pointermove", ...end); send("pointerup", ...end);
    }})()""")


def rect(it, id):
    left, top, width, height = it.js(f"""(() => {{
      const box = agents.get({id!r}).box.getBoundingClientRect(), all = $("terminals").getBoundingClientRect();
      return [(box.left - all.left) / all.width, (box.top - all.top) / all.height, box.width / all.width, box.height / all.height];
    }})()""")
    return left, top, width, height


def test_one_agent_has_all_the_room(page):
    it = page(info("a"))
    assert rect(it, "a") == (0, 0, 1, 1)
    assert not it.shown(".head") and not it.shown("#view") and it.shown("#activity")


def test_the_newest_is_the_big_one_and_four_fit(page):
    it = page(info("a"), info("b"), info("c"))
    assert it.js(ORDER) == ["c", "b", "a"]
    big, second, third = (rect(it, id) for id in "cba")
    assert big[2] > 0.5 and big[3] == 1
    assert second[0] == third[0] > big[2] and second[1] == 0 and third[1] > second[3]
    assert not it.shown("#activity")
    it.receive("added", agent=info("d"))
    it.receive("added", agent=info("e"))
    assert it.js(ORDER) == ["e", "d", "c", "b"]
    assert it.js("[...agents.values()].filter(({box}) => box.checkVisibility({visibilityProperty: true})).length") == 4
    # When one leaves, the one that waited has room.
    it.receive("removed", id="d")
    assert it.js(ORDER) == ["e", "c", "b", "a"]
    assert all(cols > 20 for cols in it.js("inSight().map((id) => agents.get(id).term.cols)"))


def test_choosing_one_makes_it_big_but_typing_in_it_does_not_move_it(page):
    it = page(info("a"), info("b"), info("c"))
    it.js("void agents.get('a').term.focus()")
    assert it.js("active") == "a" and it.js(ORDER) == ["c", "b", "a"]
    assert it.js("$('name').value") == "a"
    it.js("void agents.get('a').button.click()")
    assert it.js(ORDER) == ["a", "b", "c"]


def test_what_you_move_stays_until_you_ask(page):
    it = page(info("a"), info("b"), info("c"))
    assert not it.shown("#reset")
    drag(it, ".pane.active > .head", (0.8, 0.9), at=2)  # c, the big one, onto a
    assert it.js(ORDER) == ["a", "b", "c"] and it.shown("#reset")
    it.js("void agents.get('c').button.click()")
    it.receive("added", agent=info("d"))
    assert it.js(ORDER) == ["a", "b", "c", "d"] and it.js("active") == "d"
    it.receive("added", agent=info("e"))
    assert it.js(ORDER) == ["a", "b", "c", "e"]
    it.click("#reset")
    assert it.js(ORDER)[0] == "e" and not it.shown("#reset")


def test_the_sizes_can_be_changed_but_nothing_disappears(page):
    it = page(info("a"), info("b"), info("c"))
    drag(it, ".divider", (0.3, 0.5))
    assert rect(it, "c")[2] == pytest.approx(0.3, abs=0.01)
    drag(it, ".divider.row", (0.8, 0.7))
    assert rect(it, "b")[3] == pytest.approx(0.7, abs=0.01)
    drag(it, ".divider", (0.0, 0.5))
    drag(it, ".divider.row", (0.8, 1.0))
    assert rect(it, "c")[2] > 0.2 and rect(it, "a")[3] > 0.1
    # The agents are told their size once the change is over, not while it lasts.
    assert len([call for call in it.calls("resize") if call[0] == "c"]) <= 6


LAYOUT = {"all": True, "yours": False, "big": 0.56, "rows": []}


def test_what_you_change_is_told_and_nothing_else_is(page):
    it = page(info("a"), info("b"), info("c"))
    it.js("void agents.get('a').button.click()")
    it.receive("added", agent=info("d"))
    it.receive("removed", id="d")
    assert it.calls("arrange") == []
    drag(it, ".pane.active > .head", (0.1, 0.5), at=2)
    (layout, order) = it.calls("arrange")[-1]
    assert layout == LAYOUT | {"yours": True} and order == it.js(ORDER)
    drag(it, ".divider", (0.3, 0.5))
    drag(it, ".divider.row", (0.8, 0.7))
    (layout, order) = it.calls("arrange")[-1]
    assert layout["big"] == pytest.approx(0.3, abs=0.01) and layout["rows"] == [[pytest.approx(0.7, abs=0.01), pytest.approx(0.3, abs=0.01)]]
    it.click("#one")
    assert it.calls("arrange")[-1][0]["all"] is False
    it.click("#all")
    it.click("#reset")
    assert it.calls("arrange")[-1] == [LAYOUT, []]


def test_the_window_opens_as_you_left_it(page):
    it = page(layout={"all": True, "yours": True, "big": 0.3, "rows": [[0.7, 0.3]]})
    for id, its in (("b", 1), ("new", -1), ("a", 0)):  # in the order in which you go back to them
        it.receive("added", agent=info(id, place=its))
    assert it.js(ORDER) == ["a", "b", "new"] and it.shown("#reset")
    assert rect(it, "a")[2] == pytest.approx(0.3, abs=0.01) and rect(it, "b")[3] == pytest.approx(0.7, abs=0.01)
    it.receive("removed", id="new")
    assert rect(it, "b")[3] == 1
    it.receive("added", agent=info("other", place=-1))  # the heights of two are still yours
    assert rect(it, "b")[3] == pytest.approx(0.7, abs=0.01)
    assert it.calls("arrange") == []


def an_update(stage, version="1.2.0", text="", percent=0):
    return {"version": version, "stage": stage, "text": text, "percent": percent}


def test_a_newer_version_is_told_until_you_hide_it(page):
    it = page(info("a"), update=an_update("out"))
    assert it.shown("#update") and it.text("#update-title") == "Briareo 1.2.0 is out"
    it.click("#update-see")
    assert it.calls("last_version") == [[]] and it.calls("update") == []
    it.click("#update-hide")
    it.receive("update", update=an_update("out"))
    assert not it.shown("#update")
    it.receive("update", update=an_update("out", "1.3.0"))
    assert it.shown("#update") and it.text("#update-title") == "Briareo 1.3.0 is out"
    it.receive("settings", settings=it.start["settings"] | {"updates": False})
    assert not it.shown("#update")


def test_an_update_goes_only_when_you_press(page):
    it = page(info("a"), update=an_update("out"))
    it.click("#update-go")
    assert it.calls("update") == [[]]
    it.receive("update", update=an_update("loading", percent=40))
    assert it.shown("#update-progress") and it.js("$('update-progress').value") == 40 and not it.shown("#update-go")
    it.click("#update-hide")
    assert it.calls("cancel_update") == [[]] and it.shown("#update")
    it.receive("update", update=an_update("ready"))
    assert it.text("#update-go") == "Restart" and "stops all that is open" in it.text("#update-text") and it.calls("restart") == []
    it.receive("removed", id="a")
    assert "stops" not in it.text("#update-text")
    it.click("#update-go")
    assert it.calls("restart") == [[]] and len(it.calls("update")) == 1
    it.receive("update", update=an_update("installing"))
    assert not it.shown("#update-go") and not it.shown("#update-hide")
    it.receive("update", update=an_update("problem", text="It is not <b>signed</b>."))
    assert it.text("#update-text") == "It is not <b>signed</b>." and it.text("#update-go") == "Try again"
    it.click("#update-go")
    assert len(it.calls("update")) == 2
    it.receive("update", update=an_update("by hand", text="Because."))
    assert not it.shown("#update-go") and it.shown("#update-see")


def test_a_drop_outside_or_on_itself_changes_nothing(page):
    it = page(info("a"), info("b"))
    drag(it, ".pane.active > .head", (0.1, 0.5), at=1)
    drag(it, ".pane.active > .head", (0.5, -3), at=1)
    assert it.js(ORDER) == ["b", "a"] and not it.shown("#reset")
    assert it.js("document.querySelectorAll('.over, .moving').length") == 0


def test_one_and_all(page):
    it = page(info("a"), info("b"))
    it.click("#one")
    assert it.js(ORDER) == ["b"] and rect(it, "b") == (0, 0, 1, 1) and it.shown("#activity")
    it.js("void agents.get('a').button.click()")
    assert it.js(ORDER) == ["a"]
    it.click("#all")
    assert it.js(ORDER) == ["a", "b"]


def test_minimized_ones_leave_their_place(page):
    it = page(info("a"), info("b"), info("c"))
    it.click(".pane.front .head button:last-child")
    assert it.js(ORDER) == ["b", "a"] and it.text("#minimized b") == "c"
    it.click("#minimized .open")
    assert it.js(ORDER) == ["c", "b", "a"]


def test_each_panel_says_whether_it_is_watched(page):
    it = page(info("a", provider="OpenCode", watched=False, state="not watched"), info("b"))
    assert it.js("active") == "b"
    assert it.js("agents.get('a').unwatched.checkVisibility({visibilityProperty: true})")
    assert it.js("agents.get('a').unwatched.textContent") == "Not watched. Briareo can't see or stop what OpenCode runs."
    assert not it.js("agents.get('b').unwatched.checkVisibility({visibilityProperty: true})")


def test_briareo_knows_which_ones_you_see(page):
    it = page(info("a"), info("b"))
    it.until("calls.some(([name, ids]) => name === 'look' && ids?.length === 2)")
    it.click("#one")
    it.until("calls.filter(([name]) => name === 'look').at(-1)[1].length === 1")
    assert it.calls("look")[-1] == [["b"]]


def test_a_danger_goes_over_all_the_panels(page):
    it = page(info("a"), info("b"), info("c"))
    danger = a_danger("a", "rm -rf ~")
    it.receive("agent", agent=info("a", state="dangerous command", dangers=[danger]))
    card, terminals = it.js("[$('danger'), $('terminals')].map((one) => { const { top, bottom, width } = one.getBoundingClientRect(); return [top, bottom, width]; })")
    assert card[1] <= terminals[0] and card[2] > 900
    assert it.js(ORDER) == ["c", "b", "a"]


def test_a_narrow_window_shows_one(page):
    it = page(info("a"), info("b"), size=(720, 460))
    assert it.js(ORDER) == ["b"] and rect(it, "b") == (0, 0, 1, 1)


def offer(id, **more):
    return {"id": id, "name": id, "provider": "Claude Code", "folder": f"~/{id}", "copy": False, "talk": True, "available": True} | more


def test_the_closed_ones_are_folded_until_you_open_them(page):
    it = page(offers=[offer("a"), offer("b", available=False)])
    assert not it.shown("#offers-list") and it.text("#offers-title") == "Closed (2)" and not it.shown("#dismiss")
    it.click("#offers-title")
    assert it.shown("#offers-list") and it.shown("#dismiss")
    assert it.js("[...document.querySelectorAll('#offers li')].map((row) => row.innerText.replaceAll('\\n', ' ').trim())") == [
        "b Folder not found ×", "a Claude Code ×"]
    it.click("#offers .again")
    it.click("#offers .forget")
    assert it.calls("resume") == [["b"]] and it.calls("forget") == [["b"]]


def test_many_closed_ones_fold_into_a_line(page):
    many = [offer(id) for id in "abcde"]
    it = page(offers=many)
    assert not it.shown("#offers-list") and it.text("#offers-title") == "Closed (5)"
    it.click("#offers-title")
    assert it.shown("#offers-list")
    it.receive("offers", offers=many[:4])  # it stays open while you use it
    assert it.shown("#offers-list")
    it.click("#dismiss")
    assert it.calls("dismiss") == [[]]
    it.receive("offers", offers=[])
    it.receive("offers", offers=many)
    assert not it.shown("#offers-list")


def select(it, id, text="the bug is here"):
    it.js(f"void agents.get({id!r}).term.write({text!r}, () => {{ window.written = true; }})")
    it.until("window.written")
    it.js(f"void agents.get({id!r}).term.selectAll()")


def ready(it, *ids):
    """These have asked their terminal to mark what is pasted, as the agents do."""
    for id in ids:
        it.js(f"void agents.get({id!r}).term.write('\\x1b[?2004h')")
        it.until(f"agents.get({id!r}).term.modes.bracketedPasteMode")


def test_a_selection_is_sent_after_seeing_it(page):
    it = page(info("a"), info("b"), info("t", terminal=True, state="open"), info("c"))
    ready(it, "b", "c")
    assert not it.js("[...document.querySelectorAll('button.send')].some((one) => !one.hidden)")
    select(it, "a")
    it.js("void agents.get('a').box.querySelector('.send').click()")
    it.until("!$('send').hidden")
    assert it.js("$('work').inert") and it.text("#send-text") == "From a:\n\nthe bug is here"
    assert it.js("[...$('send-to').children].map((one) => one.textContent)") == ["b · Claude Code", "c · Claude Code"]
    it.js("void ($('send-to').children[1].click(), $('send-note').value = 'fix it', $('send-form').requestSubmit())")
    it.until("$('send').hidden")
    assert it.calls("hand_over") == [["a", "c", it.js("sending.text"), "fix it"]]
    assert it.js("active") == "c" and not it.js("$('work').inert")


def test_it_says_why_a_text_cannot_go(page):
    it = page(info("a"), info("b", state="waiting for you"))
    select(it, "a")
    it.js("void openSend('a')")
    it.until("!$('send').hidden")
    assert "Answer it first" in it.text("#send-problem") and it.js("$('send-go').disabled")
    it.receive("agent", agent=info("b"))
    assert "not ready" in it.text("#send-problem") and it.js("$('send-go').disabled")
    ready(it, "b")
    it.receive("agent", agent=info("b", state="not watched", watched=False, provider="OpenCode"))
    assert it.text("#send-go") == "Paste" and "press Enter" in it.text("#send-problem")
    it.receive("agent", agent=info("b"))
    assert it.text("#send-go") == "Send" and it.text("#send-problem") == ""
    it.js("void (window.refusal = 'No.', $('send-form').requestSubmit())")
    it.until("$('send-problem').textContent === 'No.'")
    assert it.shown("#send")
    it.receive("removed", id="b")
    assert "no agent" in it.text("#send-problem") and it.js("$('send-go').disabled")
    it.click("#send-cancel")
    assert not it.shown("#send") and not it.js("$('work').inert")


def test_with_one_agent_there_is_nobody_to_send_to(page):
    it = page(info("a"), info("t", terminal=True, state="open"))
    select(it, "a")
    assert it.js("agents.get('a').box.querySelector('.send').hidden")


def test_a_danger_goes_before_what_you_were_sending(page):
    it = page(info("a"), info("b"))
    select(it, "a")
    it.js("void openSend('a')")
    it.until("!$('send').hidden")
    danger = a_danger("b", "rm -rf ~")
    it.receive("agent", agent=info("b", state="dangerous command", dangers=[danger]))
    assert it.shown("#danger") and not it.shown("#send") and not it.js("$('work').inert")
    it.receive("agent", agent=info("b"))
    assert it.shown("#send")


def test_the_settings_are_shown_and_asked_for(page):
    it = page(info("a"), info("b"), settings={"font": 15, "warn_usage": False, "awake": True, "updates": True})
    assert it.js("agents.get('a').term.options.fontSize") == 15 and it.text("#font-size") == "15"
    it.click("#settings")
    assert it.shown("#options") and it.js("$('work').inert")
    assert [it.js(f"$('set-{name}').getAttribute('aria-checked')") for name in ("quiet", "warn_usage", "awake", "updates")] == ["false", "false", "true", "true"]
    for button in ("#font-more", "#set-warn_usage", "#set-awake", "#set-updates"):
        it.click(button)
    assert it.calls("set") == [["font", 16], ["warn_usage", True], ["awake", False], ["updates", False]]
    it.receive("settings", settings={"font": 24, "warn_usage": True, "awake": False, "updates": True})
    assert it.js("[...agents.values()].map(({ term }) => term.options.fontSize)") == [24, 24]
    assert it.js("$('font-more').disabled") and not it.js("$('font-less').disabled")
    it.click("#options-done")
    assert not it.shown("#options") and not it.js("$('work').inert")


@pytest.mark.parametrize("ask", [
    "$('new').click()", "$('terminal').click()", "agents.get('a').button.click()",
    "document.querySelector('#offers-list button').click()",
    *(f"document.dispatchEvent(new KeyboardEvent('keydown', {{ key: '{key}', metaKey: true, shiftKey: {shift} }}))"
      for key, shift in (("t", "false"), ("t", "true"), ("1", "false")))])
def test_the_settings_leave_when_you_ask_for_something_else(page, ask):
    it = page(info("a"), info("b"), offers=[offer("old")])
    it.click("#settings")
    assert it.shown("#options")
    it.js(f"void {ask}")
    assert not it.shown("#options") and not it.js("$('work').inert")


def test_the_new_agent_is_asked_for_without_the_settings_over_it(page):
    it = page(info("a"))
    it.click("#settings")
    it.click("#new")
    it.receive("choices", choices=[{"id": "1", "folder": "~/x", "others": None, "provider": None, "error": "", "problem": "",
                                    "providers": [{"id": "claude", "name": "Claude Code", "watched": True}]}])
    assert it.shown("#picker") and not it.shown("#options")
    assert it.js("document.activeElement === $('picker-list').firstChild")


def test_a_new_terminal_takes_the_place_of_the_list_of_agents(page):
    folder = {"folder": "~/x", "others": None, "provider": None, "error": "", "problem": "", "providers": []}
    asked = {"id": "3", "folder": "~/y", "others": ["a"], "provider": "claude", "error": "", "problem": ""}
    it = page(info("a"), choices=[folder | {"id": "1"}, folder | {"id": "2"}])
    assert it.shown("#picker")
    it.receive("choices", choices=[folder | {"id": "1"}, folder | {"id": "2"}, asked])
    it.click("#terminal")
    it.until("calls.some(([name]) => name === 'terminal')")
    assert it.js("calls.filter(([name]) => name === 'choose' || name === 'terminal')") == [
        ["choose", "1", "cancel"], ["choose", "2", "cancel"], ["terminal"]]
    it.receive("choices", choices=[])
    it.receive("added", agent=info("t", terminal=True))
    assert not it.shown("#picker") and not it.js("$('work').inert") and it.js("active") == "t"


def test_the_text_changes_size_with_the_keyboard(page):
    it = page(info("a"))
    for key in ("+", "-", "0"):
        it.js(f"void document.dispatchEvent(new KeyboardEvent('keydown', {{ key: '{key}', metaKey: true }}))")
    assert it.calls("set") == [["font", 14], ["font", 12], ["font", 13]]


def test_the_usage_is_that_of_the_agent_in_front(page):
    spent = {"cost": 0.0421, "tokens": 21_234, "cached": 19_456}
    it = page(info("a"), info("b", provider="OpenCode", usage="conversation", spent=spent), info("t", terminal=True, usage=""),
              info("c", provider="Codex", watched=False, usage=""), usage={"session": {"used": 40, "resets": 4e9}})
    it.js("void show('a')")
    assert it.shown("#usage-session") and not it.shown("#usage-spent") and it.text("#usage-title") == "Claude Code"
    it.js("void show('b')")
    assert not it.shown("#usage-session") and it.shown("#usage-spent")
    assert [it.text(f"#usage-{what}") for what in ("title", "cost", "tokens")] == ["OpenCode, this conversation", "$0.042", "21.2K"]
    it.receive("agent", agent=info("b", provider="OpenCode", usage="conversation", spent=None))
    assert not it.shown("#usage-spent") and "OpenCode's first reply" in it.text("#usage-empty")
    it.js("void show('c')")
    assert "Codex doesn't tell" in it.text("#usage-empty") and not it.shown("#usage-session")
    it.js("void show('t')")
    assert not it.shown("#usage")


def test_the_effort_is_next_to_the_name_and_in_the_title_of_its_panel(page):
    it = page(info("a", mode="safe", effort="high"), info("b", provider="Codex"))
    it.js("void show('a')")
    assert it.shown("#effort") and it.text("#effort") == "Effort: high"
    assert "safe · high effort" in it.js("agents.get('a').head.children[2].textContent")
    it.receive("agent", agent=info("a", mode="safe", effort="max"))
    assert it.text("#effort") == "Effort: max"
    it.js("void show('b')")
    assert not it.shown("#effort") and "effort" not in it.js("agents.get('b').head.children[2].textContent")


def test_the_list_says_the_model_and_the_context_of_each_agent(page):
    it = page(info("a", state="working", model="Opus 5.6 (1M context)", context=42), info("b", model="Haiku 5.5", context=88, project="shop"),
              info("c", provider="OpenCode"), info("d", context=0))
    said = lambda id: it.js(f"agents.get('{id}').button.lastElementChild.textContent")
    high = lambda id: it.js(f"Boolean(agents.get('{id}').button.querySelector('.context.high'))")
    assert [said(id) for id in "abcd"] == ["Opus 5.6 · working · 42%", "Haiku 5.5 · idle · 88% · shop", "OpenCode · idle", "Claude Code · idle · 0%"]
    assert [high(id) for id in "abcd"] == [False, True, False, False]
    assert it.js("agents.get('a').button.title") == "Claude Code · Opus 5.6 (1M context) · 42% of its context used\nDouble-click to rename"
    it.js("void (putAway('a'), putAway('b'))")
    assert (said("a"), said("b")) == ("working", "idle · 88%")  # out of the way, only what matters
    it.receive("agent", agent=info("b", model="<b>x</b>", context=79))
    assert said("b") == "idle" and not it.js("agents.get('b').button.querySelector('small b')")


def test_a_double_click_in_the_list_renames_agents_and_terminals(page):
    it = page(info("a"), info("b"), info("t", terminal=True, provider="Terminal", watched=False, usage=""))
    def edit(id, name, end):
        it.js(f"void (() => {{ const it = agents.get('{id}').button; it.click(); it.click(); it.dispatchEvent(new MouseEvent('dblclick', {{ bubbles: true }})) }})()")
        assert it.js("[active, document.activeElement.className, document.activeElement.value]") == [id, "naming", id]
        it.receive("agent", agent=info(id, state="working", terminal=id == "t"))  # what happens meanwhile does not end it
        it.js(f"void (() => {{ const it = document.activeElement; it.value = {name!r}; {end} }})()")
        assert it.js("document.querySelectorAll('.naming').length") == 0
    key = "it.dispatchEvent(new KeyboardEvent('keydown', {{ key: '{}', bubbles: true }}))".format
    edit("a", "api", key("Enter"))
    edit("t", "server", key("Enter"))
    edit("b", "no", key("Escape"))
    edit("b", "b", key("Enter"))  # the same
    assert it.calls("rename") == [["a", "api"], ["t", "server"]]
    edit("b", "docs", "it.blur()")
    assert it.calls("rename")[2:] == ([["b", "docs"]] if it.js("document.hasFocus()") else [])


def test_a_long_name_is_not_seen_under_the_new_one(page):
    it = page(info("a", name="Continuar con el proyecto de las cinco cabezas"), info("b"))
    name, high = "agents.get('%s').button.querySelector('b')", "agents.get('a').row.offsetHeight"
    before = it.js(high)
    assert it.js(f"{name % 'a'}.offsetHeight > {name % 'b'}.offsetHeight")  # it takes two lines
    it.js("void rename('a')")
    assert it.js(f"(() => {{ const [field, name] = [document.querySelector('.naming'), {name % 'a'}].map((one) => one.getBoundingClientRect()); return field.top <= name.top && field.bottom >= name.bottom; }})()")
    seen = "getComputedStyle(%s).visibility"
    assert [it.js(seen % (name % id)) for id in "ab"] == ["hidden", "visible"] and it.js(high) == before
    it.js("void document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))")
    assert it.js(seen % (name % "a")) == "visible" and it.js(high) == before


def test_the_picker_says_what_safe_mode_does_and_changes_it(page):
    providers = [{"id": "claude", "name": "Claude Code", "watched": True, "safe": True}, {"id": "opencode", "name": "OpenCode", "watched": True, "safe": False}]
    choice = {"id": "c", "folder": "~/api", "others": None, "provider": "", "problem": "", "error": "", "safe": True, "providers": providers}
    it = page(choices=[choice])
    assert it.shown("#mode") and "only change files in this project" in it.text("#mode")
    assert it.js("$('set-safe').getAttribute('aria-checked')") == "true"
    assert "No safe mode" in it.js("$('picker-list').children[1].textContent") and "No safe mode" not in it.js("$('picker-list').firstChild.textContent")
    it.click("#set-safe")
    assert it.calls("safe") == [["c", False]]
    it.receive("choices", choices=[choice | {"safe": False}])
    assert "off for this folder" in it.text("#mode") and "any of your files" in it.text("#mode")
    assert it.js("$('set-safe').getAttribute('aria-checked')") == "false" and it.js("$('mode').classList.contains('off')")
    it.click("#set-safe")
    assert it.calls("safe")[-1] == ["c", True]
    it.receive("choices", choices=[choice | {"id": "d", "providers": providers[1:]}])
    assert not it.shown("#mode")


def test_a_local_model_is_chosen_from_those_that_there_are(page):
    choice = {"id": "c", "folder": "~/api", "others": None, "provider": "", "problem": "", "error": "", "can_be_local": True, "local": None,
              "providers": [{"id": "claude", "name": "Claude Code", "watched": True}]}
    it = page(choices=[choice])
    assert not it.shown("#local") and "Watched" in it.js("$('picker-list').children[1].textContent")
    it.js("void $('picker-list').children[1].click()")
    assert it.shown("#local") and "Looking" in it.text("#local-text") and it.calls("look_local") == [["c"]]
    it.receive("choices", choices=[choice | {"local": []}])
    assert "ollama.com" in it.text("#local-text") and not it.js("$('local-list').children.length")
    it.click("#local-again")
    assert it.calls("look_local") == [["c"], ["c"]]
    it.receive("choices", choices=[choice | {"local": [{"id": "claude@ollama/a", "agent": "claude", "model": "<i id=bad>", "note": "Ollama · 5.2 GB"}, {"id": "claude@ollama/b", "agent": "claude", "model": "b", "note": "Ollama"}]}])
    assert it.js("[...$('local-list').children].map((one) => one.textContent)") == ["<i id=bad>Ollama · 5.2 GB", "bOllama"] and not it.js("document.getElementById('bad')")
    it.js("void $('local-list').children[1].click()")
    assert it.calls("pick") == [["c", "claude@ollama/b"]]
    it.js("void $('picker-list').children[2].click()")
    assert it.shown("#picker-form") and not it.shown("#local")
    it.receive("choices", choices=[choice | {"id": "d", "can_be_local": False}])
    assert not it.shown("#local") and it.js("$('picker-list').children.length") == 3


def test_a_local_model_can_be_for_another_agent(page):
    names = {"claude": "Claude Code", "codex": "Codex", "aider": "Aider"}
    choice = {"id": "c", "folder": "~/api", "others": None, "provider": "", "problem": "", "error": "", "can_be_local": True,
              "local": [{"id": f"{one}@ollama/a", "agent": one, "model": "a", "note": "Ollama"} for one in ("claude", "codex")],
              "providers": [{"id": one, "name": name, "watched": one != "aider"} for one, name in names.items()]}
    it = page(choices=[choice])
    it.js("void $('picker-list').children[3].click()")
    assert it.js("[...$('local-agents').children].map((one) => one.textContent + one.getAttribute('aria-pressed'))") == ["Claude Codetrue", "Codexfalse"]
    it.js("void $('local-agents').children[1].click()")
    assert it.js("document.activeElement.textContent + document.activeElement.getAttribute('aria-pressed')") == "Codextrue"
    it.js("void $('local-list').children[0].click()")
    assert it.calls("pick") == [["c", "codex@ollama/a"]] and it.js("$('local-list').children.length") == 1


def test_the_mode_is_next_to_the_name(page):
    it = page(info("api", mode="safe"), info("web", mode="standard"), info("mine", mode="", watched=False))
    for id, text in (("api", "Safe"), ("web", "Standard"), ("mine", "")):
        it.js(f"void show({id!r})")
        assert it.text("#safe") == text and it.shown("#safe") is bool(text)
    # Also over each panel, because there can be several in sight.
    assert it.js("[...document.querySelectorAll('.head span')].map((one) => one.textContent)") == [
        "Claude Code · safe", "Claude Code · standard", "Claude Code"]


def test_the_wheel_moves_through_what_was_written(page):
    it = page(info("api"))
    it.js("void agents.get('api').term.write(Array.from({ length: 200 }, (_, line) => `line ${line}`).join('\\r\\n'))")
    at = "agents.get('api').term.buffer.active.viewportY"
    it.until(f"{at} > 100")
    last = it.js(at)
    wheel = "void document.querySelector('.xterm-screen').dispatchEvent(new WheelEvent('wheel', {{ deltaY: {}, bubbles: true, cancelable: true }}))"
    it.js(wheel.format(-300))
    it.until(f"{at} < {last}")
    it.js("void agents.get('api').term.write('\\r\\nmore')")
    it.wait(0.1)
    assert it.js(at) < last  # reading above, what is new does not take you down
    it.js(wheel.format(9000))
    it.until(f"{at} > {last}")


# Each agent has always something small to say. The long rests never end by themselves, because in a page
# that is not in a window the clock goes as it wants.
CHATTY = """void (() => {
  window.trips = {}; window.rests = { 33: 0, 250: 0 };
  const [before, later] = [pywebview.api.call, window.setTimeout];
  window.setTimeout = (then, time, ...more) => {
    if (time in rests) rests[time] += 1;
    return time === 250 ? 0 : later(then, time, ...more);
  };
  pywebview.api.call = async (code, name, args) => {
    if (name !== "output") return before(code, name, args);
    trips[args[1]] = (trips[args[1]] ?? 0) + 1;
    return btoa("x");
  };
})()"""


def test_what_you_do_not_see_rests_longer_until_you_see_it(page):
    it = page()
    it.js(CHATTY)
    for id in ("a", "b"):
        it.receive("added", agent=info(id))
    it.until("trips.a && trips.b && rests[33]")
    assert it.js("rests[250]") == 0
    it.click("#one")
    it.until("rests[250] === 1")
    before = it.js("({ ...trips })")
    it.until(f"trips.b > {before['b']}")
    assert it.js("trips.a") == before["a"]
    it.js("void show('a')")
    it.until(f"trips.a > {before['a']}")


def warned(page, command, **more):
    it = page(info("api"))
    it.receive("agent", agent=info("api", state="dangerous command", dangers=[a_danger("api", command, **more)]))
    return it


def test_a_danger_that_fits_can_be_allowed_after_a_moment(page):
    it = warned(page, "ls\n\n\n\n\nrm -rf ~", unsandboxed=True)
    assert it.js("$('allow').disabled") and it.text("#danger-hint") == ""
    assert it.text("#danger-about") == "~/project · 6 lines · Asks to run outside the sandbox"
    assert it.text("#danger-command .blank") == "4 blank lines" and it.text("#danger-command .bad") == "rm -rf ~"
    it.until("!$('allow').disabled")


def test_a_long_danger_can_only_be_allowed_after_its_end(page):
    it = warned(page, "ls\n" * 60 + "rm -rf ~")
    it.wait(0.8)
    assert it.js("$('allow').disabled") and "Scroll to the end" in it.text("#danger-hint")
    it.click("#allow")
    it.js("void ($('danger-command').scrollTop = 300)")
    it.wait(0.1)
    assert it.js("$('allow').disabled")
    it.js("void ($('danger-command').scrollTop = 1e6)")
    it.until("!$('allow').disabled")
    assert it.text("#danger-hint") == "" and it.calls("decide") == []
    # The next one has to be read too.
    it.receive("agent", agent=info("api", state="dangerous command", dangers=[a_danger("api", "ls\n" * 60 + "rm -rf /", id="2")]))
    it.wait(0.8)
    assert it.js("$('allow').disabled && $('danger-command').scrollTop === 0")


def test_a_danger_that_is_not_whole_can_only_be_rejected(page):
    it = warned(page, "rm -rf ~", cut=9)
    it.wait(0.8)
    assert it.js("$('allow').disabled") and "only be rejected" in it.text("#danger-hint")


def test_the_letters_of_a_danger_are_never_reordered(page):
    it = warned(page, "rm -rf \u05d0\u05d1 ~")
    left = "((at) => { const range = document.createRange(), text = document.querySelector('#danger-command mark').firstChild; range.setStart(text, at); range.setEnd(text, at + 1); return range.getBoundingClientRect().left; })"
    assert it.js(f"{left}(7) < {left}(8)")


def a_stop(id, command, answer, **more):
    return {"id": id, "ts": 1_798_000_000, "why": f"Why {id}.", "answer": answer, "waited": 8 if answer in ("allow", "deny") else None, "harmless": False,
            "agent": "shop", "folder": "~/shop", "rows": card.rows(card.whole({"command": command}, "/")), "line": command} | more


def test_what_was_stopped_is_read_one_by_one(page):
    it = page(info("a"))
    it.js(f"void (window.halted = {json.dumps([a_stop('1', 'rm -rf ~', 'deny'), a_stop('2', 'rm -rf /', 'allow'), a_stop('3', '<b id=bad>x</b>', '')])})")
    it.click("#settings")
    it.click("#history-see")
    it.until("!$('stopped').hidden")
    assert it.shown("#stopped") and not it.shown("#options") and it.js("$('work').inert")
    assert "You rejected it" in it.text("#stopped-answer") and "rm -rf ~" in it.text("#stopped-command") and it.text("#stopped-why") == "Why 1."
    key = "void document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: '%s', bubbles: true, cancelable: true }))"
    it.js(key % "ArrowDown")
    assert "You allowed it" in it.text("#stopped-answer") and "8 s" in it.text("#stopped-waited")
    it.click("#stopped-harmless")
    it.until("$('stopped-list').textContent.includes('false alarm')")
    assert it.calls("mark_harmless") == [["2", True]] and it.text("#stopped-harmless") == "It was not a false alarm"
    it.js(key % "ArrowDown")
    assert "<b id=bad>" in it.text("#stopped-command") and not it.js("document.getElementById('bad')")
    it.js(key % "Escape")
    assert it.shown("#options") and not it.shown("#stopped") and it.js("document.activeElement === $('history-see')")
    it.click("#options-done")
    assert not it.js("$('work').inert")


def test_a_danger_goes_over_what_was_stopped(page):
    it = page(info("api"))
    it.click("#settings")
    it.click("#history-see")
    it.until("!$('stopped').hidden")
    assert "Nothing yet" in it.text("#stopped-none") and not it.shown("#stopped-both")
    it.receive("agent", agent=info("api", state="dangerous command", dangers=[a_danger("api", "rm -rf ~")]))
    assert it.shown("#danger") and not it.shown("#stopped") and not it.js("$('work').inert")
    it.receive("agent", agent=info("api"))
    assert it.shown("#stopped") and it.js("$('work').inert")
    it.js("void agents.get('api').button.click()")
    assert not it.shown("#stopped") and not it.shown("#options") and not it.js("$('work').inert")


def a_message(id, text, *files, over=True, key=""):
    files = [{"path": path, "old": "", "kind": kind, "lines": [2, 1]} for path, kind in files]
    return {"id": id, "text": text, "ts": 1_798_000_000, "over": over, "key": key or f"key-{id}", "added": 2 * len(files), "removed": len(files), "count": len(files), "files": files}


def the_changes(it, *messages, lines=(), **more):
    it.js(f"void (window.changed = {json.dumps({'name': 'a', 'folder': '~/a', 'problem': '', 'more': False, 'messages': messages} | more)})")
    it.js(f"void (window.lines = {json.dumps({'lines': lines, 'more': False, 'binary': False})})")


LINES = [{"kind": "gap", "text": ""}, {"kind": "same", "text": "one", "before": 1, "after": 1}, {"kind": "removed", "text": "two", "before": 2, "after": None},
         {"kind": "added", "text": "<b id=bad>x</b>", "before": None, "after": 2}]


def test_what_each_message_changed_is_read_file_by_file(page):
    it = page(info("a", state="working"))
    first, last = a_message("1", "Fix the login", ("c.txt", "new")), a_message("2", "<i id=worse>", ("a.txt", "changed"), ("b.txt", "deleted"), over=False)
    the_changes(it, a_message("all", "", ("a.txt", "changed")), last, first, a_message("0", "What is this?"), lines=LINES)
    it.click("#changes-see")
    it.until("!$('changes').hidden && document.querySelector('#changes-one .added')")
    assert it.js("$('work').inert") and it.text("#changes-title") == "What has changed in a"
    rows = "[...document.querySelectorAll('#changes-list .%s')].map((row) => row.textContent)"
    messages = it.js(rows % "message")
    assert "Everything" in messages[0] and "<i id=worse>" in messages[1] and "working" in messages[1] and "+4 −2" in messages[1] and "nothing changed" in messages[3]
    files = it.js(rows % "file")
    assert len(files) == 2 and files[0] == "a.txt +2 −1" and "deleted" in files[1]  # those of the last message
    assert it.calls("changed_lines") == [["a", "key-2", 0]]
    assert it.js("[...document.querySelectorAll('#changes-one div')].map((row) => row.textContent)") == ["…", "1one", "2−two", "2+<b id=bad>x</b>"]
    assert not it.js("document.getElementById('bad') || document.getElementById('worse')")
    key = "void document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: '%s', bubbles: true, cancelable: true }))"
    assert it.js("document.activeElement.textContent.startsWith('a.txt')")
    it.js(key % "ArrowDown")
    it.js("void document.activeElement.click()")
    it.until("calls.filter(([name]) => name === 'changed_lines').length === 2")
    assert it.calls("changed_lines")[1] == ["a", "key-2", 1] and it.js("document.activeElement.textContent.startsWith('b.txt')")
    it.js("void document.querySelectorAll('#changes-list .message')[3].click()")
    assert it.text("#changes-one") == "This message changed nothing." and not it.js(rows % "file")
    it.js(key % "Escape")
    assert not it.shown("#changes") and not it.js("$('work').inert") and it.js("document.activeElement === $('changes-see')")


def test_what_you_read_of_the_changes_stays_when_the_agent_goes_on(page):
    it = page(info("a", state="working"), info("b"))
    the_changes(it, a_message("all", ""), a_message("1", "Fix it", ("a.txt", "changed"), ("b.txt", "changed"), over=False), lines=LINES)
    it.js("void show('a')")
    it.click("#changes-see")
    it.until("document.querySelector('#changes-one .added')")
    it.js("void document.querySelectorAll('#changes-list .file')[1].click()")
    the_changes(it, a_message("all", ""), a_message("1", "Fix it", ("0.txt", "new"), ("a.txt", "changed"), ("b.txt", "changed"), key="other"), lines=LINES)
    it.receive("agent", agent=info("a", state="idle"))
    it.until("calls.some(([name, , key]) => name === 'changed_lines' && key === 'other')")
    assert it.calls("changed_lines")[-1] == ["a", "other", 2] and it.js("document.querySelector('#changes-list [aria-current=true]').textContent.startsWith('b.txt')")
    it.receive("agent", agent=info("a", state="dangerous command", dangers=[a_danger("a", "rm -rf ~")]))
    assert it.shown("#danger") and not it.shown("#changes") and not it.js("$('work').inert")
    it.receive("agent", agent=info("a"))
    assert it.shown("#changes")
    it.js("void agents.get('b').button.click()")
    assert not it.shown("#changes") and not it.js("$('work').inert")
    it.click("#changes-see")
    it.until("!$('changes').hidden")
    it.receive("removed", id="b")
    assert not it.shown("#changes")


def test_the_changes_are_up_to_date_with_no_message_open(page):
    it = page(info("a", state="working"))
    it.click("#changes-see")
    it.until("!$('changes').hidden")
    the_changes(it, a_message("all", ""), a_message("1", "Fix it", ("a.txt", "changed"), over=False), lines=LINES)
    it.receive("agent", agent=info("a", state="idle"))
    it.until("document.querySelector('#changes-one .added')")
    assert it.shown("#changes-both") and it.text("#changes-none") == ""
    it.js("void document.querySelector('#changes-list [aria-expanded=true]').click()")
    assert "working" in it.text("#changes-list")
    the_changes(it, a_message("all", ""), a_message("1", "Fix it", ("a.txt", "changed")), lines=LINES)
    it.receive("agent", agent=info("a", state="working"))
    it.until("!$('changes-list').textContent.includes('working')")
    assert not it.js("document.querySelector('#changes-list .file')")


def test_says_when_there_are_no_changes_to_see(page):
    it = page(info("a"))
    it.click("#changes-see")
    it.until("!$('changes').hidden")
    assert "your next message" in it.text("#changes-none") and not it.shown("#changes-both") and it.js("document.activeElement === $('changes-done')")
    it.click("#changes-done")
    the_changes(it, problem="It is not in git.")
    it.click("#changes-see")
    it.until("!$('changes').hidden")
    assert it.text("#changes-none") == "It is not in git."
    it.click("#changes-done")
    for state in ({"watched": False}, {"state": "not watched"}, {"state": "exited"}):
        it.receive("agent", agent=info("a", **state))
        assert not it.shown("#changes-see")


def test_the_history_is_deleted_only_after_asking(page):
    it = page(info("api"))
    it.click("#settings")
    it.until("$('history-note').textContent.endsWith('Now 2.4 MB.')")
    it.click("#history-ask")
    assert "can't be undone" in it.text("#history-note") and not it.shown("#history-ask") and it.shown("#history-delete")
    it.click("#history-cancel")
    it.until("$('history-note').textContent.endsWith('Now 2.4 MB.')")
    assert it.calls("delete_history") == [] and not it.shown("#history-delete")
    it.click("#history-ask")
    it.click("#options-done")
    it.click("#settings")
    assert not it.shown("#history-delete")  # it does not wait for a click of another moment
    it.click("#history-ask")
    it.click("#history-delete")
    it.until("$('history-note').textContent.endsWith('Now it is empty.')")
    assert it.calls("delete_history") == [[]] and it.js("$('history-ask').disabled")


@pytest.mark.parametrize("safe", [True, False])
def test_a_danger_says_that_safe_mode_goes_on(page, safe):
    assert warned(page, "rm -rf ~", safe=safe).shown("#danger-safe") is safe


def test_who_has_no_agent_is_told_how_to_get_one(page):
    missing = [{"id": "claude", "name": "Claude Code", "about": "Made by Anthropic.", "install": "install claude"},
               {"id": "opencode", "name": "OpenCode", "about": "Open source.", "install": "install <b>opencode</b>"}]
    choice = {"id": "c", "folder": "~/api", "others": None, "provider": "", "problem": "", "error": "", "safe": True, "providers": [], "missing": missing}
    it = page(choices=[choice])
    assert it.shown("#missing") and it.text("#picker-title") == "You need an agent first"
    assert it.js("[...document.querySelectorAll('#missing-list code')].map((one) => one.textContent)") == ["install claude", "install <b>opencode</b>"]
    assert it.js("$('picker-list').children.length") == 2  # another command and your terminal are still there
    it.js("void document.querySelectorAll('#missing-list button').forEach((one) => one.click())")
    assert it.calls("copy_install") == [["claude"], ["opencode"]] and it.calls("website") == [["claude"], ["opencode"]]
    it.js("void window.dispatchEvent(new Event('focus'))")
    assert it.calls("look_again") == [["c"]]
    found = choice | {"missing": [], "providers": [{"id": "claude", "name": "Claude Code", "watched": True, "safe": True}]}
    it.receive("choices", choices=[found])
    assert not it.shown("#missing") and it.text("#picker-title") == "Which agent?" and "Claude Code" in it.text("#picker-list")
    it.js("void window.dispatchEvent(new Event('focus'))")
    assert len(it.calls("look_again")) == 1


def test_the_numbers_follow_the_list_that_you_see(page):
    it = page(info("a"), info("b"), info("c"))
    it.js("minimize(agents.get('a'), true)")
    it.js("minimize(agents.get('a'), false)")
    for key, code, found in (("1", "Digit1", "b"), ("é", "Digit2", "c"), ("3", "Numpad3", "a")):
        it.js(f"void document.dispatchEvent(new KeyboardEvent('keydown', {{ key: '{key}', code: '{code}', metaKey: true }}))")
        assert it.js("active") == found


def test_the_settings_do_not_wait_behind_a_danger(page):
    it = page(info("a"))
    it.js("shown = { owner: 'a', id: '1' }")
    it.js("void document.dispatchEvent(new KeyboardEvent('keydown', { key: ',', metaKey: true }))")
    assert it.js("$('options').hidden")


def in_danger(agent, *ids):
    return {"agent": info(agent, state="dangerous command", dangers=[a_danger(agent, f"rm -rf ~/{agent}{id}", id=id) for id in ids])}


def test_the_danger_that_you_read_is_not_changed_by_another_one(page):
    it = page(info("a"), info("b"), info("c"))
    it.js("show('a')")
    it.receive("agent", **in_danger("b", "1"))
    it.receive("agent", **in_danger("a", "1"))
    assert "~/b1" in it.text("#danger-command")
    it.js("show('c')")
    it.js("show('a')")
    assert "~/a1" in it.text("#danger-command")
    # A click that was for the other one says nothing of this one.
    it.click("#reject")
    assert it.calls("decide") == []
    it.wait(0.7)
    it.click("#reject")
    assert it.calls("decide") == [["a", "1", False]]


def test_a_double_click_is_for_one_thing_only(page):
    it = page(info("a"), info("b"), info("c"))
    it.js("putAway('a')")
    it.js("show('c')")
    it.receive("agent", **in_danger("b", "1", "2"))
    for selector in ("#close", "#reject", "#minimized .side"):
        assert it.js(f"Boolean(document.querySelector({selector!r}))"), selector
        for detail in (1, 2):
            it.js(f"void document.querySelector({selector!r}).dispatchEvent(new MouseEvent('click', {{ bubbles: true, detail: {detail} }}))")
    assert it.calls("close") == [["c"], ["a", False]] and it.calls("decide") == [["b", "1", False]]


def test_the_question_under_a_danger_gets_the_keys_back(page):
    it = page(info("a"))
    it.click("#settings")
    it.receive("agent", **in_danger("a", "1"))
    it.js("document.activeElement.blur()")
    it.receive("agent", agent=info("a"))
    assert it.shown("#options") and it.js("document.activeElement === $('options-done')")


def test_a_failed_call_leaves_the_agents_as_you_had_them(page):
    it = page(info("a"), info("b"), info("c"))
    it.js("putAway('a')")
    it.js("show('b')")
    it.js("""void ((call) => { pywebview.api.call = async (code, name, args) => {
        if (name === "poll") { pywebview.api.call = call; throw new Error("lost"); }
        return call(code, name, args);
    }; })(pywebview.api.call)""")
    it.receive("quiet", quiet=False)
    it.until("failures.length && connected && agents.size === 3")
    assert it.js("agents.get('a').minimized") and it.js("active") == "b"
    it.js("void (failures.length = 0)")


@pytest.mark.parametrize("size", [(720, 432), (1240, 780)])
def test_the_answers_to_a_danger_are_always_in_sight(page, size):
    name = "a name of several words " * 3
    it = page(info("api", name=name), size=size)
    danger = a_danger(name, "echo hi\n" * 40, folder="~/" + "a-long-folder/" * 60 + "end", safe=True, unsandboxed=True, why="A reason that takes some room. " * 3)
    it.receive("agent", agent=info("api", name=name, state="dangerous command", dangers=[danger]))
    for button in ("reject", "allow"):
        assert it.js(f"(({{ left, top, width, height }}) => document.elementFromPoint(left + width / 2, top + height / 2) === $('{button}'))($('{button}').getBoundingClientRect())")
    assert it.js("$('danger-command').clientHeight") >= 60
    about = it.text("#danger-about")
    assert about.endswith("/end · 41 lines · Asks to run outside the sandbox") and len(about) < 150 and it.js("$('danger-about').title.length") > 800


def test_the_buttons_of_the_sidebar_are_always_in_sight(page):
    it = page(*(info(str(one)) for one in range(14)), size=(720, 460), offers=[offer(f"o{one}") for one in range(8)],
              usage={"session": {"used": 40, "resets": 4e9}, "week": {"used": 40, "resets": 4e9}})
    for button in ("new", "settings", "quiet", "terminal"):
        assert it.js(f"$('{button}').getBoundingClientRect().bottom <= innerHeight")


def test_a_danger_can_be_answered_without_the_mouse(page):
    it = page(info("a"))
    key = "void document.dispatchEvent(new KeyboardEvent('keydown', { key: 'j', metaKey: true }))"
    it.js(key)
    assert it.js("document.activeElement !== $('danger-command')")
    it.receive("agent", **in_danger("a", "1"))
    assert it.shown("#danger-keys") and it.calls("decide") == []
    it.js(key)
    assert it.js("document.activeElement === $('danger-command')") and it.calls("decide") == []


def test_without_a_danger_the_same_key_goes_to_who_waits_for_you(page):
    it = page(info("a"), info("b", state="finished"), info("c", state="stopped by an error"), info("d", state="waiting for you"), info("e", state="working"))
    press = lambda more="": it.js(f"void document.dispatchEvent(new KeyboardEvent('keydown', {{ key: 'j', metaKey: true{more} }}))")
    it.js("putAway('d')")
    it.js("show('e')")
    press(", repeat: true")
    assert it.js("active") == "e"
    seen = []
    for _ in range(4):
        press()
        seen.append(it.js("active"))
    assert seen == ["d", "c", "b", "d"] and not it.js("agents.get('d').minimized")
    assert it.calls("write") == [] and it.calls("decide") == []
    it.receive("agent", **in_danger("a", "1"))
    press()
    assert it.js("document.activeElement === $('danger-command')")
    it.receive("agent", agent=info("a"))
    for id in ("b", "c", "d"):
        it.receive("agent", agent=info(id))
    before = it.js("active")
    press()
    assert it.js("active") == before  # nobody waits
    it.click("#settings")
    it.receive("agent", agent=info("a", state="waiting for you"))
    it.js("show('b')")
    press()
    assert it.js("active") == "a" and not it.shown("#options")


def test_says_whether_a_terminal_notices_agents(page):
    choice = {"id": "1", "folder": "~/x", "others": None, "provider": None, "error": "", "problem": "", "providers": []}
    for noticed in (True, False):
        it = page(info("a"), choices=[choice | {"noticed": noticed}])
        assert ("are noticed" in it.text("#picker-list")) is noticed and ("doesn't notice" in it.text("#picker-list")) is not noticed


def test_the_texts_and_the_edges_can_be_seen(page):
    it = page(info("a"), info("b", state="exited"))
    light = """((color) => { const [r, g, b] = color.match(/[0-9.]+/g).map((one) => one / 255).map((one) => one <= 0.03928 ? one / 12.92 : ((one + 0.055) / 1.055) ** 2.4); return 0.2126 * r + 0.7152 * g + 0.0722 * b; })"""
    contrast = lambda one, other: it.js(f"(([a, b]) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05))([{one}, {other}].map({light}))")
    assert contrast("getComputedStyle($('allow')).borderTopColor", "'rgb(29, 25, 18)'") >= 3
    assert contrast("getComputedStyle($('first')).borderTopColor", "'rgb(11, 19, 17)'") >= 3 or it.js("$('first').className") == "primary"
    assert float(it.js("getComputedStyle(document.querySelector('nav .exited')).opacity")) >= 0.85


def test_on_windows_the_page_speaks_of_windows(page):
    seen = [page(info("api"), windows=build).js("document.documentElement.outerHTML") for build in (0, 26100)]
    mac, windows = [html[:html.index("<style>")] + html[html.index("</style>"):html.rindex("<script")] for html in seen]
    assert not [word for word in ("⌘", "⇧", " Mac", "Dock", "bouncing") if word in windows]
    assert not [word for word in ("Ctrl", " PC", "taskbar", "flashing") if word in mac]
    assert "{{" not in windows + mac


KEY = "document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {bubbles: true, cancelable: true, ctrlKey: true, %s}))"


@pytest.mark.parametrize("key, call", [
    ("shiftKey: true, key: 'T', code: 'KeyT'", ["terminal"]), ("shiftKey: true, key: 'N', code: 'KeyN'", ["choose_folder"]),
    ("shiftKey: true, key: 'D', code: 'KeyD'", ["quiet", True]), ("shiftKey: true, key: 'T', code: ''", ["terminal"]),
    ("shiftKey: true, key: 'Е', code: 'KeyT'", ["terminal"]), ("key: '+', code: 'BracketRight'", ["set", "font", 14]),
    # These are for the terminals, or write a character.
    ("key: 't', code: 'KeyT'", None), ("key: 'd', code: 'KeyD'", None), ("key: 'j', code: 'KeyJ'", None),
    ("altKey: true, key: '@', code: 'Digit2'", None), ("altKey: true, shiftKey: true, key: 'T', code: 'KeyT'", None)])
def test_the_keys_of_windows(page, key, call):
    it = page(info("api"), windows=26100)
    it.js("void (calls.length = 0)")
    it.js(f"void {KEY % key}")
    it.wait(0.1)
    calls = [one for one in it.js("calls") if one[0] not in ("look", "resize", "start", "write")]
    assert calls == ([call] if call else [])


def test_on_windows_ctrl_c_copies_only_what_is_selected(page):
    it = page(info("api"), windows=26100)
    it.js("void (window.copied = 0, document.execCommand = () => ++copied, agents.get('api').term.write('hello'))")
    it.wait(0.1)
    press = lambda more: it.js(f"void {KEY % more}")
    c = "key: 'c', code: 'KeyC', keyCode: 67"
    it.js("void (calls.length = 0, agents.get('api').term.focus())")
    press(c)
    it.until("calls.some(([name, , text]) => name === 'write' && text === '\\x03')")
    it.js("void (calls.length = 0, agents.get('api').term.selectAll())")
    press(c)
    it.wait(0.1)
    assert it.js("[copied, agents.get('api').term.hasSelection(), calls.filter(([name]) => name === 'write')]") == [1, False, []]
    press("key: 'v', code: 'KeyV', keyCode: 86")  # the paste of the page brings it
    it.wait(0.1)
    assert it.js("calls.filter(([name]) => name === 'write')") == []


def test_a_risky_command_is_said_also_with_several_in_sight(page):
    it = page(info("a"), info("b"))
    line = {"id": "b", "agent": "b", "ts": 0, "tool": "Bash", "detail": "git push --force"}
    it.receive("activity", lines=[line | {"findings": [{"rule": "x", "level": "critical", "why": "Stopped."}]}, line | {"findings": []}])
    assert not it.js("[...document.querySelectorAll('.warned')].some((one) => !one.hidden)")
    it.receive("activity", lines=[line | {"findings": [{"rule": "x", "level": "warning", "why": "Rewrites the remote."}]}])
    assert it.js("agents.get('b').warned.textContent") == "Rewrites the remote." and it.js("agents.get('a').warned.hidden")
    assert it.js("agents.get('b').warned.offsetHeight > 0 && document.getElementById('activity').hidden")
    it.js("agents.get('b').warned.click()")
    assert it.shown("#activity") and it.js("agents.get('b').warned.hidden") and it.js("active") == "b"


def test_a_text_for_an_idle_codex_says_that_enter_is_yours(page):
    it = page(info("a"), info("c", provider="Codex", unsaid=True))
    it.js("void Object.defineProperty(agents.get('c').term, 'modes', { value: { bracketedPasteMode: true } })")
    assert it.js("sendState(agents.get('c')).verb") == "Paste" and "press Enter" in it.js("sendState(agents.get('c')).note")
    it.receive("agent", agent=info("c", provider="Codex", unsaid=True, state="working"))
    assert it.js("sendState(agents.get('c')).verb") == "Send"


def test_there_is_no_usage_to_wait_for_without_agents(page):
    assert not page().shown("#usage") and page(usage={"session": {"used": 40, "resets": 4e9}}).shown("#usage")


def test_a_page_that_falls_comes_back_and_still_keeps_others_out(page):
    it = page(info("api"))
    for _ in range(2):
        fallen = it.view._webProcessIdentifier()
        os.kill(fallen, signal.SIGKILL)
        spin(lambda: it.view._webProcessIdentifier() not in (0, fallen))
        it.until("typeof listen === 'function' && document.readyState === 'complete'")
        it.js(f"void (0, eval)({json.dumps(STANDIN.replace('START', json.dumps(it.start)))})")
        it.js("window.dispatchEvent(new Event('pywebviewready'))")
        it.until("connected")
        assert it.js("agents.size") == 1
        it.js("void location.reload()")
        it.wait(0.3)
        assert it.js("agents.size") == 1


def test_a_page_that_always_falls_is_left(monkeypatch):
    now, times = [0.0], []
    monkeypatch.setattr(window.time, "monotonic", lambda: now[0])
    assert [window.may_load_again(times) for _ in range(5)] == [True] * 3 + [False] * 2
    now[0] = 100
    assert window.may_load_again(times)


def test_the_sizes_change_with_the_keyboard(page):
    it = page(info("a"), info("b"), info("c"))
    press = lambda at, key: it.js(f"void document.querySelectorAll('.divider')[{at}].dispatchEvent(new KeyboardEvent('keydown', {{ key: '{key}', bubbles: true }}))")
    before = rect(it, "c")[2]
    press(0, "ArrowLeft")
    assert rect(it, "c")[2] == pytest.approx(before - 0.05, abs=0.01)
    press(1, "ArrowDown")
    assert rect(it, "b")[3] == pytest.approx(0.55, abs=0.01)
    assert it.js("[...document.querySelectorAll('.divider')].map((one) => one.getAttribute('aria-valuenow'))")[:2] == ["51", "55"]
    for _ in range(30):
        press(0, "ArrowRight")
    press(0, "a")
    assert rect(it, "c")[2] < 0.76 and it.shown("#reset")


def test_the_terminals_can_be_read_aloud_when_something_does_it(page):
    it = page(info("a"))
    assert it.js("agents.get('a').term.options.screenReaderMode") is False
    assert it.js("agents.get('a').term.textarea.getAttribute('aria-label')") == "Terminal of a"
    it.js("window.reader = true")
    it.js("window.dispatchEvent(new Event('focus'))")
    it.until("agents.get('a').term.options.screenReaderMode")
    it.receive("added", agent=info("b"))
    assert it.js("agents.get('b').term.options.screenReaderMode") is True


def test_an_agent_takes_the_big_place_with_the_keyboard(page):
    it = page(info("a"), info("b"), info("c"))
    it.js("panels.yours = true")
    it.js("goTo('a')")
    before = it.js(ORDER)
    press = "void document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', metaKey: true, bubbles: true }))"
    it.js(press)
    after = it.js(ORDER)
    assert before[0] != "a" == after[0] and after[before.index("a")] == before[0] and it.shown("#reset")
    it.js(press)
    assert it.js(ORDER) == after
    it = page(info("a"), info("b"), windows=26100)
    it.js("goTo('a')")
    it.js("panels.yours = true")
    it.js("goTo('b')")
    it.js(press.replace("metaKey: true", "ctrlKey: true, shiftKey: true"))
    assert it.js(ORDER)[0] == "b" and it.shown("#reset")


@pytest.mark.parametrize(("windows", "keys"), [(0, "metaKey: true"), (26100, "ctrlKey: true, shiftKey: true, code: 'KeyL'")])
def test_the_keyboard_can_leave_the_terminal(page, windows, keys):
    it = page(info("a"), info("b"), windows=windows)
    it.js("goTo('a')")
    assert it.js("document.activeElement.closest('.pane') === agents.get('a').box")
    it.js(f"void document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {{ key: 'l', {keys}, bubbles: true }}))")
    assert it.js("document.activeElement === agents.get('a').button")


def test_tab_goes_from_the_dangerous_command_to_its_answers(page):
    """With the real key, because a Mac skips the buttons unless it is told not to."""
    it = page(info("a", state="dangerous command", dangers=[a_danger("a", "rm -rf ~")]))
    window._tab_everywhere(it.view)
    hidden = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(((-5000, -5000), (1240, 780)), 0, AppKit.NSBackingStoreBuffered, True)
    hidden.setReleasedWhenClosed_(False)
    hidden.contentView().addSubview_(it.view)
    hidden.makeFirstResponder_(it.view)
    it.until("!$('allow').disabled")  # a moment after it is shown
    it.js("$('danger-command').focus()")
    for expected in ("reject", "allow"):
        for kind, send in ((AppKit.NSEventTypeKeyDown, it.view.keyDown_), (AppKit.NSEventTypeKeyUp, it.view.keyUp_)):
            send(AppKit.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
                kind, (0, 0), 0, 0, hidden.windowNumber(), None, "\t", "\t", False, 48))
        it.until(f"document.activeElement.id === '{expected}'")
    assert not hidden.isVisible() and not it.calls("decide") and not it.calls("write")


def test_an_old_warning_goes_once_you_have_seen_the_activity(page):
    it = page(info("a"), info("b"))
    line = {"id": "b", "agent": "b", "ts": 0, "tool": "Bash", "detail": "x", "findings": [{"rule": "x", "level": "warning", "why": "Why."}]}
    it.receive("activity", lines=[line | {"old": True}])  # that of a page that is gone
    assert it.js("agents.get('b').warned.hidden") is True and it.js("agents.get('b').lines.children.length") == 1
    it.receive("activity", lines=[line])
    assert it.js("agents.get('b').warned.hidden") is False
    it.js("seeAll(false)")
    it.receive("activity", lines=[line])
    it.js("seeAll(true)")
    assert it.js("agents.get('b').warned.hidden") is True


def test_each_agent_has_its_own_activity(page):
    it = page(info("a"), info("b"))
    it.js("seeAll(false)")
    line = {"agent": "x", "ts": 0, "tool": "Bash", "findings": []}
    risky = {"findings": [{"rule": "x", "level": "warning", "why": "Rewrites the remote."}]}
    it.receive("activity", lines=[line | {"id": "a", "detail": "git push --force"} | risky, line | {"id": "b", "detail": "npm test"}, line | {"id": "gone", "detail": "x"}])
    seen = "$('log').innerText"
    assert "npm test" in it.js(seen) and "git push" not in it.js(seen)
    # What you are not looking at is marked in the list until you look at it.
    risky = "[...document.querySelectorAll('nav .risky')].map((one) => one.querySelector('b').textContent)"
    assert it.js(risky) == ["a"] and "Rewrites the remote." in it.js("agents.get('a').button.title")
    it.js("show('a')")
    assert "git push" in it.js(seen) and "npm test" not in it.js(seen) and it.js(risky) == [] and it.js("agents.get('a').button.title") == "Double-click to rename"
    it.receive("removed", id="a")
    assert "npm test" in it.js(seen) and "git push" not in it.js("$('log').textContent")


def test_the_folder_is_said_when_the_name_does_not(page):
    it = page(info("a", name="Fix the login", project="web"), info("b"))
    assert it.js("agents.get('a').button.lastElementChild.textContent") == "Claude Code · idle · web"
    assert it.js("agents.get('a').head.children[2].textContent") == "Claude Code · web"
    assert it.js("agents.get('b').button.lastElementChild.textContent") == "Claude Code · idle"


def test_your_rules_in_the_settings(page):
    it = page(info("a"))
    it.receive("yours", yours=["git push", "<img src=x>"])
    it.click("#settings")
    assert it.js("[...document.querySelectorAll('#yours-list code')].map((one) => one.textContent)") == ["git push", "<img src=x>"]
    it.js("[...document.querySelectorAll('#yours-list button')][0].click()")
    it.until("calls.some(([name, rule]) => name === 'remove_rule' && rule === 'git push')")
    it.js("void ($('yours-text').value = 'a', $('yours-add').click())")
    it.until("$('yours-problem').textContent === 'Too short.' && $('yours-text').value === 'a'")
    it.js("void ($('yours-text').value = 'npm publish', $('yours-add').click())")
    it.until("$('yours-text').value === '' && $('yours-problem').textContent === ''")
    assert it.calls("add_rule")[-1][-1] == "npm publish"
