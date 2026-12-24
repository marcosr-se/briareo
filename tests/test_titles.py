"""The title that an agent gives to its terminal, which is what its conversation is about."""

import pytest

from briareo.agents import CLAUDE, CODEX, OPENCODE
from briareo.titles import Titles

ONE = "\x1b]0;✳ Fix the login\x07".encode()


@pytest.mark.parametrize("data, title", [
    (ONE, "✳ Fix the login"), (b"hello", None), (b"", None), (b"\x1b]2;a;b\x1b\\", "a;b"), (b"\x1b]0;\x07", ""),
    (ONE + b"text\x1b]0;last\x07more", "last"), (b"\x1b]8;;https://a.b\x07\x1b]7501;title=x\x07", None),
    (b"\x1b]0;half\x1b[0m\x1b]0;whole\x07", "whole"), (b"\x1b]0;" + b"x" * 5000 + b"\x07", None), (b"\x1b]0;\xff\x07", "\N{REPLACEMENT CHARACTER}")])
def test_the_last_title_is_found(data, title):
    assert Titles().put(data) == title


@pytest.mark.parametrize("end", [b"\x07", b"\x1b\\"])
def test_a_title_can_come_in_pieces(end):
    data = b"before" + ONE[:-1] + end + b"after"
    for at in range(len(data)):
        titles = Titles()
        assert [one for one in (titles.put(data[:at]), titles.put(data[at:])) if one is not None] == ["✳ Fix the login"]
    titles = Titles()
    assert [one for byte in data if (one := titles.put(bytes([byte]))) is not None] == ["✳ Fix the login"]


def test_one_that_never_ends_takes_no_room():
    titles = Titles()
    for _ in range(100):
        assert titles.put(b"\x1b]0;" + b"x" * 700) is None
    assert len(titles._half) < 3000
    assert titles.put(b"\x07" + ONE) == "✳ Fix the login"


@pytest.mark.parametrize("provider, title, subject", [
    (CLAUDE, "✳ Fix the login", "Fix the login"), (CLAUDE, "◐ Fix the login", "Fix the login"), (CLAUDE, "✳ Claude Code", ""),
    (CLAUDE, "Claude Code", ""), (CLAUDE, r"C:\Program Files\claude.exe", ""), (CLAUDE, "", ""), (CLAUDE, "a b", ""),
    (OPENCODE, "OC | Fix the login", "Fix the login"), (OPENCODE, "OpenCode", ""), (CODEX, "⠋ project", "")])
def test_each_agent_says_it_in_its_own_way(provider, title, subject):
    assert provider.subject(title) == subject
