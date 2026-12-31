import json
import threading
import os

import pytest

from briareo import history
from briareo.agents.claude import build_event
from briareo.events import append
from briareo.hub import Hub
from briareo.logs import delete_all

NAME = "20261229-120000-abc.jsonl"


def danger(ts, id="1", command="rm -rf ~", **more):
    return build_event({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_use_id": id, "cwd": "/work/shop",
                        "tool_input": {"command": command}}) | {"ts": ts} | more


def answer(what, id="1", command="rm -rf ~", **more):
    return {"event": "Decided", "id": id, "detail": command, "answer": what, "waited": 8.0, "ts": 99.0} | more


def write(folder, *events, name=NAME):
    for event in events:
        append(folder / name, {key: value for key, value in event.items() if key != "card"})
    return folder / name


def answers(folder):
    return [(one["ts"], one["answer"]) for one in history.stopped(folder)]


def test_each_one_has_its_answer_and_the_newest_goes_first(tmp_path):
    write(tmp_path, danger(1.0), answer("allow"), danger(2.0, "2", "ls"), danger(3.0, "3"), answer("deny", "3"), danger(4.0, "4"),
          {"event": "Unanswered", "id": "4", "ts": 5.0}, danger(6.0, "5"))
    write(tmp_path, danger(3.5), answer("deny"), name="20261228-120000-def.jsonl")
    assert answers(tmp_path) == [(6.0, ""), (4.0, "none"), (3.5, "deny"), (3.0, "deny"), (1.0, "allow")]
    assert history.stopped(tmp_path)[-1]["waited"] == 8


def test_those_of_a_skill_have_no_call_and_go_by_their_command(tmp_path):
    write(tmp_path, danger(1.0, ""), danger(2.0, "", "rm -rf /"), answer("deny", "", "rm -rf /"))
    assert answers(tmp_path) == [(2.0, "deny"), (1.0, "")]


@pytest.mark.parametrize("line", [
    b"not json \"critical\"", b"[" * 100_000 + b"\"critical\"", b"[\"critical\"]", b"\"critical\"", b"\xff\"critical\"",
    b'{"event": "PreToolUse", "ts": 1, "findings": "critical", "x": "critical"}', b'{"event": "PreToolUse", "ts": 1, "findings": [{"level": "critical"}]}',
    b'{"event": "PreToolUse", "ts": 1, "findings": [{"level": "critical", "why": 3}]}', b'{"event": "PreToolUse", "ts": 1, "findings": 5, "x": "critical"}',
    b'{"event": "PreToolUse", "ts": "x", "findings": [{"level": "critical", "why": "a"}]}', b'{"event": "Decided", "ts": 1, "id": "1", "detail": "rm -rf ~", "answer": ["allow"]}',
    b'{"event": "Harmless", "ts": 1, "of": [1]}'])
def test_what_is_not_as_it_should_be_is_left_out(tmp_path, line):
    log = write(tmp_path, danger(1.0))
    with log.open("ab") as file:
        file.write(line + b"\n")
    write(tmp_path, answer("deny"))
    assert answers(tmp_path) == [(1.0, "deny")]


def test_a_link_is_not_read(tmp_path):
    folder = tmp_path / "log"
    folder.mkdir()
    (folder / NAME).symlink_to(write(tmp_path, danger(1.0), name="other.jsonl"))
    assert history.stopped(folder) == []


def test_a_false_alarm_is_noted_and_taken_back(tmp_path):
    log = write(tmp_path, danger(1.5), danger(2.5, "2"))
    os.utime(log, (1000, 1000))
    id = history.stopped(tmp_path)[-1]["id"]
    assert history.mark(tmp_path, id, True)
    assert [one["harmless"] for one in history.stopped(tmp_path)] == [False, True]
    assert log.stat().st_mtime == 1000  # it goes when it had to
    assert history.mark(tmp_path, id, False) and not history.stopped(tmp_path)[-1]["harmless"]


@pytest.mark.parametrize("id", ["", "/", NAME, f"{NAME}/9.0", "../state.json/1.0", "other.jsonl/1.0"])
def test_only_what_was_stopped_can_be_noted(tmp_path, id):
    log = write(tmp_path, danger(1.0))
    write(tmp_path, danger(1.0), name="other.jsonl")
    before = {file.name: file.read_bytes() for file in tmp_path.iterdir()}
    assert not history.mark(tmp_path, id, True)
    assert {file.name: file.read_bytes() for file in tmp_path.iterdir()} == before
    delete_all(tmp_path)
    assert not history.mark(tmp_path, f"{NAME}/1.0", True) and not log.exists()


def test_the_page_gets_the_whole_command_with_what_cannot_be_seen(tmp_path):
    write(tmp_path, danger(1.0, command="rm -rf ~\u202e\nls"))
    hub = Hub(tmp_path, ["sh"])
    try:
        (one,) = hub.stopped()
        assert one["agent"] == "shop" and [row["line"] for row in one["rows"]] == [1, 2]
        assert ["⟨U+202E⟩", "odd"] in one["rows"][0]["parts"]
        json.dumps(one)
        assert hub.mark_harmless(one["id"], True) and hub.stopped()[0]["harmless"]
        assert not hub.mark_harmless(None, True)
    finally:
        hub.close_all()


def test_what_is_kept_at_the_same_time_stays_whole(tmp_path):
    log, texts = tmp_path / "log", [str(number) * size for number, size in enumerate((1, 3000, 40, 900))]
    writers = [threading.Thread(target=lambda text=text: [append(log, {"detail": text}) for _ in range(150)]) for text in texts]
    for one in writers:
        one.start()
    for one in writers:
        one.join()
    kept = [json.loads(line)["detail"] for line in log.read_text("utf-8").splitlines()]
    assert sorted(kept) == sorted(texts * 150)
