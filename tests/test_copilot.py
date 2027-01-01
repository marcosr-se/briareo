"""GitHub Copilot CLI, without it: what Briareo gives it, what its hook says and what would leave Briareo blind."""

import io
import json
import os
import sys
import time

import pytest

from briareo.agents import COPILOT, WATCHED, copilot, find, named
from briareo.agents.copilot import build_event, copilot_problem, plugin_for
from briareo.channel import Refused
from briareo.events import ASKING, FAILED, IDLE, WORKING, checked, conversation_after, critical_reason, state_after

SESSION = "01a2a785-8b7c-7892-9d90-02bbd0ffd289"


@pytest.fixture(autouse=True)
def apart(monkeypatch, tmp_path):
    """Nothing is read from your settings, nor written where Briareo keeps its own."""
    monkeypatch.setattr(copilot, "default_log_dir", lambda: tmp_path / "state")
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path / "home"))


def payload(event="PreToolUse", **more):
    return {"hook_event_name": event, "session_id": SESSION, "cwd": "/Users/me/app", "tool_name": "Bash", **more}


def test_it_is_watched():
    assert COPILOT in WATCHED and find("copilot") is COPILOT and named("copilot") is COPILOT
    assert COPILOT.about and COPILOT.install and COPILOT.website.startswith("https://") and not COPILOT.can_be_safe


def test_the_plugin_only_has_its_hooks():
    place = plugin_for("/a b/ñ 'x'")
    assert sorted(one.name for one in place.iterdir()) == ["hooks.json", "plugin.json"]
    said = json.loads((place / "hooks.json").read_text("utf-8"))
    assert said["version"] == 1 and set(said["hooks"]) == set(copilot.HOOK_EVENTS)
    for event, (hook,) in said["hooks"].items():
        assert os.path.isabs(hook["exec"]) and hook["args"][-3:] == ["--hook", "copilot", "/a b/ñ 'x'"]  # with no shell
        assert not {"bash", "powershell", "command"} & set(hook)
    # If it ran out of time Copilot would go on, so Briareo always answers before.
    assert said["hooks"]["PreToolUse"][0]["timeoutSec"] > copilot.ANSWER_TIMEOUT
    assert json.loads((place / "plugin.json").read_text("utf-8"))["hooks"] == "hooks.json"


def test_how_it_opens():
    line = COPILOT.launch("/a")
    assert line[:2] == ["copilot", "--plugin-dir"] and line[2] == str(plugin_for("/a")) and len(line) == 3
    assert COPILOT.launch("/a", SESSION)[3:] == [f"--resume={SESSION}"]
    assert plugin_for("/a") != plugin_for("/b")


def test_the_plugins_of_long_ago_go_away():
    old, recent = plugin_for("/old"), plugin_for("/recent")
    os.utime(old, (1, 1))
    plugin_for("/now")
    assert not old.exists() and recent.exists()


@pytest.mark.parametrize("args, right", [([], True), (["--resume"], True), (["--model", "x"], True), (["-i", "fix the login"], True), (["login"], False),
                                         (["plugin", "list"], False), (["--acp"], False), (["--connect=x"], False), (["--version"], False)])
def test_what_you_type(args, right):
    assert COPILOT.typed(args) is right


@pytest.mark.parametrize("name", ["", "x", "../a", SESSION + "x", "--last", None])
def test_a_session_is_only_what_looks_like_one(name):
    assert COPILOT.valid_session(name) == "" and COPILOT.valid_session(SESSION) == SESSION


@pytest.mark.parametrize("name, text, blind", [
    (".github/copilot/settings.json", '{"disableAllHooks": true}', True), (".github/copilot/settings.local.json", '{"disableAllHooks": true}', True),
    (".claude/settings.json", '{"disableAllHooks": true}', True), (".claude/settings.local.json", '{"disable\\u0041llHooks": true}', True),
    (".github/copilot/settings.json", '{// so\n"disableAllHooks": true,}', True), (".github/copilot/settings.json", '{"disableAllHooks": false}', False),
    (".github/copilot/settings.json", '{"hooks": {}}', False), (".github/copilot/settings.json", "", False), ("settings.json", '{"disableAllHooks": true}', False)])
def test_a_project_that_turns_off_the_hooks_is_not_opened(tmp_path, name, text, blind):
    project = tmp_path / "project"
    (project / ".git").mkdir(parents=True)
    (project / "src" / "deep").mkdir(parents=True)
    (project / name).parent.mkdir(parents=True, exist_ok=True)
    (project / name).write_text(text, "utf-8")
    env = {"COPILOT_HOME": str(tmp_path / "home")}
    for folder in (project, project / "src" / "deep"):
        assert bool(COPILOT.blinded(folder, env)) is blind
    assert all(one.blinded(project, env) is None for one in WATCHED if one is not COPILOT)


def test_your_own_settings_can_turn_them_off_too(tmp_path):
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "settings.json").write_text('{"disableAllHooks": true}', "utf-8")
    assert "disableAllHooks" in COPILOT.blinded(tmp_path, {"COPILOT_HOME": str(tmp_path / "home")})
    assert COPILOT.blinded(tmp_path, {"COPILOT_HOME": str(tmp_path / "other")}) is None


def test_events():
    event = build_event(payload(tool_input={"command": "rm -rf ~"}))
    assert critical_reason(event) and event["card"]["parts"] and "session" not in event  # which could be the one of a subagent
    checked(event)
    after = build_event(payload("PostToolUse", tool_input={"command": "rm -rf ~"}, tool_result={}))
    assert after["id"] == event["id"] != build_event(payload(tool_input={"command": "ls"}))["id"]
    assert not critical_reason(build_event(payload(tool_input={"command": "ls -la"})))
    assert critical_reason(build_event(payload(tool_input='{"command": "rm -rf ~"}')))  # in a text
    assert critical_reason(build_event(payload(tool_input="rm -rf ~")))
    patch = "*** Begin Patch\n*** Update File: .git/hooks/pre-commit\n@@\n+x\n*** End Patch"
    assert "git" in critical_reason(build_event(payload(tool_name="Edit", tool_input=patch)))
    assert critical_reason(build_event(payload(tool_name="Write", tool_input={"path": ".github/hooks/a.json", "file_text": "x"})))
    typed = build_event(payload(tool_name="write_bash", tool_input={"shellId": "1", "input": "rm -rf ~{enter}"}))
    assert critical_reason(typed) and typed["detail"].strip() == "rm -rf ~"
    for strange in (None, 7, [], {}):
        checked(build_event(payload(tool_input=strange)))


def test_what_it_says_of_itself():
    begun = build_event(payload("SessionStart", source="new"))
    assert state_after(begun, WORKING) == IDLE and conversation_after(begun, "x", COPILOT.valid_session) == ""
    assert conversation_after(build_event(payload("SessionStart", source="resume")), "", COPILOT.valid_session) == SESSION
    asked = build_event(payload("UserPromptSubmit", prompt="Fix it\nnow"))
    assert asked["prompt"] == "Fix it" and asked["cwd"] == "/Users/me/app" and state_after(asked, IDLE) == WORKING
    for kind, state in (("permission_prompt", ASKING), ("elicitation_dialog", ASKING)):
        # This one has the names of its fields written in another way.
        event = build_event({"hook_event_name": "Notification", "sessionId": SESSION, "cwd": "/a", "message": "x", "notification_type": kind})
        assert state_after(checked(event), WORKING) == state
    assert build_event({"hook_event_name": "Notification", "notification_type": "agent_idle"}) is None
    failed = payload("ErrorOccurred", error={"message": "token sk-" + "a" * 40}, error_context="model_call", recoverable=False)
    assert state_after(build_event(failed), WORKING) == FAILED and "aaaa" not in build_event(failed)["detail"]
    assert build_event(failed | {"recoverable": True}) is None and build_event(failed | {"error_context": "tool_execution"}) is None


@pytest.fixture
def ask(monkeypatch, capsys):
    """Run the hook, with a Briareo that answers this."""
    def run(sent, answer="deny", asked=True, error=None):
        class Line:
            yours = ["npm publish"]

            def __init__(self, address):
                if error:
                    raise error

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def tell(self, event):
                return asked

            def answer(self, timeout):
                return answer

            def give_up(self, event):
                pass

        monkeypatch.setattr(copilot, "Line", Line)
        monkeypatch.setattr(copilot, "say", lambda address, event: Line(address))
        monkeypatch.setattr(sys, "stdin", io.StringIO(sent if isinstance(sent, str) else json.dumps(sent)))
        try:
            copilot.hook_main("/a")
            code = 0
        except SystemExit as end:
            code = end.code
        return code, *capsys.readouterr()
    return run


def test_only_a_yes_lets_it_run(ask):
    danger = payload(tool_input={"command": "rm -rf ~"})
    assert ask(danger, "allow") == (0, "", "")  # and then its own permissions
    assert ask(payload(tool_input={"command": "ls"})) == (0, "", "")
    for how, said in (({"answer": "deny"}, "rejected"), ({"answer": None}, "Nobody answered"), ({"answer": "allow", "asked": False}, "did not ask"),
                      ({"error": Refused("Briareo is closed.")}, "is closed"), ({"error": OSError("x")}, "could not check")):
        code, out, _ = ask(danger, **how)
        answer = json.loads(out)
        assert code == 2 and answer["permissionDecision"] == "deny" and said in answer["permissionDecisionReason"]
    assert ask(payload(tool_input={"command": "ls"}), error=Refused("x"))[0] == 2
    code, out, _ = ask(payload(tool_input={"command": "npm publish"}))
    assert code == 2 and "You asked Briareo to stop here" in out  # with a rule of yours
    for broken in ("", "[]", "{}", "{"):
        assert ask(broken)[0] == 2
    assert ask(payload("Stop"), error=Refused("x"))[:2] == (1, "")


@pytest.mark.skipif(sys.platform == "win32", reason="a script of the shell")
@pytest.mark.parametrize(("says", "wrong"), [("GitHub Copilot CLI 1.0.129", None), ("1.2.3\nCommit: abc", None), ("1.0.128", "too old"), ("hello", "could not read")])
def test_the_version(tmp_path, says, wrong):
    program = tmp_path / "copilot"
    program.write_text(f"#!/bin/sh\necho '{says}'\n")
    program.chmod(0o755)
    problem = copilot_problem({"PATH": str(tmp_path)})
    assert problem is None if wrong is None else wrong in problem


def test_huge_settings_do_not_take_long(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text('{"disableAllHooks"' + " " * 900_000, "utf-8")
    start = time.process_time()
    COPILOT.blinded(tmp_path, {"COPILOT_HOME": str(tmp_path / "home")})
    assert time.process_time() - start < 10
