"""What Briareo asks of Windows, with real processes. The other systems skip it."""

import os
import subprocess
import sys
import time

import pytest

if sys.platform != "win32":
    pytest.skip("only for Windows", allow_module_level=True)

from briareo import events, logs, processes
from briareo.files import read_file, take, write_file
from briareo.processes import Process, find, lineage
from briareo.saved import Saved
from briareo.windows import power, processes as windows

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


def test_only_one_briareo_has_the_file(tmp_path):
    first = Saved(tmp_path)
    first.save_quiet(True)
    second = Saved(tmp_path)
    assert not second.quiet()
    second.save_setting("font", 20)
    first.close()
    third = Saved(tmp_path)
    assert third.quiet() and third.settings()["font"] == 13
    third.close()


def test_the_lock_goes_with_who_had_it(tmp_path):
    child, _ = start("import pathlib, sys, time; from briareo.files import take; it = take(pathlib.Path(sys.argv[1])); print(it, flush=True); time.sleep(30)", str(tmp_path))
    assert take(tmp_path) is None
    child.kill()
    child.wait()
    end = time.monotonic() + 5
    while (mine := take(tmp_path)) is None and time.monotonic() < end:
        time.sleep(0.05)
    os.close(mine)


def test_files_are_read_as_they_are(tmp_path):
    (tmp_path / "x").write_bytes(b"a\r\nb\x1ac")
    assert read_file(tmp_path / "x", 100) == b"a\r\nb\x1ac"
    write_file(tmp_path / "state.json", "ñ 😀")
    assert (tmp_path / "state.json").read_bytes() == "ñ 😀".encode()
    with pytest.raises(OSError):
        read_file(tmp_path, 100)


def test_the_log_is_among_your_data(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    folder = events.default_log_dir()
    assert folder == tmp_path / "Briareo"
    logs.make_private(folder)
    log = folder / "20261224-120000-1.jsonl"
    events.append(log, {"event": "Stop", "detail": "ñ"})
    assert logs.size(folder) == log.stat().st_size > 0
    logs.delete_all(folder)
    assert not log.exists()


def test_the_computer_is_kept_awake():
    assert isinstance(power.plugged_in(), bool)
    held = power.hold()
    assert held
    power.release(held)


@pytest.mark.skipif(not os.environ.get("GITHUB_ACTIONS"), reason="it changes the PATH of who is there, for a moment")
def test_what_is_installed_later_is_found():
    """Only of your user, and as it was afterwards."""
    import winreg

    from briareo.hub import agent_environment
    from briareo.windows.processes import path_now

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            before = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            before = None
        new = r"%SystemRoot%\briareo-test"
        try:
            winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, f"{before[0]};{new}" if before else new)
            real = os.path.expandvars(new)
            assert "%" not in real and path_now().split(";")[-1] == real
            places = agent_environment()["PATH"].split(";")
            assert real in places and len(places) == len(set(places))
        finally:
            if before:
                winreg.SetValueEx(key, "Path", 0, before[1], before[0])
            else:
                winreg.DeleteValue(key, "Path")
