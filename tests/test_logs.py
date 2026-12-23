import os
import stat
import time

import pytest

from briareo import logs
from briareo.hub import Hub

DAY = 24 * 3600


def log(folder, number, days=0, size=10):
    file = folder / f"20261201-1200{number:02}-abc{number}.jsonl"
    file.write_bytes(b"x" * size)
    os.utime(file, (time.time() - days * DAY,) * 2)
    return file


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_old_logs_go_and_recent_ones_stay(tmp_path):
    old, recent, in_use = log(tmp_path, 1, 31), log(tmp_path, 2, 29), log(tmp_path, 3, 90)
    logs.tidy(tmp_path, [in_use])
    assert not old.exists() and recent.exists() and in_use.exists()


def test_the_oldest_go_when_all_of_them_take_too_much(tmp_path, monkeypatch):
    monkeypatch.setattr(logs, "KEPT_BYTES", 100)
    made = [log(tmp_path, number, 10 - number, 40) for number in range(5)]
    logs.tidy(tmp_path)
    assert [file.exists() for file in made] == [False, False, False, True, True]


@pytest.mark.parametrize("name", ["state.json", "usage.json", "20261201-120000-abc.jsonl.bak", "notes.jsonl", "20261201-120000-.jsonl"])
def test_nothing_else_is_removed(tmp_path, name):
    (tmp_path / name).touch()
    os.utime(tmp_path / name, (0, 0))
    logs.tidy(tmp_path)
    assert (tmp_path / name).exists()


def test_a_link_with_the_name_of_a_log_leaves_your_file_alone(tmp_path):
    mine = tmp_path / "mine"
    mine.touch(0o644)
    os.utime(mine, (0, 0))
    folder = tmp_path / "log"
    folder.mkdir()
    (folder / "20261201-120000-abc.jsonl").symlink_to(mine)
    logs.make_private(folder)
    logs.tidy(folder)
    assert mine.exists() and mode(mine) == 0o644


def test_only_you_can_read_what_briareo_keeps(tmp_path):
    folder = tmp_path / "log"
    folder.mkdir(mode=0o755)
    file = log(folder, 1)
    file.chmod(0o644)
    os.mkfifo(folder / "pipe")  # opening it must not wait for ever
    logs.make_private(folder)
    assert mode(folder) == 0o700 and mode(file) == 0o600


def test_briareo_does_it_when_it_starts_and_with_each_agent(tmp_path):
    folder = tmp_path / "log"
    folder.mkdir(mode=0o755)
    old = log(folder, 1, 40)
    hub = Hub(folder, ["sh"])
    assert not old.exists() and mode(folder) == 0o700
    old = log(folder, 1, 40)
    first = hub.add(tmp_path)
    assert not old.exists()
    first.log.touch()
    os.utime(first.log, (0, 0))
    hub.add(tmp_path)
    assert first.log.exists()
    hub.close_all()


def test_deleting_the_history_removes_the_logs_and_nothing_else(tmp_path):
    folder = tmp_path / "log"
    folder.mkdir()
    old = log(folder, 1, size=70)
    hub = Hub(folder, ["sh"])
    agent = hub.add(tmp_path)
    (folder / "usage.json").write_text("{}")
    assert hub.history() == 70
    assert hub.delete_history() == 0
    assert not old.exists() and (folder / "usage.json").exists()
    hub._keep(agent, {"event": "Stop"})
    assert agent.log.exists() and hub.history() > 0
    hub.close_all()
