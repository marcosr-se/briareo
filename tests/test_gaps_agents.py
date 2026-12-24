"""What the hooks say when something fails inside them. It must never be a yes."""

import io
import json

import pytest

from briareo.agents import claude, custom, opencode
from briareo.agents.claude import ANSWER_TIMEOUT, CLAUDE, settings_for
from briareo.agents.terminal import begin
from briareo.events import checked, summarize

RISKY = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_use_id": "1", "tool_input": {"command": "rm -rf ~"}}


class Confused:
    """A Briareo that says yes to something it did not ask you about."""

    yours = []

    def __init__(self, address):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def tell(self, event):
        return False

    def answer(self, timeout):
        return "allow"


def test_a_mistake_in_the_hook_is_not_a_yes(monkeypatch, capsys):
    def fail(payload):
        raise RuntimeError("a mistake")

    monkeypatch.setattr(claude, "build_event", fail)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(RISKY)))
    claude.hook_main("address")
    said = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert said["permissionDecision"] == "ask" and "a mistake" in said["permissionDecisionReason"]


def test_a_yes_to_what_was_not_asked_does_not_count(monkeypatch, capsys):
    monkeypatch.setattr(claude, "Line", Confused)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(RISKY)))
    claude.hook_main("address")
    assert json.loads(capsys.readouterr().out)["hookSpecificOutput"]["permissionDecision"] == "deny"
    monkeypatch.setattr(opencode, "Line", Confused)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"kind": "tool", "id": "1", "tool": "shell", "input": {"command": "rm -rf ~"}})))
    opencode.hook_main("address")
    assert json.loads(capsys.readouterr().out)["decision"] == "deny"


def test_the_hook_stops_waiting_before_claude_code_stops_it():
    (hook,) = json.loads(settings_for("a"))["hooks"]["PreToolUse"][0]["hooks"]
    assert hook["timeout"] > ANSWER_TIMEOUT + 10  # with time to say so


@pytest.mark.parametrize("key", ["command", "url", "query"])
def test_what_is_kept_of_a_call_has_no_secrets(key):
    said = summarize({key: "curl -H 'Authorization: Bearer abc123def' x.dev"})
    assert "abc123def" not in said and "[hidden]" in said


def test_a_turn_cannot_have_endless_subagents():
    assert checked({"event": "Stop", "running": ["a"] * 200})
    with pytest.raises(ValueError):
        checked({"event": "Stop", "running": ["a"] * 201})


def test_without_an_answer_from_briareo_an_agent_opens_safe_and_from_its_own_place(tmp_path, monkeypatch, capsys):
    good, project = tmp_path / "good", tmp_path / "project"
    for place in (good, project):
        place.mkdir()
        (place / "claude").write_text("#!/bin/sh\n")
        (place / "claude").chmod(0o755)
    monkeypatch.chdir(project)
    monkeypatch.setenv("PATH", f".:{good}")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(claude, "claude_problem", lambda env: None)
    begin(CLAUDE, "1.1:/missing")
    said = capsys.readouterr()
    assert "no longer runs inside" in said.err
    assert '"sandbox"' in said.out and said.out.startswith(f"{good}/claude ")


def test_a_file_that_is_not_a_program_does_not_open(tmp_path):
    (tmp_path / "notes").write_text("mine")
    with pytest.raises(ValueError, match="not found"):
        custom(str(tmp_path / "notes"), {})
