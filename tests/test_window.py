import subprocess
import sys
from types import SimpleNamespace

import pytest

from briareo import window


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


def test_long_agent_names_are_cut(sent):
    api = SimpleNamespace(_dock=SimpleNamespace(show=lambda *args, **options: None))
    window.Api._alarm(api, 1, {"agent": "x" * 300, "why": "why"})
    assert sent[0][-2:] == ["x" * 80 + " wants to run something dangerous", "why"]
