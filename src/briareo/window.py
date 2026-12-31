"""The Briareo window: a web page inside a native window."""

from __future__ import annotations

import functools
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import webview
from webview.dom import _dnd_state as dropped_files

from . import VERSION, install, notices
from .agents import WATCHED
from .awake import Awake
from .events import ASKING, FAILED, FINISHED
from .files import write_file
from .hub import SYSTEM, Hub, default_log_dir
from .names import MAX_NAME, as_dropped
from .updates import PAGE as LAST_VERSION
from .updates import Updates

if sys.platform == "win32":
    from .windows import window as native

WEB = Path(__file__).parent / "web"
BACKGROUND = "#0B1311"
# Of the web, in plain letters and without a user, which could pass for the site.
ADDRESS = re.compile(r"https?://(?:[A-Za-z0-9._-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]{1,5})?(?:[/?#][!-~]*)?")
LONGEST_ADDRESS = 4000
MOST_FILES = 100  # dropped at once
# What a notification says when an agent waits for you and there is no danger in it.
WAITS = {
    ASKING: ("{} is waiting for you", "It asks for permission or has a question. Answer in its terminal."),
    FAILED: ("{} stopped because of an error", "Open it to see what happened."),
    FINISHED: ("{} has finished", "It is ready for your next message."),
}


def page(code: str, windows: int = 0) -> str:
    """The page, with the code that it has to say in all that it asks for. On Windows, with its version."""
    def read(name: str) -> str:
        text = (WEB / name).read_text(encoding="utf-8")
        # {{what it says on a Mac|what it says on Windows}}
        return text if "/" in name else re.sub(r"\{\{([^{}|]*)\|([^{}|]*)\}\}", r"\2" if windows else r"\1", text)

    html = read("index.html").replace("{{windows}}", str(windows)).replace("{{version}}", VERSION)
    html = html.replace("{{logo}}", read("logo.svg")).replace("{{alert}}", read("alert.svg"))
    html = html.replace("/*{{css}}*/", read("vendor/xterm.css") + read("style.css"))
    scripts = ";\n".join(read(name) for name in ("vendor/xterm.js", "vendor/addon-fit.js", "app.js", "panels.js", "send.js", "links.js"))
    return html.replace("/*{{js}}*/", scripts.replace("</script", "<\\/script")).replace("{{code}}", code)


def answer_to(api: Api, code: str) -> Callable[[object, object, object], object]:
    """The only function that a page can reach, which only answers to the page of Briareo.

    pywebview would let any page follow the attributes of an object that it is given, also the
    private ones, so it is never given the Api.
    """
    known = {name: getattr(api, name) for name, it in vars(Api).items() if callable(it) and not name.startswith("_")}

    def call(code_: object, name: object, args: object) -> object:
        if not isinstance(code_, str) or not secrets.compare_digest(code_.encode("utf-8", "replace"), code.encode()):
            return None
        if not isinstance(name, str) or name not in known or not isinstance(args, list):
            return None
        return known[name](*args)

    return call


def notify(title: str, message: str, agent: str = "") -> None:
    """A system notification, about an agent if it says its id. The texts travel as arguments, never as code."""
    texts = [re.sub(r"[\x00-\x1f\x7f-\x9f]", "", text) for text in (title, message)]
    if sys.platform == "win32":
        native.notify(*texts)
        return
    try:
        if sys.platform == "darwin" and notices.send(*texts, agent):
            return
    except Exception:
        pass  # better with the icon of another app than not at all
    script = "on run argv\ndisplay notification (item 2 of argv) with title (item 1 of argv)\nend run"
    # Everything after "--" is an argument, even if it looks like an option.
    subprocess.Popen(["/usr/bin/osascript", "-e", script, "--", *texts], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Dock:
    """The Dock icon: the colossus, with an orange head while something needs you."""

    def __init__(self) -> None:
        self._alert: bool | None = None
        self._requests: list[int] = []  # the bounces asked for, only used in the main thread

    def show(self, alert: bool) -> None:
        if sys.platform != "darwin":
            return
        import AppKit
        from PyObjCTools import AppHelper

        def change() -> None:
            app = AppKit.NSApplication.sharedApplication()
            if alert != self._alert:
                self._alert = alert
                path = WEB / ("dock-alert.png" if alert else "dock.png")
                app.setApplicationIconImage_(AppKit.NSImage.alloc().initWithContentsOfFile_(str(path)))

        AppHelper.callAfter(change)

    def bounce(self, once: bool = False) -> None:
        """Jump until you open the window, or only once."""
        if sys.platform != "darwin":
            return
        import AppKit
        from PyObjCTools import AppHelper

        kind = AppKit.NSInformationalRequest if once else AppKit.NSCriticalRequest
        AppHelper.callAfter(lambda: self._requests.append(
            AppKit.NSApplication.sharedApplication().requestUserAttention_(kind)))

    def settle(self) -> None:
        """Stop jumping. It runs after any bounce asked for before it."""
        if sys.platform != "darwin":
            return
        import AppKit
        from PyObjCTools import AppHelper

        def change() -> None:
            while self._requests:
                AppKit.NSApplication.sharedApplication().cancelUserAttentionRequest_(self._requests.pop())

        AppHelper.callAfter(change)


class Api:
    """What the page can ask for, except the names starting with _. See answer_to()."""

    def __init__(self, folders: list[Path]) -> None:
        self._folders = folders
        self._dock = native.Taskbar() if sys.platform == "win32" else Dock()
        self._hub = Hub(default_log_dir(), on_alarm=self._alarm, on_waiting=self._waiting,
                        on_usage=self._usage, on_busy=Awake().update)
        self._updates = Updates(lambda: self._hub.settings()["updates"], self._hub.tell_update, self._hub.log_dir)
        if version := install.went_back(self._hub.log_dir):
            self._updates.went_back(version)
        self._works = False  # whether the page has asked for something
        self._window: webview.Window | None = None
        self._last_folder = str(Path.home())

    def _alarm(self, pending: int, new: dict | None) -> None:
        self._dock.show(pending > 0)
        if new:
            self._interrupt(f"{new['agent'][:MAX_NAME]} wants to run something dangerous", new["why"], self._dock.bounce, new.get("of", ""))

    def _waiting(self, agent: str, reason: str, id: str = "") -> None:
        """An agent waits for you, with no danger in it. The Dock icon only changes for dangers.

        If it asks you something it is stopped, so the icon jumps once. If it has finished
        there is no hurry, and the notification is enough.
        """
        title, message = WAITS[reason]
        jump = (lambda: self._dock.bounce(once=True)) if reason == ASKING else (lambda: None)
        self._interrupt(title.format(agent[:MAX_NAME]), message, jump, id)

    def _usage(self, limit: str, level: int, resets: float) -> None:
        when = time.strftime("%H:%M" if resets - time.time() < 20 * 3600 else "%A, %H:%M", time.localtime(resets))
        what = {"session": "this session", "week": "this week"}[limit]
        self._interrupt(f"Claude: {level}% of {what} used", f"It resets at {when}." if limit == "session" else f"It resets {when}.", lambda: None)

    def _interrupt(self, title: str, message: str, jump: Callable[[], None], agent: str = "") -> None:
        """Call you from whatever you are doing. Everything that does so must go through here.

        Quiet stops it here and nowhere else: the icon and the window show the warning anyway.
        What is skipped is not kept for later.
        """
        if self._hub.quiet:
            return
        jump()
        notify(title, message, agent)

    def _clicked(self, agent: str) -> None:
        """You have clicked a notification: the window comes back, with its agent in front."""
        threading.Thread(target=self._window.show, daemon=True).start()  # it waits for the thread that is calling
        self._hub.show(agent)

    def _count(self) -> None:
        # Ask before quitting only if that would stop an agent.
        self._window.confirm_close = self._hub.running() > 0

    def snapshot(self) -> dict:
        folders, self._folders = self._folders, []
        for folder in folders:
            self._hub.open(folder)
        return self._hub.snapshot()

    def poll(self, page: int) -> list[dict] | None:
        messages = self._hub.poll(page)
        if not self._works:
            self._works = True
            try:  # the one that has just put this version here waits for it
                write_file(self._hub.log_dir / install.OPENED, VERSION)
            except OSError:
                pass
        self._count()
        return messages

    def output(self, page: int, agent_id: str) -> str | None:
        return self._hub.output(page, agent_id)

    def choose_folder(self) -> None:
        chosen = self._window.create_file_dialog(webview.FileDialog.FOLDER, directory=self._last_folder)
        if chosen:
            folder = Path(chosen[0])
            self._last_folder = str(folder.parent)
            self._hub.open(folder)

    def terminal(self) -> None:
        self._hub.open_terminal()

    def pick(self, choice_id: str, provider_id: str, command: str = "") -> None:
        self._hub.pick(choice_id, provider_id, command)

    def look_again(self, choice_id: str) -> None:
        self._hub.look_again(choice_id)

    def look_local(self, choice_id: str) -> None:
        self._hub.look_local(choice_id)

    # The page only says which agent, so it can neither open any address nor copy any text.
    def copy_install(self, provider_id: str) -> None:
        if one := next((one for one in WATCHED if one.id == provider_id), None):
            if sys.platform == "win32":
                native.copy(one.install)
                return
            import AppKit

            board = AppKit.NSPasteboard.generalPasteboard()
            board.clearContents()
            board.setString_forType_(one.install, AppKit.NSPasteboardTypeString)

    def website(self, provider_id: str) -> None:
        if one := next((one for one in WATCHED if one.id == provider_id), None):
            _browse(one.website)

    def open_link(self, address: str) -> bool:
        """One that you have seen whole and said yes to. The page has already written it as the browser reads it."""
        if not isinstance(address, str) or len(address) > LONGEST_ADDRESS or not ADDRESS.fullmatch(address):
            return False
        try:
            _browse(address)
        except Exception:
            return False
        return True

    def last_version(self) -> None:
        _browse(LAST_VERSION)

    def update(self) -> None:
        threading.Thread(target=self._updates.get, daemon=True).start()

    def cancel_update(self) -> None:
        self._updates.cancel()

    def restart(self) -> None:
        """Only does something if there is a new version ready to take the place of this one."""
        if self._updates.put():
            _end(self)

    def safe(self, choice_id: str, on: bool) -> None:
        self._hub.set_safe(choice_id, on)

    def choose(self, choice_id: str, how: str) -> None:
        self._hub.choose(choice_id, how)

    def rename(self, agent_id: str, name: str) -> None:
        self._hub.rename(agent_id, name)

    def add_rule(self, text: str) -> str:
        return self._hub.add_rule(text)

    def remove_rule(self, rule: str) -> None:
        self._hub.remove_rule(rule)

    def resume(self, offer_id: str) -> None:
        self._hub.resume(offer_id)

    def forget(self, offer_id: str) -> None:
        self._hub.forget(offer_id)

    def dismiss(self) -> None:
        self._hub.dismiss()

    def quiet(self, on: bool) -> None:
        self._hub.set_quiet(on is True)
        if on is True:
            self._dock.settle()

    def set(self, name: str, value: object) -> None:
        self._hub.set(name, value)
        if name == "updates" and value is True:
            threading.Thread(target=self._updates.look, daemon=True).start()

    def arrange(self, layout: dict, agent_ids: list[str]) -> None:
        self._hub.arrange(layout, agent_ids)

    def screen_reader(self) -> bool:
        """Whether something reads aloud what is on the screen."""
        if sys.platform == "win32":
            return native.screen_reader()
        import AppKit

        return bool(AppKit.NSWorkspace.sharedWorkspace().isVoiceOverEnabled())

    def history(self) -> int:
        return self._hub.history()

    def stopped(self) -> list[dict]:
        return self._hub.stopped()

    def changes(self, agent_id: str) -> dict | None:
        return self._hub.changes(agent_id)

    def changed_lines(self, agent_id: str, key: str, number: int) -> dict | None:
        return self._hub.changed_lines(agent_id, key, number)

    def mark_harmless(self, id: str, harmless: bool) -> bool:
        return self._hub.mark_harmless(id, harmless)

    def delete_history(self) -> int:
        return self._hub.delete_history()

    def start(self, agent_id: str, cols: int, rows: int) -> None:
        self._hub.start(agent_id, int(cols), int(rows))
        self._count()

    def write(self, agent_id: str, text: str) -> None:
        self._hub.write(agent_id, text)

    def quote(self, agent_id: str, text: str) -> str:
        return self._hub.quote(agent_id, text) if isinstance(text, str) else ""

    def hand_over(self, from_id: str, to_id: str, text: str, note: str) -> str:
        if not isinstance(text, str) or not isinstance(note, str):
            return "There is nothing to send."
        return self._hub.hand_over(from_id, to_id, text, note)

    def dropped(self) -> str:
        """What to write in a terminal for the files that you have just dropped on it. A web page is never told where they are."""
        paths, dropped_files["paths"] = dropped_files["paths"], []
        paths = [path.rstrip("/") or path for _, path in paths[:MOST_FILES]]
        return "".join(f"{one} " for one in map(as_dropped, paths) if one)

    def resize(self, agent_id: str, cols: int, rows: int) -> None:
        self._hub.resize(agent_id, int(cols), int(rows))

    def look(self, agent_ids: list[str]) -> None:
        self._hub.look([id for id in agent_ids if isinstance(id, str)] if isinstance(agent_ids, list) else [])

    def decide(self, agent_id: str, tool_use_id: str, allow: bool) -> None:
        self._hub.decide(agent_id, tool_use_id, allow is True)

    def reopen(self, agent_id: str) -> None:
        self._hub.reopen(agent_id)

    def close(self, agent_id: str, keep: bool = True) -> None:
        self._hub.close(agent_id, keep is not False)


def _end(api: Api) -> None:
    """Quit without asking, as you have already said so."""
    def by_force() -> None:
        time.sleep(15)
        api._hub.close_all()
        os._exit(0)

    threading.Thread(target=by_force, daemon=True).start()
    api._hub.close_all()
    if sys.platform == "win32":
        native.let_it_close()
    api._window.destroy()


def _browse(address: str) -> None:
    if sys.platform == "win32":
        os.startfile(address)
        return
    import AppKit

    AppKit.NSWorkspace.sharedWorkspace().openURL_(AppKit.NSURL.URLWithString_(address))


def _tab_everywhere(view) -> None:
    """Without it, Tab skips the buttons on a Mac that has not been told otherwise, and those of a dangerous command too."""
    view.configuration().preferences().setTabFocusesLinks_(True)


def _dress(window: webview.Window) -> None:
    """Make the title bar blend in with the page."""
    if sys.platform == "win32":
        native.dress(window)
    if sys.platform != "darwin":
        return
    import AppKit
    from PyObjCTools import AppHelper

    def change() -> None:
        from webview.platforms.cocoa import BrowserView

        _tab_everywhere(BrowserView.instances[window.uid].webview)
        native = window.native
        native.setAppearance_(AppKit.NSAppearance.appearanceNamed_(AppKit.NSAppearanceNameDarkAqua))
        native.setTitlebarAppearsTransparent_(True)
        native.setTitleVisibility_(AppKit.NSWindowTitleHidden)
        native.setBackgroundColor_(AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(11 / 255, 19 / 255, 17 / 255, 1))

    AppHelper.callAfter(change)


def _outlive_the_window(window: webview.Window) -> None:
    """Closing the window only puts it away, and the Dock icon brings it back. Quitting is ⌘Q.

    The page goes on living in it, so it comes back as it was.
    """
    if sys.platform == "win32":
        native.outlive_the_window(window)
    if sys.platform != "darwin":
        return
    from PyObjCTools import AppHelper

    def change() -> None:
        import AppKit

        when_closed, when_reopened = _delegates()
        app, native = AppKit.NSApplication.sharedApplication(), window.native
        delegates = when_closed.alloc().init(), when_reopened.alloc().init()
        for delegate in delegates:
            delegate.page = window
        # Without a window macOS would slow Briareo down, and the warnings with it. The Mac can still sleep.
        awake = AppKit.NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
            AppKit.NSActivityUserInitiatedAllowingIdleSystemSleep, "Watching agents")
        _kept.extend((*delegates, awake))
        native.setDelegate_(delegates[0])
        app.setDelegate_(delegates[1])

    AppHelper.callAfter(change)


_kept: list = []  # macOS does not keep its delegates alive


@functools.cache
def _delegates() -> tuple[type, type]:
    import AppKit
    import objc
    from webview.platforms.cocoa import BrowserView

    class BriareoWindowDelegate(BrowserView.WindowDelegate):
        def windowShouldClose_(self, native):
            self.leaving = bool(native.styleMask() & AppKit.NSWindowStyleMaskFullScreen)
            if self.leaving:
                native.toggleFullScreen_(None)  # hidden before it ends, it would leave an empty space
            else:
                self.page.hide()
            return False

        def windowDidExitFullScreen_(self, notification):
            objc.super(BriareoWindowDelegate, self).windowDidExitFullScreen_(notification)
            if getattr(self, "leaving", False):
                self.leaving = False
                self.page.hide()

    class BriareoAppDelegate(BrowserView.AppDelegate):
        def applicationShouldHandleReopen_hasVisibleWindows_(self, app, visible):
            if not visible:
                self.page.show()
            return bool(visible)

    return BriareoWindowDelegate, BriareoAppDelegate


def _keep_the_page(html: str = "") -> None:
    """Load the page once, and nothing else in its place: not a link, a dropped file or a reload.

    Another page would have the same way to talk to Briareo. It has to be done before the
    window exists, because its page starts to load at once. If the system ends the process that
    draws it, it is loaded again: the agents have gone on, and it asks for all that there is.
    """
    dropped_files["num_listeners"] = 1  # so that pywebview notes where they are
    if sys.platform == "win32":
        native.keep_the_page(may_load_again, lambda: _kept_page["lost"]())
    if sys.platform != "darwin":
        return
    from webview.platforms.cocoa import BrowserView

    _kept_page["html"] = html
    BrowserView.BrowserDelegate = _page_keeper()


_kept_page = {"html": "", "lost": lambda: None}


def _lost(api: Api) -> None:
    """The page is not coming back, so nothing of what it had is in sight any more."""
    def say() -> None:
        api._hub.look([])
        notify("Briareo can't show its window", "Your agents go on until you quit Briareo. Quit it and open it again to go on with their conversations.")

    threading.Thread(target=say, daemon=True).start()  # who calls is the window itself


def may_load_again(times: list[float]) -> bool:
    """Not for ever: if it fails as soon as it is loaded, doing it again would only waste the battery."""
    now = time.monotonic()
    times[:] = [one for one in times if now - one < 60] + [now]
    return len(times) <= 3


@functools.cache
def _page_keeper() -> type:
    import WebKit
    from webview.platforms.cocoa import BrowserView

    class BriareoPageKeeper(BrowserView.BrowserDelegate):
        def webView_decidePolicyForNavigationAction_decisionHandler_(self, view, action, answer):
            first = not getattr(self, "loaded", False) and str(action.request().URL()) == "about:blank"
            self.loaded = True
            answer(WebKit.WKNavigationActionPolicyAllow if first else WebKit.WKNavigationActionPolicyCancel)

        def webViewWebContentProcessDidTerminate_(self, view):
            self.falls = getattr(self, "falls", [])
            if may_load_again(self.falls):
                self.loaded = False
                view.loadHTMLString_baseURL_(_kept_page["html"], None)
            else:
                _kept_page["lost"]()

        def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(self, view, config, action, features):
            return None

    return BriareoPageKeeper


def _say(problem: str) -> None:
    """Before there is a window, or a Dock icon that goes away without a word would be all you see."""
    if sys.platform == "win32":
        native.say(problem)
        return
    import AppKit

    AppKit.NSApplication.sharedApplication().setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
    alert = AppKit.NSAlert.alloc().init()
    alert.setMessageText_("Briareo can't open")
    alert.setInformativeText_(problem)
    alert.runModal()


def run(folders: list[Path], after_start=None) -> None:
    if sys.platform == "win32":
        if problem := native.problem():
            _say(problem)
            sys.exit(1)
        # With a folder, it is another one that you have asked for.
        if not folders and native.another_is_open(default_log_dir()):
            return
    try:
        api = Api(folders)
    except OSError as error:
        _say(f"Briareo needs to keep its files in {default_log_dir()}, and {SYSTEM} did not allow it: {error.strerror or error}.")
        sys.exit(1)
    code = secrets.token_urlsafe(32)
    webview.settings["ALLOW_FILE_URLS"] = False
    html = page(code, native.build() if sys.platform == "win32" else 0)
    _keep_the_page(html)
    window = webview.create_window(
        "Briareo", html=html, width=1240, height=780, min_size=(720, 460),
        background_color=BACKGROUND, text_select=True,
        localization={"global.quitConfirmation": "Quit Briareo? Running agents will stop.",
                      "global.quit": "Quit", "global.cancel": "Cancel"},
    )
    window.expose(answer_to(api, code))
    api._window = window
    _kept_page["lost"] = lambda: _lost(api)
    window.events.shown += lambda: (_dress(window), _outlive_the_window(window), api._dock.show(False))
    window.events.closed += api._hub.close_all
    if sys.platform == "darwin":
        window.events.shown += lambda: notices.listen(api._clicked)
    if getattr(sys, "frozen", False):  # whoever runs it from its code already has a way to know
        api._updates.start()
    icon = {"icon": str(WEB / "briareo.ico")} if sys.platform == "win32" else {}
    webview.start(after_start, (window, api) if after_start else None, **icon)
    if sys.platform == "win32":
        native.leave()
    # A thread that was handing something to the page never hears back from it, and Python
    # would wait for that thread for ever before ending.
    api._hub.close_all()
    os._exit(0)
