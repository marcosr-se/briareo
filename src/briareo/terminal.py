"""Widget de Textual que pinta una PtySession y le envía el teclado."""

from __future__ import annotations

from rich.segment import Segment
from rich.style import Style
from textual import events
from textual.message import Message
from textual.strip import Strip
from textual.widget import Widget

from .pty_session import PtySession

PREFIX = "ctrl+b"

KEYS = {
    "enter": "\r", "tab": "\t", "shift+tab": "\x1b[Z", "escape": "\x1b",
    "backspace": "\x7f", "delete": "\x1b[3~", "insert": "\x1b[2~",
    "pageup": "\x1b[5~", "pagedown": "\x1b[6~", "shift+enter": "\x1b\r",
    "ctrl+left": "\x1b[1;5D", "ctrl+right": "\x1b[1;5C",
    "alt+left": "\x1bb", "alt+right": "\x1bf", "alt+backspace": "\x1b\x7f",
}
ARROWS = {"up": "A", "down": "B", "right": "C", "left": "D", "home": "H", "end": "F"}
APPLICATION_CURSOR = 1 << 5
BRACKETED_PASTE = 2004 << 5

_COLORS = {"brown": "yellow", "brightbrown": "bright_yellow"}


def key_bytes(key: str, character: str | None, application: bool = False) -> bytes:
    if key in KEYS:
        return KEYS[key].encode()
    if key in ARROWS:
        return ("\x1bO" if application else "\x1b[").encode() + ARROWS[key].encode()
    if character:
        return character.encode()
    if key.startswith("ctrl+") and len(key) == 6 and key[-1].isalpha():
        return bytes([ord(key[-1]) - 96])
    if key.startswith("alt+") and len(key) == 5:
        return b"\x1b" + key[-1].encode()
    return b""


def _color(name: str) -> str | None:
    if name == "default":
        return None
    if len(name) == 6 and all(c in "0123456789abcdefABCDEF" for c in name):
        return f"#{name}"
    if name.startswith("bright") and name not in _COLORS:
        return f"bright_{name[6:]}"
    return _COLORS.get(name, name)


_styles: dict[tuple, Style] = {}


def _style(char, cursor: bool) -> Style:
    key = (char.fg, char.bg, char.bold, char.italics, char.underscore,
           char.strikethrough, char.reverse != cursor)
    if key not in _styles:
        _styles[key] = Style(color=_color(key[0]), bgcolor=_color(key[1]), bold=key[2],
                             italic=key[3], underline=key[4], strike=key[5], reverse=key[6])
    return _styles[key]


class Terminal(Widget, can_focus=True):
    class Command(Message):
        """Tecla pulsada después del prefijo."""

        def __init__(self, key: str) -> None:
            super().__init__()
            self.key = key

    def __init__(self, session: PtySession, **kwargs) -> None:
        super().__init__(**kwargs)
        self.session = session
        self._prefix = False

    def on_resize(self, event: events.Resize) -> None:
        self.session.resize(event.size.width, event.size.height)
        self.refresh()

    def render_line(self, y: int) -> Strip:
        screen = self.session.screen
        if y >= screen.lines:
            return Strip.blank(self.size.width)
        row = screen.buffer[y]
        show_cursor = (self.has_focus and self.session.alive and not screen.cursor.hidden
                       and y == screen.cursor.y)
        segments, text, style = [], "", None
        for x in range(screen.columns):
            char = row[x]
            new = _style(char, show_cursor and x == screen.cursor.x)
            if new is not style and text:
                segments.append(Segment(text, style))
                text = ""
            style = new
            text += char.data
        segments.append(Segment(text, style))
        return Strip(segments).adjust_cell_length(self.size.width)

    def on_key(self, event: events.Key) -> None:
        event.stop()
        event.prevent_default()
        if self._prefix:
            self._prefix = False
            if event.key == PREFIX:
                self.session.write(b"\x02")
            else:
                self.post_message(self.Command(event.key))
            return
        if event.key == PREFIX:
            self._prefix = True
            return
        application = APPLICATION_CURSOR in self.session.screen.mode
        self.session.write(key_bytes(event.key, event.character, application))

    def on_paste(self, event: events.Paste) -> None:
        event.stop()
        data = event.text.replace("\x1b", "").replace("\r\n", "\r").replace("\n", "\r").encode()
        if BRACKETED_PASTE in self.session.screen.mode:
            data = b"\x1b[200~" + data + b"\x1b[201~"
        self.session.write(data)

    def on_mouse_scroll_up(self, event: events.MouseScrollUp) -> None:
        event.stop()
        self.session.screen.prev_page()
        self.refresh()

    def on_mouse_scroll_down(self, event: events.MouseScrollDown) -> None:
        event.stop()
        self.session.screen.next_page()
        self.refresh()
