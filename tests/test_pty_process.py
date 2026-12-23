import os
import signal
import sys
import threading
import time

import pytest

from briareo import processes, pty_process
from briareo.processes import find, program
from briareo.pty_process import PtyProcess


def until(condition, timeout=8):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


def test_closing_frees_whoever_writes_to_a_program_that_does_not_read():
    ready = threading.Event()
    program = "trap '' HUP; stty raw -echo; echo ready; exec sleep 8"
    process = PtyProcess(["sh", "-c", program], "/", dict(os.environ), 80, 24,
                         on_output=lambda data: ready.set(), on_exit=lambda code: None)
    assert ready.wait(5)
    writing = threading.Thread(target=process.write, args=(b"x" * 200_000,), daemon=True)
    writing.start()
    time.sleep(0.3)
    assert writing.is_alive()
    process.terminate()
    writing.join(3)
    assert not writing.is_alive()


def test_a_long_text_arrives_whole():
    output, ended = [], threading.Event()
    program = "stty raw -echo; echo ready; head -c 100000 | cksum"
    process = PtyProcess(["sh", "-c", program], "/", dict(os.environ), 80, 24,
                         on_output=output.append, on_exit=lambda code: ended.set())
    while not output:
        time.sleep(0.01)
    process.write(b"0123456789" * 10_000)
    assert ended.wait(10)
    assert b" 100000" in b"".join(output)


def left(tmp_path, name):
    """The process that wrote its number there, as soon as it does."""
    file = tmp_path / name
    end = time.monotonic() + 5
    while time.monotonic() < end and not (file.exists() and file.read_text().endswith("\n")):
        time.sleep(0.02)
    return find(int(file.read_text()))


def opened(tmp_path, program, mark="", **more):
    env = dict(os.environ) | {"PY": sys._base_executable, "D": str(tmp_path)}
    return PtyProcess(["/bin/sh", "-c", program], str(tmp_path), env, 80, 24,
                      on_output=lambda data: None, on_exit=lambda code: None, mark=mark)


LONG = '"$PY" -c "import time; time.sleep(20)"'


@pytest.mark.parametrize("program", [
    f"{LONG} & echo $! > $D/it; wait",  # its child
    f"(set -m; {LONG} & echo $! > $D/it); sleep 20",  # in another group, without a parent
    "\"$PY\" -c \"import os, time; os.fork() and os._exit(0); os.setsid(); open(os.environ['D'] + '/it', 'w').write(f'{os.getpid()}\\n'); time.sleep(20)\"; sleep 20",  # in another session
    "\"$PY\" -c \"import os; os.fork() and os._exit(0); os.setsid(); os.system('sleep 20 & echo \\$! > \\$D/it; \\\"\\$PY\\\" -c \\\"import time; time.sleep(20)\\\"')\"; sleep 20",  # one of the system there
    f"trap '' HUP TERM; {LONG} & echo $! > $D/it; wait; sleep 20",  # which do not listen
])
def test_closing_ends_what_it_left_and_nothing_else(tmp_path, monkeypatch, program):
    monkeypatch.setattr(pty_process, "GRACE", 0.5)
    (tmp_path / "other").mkdir()
    process, other = opened(tmp_path, program, "one"), opened(tmp_path / "other", f"{LONG} & echo $! > $D/it; wait", "two")
    its, others = left(tmp_path, "it"), left(tmp_path / "other", "it")
    assert its and others
    process.terminate()
    process.wait_closed()
    time.sleep(0.1)
    assert find(its.pid) != its and find(process.pid) != process.root
    assert find(others.pid) == others and find(other.pid) == other.root
    other.terminate()
    other.wait_closed()


def test_what_it_left_ends_even_if_it_had_already_ended(tmp_path):
    process = opened(tmp_path, f"(set -m; trap '' HUP; {LONG} </dev/null >/dev/null 2>&1 & echo $! > $D/it)", "one")
    its = left(tmp_path, "it")
    assert process._ended.wait(5) and find(its.pid) == its
    process.terminate()
    process.wait_closed()
    time.sleep(0.1)
    assert find(its.pid) != its


def test_without_a_mark_only_the_program_is_closed(tmp_path):
    process = opened(tmp_path, f"nohup {LONG} >/dev/null 2>&1 & echo $! > $D/it; wait")
    its = left(tmp_path, "it")
    until(lambda: "nohup" not in program(its) and not program(its).endswith("sh"))  # which would not have ignored it yet
    process.terminate()
    assert process._ended.wait(5) and find(its.pid) == its
    os.kill(its.pid, signal.SIGKILL)


def test_an_app_that_it_opened_goes_on_with_all_that_is_in_it(monkeypatch):
    here = os.getpid()
    # An app, a terminal in it, and what an agent left behind. All of them have the mark.
    running = {10: 1, 11: 10, 12: 11, 20: 1, 21: 20, here: 1}
    sessions = {10: 1, 11: 11, 12: 11, 20: 20, 21: 20, here: 5}
    monkeypatch.setattr(processes, "_all", lambda: {pid: (processes.Process(pid, 0), up) for pid, up in running.items()})
    monkeypatch.setattr(processes, "_session", sessions.get)
    monkeypatch.setattr(processes, "_carries", lambda *args: True)
    assert {one.pid for one in processes.left_by(None, "x")} - {here} == {20, 21}


def test_knows_whether_its_shell_is_who_reads(tmp_path):
    process = PtyProcess(["/bin/bash", "--norc", "--noprofile", "-i"], str(tmp_path), {"PATH": "/usr/bin:/bin"}, 80, 24, lambda data: None, lambda code: None)
    try:
        until(process.at_the_shell)  # it takes the terminal when it starts
        process.write(b"cat\n")
        until(lambda: not process.at_the_shell())
    finally:
        process.terminate()
        process.wait_closed()
