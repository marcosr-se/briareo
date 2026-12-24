import json
import os
import stat
from pathlib import Path

import pytest

from briareo.saved import LAYOUT, MAX_CONVERSATIONS, MAX_SIZE, Conversation, Saved

ONE, OTHER = "4db4d884-e94b-42f7-a7cd-391796363d31", "df03ed71-85b8-4a5c-bcfe-e723281df2ab"
GOOD = {"folder": "/a", "session": ONE}


def reopen(saved):
    saved.close()
    return Saved(saved.path.parent)


def test_keeps_the_conversations_for_the_next_run(tmp_path):
    saved = Saved(tmp_path)
    assert saved.conversations() == []
    saved.save([Conversation(Path("/a"), ONE), Conversation(Path("/ñ b"), OTHER)])
    assert stat.S_IMODE(saved.path.stat().st_mode) == 0o600
    assert os.listdir(tmp_path) == ["state.json"]
    assert reopen(saved).conversations() == [Conversation(Path("/a"), ONE), Conversation(Path("/ñ b"), OTHER)]


def test_is_private_even_if_something_was_left_in_its_place(tmp_path):
    outside = tmp_path / "outside"
    outside.write_text("mine")
    folder = tmp_path / "state"
    folder.mkdir()
    (folder / "state.tmp").symlink_to(outside)
    (folder / "state.json").write_text("{}")
    saved = Saved(folder)
    saved.save([Conversation(Path("/a"), ONE)])
    assert outside.read_text() == "mine"
    assert stat.S_IMODE(saved.path.stat().st_mode) == 0o600


@pytest.mark.parametrize("text", [
    "", "{", "[]", "null", "7", '"x"', "{}", '{"agents": 7}', '{"agents": {"a": 1}}', "[" * 100_000, "\udcff",
    json.dumps({"agents": [GOOD], "padding": "x" * MAX_SIZE}),
])
def test_a_broken_file_is_ignored(tmp_path, text):
    (tmp_path / "state.json").write_text(text, errors="surrogateescape")
    saved = Saved(tmp_path)
    assert saved.conversations() == []
    saved.save([Conversation(Path("/a"), ONE)])
    assert reopen(saved).conversations() == [Conversation(Path("/a"), ONE)]


def test_only_the_entries_that_are_right_are_used(tmp_path):
    bad = [7, None, [], {}, {"folder": "/a"}, {"session": ONE}, GOOD | {"folder": "relative"}, GOOD | {"folder": 7},
           GOOD | {"folder": ["/a"]}, GOOD | {"session": "--dangerously-skip-permissions"}, GOOD | {"session": f"{ONE}\n"},
           GOOD | {"session": [ONE]}, GOOD | {"provider": "unknown"}, GOOD | {"provider": ["claude"]}, GOOD | {"provider": None}]
    data = {"agents": [*bad, GOOD | {"unknown": {"x": 1}}, GOOD], "unknown": [1]}
    (tmp_path / "state.json").write_text(json.dumps(data))
    assert Saved(tmp_path).conversations() == [Conversation(Path("/a"), ONE)]


def test_a_very_long_list_is_cut(tmp_path):
    agents = [{"folder": f"/{number}", "session": ONE} for number in range(MAX_CONVERSATIONS + 5)]
    (tmp_path / "state.json").write_text(json.dumps({"agents": agents}))
    found = Saved(tmp_path).conversations()
    assert len(found) == MAX_CONVERSATIONS and found[-1][0] == Path(agents[-1]["folder"])


def test_does_not_wait_for_something_that_is_not_a_file(tmp_path):
    os.mkfifo(tmp_path / "state.json")
    assert Saved(tmp_path).conversations() == []


def test_a_second_briareo_leaves_the_file_to_the_first(tmp_path):
    first = Saved(tmp_path)
    first.save([Conversation(Path("/a"), ONE)])
    second = Saved(tmp_path)
    assert second.conversations() == []
    second.save([Conversation(Path("/b"), OTHER)])
    second.close()
    assert reopen(first).conversations() == [Conversation(Path("/a"), ONE)]


def test_quiet_and_the_conversations_do_not_erase_each_other(tmp_path):
    saved = Saved(tmp_path)
    assert saved.quiet() is False
    saved.save([Conversation(Path("/a"), ONE)])
    saved = reopen(saved)
    saved.save_quiet(True)  # without having asked for the conversations
    saved = reopen(saved)
    assert saved.quiet() is True and saved.conversations() == [Conversation(Path("/a"), ONE)]
    saved.save([Conversation(Path("/b"), OTHER)])
    saved = reopen(saved)
    assert saved.quiet() is True and saved.conversations() == [Conversation(Path("/b"), OTHER)]
    saved.save_quiet(False)
    saved = reopen(saved)
    assert saved.quiet() is False and saved.conversations() == [Conversation(Path("/b"), OTHER)]


@pytest.mark.parametrize("value", ["false", "null", "1", '"true"', '"yes"', "[true]", '{"on": true}'])
def test_only_true_turns_quiet_on(tmp_path, value):
    (tmp_path / "state.json").write_text(f'{{"agents": [], "quiet": {value}}}')
    assert Saved(tmp_path).quiet() is False


def test_quiet_does_not_depend_on_the_conversations_being_right(tmp_path):
    (tmp_path / "state.json").write_text('{"agents": 7, "quiet": true}')
    saved = Saved(tmp_path)
    assert saved.quiet() is True and saved.conversations() == []


def test_a_second_briareo_starts_with_quiet_off_and_does_not_save_it(tmp_path):
    first = Saved(tmp_path)
    first.save_quiet(True)
    second = Saved(tmp_path)
    assert second.quiet() is False
    second.save_quiet(True)
    first.save_quiet(False)
    second.save_quiet(True)
    second.close()
    assert reopen(first).quiet() is False


def test_a_failed_save_is_tried_again(tmp_path):
    saved = Saved(tmp_path)
    blocked = tmp_path / "state.tmp"
    blocked.mkdir()
    saved.save([Conversation(Path("/a"), ONE)])
    assert not saved.path.exists()
    blocked.rmdir()
    saved.save([Conversation(Path("/a"), ONE)])
    assert reopen(saved).conversations() == [Conversation(Path("/a"), ONE)]


@pytest.mark.parametrize("name, kept", [
    ("api", "api"), ("a\u202e\nb", "a b"), ("x" * 300, "x" * 80), ("\u200b", ""), (7, ""), (None, ""), (["a"], "")])
def test_the_name_is_checked_when_it_is_read(tmp_path, name, kept):
    (tmp_path / "state.json").write_text(json.dumps({"agents": [GOOD | {"name": name}]}))
    assert Saved(tmp_path).conversations() == [Conversation(Path("/a"), ONE, kept)]


def test_settings_last_and_what_is_wrong_is_ignored(tmp_path):
    saved = Saved(tmp_path)
    initial = {"font": 13, "warn_usage": True, "awake": True, "updates": True}
    assert saved.settings() == initial and saved.warned() == {}
    saved.save_setting("font", 18)
    saved.save_warned({"week": [80, 5000]})
    saved.close()
    again = Saved(tmp_path)
    assert again.settings() == initial | {"font": 18} and again.warned() == {"week": [80, 5000]}
    again.close()
    (tmp_path / "state.json").write_text('{"settings": {"font": 900, "warn_usage": 0, "other": 1, "awake": false}, "warned": {"a": 1, "b": ["x", 2]}}')
    last = Saved(tmp_path)
    assert last.settings() == initial | {"awake": False} and last.warned() == {}


@pytest.mark.parametrize("wrong", ["/a", 1, [1], ["a"], [None, "b/c"], {"/a": 1}])
def test_folders_are_safe_unless_it_says_otherwise(tmp_path, wrong):
    saved = Saved(tmp_path)
    assert saved.standard() == []
    saved.save_standard(["/a", "/b"])
    saved.save_quiet(True)
    saved.close()
    again = Saved(tmp_path)
    assert again.standard() == ["/a", "/b"]
    again.close()
    (tmp_path / "state.json").write_text(json.dumps({"standard": wrong}))
    last = Saved(tmp_path)
    assert last.standard() == []
    last.close()


def test_numbers_that_cannot_be_counted_with_are_ignored(tmp_path):
    endless = "9" * 400
    (tmp_path / "state.json").write_text(f'{{"quiet": true, "warned": {{"week": [80, {endless}], "session": [80, Infinity], "good": [80, 5]}}}}')
    saved = Saved(tmp_path)
    assert saved.warned() == {"good": [80.0, 5.0]} and saved.quiet()


def test_how_the_window_is_shared_lasts(tmp_path):
    saved = Saved(tmp_path)
    assert saved.layout() == LAYOUT
    mine = {"all": False, "yours": True, "big": 0.4, "rows": [[0.3, 0.7], [0.2, 0.3, 0.5]]}
    saved.save([Conversation(Path("/a"), ONE, place=2), Conversation(Path("/b"), OTHER)])
    saved.save_layout(mine)
    again = reopen(saved)
    assert again.layout() == mine and [one.place for one in again.conversations()] == [2, -1]


@pytest.mark.parametrize("wrong", [
    None, [], {}, {"all": 1}, {"big": "x"}, {"big": 0}, {"big": float("inf")}, {"rows": {}}, {"rows": [[1]]}, {"rows": [[0.5, 0.6]]},
    {"rows": [[0, 1]]}, {"rows": [[0.5, 0.5]] * 3}, {"rows": [["a", "b"]]}, {"rows": [[True, 0.5]]}, {"more": 1}])
def test_what_is_wrong_in_it_is_ignored(tmp_path, wrong):
    layout = LAYOUT | wrong if isinstance(wrong, dict) and wrong else wrong
    (tmp_path / "state.json").write_text(json.dumps({"layout": layout, "agents": [GOOD | {"place": 9}]}))
    saved = Saved(tmp_path)
    assert saved.layout() == LAYOUT and saved.conversations()[0].place == -1


def test_who_chose_the_name_lasts(tmp_path):
    saved = Saved(tmp_path)
    saved.save([Conversation(Path("/a"), ONE, "mine", named=True), Conversation(Path("/b"), OTHER, "b", named=False)])
    assert [one.named for one in reopen(saved).conversations()] == [True, False]


def test_what_is_not_known_of_a_name_is_not_made_up(tmp_path):
    (tmp_path / "state.json").write_text(json.dumps({"agents": [GOOD, GOOD | {"folder": "/z", "named": 1}]}))
    assert [one.named for one in Saved(tmp_path).conversations()] == [None, None]


def test_your_rules_last(tmp_path):
    saved = Saved(tmp_path)
    assert saved.yours() == []
    saved.save_yours(["git push"])
    assert reopen(saved).yours() == ["git push"]


@pytest.mark.parametrize("wrong, kept", [(None, []), ("git push", []), ([1, "a", "git push", "git  push", {}], ["git push"])])
def test_a_rule_that_cannot_be_is_ignored(tmp_path, wrong, kept):
    (tmp_path / "state.json").write_text(json.dumps({"yours": wrong}))
    assert Saved(tmp_path).yours() == kept
