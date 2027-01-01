"""Grok Build, without it: what Briareo gives it, what its hook says and what would leave Briareo blind."""

import io
import json
import os
import shlex
import sys

import pytest

from briareo.agents import GROK, WATCHED, find, grok, named
from briareo.agents.grok import build_event, grok_problem, plugin_for
from briareo.channel import Refused
from briareo.events import ASKING, FAILED, IDLE, WORKING, checked, conversation_after, critical_reason, state_after

SESSION, CHILD = "01a2a785-8b7c-7892-9d90-02bbd0ffd289", "01a2a785-8b7c-7892-9d90-02bbd0ffd290"


@pytest.fixture(autouse=True)
def apart(monkeypatch, tmp_path):
    """Nothing is written where Briareo keeps its own."""
    monkeypatch.setattr(grok, "default_log_dir", lambda: tmp_path / "state")


def payload(event="pre_tool_use", **more):
    return {"hookEventName": event, "sessionId": SESSION, "cwd": "/Users/me/app", "workspaceRoot": "/Users/me/app", **more}


def tool(given, name="run_terminal_command", event="pre_tool_use", **more):
    return payload(event, toolName=name, toolUseId="call_1", toolInput=given, toolInputTruncated=False, **more)


def test_it_is_watched():
    assert GROK in WATCHED and find("grok") is GROK and named("grok") is GROK
    assert GROK.about and GROK.install and GROK.website.startswith("https://") and not GROK.can_be_safe and not GROK.speaks_first
    assert not named("cursor-agent").watched  # the one before is another program


def test_the_plugin_only_has_its_hooks():
    address = "/a/b" if sys.platform == "win32" else "/a b/ñ 'x'"
    place = plugin_for(address)
    assert sorted(str(one.relative_to(place)) for one in place.rglob("*") if one.is_file()) == [os.path.join("hooks", "hooks.json"), "plugin.json"]
    hooks = json.loads((place / "hooks" / "hooks.json").read_text("utf-8"))["hooks"]
    assert set(hooks) == set(grok.HOOK_EVENTS)
    for event, ((only,),) in ((event, [group["hooks"] for group in groups]) for event, groups in hooks.items()):
        assert only["type"] == "command" and only["command"].endswith(shlex.join(["--hook", "grok", address]))
        assert only.get("failClosed", False) is (event == "PreToolUse")  # if it fails, the tool does not run
    assert hooks["PreToolUse"][0]["hooks"][0]["timeout"] > grok.ANSWER_TIMEOUT


def test_a_project_cannot_know_the_name_of_the_plugin():
    names = {json.loads((plugin_for(address) / "plugin.json").read_text("utf-8"))["name"] for address in ("/a", "/b")}
    assert len(names) == 2 and all(name.startswith("briareo-") for name in names)


def test_how_it_opens():
    assert GROK.launch("/a") == ["grok", "--plugin-dir", str(plugin_for("/a"))]
    assert GROK.launch("/a", SESSION)[3:] == ["--resume", SESSION]


@pytest.mark.parametrize("args, right", [([], True), (["--resume"], True), (["-m", "x"], True), (["fix the login"], True), (["login"], False),
                                         (["agent", "stdio"], False), (["dashboard"], False), (["--leader"], False), (["cloud", "send"], False), (["--version"], False)])
def test_what_you_type(args, right):
    assert GROK.typed(args) is right


@pytest.mark.parametrize("name", ["", "x", "../a", SESSION + "x", "--last", None])
def test_a_session_is_only_what_looks_like_one(name):
    assert GROK.valid_session(name) == "" and GROK.valid_session(SESSION) == SESSION


@pytest.mark.parametrize("name, text, blind", [
    ("requirements.toml", "allow_managed_hooks_only = true", True), ("managed_config.toml", "allowManagedHooksOnly = 1", True),
    ("config.toml", "[cli]\nuse_leader = true", True), ("config.toml", "[cli]\nuse_leader = false", False), ("config.toml", "cli = 3", False),
    ("config.toml", "[models]\ndefault = 'x'", False), ("config.toml", "what", False), ("config.toml", "", False)])
def test_settings_that_leave_it_without_hooks(tmp_path, name, text, blind):
    (tmp_path / name).write_text(text, "utf-8")
    assert bool(GROK.blinded(tmp_path, {"GROK_HOME": str(tmp_path)})) is blind


def test_events():
    event = build_event(tool({"command": "rm -rf ~"}))
    assert critical_reason(event) and event["card"]["parts"] and event["session"] == SESSION and event["id"] == "call_1"
    checked(event)
    assert build_event(tool({"command": "rm -rf ~"}, event="post_tool_use", toolResult={}))["id"] == event["id"]
    assert not critical_reason(build_event(tool({"command": "ls -la"})))
    assert critical_reason(build_event(tool({"command": "rm -rf ~"}, "monitor")))
    assert critical_reason(build_event(tool({"file_path": ".grok/hooks/a.json", "old_string": "", "new_string": "x"}, "search_replace")))
    for strange in (None, 7, [], {}):
        checked(build_event(tool(strange)))


def test_the_names_can_come_in_another_way():
    for name in ("PreToolUse", "preToolUse", "pre_tool_use"):
        assert critical_reason(build_event({"hook_event_name": name, "session_id": SESSION, "cwd": "/a", "tool_name": "Bash", "tool_input": {"command": "rm -rf ~"}}))


def test_what_is_cut_is_not_judged():
    for given in ({"toolInput": '{"command": "true [truncated]', "toolInputTruncated": True}, {"toolInput": "rm"}):
        with pytest.raises(Refused):
            build_event(payload(toolName="run_terminal_command", **given))


def test_what_it_says_of_itself():
    begun = build_event(payload("session_start", source="startup"))
    assert state_after(checked(begun), WORKING) == IDLE and conversation_after(begun, "x", GROK.valid_session) == ""
    assert conversation_after(build_event(payload("session_start", source="resume")), "", GROK.valid_session) == SESSION
    asked = build_event(payload("user_prompt_submit", prompt="Fix it\nnow"))
    assert asked["prompt"] == "Fix it" and asked["cwd"] == "/Users/me/app" and state_after(asked, IDLE) == WORKING
    tasks = [{"id": "a", "type": "subagent", "status": "running"}, {"id": "b", "type": "shell", "status": "running"}, 3]
    assert state_after(checked(build_event(payload("stop", reason="end_turn", backgroundTasks=tasks))), WORKING) == WORKING
    assert state_after(build_event(payload("stop", reason="end_turn", backgroundTasks=tasks[1:])), WORKING) == IDLE
    assert build_event(payload("stop", reason="shutdown")) is None
    assert state_after(build_event(payload("stop_cancelled", reason="user_interrupt")), WORKING) == IDLE
    assert state_after(checked(build_event(payload("notification", notificationType="permission_prompt", message="x"))), WORKING) == ASKING
    assert build_event(payload("notification", notificationType="idle_prompt")) is None
    failed = build_event(payload("stop_failure", error="authentication_failed", errorDetails="token sk-" + "a" * 40))
    assert state_after(checked(failed), WORKING) == FAILED and "aaaa" not in failed["detail"] and "grok login" in GROK.failure(failed["error"])


def test_a_subagent_is_not_the_conversation():
    child = {"sessionId": CHILD, "subagentType": "explore"}
    event = build_event(tool({"command": "rm -rf ~"}) | child)
    assert critical_reason(event) and event["subagent"] == CHILD and "session" not in event
    for name in ("user_prompt_submit", "session_end"):
        assert build_event(payload(name) | child) is None
    for name in ("subagent_stop", "stop_cancelled"):
        assert build_event(payload(name) | child) == {"event": "SubagentStop", "subagent": CHILD}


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

        monkeypatch.setattr(grok, "Line", Line)
        monkeypatch.setattr(grok, "say", lambda address, event: Line(address))
        monkeypatch.setattr(sys, "stdin", io.StringIO(sent if isinstance(sent, str) else json.dumps(sent)))
        try:
            grok.hook_main("/a")
            code = 0
        except SystemExit as end:
            code = end.code
        return code, capsys.readouterr().out
    return run


def test_only_a_yes_lets_it_run(ask):
    danger = tool({"command": "rm -rf ~"})
    # It has to say something, because saying nothing is a failure. Its own permissions come after.
    for code, out in (ask(danger, "allow"), ask(tool({"command": "ls"}))):
        assert code == 0 and json.loads(out) == {"decision": "allow"}
    for how, said in (({"answer": "deny"}, "rejected"), ({"answer": None}, "Nobody answered"), ({"answer": "allow", "asked": False}, "did not ask"),
                      ({"error": Refused("Briareo is closed.")}, "is closed"), ({"error": OSError("x")}, "could not check")):
        code, out = ask(danger, **how)
        assert code == 2 and json.loads(out)["decision"] == "deny" and said in json.loads(out)["reason"]
    assert ask(tool({"command": "ls"}), error=Refused("x"))[0] == 2
    code, out = ask(tool({"command": "npm publish"}))
    assert code == 2 and "You asked Briareo to stop here" in out  # with a rule of yours
    code, out = ask(payload(toolName="x", toolInput="{ [truncated]", toolInputTruncated=True), "allow")
    assert code == 2 and "too long" in out
    for broken in ("", "[]", "{}", "{", '{"hookEventName": "other"}'):
        assert ask(broken)[0] == 2
    assert ask(payload("stop"), error=Refused("x")) == (1, "")


@pytest.mark.skipif(sys.platform == "win32", reason="a script of the shell")
@pytest.mark.parametrize(("says", "wrong"), [("grok 2.0.31 (6601fc1d2a9d, public 1.0.122) [unified]", None), ("grok 1.0.122", "too old"), ("hello", "could not read")])
def test_the_version(tmp_path, says, wrong):
    program = tmp_path / "grok"
    program.write_text(f"#!/bin/sh\necho '{says}'\n")
    program.chmod(0o755)
    problem = grok_problem({"PATH": str(tmp_path)})
    assert problem is None if wrong is None else wrong in problem
