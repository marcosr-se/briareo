"""Only what an agent left may get a signal. Nothing here sends a real one."""

import os
import signal

import pytest

from briareo import processes
from briareo.processes import Process, find, left_by, signal_to


def test_a_process_that_got_the_number_of_another_gets_no_signal(monkeypatch):
    sent, me = [], find(os.getpid())
    monkeypatch.setattr(processes.os, "kill", lambda *what: sent.append(what))
    signal_to(Process(me.pid, me.started - 1), signal.SIGKILL)
    assert sent == []
    signal_to(me, signal.SIGTERM)
    assert sent == [(me.pid, signal.SIGTERM)]


@pytest.fixture
def running(monkeypatch):
    """An agent, 20, with a child, and Briareo itself opened from it."""
    here = os.getpid()
    parents = {20: 9, 21: 20, here: 20}
    monkeypatch.setattr(processes, "_all", lambda: {pid: (Process(pid, 5), up) for pid, up in parents.items()})
    monkeypatch.setattr(processes, "_session", {20: 20, 21: 20, here: 20}.get)
    monkeypatch.setattr(processes, "_carries", lambda *args: False)


def test_briareo_never_ends_itself(running):
    assert {one.pid for one in left_by(Process(20, 5), "x")} == {20, 21}


def test_what_has_the_number_of_an_agent_that_ended_is_not_its_own(running):
    assert left_by(Process(20, 4), "x") == set()
