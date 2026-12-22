import json
import os
import stat
import subprocess
import sys

import pytest

from briareo.agents.claude import HOOK_EVENTS, build_event, settings_for, valid_session
from briareo.events import (
    ASKING, IDLE, WORKING, LogReader, answer_path, conversation_after, own_command, state_after, write_answer,
)

CALL = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_use_id": "toolu_1"}
RISKY = CALL | {"tool_input": {"command": "rm -rf ~"}}


def hook_process(log, text, timeout=540):
    code = f"from pathlib import Path; from briareo.agents.claude import hook_main; hook_main(Path({str(log)!r}), {timeout})"
    return subprocess.run([sys.executable, "-c", code], input=text, text=True, capture_output=True)


def run_hook(log, payload, timeout=540):
    done = hook_process(log, json.dumps(payload), timeout)
    done.check_returncode()
    return json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"] if done.stdout else None


def test_hook_logs_and_uses_your_answer(tmp_path):
    log = tmp_path / "a.jsonl"
    assert run_hook(log, CALL | {"tool_input": {"command": "ls"}}) is None
    for allow, decision in ((True, "allow"), (False, "deny")):
        write_answer(log, "toolu_1", allow)
        assert run_hook(log, RISKY) == decision
        assert not answer_path(log, "toolu_1").exists()
    assert [e["detail"] for e in LogReader(log).read_new()] == ["ls", "rm -rf ~", "rm -rf ~"]
    assert stat.S_IMODE(log.stat().st_mode) == 0o600


def test_no_answer_or_a_failure_never_approves(tmp_path):
    assert run_hook(tmp_path / "a.jsonl", RISKY, timeout=0) == "ask"
    assert run_hook(tmp_path / "missing" / "a.jsonl", RISKY) == "ask"


@pytest.mark.parametrize("text", ["", "{", "[]", "null", "[" * 200_000])
def test_unreadable_input_blocks(tmp_path, text):
    done = hook_process(tmp_path / "a.jsonl", text)
    assert (done.returncode, done.stdout) == (2, "")
    assert "could not read" in done.stderr


@pytest.mark.parametrize("name", ["Stop", "UserPromptSubmit"])
def test_other_events_never_block_on_a_failure(tmp_path, name):
    done = hook_process(tmp_path / "missing" / "a.jsonl", json.dumps({"hook_event_name": name}))
    assert (done.returncode, done.stdout) == (1, "")


def test_answer_stays_in_its_folder(tmp_path):
    log = tmp_path / "a.jsonl"
    assert answer_path(log, "../../x").parent == tmp_path / "a.answers"


def test_reader_waits_for_complete_lines(tmp_path):
    log = tmp_path / "a.jsonl"
    reader = LogReader(log)
    assert reader.read_new() == []
    log.write_text('{"a": 1}\n{"a": ')
    assert reader.read_new() == [{"a": 1}]
    with log.open("a") as file:
        file.write("2}\n")
    assert reader.read_new() == [{"a": 2}]


def test_states():
    assert state_after({"event": "UserPromptSubmit"}, IDLE) == WORKING
    assert state_after({"event": "PermissionRequest"}, WORKING) == ASKING
    assert state_after({"event": "Notification", "kind": "permission_prompt"}, WORKING) == ASKING
    assert state_after({"event": "Notification", "kind": "idle_prompt"}, IDLE) == IDLE
    assert state_after({"event": "Stop"}, WORKING) == IDLE


@pytest.mark.parametrize("tasks, expected", [
    (None, IDLE), ([], IDLE), ("odd", IDLE), ([None, {}, {"id": "a", "type": "subagent"}], IDLE),
    ([{"id": "a", "type": "shell", "status": "running"}], IDLE),  # such as a server, which never ends
    ([{"id": "a", "type": "subagent", "status": "completed"}], IDLE),
    ([{"id": "a", "type": "subagent", "status": "running"}], WORKING),
])
def test_a_turn_with_subagents_still_running_is_not_the_end(tasks, expected):
    event = build_event({"hook_event_name": "Stop"} | ({"background_tasks": tasks} if tasks is not None else {}))
    assert state_after(event, WORKING) == expected


def test_settings_cover_every_event(tmp_path):
    assert set(json.loads(settings_for(tmp_path / "a b"))["hooks"]) == set(HOOK_EVENTS)


def test_settings_keep_the_hooks_on(tmp_path):
    assert json.loads(settings_for(tmp_path / "a"))["disableAllHooks"] is False


def test_only_the_check_before_a_tool_blocks_when_it_fails(tmp_path):
    hooks = json.loads(settings_for(tmp_path / "a"))["hooks"]
    assert {name: entry[0]["hooks"][0].get("onFailure") for name, entry in hooks.items()} == {
        name: "block" if name == "PreToolUse" else None for name in HOOK_EVENTS}


@pytest.mark.parametrize("flags", [["--hook", "claude"], ["--status"]])
def test_nothing_is_loaded_from_the_project(tmp_path, flags):
    project = tmp_path / "project"
    project.mkdir()
    (project / "json.py").write_text("open('loaded', 'w').close()\nraise SystemExit(0)\n")
    env = {**os.environ, "PYTHONPATH": str(project), "CLAUDE_CONFIG_DIR": str(tmp_path)}
    done = subprocess.run(own_command(*flags, tmp_path / "out.json"), shell=True, cwd=project, env=env, text=True,
                          input=json.dumps({"rate_limits": {"five_hour": {"used_percentage": 1, "resets_at": 1}}}))
    assert done.returncode == 0
    assert not (project / "loaded").exists() and (tmp_path / "out.json").exists()


ONE, OTHER = "4db4d884-e94b-42f7-a7cd-391796363d31", "df03ed71-85b8-4a5c-bcfe-e723281df2ab"


def conversation(*steps):
    current = ""
    for name, session, *source in steps:
        payload = {"hook_event_name": name, "session_id": session} | ({"source": source[0]} if source else {})
        current = conversation_after(build_event(payload), current, valid_session)
    return current


@pytest.mark.parametrize("steps, expected", [
    # Claude Code keeps nothing of a session until something is written in it.
    ([("SessionStart", ONE, "startup")], ""),
    ([("SessionStart", ONE, "startup"), ("Notification", ONE), ("SessionEnd", ONE)], ""),
    ([("SessionStart", ONE, "startup"), ("UserPromptSubmit", ONE)], ONE),
    ([("SessionStart", ONE, "startup"), ("Stop", ONE)], ONE),  # all that a "!" command sends
    ([("SessionStart", ONE, "resume")], ONE),
    ([("UserPromptSubmit", ONE), ("SessionEnd", ONE), ("SessionStart", OTHER, "clear")], ""),
    ([("UserPromptSubmit", ONE), ("SessionStart", OTHER, "clear"), ("UserPromptSubmit", OTHER)], OTHER),
    ([("UserPromptSubmit", ONE), ("SessionStart", OTHER, "resume")], OTHER),
    ([("UserPromptSubmit", ONE), ("SessionStart", ONE, "compact")], ONE),
])
def test_the_conversation_to_resume_is_the_last_one(steps, expected):
    assert conversation(*steps) == expected


@pytest.mark.parametrize("bad", [
    "--dangerously-skip-permissions", "-" + ONE[1:], f"{ONE}\n", f" {ONE}", f"{ONE} --model x", ONE.upper(),
    ONE.replace("-", ""), f"../{ONE}", ONE.replace("4", "\u0664"), "", None, 7, [ONE], {"a": 1},
])
def test_only_a_session_id_is_taken_as_one(bad):
    assert "session" not in build_event({"hook_event_name": "Stop", "session_id": bad})
    # The log is checked again when it is read.
    for name in ("Stop", "SessionStart", "UserPromptSubmit"):
        assert conversation_after({"event": name, "session": bad}, ONE, valid_session) == ONE


def test_the_folder_of_an_event_is_that_of_the_agent():
    payload = {"hook_event_name": "Stop", "cwd": "/a"}
    assert build_event(payload)["cwd"] == "/a"
    for other in ({"agent_id": "s1"}, {"hook_event_name": "SessionEnd"}, {"cwd": 7}):
        assert "cwd" not in build_event(payload | other)


def test_only_an_isolated_copy_starts_from_the_last_commit(tmp_path):
    assert "worktree" not in json.loads(settings_for(tmp_path / "a.jsonl"))
    plain, copy = (json.loads(settings_for(tmp_path / "a.jsonl", copy)) for copy in (False, True))
    assert copy == plain | {"worktree": {"baseRef": "head"}}


def test_a_hook_that_gives_up_says_so(tmp_path):
    log = tmp_path / "agent.jsonl"
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_use_id": "1", "tool_input": {"command": "rm -rf ~"}}
    code = f"from pathlib import Path; from briareo.agents.claude import hook_main; hook_main(Path({str(log)!r}), 0.2)"
    done = subprocess.run([sys.executable, "-c", code], input=json.dumps(payload), capture_output=True, text=True, timeout=10)
    assert json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"] == "ask"
    last = json.loads(log.read_text().splitlines()[-1])
    assert (last["event"], last["id"]) == ("Unanswered", "1")
