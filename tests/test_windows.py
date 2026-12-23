"""What Briareo asks of Windows, with real processes. The other systems skip it."""

import os
import subprocess
import sys
import time

import pytest

if sys.platform != "win32":
    pytest.skip("only for Windows", allow_module_level=True)

from briareo import processes
from briareo.processes import Process, find, lineage
from briareo.windows import processes as windows

SLEEP = "import time; print('on', flush=True); time.sleep(30)"


def start(code, *args):
    child = subprocess.Popen([sys.executable, "-c", code, *args], stdout=subprocess.PIPE, text=True)
    return child, child.stdout.readline().strip()


def gone(pid):
    end = time.monotonic() + 5
    while find(pid) and time.monotonic() < end:
        time.sleep(0.02)
    return find(pid) is None


def test_a_process_is_known_by_when_it_started():
    before = time.time_ns() // 1000
    child, _ = start(SLEEP)
    try:
        it = find(child.pid)
        assert before - 100_000 <= it.started <= time.time_ns() // 1000
        assert Process.read(str(it)) == it
        assert os.path.samefile(processes.program(find(os.getpid())), windows.program(os.getpid()))
        assert processes.program(Process(child.pid, it.started + 1)) == ""
    finally:
        child.kill()
        child.wait()
    # Popen still holds it, so the system goes on telling of it.
    assert find(child.pid) is None and lineage(it) == []


def test_the_ancestors_of_a_process():
    child, grandchild = start(f"import subprocess, sys; it = subprocess.Popen([sys.executable, '-c', {SLEEP!r}]); print(it.pid, flush=True); it.wait()")
    try:
        line = lineage(find(int(grandchild)))
        assert line[0].pid == int(grandchild) and find(child.pid) in line and find(os.getpid()) in line
    finally:
        windows.end(int(grandchild), find(int(grandchild)).started)
        child.wait(10)
    assert gone(int(grandchild))


def test_a_parent_that_has_ended_is_nobody():
    child, orphan = start(f"import subprocess, sys; print(subprocess.Popen([sys.executable, '-c', {SLEEP!r}], stdout=subprocess.DEVNULL).pid, flush=True)")
    child.wait(10)
    it = find(int(orphan))
    try:
        assert find(child.pid) is None and find(os.getpid()) not in lineage(it)
    finally:
        windows.end(it.pid, it.started)
    assert gone(it.pid)


def test_only_ends_the_one_it_was_told():
    child, _ = start(SLEEP)
    it = find(child.pid)
    windows.end(it.pid, it.started + 1)
    assert find(it.pid) == it
    windows.end(it.pid, it.started)
    assert child.wait(10) == 1


def test_numbers_that_are_nobody():
    assert [find(pid) for pid in (0, -1, 2**31 - 4)] == [None] * 3
