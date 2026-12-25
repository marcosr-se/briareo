import sys
from types import SimpleNamespace

import pytest

from briareo import presence


@pytest.mark.skipif(sys.platform != "darwin", reason="each system says it in its own way")
@pytest.mark.parametrize("session, screens, away", [
    ({}, [False], False), ({}, [True], True), ({}, [True, False], False), ({}, [], True),
    ({"CGSSessionScreenIsLocked": 1}, [False], True), (None, [True], False),
])
def test_away_is_locked_or_without_a_screen_that_is_on(monkeypatch, session, screens, away):
    monkeypatch.setitem(sys.modules, "Quartz", SimpleNamespace(
        CGSessionCopyCurrentDictionary=lambda: session, CGGetActiveDisplayList=lambda most, _, __: (0, range(len(screens)), len(screens)),
        CGDisplayIsAsleep=lambda screen: screens[screen]))
    assert presence.away() is away


def test_it_can_be_asked_here():
    assert presence.away() in (True, False)


def test_what_is_not_known_is_not_away(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert presence.away() is False


@pytest.mark.skipif(sys.platform != "win32", reason="only there")
def test_windows_says_whether_it_is_locked():
    from briareo.windows import session
    assert session.locked() in (True, False)
