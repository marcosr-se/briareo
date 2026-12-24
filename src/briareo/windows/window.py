"""The window on Windows: its icons, its notifications, and what happens when it is closed.

Closing it only puts it away. It goes on in its icon by the clock, which brings it back and is
where Briareo is quit.
"""

from __future__ import annotations

import ctypes
import functools
import hashlib
import os
import sys
import threading
import uuid
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path

ICONS = Path(__file__).parent.parent / "web"
TITLE, TEXT = 63, 255  # what fits in a notification
# From <dwmapi.h>. The colours, as 0x00BBGGRR, are those of the page.
DARK, CAPTION, CAPTION_TEXT, BACKGROUND, FOREGROUND = 20, 35, 36, 0x0011130B, 0x00E4EDE9
# From <winuser.h>.
HIDE, SHOW, SHOW_MINIMIZED_WITHOUT_FOCUS, RESTORE = 0, 5, 7, 9
FLASH_STOP, FLASH_BUTTON, FLASH_UNTIL_SEEN = 0, 2, 12
ERROR_ALREADY_EXISTS, FOREVER, ANY_PROCESS = 183, 0xFFFFFFFF, 0xFFFFFFFF


class _Flash(ctypes.Structure):
    _fields_ = [("size", wintypes.UINT), ("window", wintypes.HWND), ("flags", wintypes.DWORD),
                ("times", wintypes.UINT), ("every", wintypes.DWORD)]


def say(problem: str) -> None:
    """Before there is a window."""
    ctypes.WinDLL("user32").MessageBoxW(None, ctypes.c_wchar_p(problem), ctypes.c_wchar_p("Briareo can't open"), wintypes.UINT(0x10))


def problem() -> str:
    """Why the page cannot be shown, or an empty string if it can.

    Without what Edge brings, pywebview would use Internet Explorer, which cannot show it.
    """
    # These could change which browser it is and how it runs.
    for name in [name for name in os.environ if name.upper().startswith("WEBVIEW2_")]:
        del os.environ[name]
    # PyInstaller looks for its parts in its folder, and what is opened from here would do so too.
    ctypes.WinDLL("kernel32").SetDllDirectoryW(None)
    try:
        from webview.platforms import winforms
    except Exception as error:  # .NET says it in its own ways
        return f"Windows did not load a part of it: {error}"
    if not winforms.is_chromium:
        return "It needs WebView2, from Microsoft, which comes with Windows 11. Install it from https://go.microsoft.com/fwlink/p/?LinkId=2124703 and open Briareo again."
    return ""


def another_is_open(folder: Path) -> bool:
    """Whether there is another Briareo with this folder. If there is, it comes to the front.

    If not, from now on this is the one that comes when another one starts.
    """
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateEventW.restype = wintypes.HANDLE
    kernel.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.SetEvent.argtypes = kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    name = hashlib.sha256(os.path.normcase(folder).encode("utf-8", "surrogatepass")).hexdigest()[:32]
    called = kernel.CreateEventW(None, False, False, f"Local\\Briareo-{name}")
    if not called:
        return False  # it opens all the same
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        ctypes.WinDLL("user32").AllowSetForegroundWindow(wintypes.DWORD(ANY_PROCESS))
        kernel.SetEvent(called)
        kernel.CloseHandle(called)
        return True

    def wait() -> None:
        while kernel.WaitForSingleObject(called, FOREVER) == 0:
            _in_the_window(_bring)

    threading.Thread(target=wait, daemon=True).start()
    return False


# --- The page ---------------------------------------------------------------

RENDERER_ENDED, BROWSER_ENDED = 1, 0  # CoreWebView2ProcessFailedKind


def keep_the_page(may_load_again: Callable[[list[float]], bool], lost: Callable[[], None]) -> None:
    """Load the page once, and nothing else in its place. It has to be done before the window exists.

    If the process that draws it ends, it is loaded again.
    """
    from webview.platforms.edgechromium import EdgeChrome
    from webview.platforms.winforms import BrowserView

    ready, loaded = EdgeChrome.on_webview_ready, EdgeChrome.on_navigation_completed

    def only_the_first(self, sender, args) -> None:
        args.Cancel = getattr(self, "loaded_once", False)
        self.loaded_once = True

    def only_once(self, sender, args) -> None:
        # Also what was not let in ends here, and doing it again would leave the page without answers.
        if not getattr(self, "told", False):
            self.told = True
            loaded(self, sender, args)
            self.webview.Focus()  # so that the keys work without a click first

    def fallen(self, sender, args) -> None:
        self.falls = getattr(self, "falls", [])
        kind = int(args.ProcessFailedKind)
        if kind == RENDERER_ENDED and may_load_again(self.falls):
            self.loaded_once = self.told = False
            sender.NavigateToString(self.html)
        elif kind in (RENDERER_ENDED, BROWSER_ENDED):
            lost()

    def never(self, sender, args) -> None:
        args.Cancel = True

    def no_other_window(self, sender, args) -> None:
        args.Handled = True

    def when_ready(self, sender, args) -> None:
        if args.IsSuccess:
            core = sender.CoreWebView2
            core.ProcessFailed += functools.partial(fallen, self)
            core.FrameNavigationStarting += functools.partial(never, self)
            core.Settings.IsZoomControlEnabled = core.Settings.IsPinchZoomEnabled = False
        ready(self, sender, args)
        if args.IsSuccess:
            sender.CoreWebView2.Settings.IsZoomControlEnabled = False  # that turns it on

    EdgeChrome.on_navigation_start = only_the_first
    EdgeChrome.on_navigation_completed = only_once
    EdgeChrome.on_new_window_request = no_other_window
    EdgeChrome.on_webview_ready = when_ready
    BrowserView.BrowserForm.is_dark_theme = lambda self: True
    BrowserView.BrowserForm.on_closing = _closing


# --- The window and its icon by the clock ------------------------------------

class _Shown:
    """What is on the screen. Only the thread of the window touches it."""

    form = None
    page = None  # the window, as pywebview knows it
    tray = None
    leaving = False
    said = False  # that it goes on by the clock


_it = _Shown()


def _in_the_window(what: Callable[[], None]) -> None:
    """Do it in the thread of the window, without waiting for it."""
    if _it.form is None:
        return
    from System import Action

    def safely() -> None:
        try:
            what()
        except Exception as error:  # out of here it would open an error dialog of .NET
            print(f"The window: {error}", file=sys.stderr) if sys.stderr else None

    try:
        _it.form.BeginInvoke(Action(safely))
    except Exception:
        pass  # it has just been closed


def _bring() -> None:
    _show(RESTORE if ctypes.WinDLL("user32").IsIconic(wintypes.HWND(_handle())) else SHOW)
    _it.form.Activate()


def _show(how: int) -> None:
    """Always asked to Windows, because .NET cannot show it without giving it the keys, and would not know of it."""
    ctypes.WinDLL("user32").ShowWindow(wintypes.HWND(_handle()), how)


def _visible() -> bool:
    return bool(ctypes.WinDLL("user32").IsWindowVisible(wintypes.HWND(_handle())))


def _quit() -> None:
    from System.Windows.Forms import DialogResult, MessageBox, MessageBoxButtons, MessageBoxIcon

    if _it.page.confirm_close:
        text = _it.page.localization["global.quitConfirmation"]
        if MessageBox.Show(text, "Briareo", MessageBoxButtons.OKCancel, MessageBoxIcon.Warning) != DialogResult.OK:
            return
    _it.leaving = True
    _it.form.Close()


def _closing(form, sender, args) -> None:
    """Only you closing the window puts it away. If Windows is shutting down, it lets it."""
    from System.Windows.Forms import CloseReason

    if args.CloseReason == CloseReason.UserClosing and not _it.leaving and _it.tray is not None:
        args.Cancel = True
        _show(HIDE)
        if not _it.said:
            _it.said = True
            _tell("Briareo is still open", "Click its icon by the clock to bring it back, or right-click it to quit.")


def outlive_the_window(window) -> None:
    def make() -> None:
        from System import EventHandler
        from System.Windows.Forms import ContextMenuStrip, MouseButtons, MouseEventHandler, NotifyIcon

        menu, tray = ContextMenuStrip(), NotifyIcon()
        menu.Items.Add("Open Briareo").Click += EventHandler(lambda *_: _bring())
        menu.Items.Add("Quit Briareo").Click += EventHandler(lambda *_: _quit())
        tray.Text, tray.Icon, tray.ContextMenuStrip = "Briareo", _icon("briareo.ico"), menu
        tray.MouseClick += MouseEventHandler(lambda _, args: _bring() if args.Button == MouseButtons.Left else None)
        tray.BalloonTipClicked += EventHandler(lambda *_: _bring())
        tray.Visible = True
        _it.tray = tray

    _it.form, _it.page = window.native, window
    _in_the_window(make)


def let_it_close() -> None:
    """The next time that the window is closed is for good."""
    _it.leaving = True


def leave() -> None:
    """Without this its icon would stay by the clock until the mouse went over it."""
    if _it.tray is not None:
        _it.tray.Visible = False


def dress(window) -> None:
    def change() -> None:
        for what, value in ((DARK, 1), (CAPTION, BACKGROUND), (CAPTION_TEXT, FOREGROUND)):
            value = ctypes.c_int(value)  # those that do not know the colours only ignore them
            ctypes.WinDLL("dwmapi").DwmSetWindowAttribute(wintypes.HWND(_handle()), wintypes.DWORD(what), ctypes.byref(value), wintypes.DWORD(4))

        # All of it has to be on the screen, also on a small one.
        form = _it.form
        place = Screen.FromControl(form).WorkingArea
        if form.Width > place.Width or form.Height > place.Height:
            form.MinimumSize = Size(min(form.MinimumSize.Width, place.Width), min(form.MinimumSize.Height, place.Height))
            form.Bounds = Rectangle.Intersect(Rectangle(place.X, place.Y, form.Width, form.Height), place)

    from System.Drawing import Rectangle, Size
    from System.Windows.Forms import Screen

    _it.form = window.native
    _in_the_window(change)


def _handle() -> int:
    return _it.form.Handle.ToInt64()


@functools.cache
def _icon(name: str):
    from System.Drawing import Icon

    return Icon(str(ICONS / name))


def notify(title: str, message: str) -> None:
    _in_the_window(lambda: _tell(title, message))


def _tell(title: str, message: str) -> None:
    from System.Windows.Forms import ToolTipIcon

    if _it.tray is not None:
        _it.tray.ShowBalloonTip(10_000, title[:TITLE], message[:TEXT] or " ", getattr(ToolTipIcon, "None"))


class Taskbar:
    """Its icons, with an orange head while something needs you."""

    def __init__(self) -> None:
        self._alert = False

    def show(self, alert: bool) -> None:
        def change() -> None:
            if alert == self._alert:
                return
            self._alert = alert
            icon = _icon("alert.ico" if alert else "briareo.ico")
            _it.form.Icon = icon
            if _it.tray is not None:
                _it.tray.Icon = icon
                _it.tray.Text = "Briareo: something needs you" if alert else "Briareo"
            _badge(_handle(), icon.Handle.ToInt64() if alert else 0)

        _in_the_window(change)

    def bounce(self, once: bool = False) -> None:
        """Flash its button until you open the window, or only once. If it was put away, it comes back to the bar."""
        def flash() -> None:
            if not _visible():
                _show(SHOW_MINIMIZED_WITHOUT_FOCUS)
                if self._alert:
                    _badge(_handle(), _icon("alert.ico").Handle.ToInt64())
            _flash(FLASH_BUTTON | (0 if once else FLASH_UNTIL_SEEN), 3 if once else 0)

        _in_the_window(flash)

    def settle(self) -> None:
        _in_the_window(lambda: _flash(FLASH_STOP, 0))


def _flash(flags: int, times: int) -> None:
    if ctypes.WinDLL("user32").GetForegroundWindow() == _handle() and flags:
        return  # you are already looking at it
    asked = _Flash(ctypes.sizeof(_Flash), _handle(), flags, times, 0)
    ctypes.WinDLL("user32").FlashWindowEx(ctypes.byref(asked))


def _badge(window: int, icon: int) -> bool:
    """A small icon over its button in the taskbar, or none with 0. Also with other icons than its own there."""
    ole, bar = ctypes.WinDLL("ole32"), ctypes.c_void_p()
    kind, list3 = (uuid.UUID(text).bytes_le for text in ("56FDF344-FD6D-11d0-958A-006097C9A090", "EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF"))
    if ole.CoCreateInstance(kind, None, 1, list3, ctypes.byref(bar)) or not bar:
        return False

    def method(place: int, *kinds: type) -> Callable[..., int]:
        table = ctypes.cast(bar, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *kinds)(table[place])

    try:  # the order of its methods in <shobjidl_core.h>
        return not method(3)(bar) and not method(18, wintypes.HWND, wintypes.HICON, wintypes.LPCWSTR)(
            bar, window, icon or None, "Something needs you" if icon else None)
    finally:
        method(2)(bar)


def screen_reader() -> bool:
    """Whether one has told Windows that it is there. Those that people install do."""
    there = wintypes.BOOL()
    ctypes.WinDLL("user32").SystemParametersInfoW(wintypes.UINT(0x46), wintypes.UINT(0), ctypes.byref(there), wintypes.UINT(0))  # SPI_GETSCREENREADER
    return bool(there.value)


def copy(text: str) -> None:
    from System.Windows.Forms import Clipboard

    _in_the_window(lambda: Clipboard.SetText(text))


def build() -> int:
    return sys.getwindowsversion().build
