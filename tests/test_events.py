import json
import stat
import subprocess
import sys

from briareo.events import (
    HOOK_EVENTS, IDLE, WAITING, WORKING, LogReader, answer_path, settings_for, state_after, write_answer,
)

CALL = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_use_id": "toolu_1"}
RISKY = CALL | {"tool_input": {"command": "rm -rf ~"}}


def run_hook(log, payload, timeout=540):
    code = f"from pathlib import Path; from briareo.events import hook_main; hook_main(Path({str(log)!r}), {timeout})"
    done = subprocess.run([sys.executable, "-c", code], input=json.dumps(payload), text=True,
                          capture_output=True, check=True)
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
    assert state_after({"event": "PermissionRequest"}, WORKING) == WAITING
    assert state_after({"event": "Notification", "kind": "idle_prompt"}, IDLE) == IDLE
    assert state_after({"event": "Stop"}, WORKING) == IDLE


def test_settings_cover_every_event(tmp_path):
    assert set(json.loads(settings_for(tmp_path / "a b"))["hooks"]) == set(HOOK_EVENTS)


def test_settings_keep_the_hooks_on(tmp_path):
    assert json.loads(settings_for(tmp_path / "a"))["disableAllHooks"] is False
