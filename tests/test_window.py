import hashlib
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from webview.event import Event

from briareo import window
from briareo.events import ASKING, FINISHED


@pytest.fixture(autouse=True)
def nothing_is_said_on_screen(monkeypatch):
    """A real alert would wait for somebody to close it, and the tests with it."""
    def say(problem):
        raise AssertionError(problem)

    monkeypatch.setattr(window, "_say", say)


@pytest.fixture
def sent(monkeypatch):
    """The commands that notify would have run. Nothing is shown on screen."""
    commands = []
    monkeypatch.setattr(window, "subprocess", SimpleNamespace(
        DEVNULL=subprocess.DEVNULL, Popen=lambda argv, **options: commands.append(argv)))
    return commands


@pytest.mark.skipif(sys.platform != "darwin", reason="osascript only exists on macOS")
def test_notification_texts_are_only_texts(sent):
    window.notify("-e title", "--")
    command = sent[0]
    # The same command, with a script that returns its arguments instead of showing them.
    command[command.index("-e") + 1] = 'on run argv\nreturn (item 1 of argv) & "|" & (item 2 of argv)\nend run'
    assert subprocess.run(command, capture_output=True, text=True).stdout == "-e title|--\n"


def test_notification_drops_control_characters(sent):
    window.notify("a\x00\x1b[2J\nb\x7f\x9fñ 🚀", "why\r")
    assert sent[0][-2:] == ["a[2Jbñ 🚀", "why"]


NEW = {"agent": "a", "why": "why"}


@pytest.fixture
def noted_api(tmp_path, monkeypatch):
    """The real Api with a Dock that only notes what it is asked."""
    dock = []
    monkeypatch.setattr(window, "default_log_dir", lambda: tmp_path)
    monkeypatch.setattr(window, "Dock", lambda: SimpleNamespace(
        show=lambda alert: dock.append(("show", alert)), bounce=lambda once=False: dock.append("hop" if once else "bounce"),
        settle=lambda: dock.append("settle")))
    api = window.Api([])
    yield api, dock
    api._hub.close_all()


def test_long_agent_names_are_cut(noted_api, sent):
    api, _ = noted_api
    api._alarm(1, NEW | {"agent": "x" * 300})
    assert sent[0][-2:] == ["x" * 80 + " wants to run something dangerous", "why"]


def test_in_quiet_a_warning_only_changes_the_icon(noted_api, sent):
    api, dock = noted_api
    api.quiet(True)
    api._alarm(1, NEW)
    api._alarm(0, None)
    assert dock == ["settle", ("show", True), ("show", False)] and sent == []


def test_leaving_quiet_only_calls_you_for_what_comes_next(noted_api, sent):
    api, dock = noted_api
    api.quiet(True)
    api._alarm(1, NEW)
    dock.clear()
    api.quiet(False)
    api._alarm(1, None)
    assert dock == [("show", True)] and sent == []
    api._alarm(2, NEW)
    assert dock == [("show", True), ("show", True), "bounce"] and len(sent) == 1


@pytest.mark.parametrize("value", [None, 1, "true", "", [], {}])
def test_only_true_turns_quiet_on(noted_api, value):
    api, dock = noted_api
    api.quiet(value)
    assert api.snapshot()["quiet"] is False and dock == []


@pytest.mark.skipif(sys.platform != "darwin", reason="there is only a Dock on macOS")
def test_turning_quiet_on_stops_the_icon_that_is_jumping(monkeypatch):
    import AppKit
    from PyObjCTools import AppHelper
    calls, later = [], []
    app = SimpleNamespace(requestUserAttention_=lambda kind: calls.append(kind) or len(calls),
                          cancelUserAttentionRequest_=lambda request: calls.append(f"cancel {request}"))
    monkeypatch.setattr(AppKit, "NSApplication", SimpleNamespace(sharedApplication=lambda: app))
    monkeypatch.setattr(AppHelper, "callAfter", later.append)
    dock = window.Dock()
    dock.bounce()
    dock.bounce(once=True)
    dock.settle()
    dock.settle()
    for change in later:
        change()
    assert calls == [AppKit.NSCriticalRequest, AppKit.NSInformationalRequest, "cancel 2", "cancel 1"]


@pytest.mark.parametrize("reason, jumps, title", [
    (ASKING, ["hop"], " is waiting for you"), (FINISHED, [], " has finished")])
def test_an_agent_that_waits_does_not_call_like_a_warning(noted_api, sent, reason, jumps, title):
    api, dock = noted_api
    api._waiting("x" * 300, reason)
    assert dock == jumps and sent[0][-2] == "x" * 80 + title
    api.quiet(True)
    dock.clear()
    api._waiting("a", reason)
    assert dock == [] and len(sent) == 1


@pytest.mark.parametrize("value, seen", [
    (["a", "b"], {"a", "b"}), ([], set()), (None, set()), ("a", set()), (1, set()), (True, set()), ({"a": 1}, set()), ([1, None, ["a"], "a"], {"a"}),
])
def test_only_ids_are_agents_in_sight(noted_api, value, seen):
    api, _ = noted_api
    api.look(value)
    assert api._hub.viewed == seen


def test_the_app_ends_whatever_was_left_waiting(monkeypatch, tmp_path):
    done = []
    events = SimpleNamespace(shown=Event(None), closed=Event(None))
    monkeypatch.setattr(window, "default_log_dir", lambda: tmp_path)
    monkeypatch.setattr(window.webview, "create_window", lambda *args, **options: SimpleNamespace(events=events, expose=lambda function: None))
    monkeypatch.setattr(window.webview, "start", lambda *args: done.append("window closed"))
    monkeypatch.setattr(window.Hub, "close_all", lambda hub: done.append("agents closed"))
    monkeypatch.setattr(window.os, "_exit", done.append)
    window.run([])
    assert done == ["window closed", "agents closed", 0]


def test_only_the_page_with_the_code_is_answered(noted_api):
    api, _ = noted_api
    done = []
    api._hub.write = lambda *args: done.append(args)
    call = window.answer_to(api, "the code")
    call("the code", "write", ["1", "ls"])
    assert done == [("1", "ls")] and call("the code", "snapshot", [])["agents"] == []
    for code in ("", "the cod", "the code ", "códe", None, True, 1, ["the code"], {}):
        assert call(code, "write", ["1", "ls"]) is None and call(code, "snapshot", []) is None
    assert len(done) == 1


@pytest.mark.parametrize("name", ["_hub", "_hub.write", "_count", "__init__", "__class__", "write.__globals__", "nothing", "", None, 1, ["write"]])
def test_the_page_reaches_nothing_but_what_it_can_ask_for(noted_api, name):
    call = window.answer_to(noted_api[0], "the code")
    assert call("the code", name, []) is None


def test_every_page_has_its_own_code():
    assert '"one"' in window.page("one") and "{{code}}" not in window.page("one")
    assert window.page("one").replace("one", "two") == window.page("two").replace("one", "two")


def test_pywebview_only_sees_the_function_that_asks_for_the_code(monkeypatch, tmp_path):
    given, exposed = {}, []
    events = SimpleNamespace(shown=Event(None), closed=Event(None))
    monkeypatch.setattr(window, "default_log_dir", lambda: tmp_path)
    monkeypatch.setattr(window.webview, "create_window", lambda *args, **options: given.update(options) or SimpleNamespace(events=events, expose=exposed.append))
    monkeypatch.setattr(window.webview, "start", lambda *args: None)
    monkeypatch.setattr(window.os, "_exit", lambda code: None)
    window.run([])
    assert "js_api" not in given and [one.__name__ for one in exposed] == ["call"]
    assert window.webview.settings["ALLOW_FILE_URLS"] is False


def open_both(api):
    """Pick an agent for each of the two folders given at the start."""
    places = api._folders[0] / "bin"
    places.mkdir()
    (places / "claude").touch(0o755)
    api._hub._env = {"PATH": f"{places}:/usr/bin:/bin"}
    for choice in api.snapshot()["choices"]:
        assert api._hub.agents == {} or choice["others"] is None
        api.pick(choice["id"], "claude")
    return api.snapshot()


def test_a_folder_given_twice_is_not_opened_twice_without_asking(noted_api, tmp_path):
    api, _ = noted_api
    api._folders = [tmp_path, tmp_path]
    snapshot = open_both(api)
    assert len(snapshot["agents"]) == 1 and len(snapshot["choices"]) == 1
    assert api.snapshot()["choices"] == snapshot["choices"]


@pytest.mark.parametrize("how", ["", "COPY", None, True, ["same"], {}])
def test_only_a_known_answer_opens_a_folder(noted_api, tmp_path, how):
    api, _ = noted_api
    api._folders = [tmp_path, tmp_path]
    api.choose(open_both(api)["choices"][0]["id"], how)
    snapshot = api.snapshot()
    assert len(snapshot["agents"]) == 1 and len(snapshot["choices"]) == 1


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS")
@pytest.mark.parametrize("full_screen", [False, True])
def test_the_red_button_only_puts_the_window_away(monkeypatch, full_screen):
    import AppKit
    from webview.platforms.cocoa import BrowserView

    done = []
    monkeypatch.setattr(BrowserView, "should_close", lambda window: done.append("asked to quit"))
    monkeypatch.setattr(BrowserView, "get_instance", lambda *args: None)
    closed = window._delegates()[0].alloc().init()
    closed.page = SimpleNamespace(hide=lambda: done.append("hidden"))
    native = SimpleNamespace(styleMask=lambda: AppKit.NSWindowStyleMaskFullScreen if full_screen else 0,
                             toggleFullScreen_=lambda sender: done.append("leaving full screen"))
    assert not closed.windowShouldClose_(native)
    assert done == (["leaving full screen"] if full_screen else ["hidden"])
    note = AppKit.NSNotification.notificationWithName_object_("x", None)
    closed.windowDidExitFullScreen_(note)
    closed.windowDidExitFullScreen_(note)  # you leave it yourself another time
    assert done.count("hidden") == 1


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS")
def test_the_dock_icon_brings_the_window_back():
    done = []
    app = window._delegates()[1].alloc().init()
    app.page = SimpleNamespace(show=lambda: done.append("shown"))
    app.applicationShouldHandleReopen_hasVisibleWindows_(None, True)
    assert done == []
    app.applicationShouldHandleReopen_hasVisibleWindows_(None, False)
    assert done == ["shown"]


def test_a_usage_warning_says_how_much_and_until_when(noted_api, sent):
    api, dock = noted_api
    api._usage("session", 80, window.time.time() + 3600)
    assert sent[0][-2] == "Claude: 80% of this session used" and sent[0][-1].startswith("It resets at ") and dock == []
    api.quiet(True)
    api._usage("week", 95, window.time.time() + 3600)
    assert len(sent) == 1


def test_the_files_of_others_are_those_that_were_checked():
    vendor = window.WEB / "vendor"
    said = dict(reversed(line.split("  ")) for line in (vendor / "SOURCES").read_text().splitlines() if "  " in line)
    assert said == {file.name: hashlib.sha256(file.read_bytes()).hexdigest() for file in vendor.iterdir() if file.name != "SOURCES"}


def test_the_page_can_only_copy_and_open_what_briareo_knows(noted_api, monkeypatch):
    opened, copied = [], []

    class Workspace:
        openURL_ = staticmethod(lambda url: opened.append(str(url)))

    class Board:
        clearContents = staticmethod(lambda: None)
        setString_forType_ = staticmethod(lambda text, kind: copied.append(text))

    import AppKit
    monkeypatch.setattr(AppKit, "NSWorkspace", type("W", (), {"sharedWorkspace": staticmethod(Workspace)}))
    monkeypatch.setattr(AppKit, "NSPasteboard", type("P", (), {"generalPasteboard": staticmethod(Board)}))
    for id in ("claude", "opencode", "https://x.dev", None, ["claude"]):
        noted_api[0].copy_install(id)
        noted_api[0].website(id)
    assert opened == ["https://code.claude.com/docs", "https://opencode.ai"]
    assert copied == ["curl -fsSL https://claude.ai/install.sh | bash", "curl -fsSL https://opencode.ai/v2/install | bash"]


@pytest.mark.parametrize("address, opens", [
    *((one, True) for one in ("https://a.dev", "http://localhost:3000/x?y=%20z#w", "https://xn--pple-43d.com/", "http://[::1]:80/", "https://a.dev/@me")),
    *((one, False) for one in ("file:///etc/passwd", "javascript:alert(1)", "https://a.dev@b.dev/", "https://a.dev/ x", "https://a.dev/\n", "https://\u0430.dev/",
                               "https://", "HTTPS://a.dev", " https://a.dev", "-a", "https://a.dev/" + "x" * 5000, "", None, ["https://a.dev"]))])
def test_only_addresses_of_the_web_are_opened(noted_api, monkeypatch, address, opens):
    opened = []
    monkeypatch.setattr(window, "_browse", opened.append)
    assert noted_api[0].open_link(address) is opens and opened == ([address] if opens else [])


def test_it_says_when_a_link_could_not_be_opened(noted_api, monkeypatch):
    monkeypatch.setattr(window, "_browse", lambda address: 1 / 0)
    assert noted_api[0].open_link("https://a.dev") is False


def test_without_a_place_for_its_files_it_says_so_and_ends(monkeypatch):
    def refuse(*args, **options):
        raise PermissionError(13, "Permission denied")

    said = []
    monkeypatch.setattr(window, "Hub", refuse)
    monkeypatch.setattr(window, "_say", said.append)
    with pytest.raises(SystemExit):
        window.run([])
    assert len(said) == 1 and "Permission denied" in said[0]


def test_it_says_so_if_the_page_cannot_come_back(noted_api, sent):
    window._lost(noted_api[0])
    end = time.monotonic() + 5
    while not sent and time.monotonic() < end:
        time.sleep(0.01)
    assert "can't show its window" in str(sent)


def test_new_versions_are_looked_for_when_you_ask_for_it(noted_api, monkeypatch):
    looked = threading.Event()
    monkeypatch.setattr(noted_api[0]._updates, "look", looked.set)
    noted_api[0].set("updates", False)
    noted_api[0].set("updates", "yes")
    assert not looked.wait(0.1)
    noted_api[0].set("updates", True)
    assert looked.wait(5)


def test_the_files_dropped_are_told_once(noted_api, monkeypatch):
    monkeypatch.setitem(window.dropped_files, "paths", [("b", "/a/b c"), ("bad", "/a/b\x1b"), ("folder", "/a/folder/"), ("", "/")])
    space = '"/a/b c"' if sys.platform == "win32" else "/a/b\\ c"
    assert noted_api[0].dropped() == f"{space} /a/folder / "
    assert noted_api[0].dropped() == ""


def test_it_only_ends_if_the_new_version_is_ready(noted_api, monkeypatch):
    api, ended = noted_api[0], []
    api._window = SimpleNamespace(destroy=lambda: ended.append(True))
    monkeypatch.setattr(window.time, "sleep", lambda seconds: threading.Event().wait())
    api.restart()
    assert not ended
    monkeypatch.setattr(api._updates, "put", lambda: True)
    api.restart()
    assert ended == [True]


def test_it_says_that_it_works_once_the_page_asks(noted_api, tmp_path):
    api = noted_api[0]
    api._window = SimpleNamespace(confirm_close=False)
    page = api.snapshot()["page"]
    assert window.install.said_open(tmp_path) == ""
    api.poll(page - 1)
    assert window.install.said_open(tmp_path) == window.VERSION


def test_a_version_that_did_not_work_is_told_the_next_time(tmp_path, monkeypatch):
    monkeypatch.setattr(window, "default_log_dir", lambda: tmp_path)
    (tmp_path / "went-back").write_text("9.8.7")
    api = window.Api([])
    assert api.snapshot()["update"]["stage"] == "problem" and "9.8.7" in api.snapshot()["update"]["text"]
    api._hub.close_all()


def test_a_notification_says_which_agent_it_is_about(noted_api, monkeypatch):
    api, _ = noted_api
    told = []
    monkeypatch.setattr(window, "notify", lambda title, message, agent="": told.append(agent))
    api._alarm(1, NEW | {"of": "one"})
    api._waiting("a", ASKING, "two")
    assert told == ["one", "two"]


@pytest.mark.skipif(sys.platform != "darwin", reason="only macOS has them")
def test_from_its_code_notifications_go_out_another_way(sent):
    from briareo import notices
    assert notices.send("a", "b") is False and sent == []
    notices.listen(lambda agent: None)


@pytest.mark.skipif(sys.platform != "darwin", reason="only macOS has them")
@pytest.mark.parametrize("said, asked, shown, taken", [("unknown", 1, 0, False), ("yes", 0, 1, True), ("no", 0, 0, True)])
def test_your_answer_to_the_notifications_counts(monkeypatch, said, asked, shown, taken):
    import UserNotifications as system
    from briareo import notices
    status = {"unknown": system.UNAuthorizationStatusNotDetermined, "yes": system.UNAuthorizationStatusAuthorized, "no": system.UNAuthorizationStatusDenied}[said]
    asks, requests = [], []
    center = SimpleNamespace(
        getNotificationSettingsWithCompletionHandler_=lambda answer: answer(SimpleNamespace(authorizationStatus=lambda: status)),
        requestAuthorizationWithOptions_completionHandler_=lambda options, answer: asks.append(options),
        addNotificationRequest_withCompletionHandler_=lambda request, answer: requests.append(request))
    monkeypatch.setattr(notices, "_center", lambda: center)
    monkeypatch.setattr(notices, "_seen", {"yes": False, "no": False})
    assert notices.send("title", "why", "an id") is taken
    assert (len(asks), len(requests)) == (asked, shown)
    if requests:
        content = requests[0].content()
        assert (content.title(), content.body(), content.userInfo()["agent"]) == ("title", "why", "an id")


@pytest.mark.skipif(sys.platform != "darwin", reason="only macOS has them")
def test_clicking_a_notification_says_its_agent():
    from briareo import notices
    listener, clicked, done = notices._listener().alloc().init(), [], []
    listener.clicked = clicked.append
    content = SimpleNamespace(userInfo=lambda: {"agent": "an id"})
    response = SimpleNamespace(notification=lambda: SimpleNamespace(request=lambda: SimpleNamespace(content=lambda: content)))
    type(listener).userNotificationCenter_didReceiveNotificationResponse_withCompletionHandler_.callable(listener, None, response, lambda: done.append(1))
    assert clicked == ["an id"] and done == [1]
