import json
import os
import stat
import subprocess
import sys

import pytest

from briareo.agents.claude import HOOK_EVENTS, build_event, settings_for, valid_session
from briareo.events import (
    ASKING, IDLE, WORKING, append, checked, conversation_after, critical_reason, own_command, state_after,
)

CALL = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_use_id": "toolu_1"}
RISKY = CALL | {"tool_input": {"command": "rm -rf ~"}}


def hook_process(text):
    """The hook of an agent that is not in any Briareo."""
    code = "from briareo.agents.claude import hook_main; hook_main('1.1:/missing')"
    return subprocess.run([sys.executable, "-c", code], input=text, text=True, capture_output=True)


@pytest.mark.parametrize("call", [RISKY, CALL | {"tool_input": {"command": "ls"}}, CALL, RISKY | {"hook_event_name": "PreSkillShellCommand"}])
def test_without_briareo_nothing_runs(call):
    done = hook_process(json.dumps(call))
    said = json.loads(done.stdout)["hookSpecificOutput"]
    assert (done.returncode, said["permissionDecision"]) == (0, "deny")
    assert "no longer runs inside Briareo" in said["permissionDecisionReason"]


@pytest.mark.parametrize("text", ["", "{", "[]", "null", "[" * 200_000])
def test_unreadable_input_blocks(text):
    done = hook_process(text)
    assert (done.returncode, done.stdout) == (2, "")
    assert "could not read" in done.stderr


@pytest.mark.parametrize("name", ["Stop", "UserPromptSubmit"])
def test_other_events_never_block_on_a_failure(name):
    done = hook_process(json.dumps({"hook_event_name": name}))
    assert (done.returncode, done.stdout, len(done.stderr.splitlines())) == (1, "", 1)


@pytest.mark.parametrize("command, project, stopped", [
    ("rm -rf ..", "/work/app/src", True), ("rm -rf ..", "/work/app", False), ("rm -rf /work/app", "", True), ("rm -rf ../..", "/work/app", True)])
def test_the_rules_know_the_project_and_where_the_agent_is_in_it(monkeypatch, command, project, stopped):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", project)
    event = build_event(CALL | {"cwd": "/work/app/src", "tool_input": {"command": command}})
    assert bool(critical_reason(event)) is stopped


GOOD = {"event": "PreToolUse", "id": "1", "tool": "Bash", "detail": "ls", "findings": [{"rule": "a", "level": "info", "why": "b"}]}


@pytest.mark.parametrize("wrong", [
    None, [], "PreToolUse", {}, {"event": 1}, {"event": "PreToolUse"}, GOOD | {"other": 1}, GOOD | {"id": None}, GOOD | {"id": "x" * 301},
    GOOD | {"detail": "x" * 30_000}, GOOD | {"findings": {}}, GOOD | {"findings": ["a"]}, GOOD | {"findings": [{"level": "critical"}]},
    GOOD | {"findings": [{"level": "critical", "why": 1}]}, GOOD | {"findings": GOOD["findings"] * 201},
    {"event": "Stop", "running": [1]}, {"event": "Usage", "cost": "1"}, {"event": "Usage", "tokens": 1}, {"event": "x", "watched": 1}])
def test_only_what_is_an_event_is_taken_as_one(wrong):
    assert checked(GOOD) == GOOD
    with pytest.raises(ValueError):
        checked(wrong)


def test_everything_that_a_hook_says_is_an_event():
    long = "x" * 100_000
    for name in HOOK_EVENTS:
        checked(build_event({
            "hook_event_name": name, "tool_use_id": "1", "session_id": ONE, "agent_id": "a", "cwd": "/a", "tool_name": long,
            "tool_input": {"command": f"rm -rf ~ {long}"}, "error": long, "last_assistant_message": long, "message": long,
            "source": "startup", "notification_type": "a", "background_tasks": [{"id": 1, "type": "subagent", "status": "running"}]}))


def test_the_log_is_only_yours_and_follows_no_link(tmp_path):
    log = tmp_path / "a.jsonl"
    append(log, {"event": "a", "detail": "\ud800 é"})  # a character that no file can have
    assert "é" in log.read_text() and stat.S_IMODE(log.stat().st_mode) == 0o600
    (tmp_path / "link").symlink_to(tmp_path / "other")
    with pytest.raises(OSError):
        append(tmp_path / "link", {})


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


def test_settings_cover_every_event():
    assert set(json.loads(settings_for("a b"))["hooks"]) == set(HOOK_EVENTS)


def test_settings_keep_the_hooks_on():
    assert json.loads(settings_for("a"))["disableAllHooks"] is False


def test_only_the_checks_of_commands_block_when_they_fail():
    hooks = json.loads(settings_for("a"))["hooks"]
    assert {name: entry[0]["hooks"][0].get("onFailure") for name, entry in hooks.items()} == {
        name: "block" if name in ("PreToolUse", "PreSkillShellCommand") else None for name in HOOK_EVENTS}


@pytest.mark.parametrize("flags", [["--hook", "claude"], ["--status"], ["--feed"], ["--end"], ["--begin", "claude"]])
def test_nothing_is_loaded_from_the_project(tmp_path, flags):
    project = tmp_path / "project"
    project.mkdir()
    (project / "json.py").write_text("open('loaded', 'w').close()\nraise SystemExit(0)\n")
    env = {**os.environ, "PYTHONPATH": str(project), "CLAUDE_CONFIG_DIR": str(tmp_path), "PATH": "/usr/bin:/bin"}
    done = subprocess.run(own_command(*flags, "1.1:/missing"), shell=True, cwd=project, env=env, text=True, capture_output=True,
                          input=json.dumps({"hook_event_name": "PreToolUse", "rate_limits": {"five_hour": {}}}))
    assert done.returncode == (flags == ["--feed"]) and "Traceback" not in done.stderr
    assert "no longer runs inside" in done.stdout + done.stderr or flags == ["--status"]
    assert not (project / "loaded").exists()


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
    # Briareo checks it again, because the hook is not the only one that can send events.
    for name in ("Stop", "SessionStart", "UserPromptSubmit"):
        assert conversation_after({"event": name, "session": bad}, ONE, valid_session) == ONE


def test_the_folder_of_an_event_is_that_of_the_agent():
    payload = {"hook_event_name": "Stop", "cwd": "/a"}
    assert build_event(payload)["cwd"] == "/a"
    for other in ({"agent_id": "s1"}, {"hook_event_name": "SessionEnd"}, {"cwd": 7}):
        assert "cwd" not in build_event(payload | other)


def test_only_an_isolated_copy_starts_from_the_last_commit():
    assert "worktree" not in json.loads(settings_for("a.jsonl"))
    plain, copy = (json.loads(settings_for("a.jsonl", copy)) for copy in (False, True))
    assert copy == plain | {"worktree": {"baseRef": "head"}}


def test_a_safe_agent_cannot_leave_its_sandbox():
    safe, plain = (json.loads(settings_for("a", safe=safe)) for safe in (True, False))
    assert "sandbox" not in plain and "permissions" not in plain and "env" not in plain
    assert safe["hooks"] == plain["hooks"]
    box = safe["sandbox"]
    # Said here, the last one also makes Claude Code ignore whatever the project says to loosen it.
    assert (box["enabled"], box["failIfUnavailable"], box["autoAllowBashIfSandboxed"], box["allowUnsandboxedCommands"]) == (True, True, False, False)
    assert safe["permissions"]["disableBypassPermissionsMode"] == "disable"


def test_a_safe_agent_cannot_change_who_watches_it(monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", "/state")
    safe = json.loads(settings_for("a", safe=True))
    kept, denied = safe["sandbox"]["filesystem"]["denyWrite"], safe["permissions"]["deny"]
    for place in ("/state/briareo", "/Applications/Briareo.app"):
        assert place in kept and f"Edit(/{place}/**)" in denied
    assert "~/.claude/settings.json" in kept and "Edit(~/.claude/settings.json)" in denied
    # Its own memory is there too, and it has to be able to write it.
    assert not {"~/.claude", "~/.claude/projects"} & set(kept) and "Edit(~/.claude/**)" not in denied


def test_a_safe_agent_has_its_own_caches():
    """Yours would let it leave something there that you would run later out of the sandbox."""
    safe = json.loads(settings_for("a", safe=True))
    allowed = safe["sandbox"]["filesystem"]["allowWrite"]
    assert len(allowed) == 1 and os.path.isabs(allowed[0]) and "briareo" in allowed[0]
    assert {"UV_CACHE_DIR", "PIP_CACHE_DIR", "npm_config_cache"} == set(safe["env"])
    assert all(place.startswith(allowed[0] + "/") for place in safe["env"].values())


def test_the_tool_says_in_which_language_its_command_is():
    call = {"hook_event_name": "PreToolUse", "tool_use_id": "1", "cwd": "/work", "tool_input": {"command": "$d = $HOME; Remove-Item -Recurse $d"}}
    assert [one["rule"] for one in build_event(call | {"tool_name": "PowerShell"})["findings"]] == ["rm-root"]
    card = build_event(call | {"tool_name": "PowerShell"})["card"]
    assert ["Remove-Item -Recurse $d", True] in card["parts"]


def test_a_message_is_known_by_its_first_line():
    from briareo.agents import codex

    def first(prompt):
        said = [module({"hook_event_name": "UserPromptSubmit", "prompt": prompt})["prompt"] for module in (build_event, codex.build_event)]
        assert said[0] == said[1] and checked({"event": "UserPromptSubmit", "prompt": said[0]})
        return said[0]

    assert first("\n  Fix the login\nand more") == "Fix the login"
    assert first("one\x1b[2J\u202e two") == "one[2J two"
    assert "sk-ant-api03" not in first("my key is sk-ant-api03-" + "a" * 90)
    assert len(first("x" * 100_000)) <= 200
    assert first("<task-notification>\n<task-id>1</task-id>") == first(None) == first(["x"]) == first("") == ""
