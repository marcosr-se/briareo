"""What each end of the channel does when the other one, or the folder, is not as it should be."""

import json
import os
import socket
import subprocess
import sys
import threading
import time

import pytest

from briareo import channel, listener as listener_module
from briareo.channel import Line, Refused
from briareo.listener import Listener, _make_private, _private, _sweep


@pytest.fixture
def listening(tmp_path):
    """Starts a Listener that takes this process for an agent, or for whoever owner says."""
    started = []

    def start(owner=lambda line: "one", hear=lambda *_: False, cut=lambda: None):
        started.append(Listener(tmp_path / "log", owner, hear, lambda *_: None, cut))
        return started[-1]

    yield start
    for one in started:
        one.close()


def connected(listener):
    """A connection, and the word that it was told."""
    end = time.monotonic() + 30
    while True:
        ours = socket.socket(socket.AF_UNIX)
        ours.settimeout(30)
        try:
            ours.connect(listener._path)
            return ours, json.loads(ours.recv(999))
        except ConnectionRefusedError:  # it is there a moment before somebody listens in it
            ours.close()
            assert time.monotonic() < end
            time.sleep(0.01)


def test_a_folder_that_others_can_enter_is_not_private(tmp_path, monkeypatch):
    folder = tmp_path / "folder"
    folder.mkdir(mode=0o700)
    assert _private(folder)
    (tmp_path / "link").symlink_to(folder)
    assert not _private(tmp_path / "link")
    folder.chmod(0o750)
    assert not _private(folder)
    folder.chmod(0o700)
    me = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: me + 1)
    assert not _private(folder)  # it is of another user


def test_a_link_in_the_place_of_the_folder_does_not_change_what_it_leads_to(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    elsewhere.chmod(0o755)
    (tmp_path / "link").symlink_to(elsewhere)
    with pytest.raises(OSError):
        _make_private(tmp_path / "link")
    assert elsewhere.stat().st_mode & 0o777 == 0o755


def test_a_folder_that_is_opened_to_others_is_closed_again(listening, monkeypatch):
    monkeypatch.setattr(listener_module, "CHECK_PAUSE", 0.01)
    cut = threading.Event()
    folder = os.path.dirname(listening(cut=cut.set)._path)
    os.chmod(folder, 0o755)
    assert cut.wait(30)
    end = time.monotonic() + 30
    while os.stat(folder).st_mode & 0o777 != 0o700:
        assert time.monotonic() < end
        time.sleep(0.01)


def test_only_what_a_dead_briareo_left_is_removed(tmp_path):
    dead = subprocess.Popen([sys.executable, "-c", ""])
    dead.wait()
    for name in (f"{os.getpid()}-abc", f"{dead.pid}-abc", "notes"):
        (tmp_path / name).touch()
    _sweep(tmp_path)
    assert sorted(one.name for one in tmp_path.iterdir()) == sorted([f"{os.getpid()}-abc", "notes"])


def test_closing_leaves_what_somebody_else_put_there(listening, monkeypatch):
    monkeypatch.setattr(listener_module, "CHECK_PAUSE", 60)
    one, other = listening(), listening()
    os.unlink(one._path)
    one.close()  # there is nothing left to remove
    os.unlink(other._path)
    with open(other._path, "w") as file:
        file.write("mine")
    other.close()
    assert os.path.exists(other._path)
    os.unlink(other._path)


def test_who_says_nothing_is_not_waited_for_ever(listening, monkeypatch):
    monkeypatch.setattr(listener_module, "TALK_TIME", 0.1)
    ours, _ = connected(listening())
    with ours:
        assert ours.recv(999) == b""


def test_who_is_of_another_agent_when_it_speaks_is_not_heard(listening):
    owners, heard = iter(["one", "two"]), []
    ours, hello = connected(listening(lambda line: next(owners), lambda *said: heard.append(said) or False))
    with ours:
        ours.sendall(json.dumps(hello | {"event": {"event": "Stop"}}).encode() + b"\n")
        assert "could not tell who" in json.loads(ours.recv(999))["why"]
    assert not heard


@pytest.fixture
def line():
    """An open conversation, and the end of Briareo."""
    ours, theirs = socket.socketpair()
    line = Line.__new__(Line)
    line._socket, line._read, line._word, line.safe = ours, b"", "word", True
    with ours, theirs:
        yield line, theirs


@pytest.mark.parametrize("said", [{"answer": "maybe"}, {"answer": True}, {"answer": ["allow"]}, {}])
def test_only_allow_and_deny_are_an_answer(line, said):
    line, briareo = line
    briareo.sendall(json.dumps(said).encode() + b"\n")
    with pytest.raises(Refused):
        line.answer(10)


def test_a_yes_is_not_taken_once_the_agent_has_gone(line, monkeypatch):
    line, briareo = line
    briareo.sendall(b'{"answer": "allow"}\n')
    monkeypatch.setattr(channel.os, "getppid", lambda: 1)
    assert line.answer(10) == ""


@pytest.mark.parametrize("said", [{"said": "perhaps"}, {"said": None}, {"said": True}])
def test_what_briareo_does_not_say_it_has_heard_is_refused(line, said):
    line, briareo = line
    briareo.sendall(json.dumps(said).encode() + b"\n")
    with pytest.raises(Refused):
        line.tell({"event": "Stop"})


@pytest.mark.parametrize("more, safe", [({}, True), ({"safe": None}, True), ({"safe": True}, True), ({"safe": False}, False)])
def test_an_agent_opens_safe_unless_briareo_says_that_it_is_not(line, more, safe):
    line, briareo = line
    briareo.sendall(json.dumps({"said": "noted"} | more).encode() + b"\n")
    assert line.tell({"event": "Stop"}) is False and line.safe is safe


def test_a_line_that_is_too_long_is_not_read(line):
    """Whoever is there has not been identified yet, so it could go on for ever."""
    line, briareo = line
    text = json.dumps({"word": "x" * (2 * channel.MOST_BYTES)}).encode() + b"\n"

    def talk():
        try:
            briareo.sendall(text)
        except OSError:
            pass  # nobody reads it any more

    talking = threading.Thread(target=talk, daemon=True)
    talking.start()
    with pytest.raises(OSError):
        line._listen(time.monotonic() + 30)
    line._socket.close()
    talking.join(30)
