"""Codex, without it: what Briareo gives it, what its hook says and what the window knows meanwhile."""

import io
import json
import sys
import time
import tomllib

import pytest

from briareo.agents import CODEX, codex
from briareo.agents.codex import build_event, codex_problem, fingerprint, settings_for
from briareo.channel import Refused
from briareo.events import ASKING, FAILED, IDLE, NOT_WATCHED, READY, STARTING, WORKING, checked, critical_reason, state_after
from briareo.hub import Hub

SESSION = "01a2a785-8b7c-7892-9d90-02bbd0ffd289"


def given(words):
    """The settings, as Codex reads them."""
    assert words[::2] == ["-c"] * (len(words) // 2)
    return dict(word.split("=", 1) for word in words[1::2])


def value(text):
    return tomllib.loads(f"it = {text}")["it"]


def payload(event="PreToolUse", **more):
    return {"hook_event_name": event, "session_id": SESSION, "cwd": "/Users/me/app", "tool_name": "Bash", "tool_use_id": "call_1", **more}


def test_the_fingerprint_is_the_one_of_codex():
    # The ones that Codex 0.180.0 has in its own tests, in core/tests/suite/hooks.rs.
    assert fingerprint("PreToolUse", {"type": "command", "command": "a", "timeout": 1, "async": False}).startswith("sha256:")
    one = fingerprint("PreToolUse", {"type": "command", "command": "ñ \"a\" 'b'", "timeout": 600, "async": False, "onFailure": "block"})
    import hashlib
    text = '{"event_name":"pre_tool_use","hooks":[{"async":false,"command":"ñ \\"a\\" \'b\'","onFailure":"block","timeout":600,"type":"command"}]}'
    assert one == "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def test_only_its_own_hooks_are_approved():
    found = given(settings_for("/a b/ñ"))
    assert found["features.hooks"] == "true"
    state = value(found["hooks.state"])
    events = [name.removeprefix("hooks.") for name in found if name.startswith("hooks.") and name != "hooks.state"]
    assert len(state) == len(events) == len(codex.HOOK_EVENTS)
    for event in events:
        ((group),) = value(found[f"hooks.{event}"])
        (hook,) = group["hooks"]
        assert state[f"{codex.SOURCE}:{codex._label(event)}:0:0"] == {"enabled": True, "trusted_hash": fingerprint(event, hook)}
        assert hook.get("onFailure") == ("block" if event == "PreToolUse" else None)
    assert not any("dangerously" in word or "bypass" in word for word in settings_for("/a", True))


def test_safe_mode():
    plain, safe = given(settings_for("/a")), given(settings_for("/a", True))
    assert "sandbox_mode" not in plain and value(safe["sandbox_mode"]) == "workspace-write"
    assert value(safe["approval_policy"]) == "on-request" and value(safe["approvals_reviewer"]) == "user"
    assert value(safe["sandbox_workspace_write"]) == {"network_access": False, "writable_roots": []}
    assert CODEX.launch("/a", SESSION)[:4] == ["codex", "resume", SESSION, "--no-daemon"]
    assert CODEX.stays_safe(["--model", "x", "fix the bug"]) and CODEX.stays_safe([])
    for args in (["-s", "read-only"], ["--sandbox=danger-full-access"], ["--yolo"], ["-c", "sandbox_mode=x"], ["--ask-for-approval", "never"], ["-anever"], ["-C", "/"], ["--cd=/"]):
        assert not CODEX.stays_safe(args)


@pytest.mark.parametrize(("args", "right"), [([], True), (["resume", "--last"], True), (["fork"], True), (["exec", "x"], False), (["login"], False),
                                             (["--remote=ws://x"], False), (["app-server"], False),
                                             (["--disable", "hooks"], False), (["-c", "features.hooks=false"], False), (["-chooks.state={}"], False),
                                             (["fix the hooks of the app"], True), (["-c", "model=x"], True)])
def test_what_you_type(args, right):
    assert CODEX.typed(args) is right


@pytest.mark.parametrize("name", ["", "x", "../a", SESSION + "x", "--last", None])
def test_a_session_is_only_what_looks_like_one(name):
    assert CODEX.valid_session(name) == ""
    assert CODEX.valid_session(SESSION) == SESSION


def test_events():
    event = build_event(payload(tool_input={"command": "rm -rf ~"}))
    assert critical_reason(event) and event["card"]["parts"] and event["id"] == "call_1" and "cwd" not in event
    checked(event)
    assert not critical_reason(build_event(payload(tool_input={"command": "ls -la"})))
    patch = build_event(payload(tool_name="apply_patch", tool_input={
        "command": "*** Begin Patch\n*** Update File: .git/hooks/pre-commit\n@@\n+rm -rf ~\n*** End Patch"}))
    assert "Git" in critical_reason(patch) or "git" in critical_reason(patch)
    harmless = build_event(payload(tool_name="apply_patch", tool_input={"command": "*** Begin Patch\n*** Add File: notes.md\n+rm -rf ~\n*** End Patch"}))
    assert not critical_reason(harmless)
    assert build_event(payload("UserPromptSubmit", tool_use_id=None))["cwd"] == "/Users/me/app"
    resumed = build_event(payload("PostModelRequest", error=None))
    assert (state_after(resumed, FAILED), state_after(resumed, IDLE)) == (WORKING, IDLE)
    assert build_event(payload("PostModelRequest", error="x", kind="background_compaction")) is None
    assert build_event(payload("SessionStart", source="compact")) is None
    # What a review asks its model has another thread, and a subagent says that it is one.
    apart = {"thread_id": "another", "kind": "sampling", "status": "completed", "error": None, "request_id": "r", "attempt_number": 2}
    asked, answered = (build_event(payload(name, **apart)) for name in ("PreModelRequest", "PostModelRequest"))
    assert (asked["event"], answered["event"]) == ("Apart", "ApartAnswered") and asked["id"] == answered["id"] == "r:2"
    checked(asked)
    for own in ({"thread_id": SESSION}, {"agent_id": "sub"}, {"kind": "background_compaction"}):
        assert build_event(payload("PreModelRequest", **apart | own)) is None
        assert (build_event(payload("PostModelRequest", **apart | own)) or {}).get("event") in ("Resumed", None)
    for status, said in (("cancelled", "Resumed"), ("failed", "StopFailure")):
        event = build_event(payload("PostModelRequest", **apart | {"status": status, "error": "x" if status == "failed" else None}))
        assert (event["event"], event["id"]) == (said, "r:2")
    failed = build_event(payload("PostModelRequest", error={"message": "token sk-" + "a" * 40}, tool_use_id=None))
    assert failed["event"] == "StopFailure" and "aaaa" not in failed["detail"] and state_after(failed, WORKING) == FAILED
    assert build_event(payload("Stop", agent_id="sub", tool_use_id=None))["subagent"] == "sub"


@pytest.mark.parametrize("command", [
    "bash", "python3", "cd x && zsh -il", "bash < /dev/tty", "/usr/bin/env python3.12", "exec sh", "node; ls", "python -i", "pwsh -NoLogo", "FOO=1 bash", "env -i bash",
    "sudo bash", "sudo -s", "bash --noprofile --norc", "zsh -f", "bash -s", "bash -x", "python3 -", "python3 -B", "python3 2>&1", "python3 -i script.py",
    "uv run python", "poetry run python", "(bash)", "time bash", "nohup bash", "bash -c bash", "ipython", "irb"])
def test_an_interpreter_left_waiting(command):
    assert "can't see what Codex types" in critical_reason(build_event(payload(tool_input={"command": command})))


@pytest.mark.parametrize("command", ["bash build.sh", "python3 -m pytest", "node index.js", "which python3", "echo bash", "python3 --version",
                                     "command -v node", "python3 - <<'E'\nprint(1)\nE", "git commit -m 'use bash'", "pyenv shell",
                                     "brew install \\\n git \\\n node", "cat > .tool-versions <<'E'\nnode\npython\nE", "git commit -m 'These:\nbash\nzsh'",
                                     "echo 'a; bash'", "curl 'http://localhost/?a=1&python'", "php -i", "bash --version", "node -v", "echo 'print(1)' | python3",
                                     "python3 < a.py", "bash <<'E'\nls\nE"])
def test_one_with_something_to_run(command):
    assert not critical_reason(build_event(payload(tool_input={"command": command})))


@pytest.mark.parametrize("piece", ["a/", "bash ", "i", "\n", "env ", ";a", " ", "bash -i;", "/env "])
def test_a_huge_command_does_not_take_long(piece):
    start = time.process_time()
    for before in ("", "bash -", "exec "):
        codex.left_waiting({"command": before + piece * (200_000 // len(piece))})
    assert time.process_time() - start < 30  # some computers are very slow, but what is wrong would take minutes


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

        monkeypatch.setattr(codex, "Line", Line)
        monkeypatch.setattr(codex, "say", lambda address, event: Line(address))
        monkeypatch.setattr(sys, "stdin", io.StringIO(sent if isinstance(sent, str) else json.dumps(sent)))
        try:
            codex.hook_main("/a")
            code = 0
        except SystemExit as end:
            code = end.code
        return code, *capsys.readouterr()
    return run


def test_only_a_yes_lets_it_run(ask):
    danger = payload(tool_input={"command": "rm -rf ~"})
    assert ask(danger, "allow") == (0, "", "")
    assert ask(payload(tool_input={"command": "ls"})) == (0, "", "")
    for how, said in (({"answer": "deny"}, "rejected"), ({"answer": None}, "Nobody answered"), ({"answer": "allow", "asked": False}, "did not ask"),
                      ({"error": Refused("Briareo is closed.")}, "is closed"), ({"error": OSError("x")}, "could not check")):
        code, out, error = ask(danger, **how)
        assert (code, out) == (2, "") and said in error
    assert ask(payload(tool_input={"command": "ls"}), error=Refused("x"))[0] == 2
    code, _, error = ask(payload(tool_input={"command": "npm publish"}))
    assert code == 2 and "You asked Briareo to stop here" in error  # with a rule of yours
    assert ask(payload(tool_input={"command": "npm publish"}), "allow") == (0, "", "")
    for broken in ("", "[]", "{}", "{"):
        assert ask(broken)[0] == 2
    assert ask(payload("Stop"), error=Refused("x"))[:2] == (1, "")


@pytest.mark.skipif(sys.platform == "win32", reason="a script of the shell")
@pytest.mark.parametrize(("says", "wrong"), [("codex-cli 0.180.0", None), ("codex-cli 1.2.3", None), ("codex-cli 0.179.9", "too old"), ("hello", "could not read")])
def test_the_version(tmp_path, says, wrong):
    program = tmp_path / "codex"
    program.write_text(f"#!/bin/sh\necho '{says}'\n")
    program.chmod(0o755)
    problem = codex_problem({"PATH": str(tmp_path)})
    assert problem is None if wrong is None else wrong in problem
    assert "not found" in codex_problem({"PATH": str(tmp_path / "x")})


@pytest.fixture
def quiet(tmp_path, monkeypatch):
    """A Codex that says nothing, as it does until your first message."""
    from briareo import hub as module
    monkeypatch.setattr(module, "WATCH_TIMEOUT", 0.3)
    hub = Hub(tmp_path / "state", command=["/bin/cat"])
    agent = hub.add(tmp_path, provider=CODEX)
    hub.start(agent.id, 80, 24)
    yield hub, agent
    hub.close_all()


@pytest.mark.skipif(sys.platform == "win32", reason="there is no cat")
def test_its_silence_is_not_an_alarm_until_you_write_to_it(quiet):
    hub, agent = quiet
    time.sleep(0.8)
    assert agent.state == READY
    # Its menus, its orders and what you take back.
    for text in ("\r", "1", "\r", "/", "m", "\r", "\x1b[A", "\r", "!", "l", "\r", "\x1b[200~/model\x1b[201~", "\r", " ", "/", "a", "\r", "a", "\x7f", "\r"):
        hub.write(agent.id, text)
    assert agent.state == READY
    for text in ("/", "\x7f", "2", " ", "b", "\r"):
        hub.write(agent.id, text)
    assert agent.state == STARTING
    time.sleep(0.8)
    assert agent.state == NOT_WATCHED
    hub._handle(agent, {"event": "UserPromptSubmit", "session": SESSION, "ts": 0}, None)
    assert agent.state == WORKING and agent.session == SESSION


@pytest.mark.skipif(sys.platform == "win32", reason="there is no cat")
def test_a_pasted_message_counts_and_is_heard(quiet):
    hub, agent = quiet
    hub.write(agent.id, "\x1b[200~fix it\x1b[201~")
    hub.write(agent.id, "\r")
    assert agent.state == STARTING
    hub._handle(agent, {"event": "SessionStart", "source": "startup", "session": SESSION, "ts": 0}, None)
    assert agent.state == IDLE


def happens(hub, agent, name, **more):
    hub._handle(agent, {"event": name, "session": SESSION, "ts": 0, "tool": "Bash", "detail": "ls", "findings": [], **more}, None)
    return agent.state


@pytest.mark.skipif(sys.platform == "win32", reason="there is no cat")
def test_its_subagents_do_not_leave_it_working_for_ever(quiet):
    hub, agent = quiet
    assert happens(hub, agent, "UserPromptSubmit") == WORKING
    assert happens(hub, agent, "SubagentStop", subagent="one") == WORKING  # its own turn goes on
    assert happens(hub, agent, "Stop") == IDLE
    assert happens(hub, agent, "PreToolUse", subagent="two", id="1") == WORKING
    assert happens(hub, agent, "SubagentStop", subagent="two") == IDLE


@pytest.mark.skipif(sys.platform == "win32", reason="there is no cat")
def test_a_review_ends_when_nothing_follows_its_last_answer(quiet, monkeypatch):
    from briareo import hub as module
    monkeypatch.setattr(module, "APART_DELAY", 0.3)
    hub, agent = quiet
    happens(hub, agent, "UserPromptSubmit")
    for follows in ("PreToolUse", "Apart"):  # however long the tool or the model takes
        assert happens(hub, agent, "ApartAnswered", id=follows) == WORKING
        happens(hub, agent, follows, id="1")
        time.sleep(1)
        assert agent.state == WORKING
    happens(hub, agent, "Apart", id="1")
    happens(hub, agent, "PreToolUse", id="long")
    happens(hub, agent, "ApartAnswered", id="1")  # the tool had already started
    time.sleep(1)
    assert agent.state == WORKING
    happens(hub, agent, "Apart", id="2")
    happens(hub, agent, "ApartAnswered", id="2")
    happens(hub, agent, "SubagentStop", subagent="one")  # it has nothing to do with it
    happens(hub, agent, "Apart", id="2")  # late
    time.sleep(1)
    assert agent.state == IDLE and agent.finished
    assert happens(hub, agent, "UserPromptSubmit") == WORKING
    time.sleep(1)
    assert agent.state == WORKING


@pytest.mark.skipif(sys.platform == "win32", reason="there is no cat")
def test_a_review_that_ends_in_another_way(quiet, monkeypatch):
    from briareo import hub as module
    monkeypatch.setattr(module, "APART_DELAY", 0.3)
    hub, agent = quiet
    happens(hub, agent, "UserPromptSubmit", turn="one")
    happens(hub, agent, "StopFailure", id="1", error="", detail="No network.")
    assert happens(hub, agent, "Apart", id="1", turn="one") == FAILED  # late
    happens(hub, agent, "UserPromptSubmit", turn="two")
    happens(hub, agent, "Resumed", id="2")
    happens(hub, agent, "Interrupt")
    assert happens(hub, agent, "Apart", id="2", turn="two") == IDLE  # late
    # It ends while a subagent asks for something.
    happens(hub, agent, "UserPromptSubmit", turn="three")
    happens(hub, agent, "PermissionRequest", subagent="one")
    assert happens(hub, agent, "ApartAnswered", id="3", turn="three") == ASKING
    time.sleep(0.8)
    happens(hub, agent, "SubagentStop", subagent="one")
    time.sleep(0.8)
    assert agent.state == IDLE
    # Its request is heard after what its tool asks you.
    happens(hub, agent, "UserPromptSubmit", turn="five")
    happens(hub, agent, "PreToolUse", id="6")
    assert happens(hub, agent, "PermissionRequest") == ASKING
    assert happens(hub, agent, "Apart", id="6", turn="five") == ASKING
    agent.asked_at -= 5
    assert happens(hub, agent, "Apart", id="7", turn="five") == WORKING
    # What Codex asks by itself is not the review that you asked for.
    happens(hub, agent, "UserPromptSubmit", turn="four")
    happens(hub, agent, "PreToolUse", id="4")
    happens(hub, agent, "Apart", id="5", turn="its own")
    happens(hub, agent, "ApartAnswered", id="5", turn="its own")
    time.sleep(0.8)
    assert agent.state == WORKING


@pytest.mark.skipif(sys.platform == "win32", reason="there is no cat")
def test_what_it_asks_is_never_answered_by_another_agent(quiet, tmp_path):
    hub, agent = quiet
    other, written = hub.add(tmp_path, provider=CODEX), []
    agent.process.write = written.append
    happens(hub, agent, "PreToolUse", tool="AskUserQuestion", id="1")
    assert happens(hub, agent, "PermissionRequest", tool="AskUserQuestion", id="1") == "waiting for you"
    assert "waiting for your answer" in hub.hand_over(other.id, agent.id, "hello") and not written
    assert happens(hub, agent, "PostToolUse", id="1") == WORKING
    happens(hub, agent, "Stop")  # and then it may ask whether to go on with its plan, without saying so
    assert hub.hand_over(other.id, agent.id, "hello") == "" and b"\r" not in written
    happens(hub, agent, "UserPromptSubmit")
    assert hub.hand_over(other.id, agent.id, "hello") == "" and written[-1] == b"\r"


@pytest.mark.skipif(sys.platform == "win32", reason="there is no cat")
def test_what_another_agent_leaves_written_is_a_message(quiet, tmp_path):
    hub, agent = quiet
    other = hub.add(tmp_path, provider=CODEX)
    hub.hand_over(other.id, agent.id, "hello")
    assert agent.state == READY
    hub.write(agent.id, "\r")
    assert agent.state == STARTING


@pytest.mark.parametrize(("args", "told"), [([], False), (["fix it"], True), (["-m", "x"], False), (["-m", "x", "fix it"], True), (["resume", "x"], False)])
def test_whether_it_already_has_a_message(args, told):
    assert CODEX.told(args) is told


def test_a_question_says_that_it_waits_for_you(ask, monkeypatch):
    said, asks = [], payload(tool_name="request_user_input", tool_input={"questions": []})
    assert ask(asks) == (0, "", "")
    monkeypatch.setattr(codex, "say", lambda address, event: said.append(event))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(asks)))
    codex.hook_main("/a")
    assert [(one["event"], one["tool"], one["id"]) for one in said] == [("PermissionRequest", "AskUserQuestion", "call_1")]


@pytest.mark.parametrize("header", ["*** Update File: /Users/me/.zshrc", "  *** Update File: /Users/me/.zshrc", "*** Update File: /Users/me/.zshrc  ",
                                    "\t*** Add File: .git/hooks/pre-commit", "*** Update File: a\n *** Move to: /Users/me/.zshrc", "*** Update File: .codex/config.toml\r"])
def test_a_patch_is_read_as_codex_reads_it(header):
    text = f"*** Begin Patch\n{header}\n@@\n+x\n*** End Patch"
    assert critical_reason(build_event(payload(tool_name="apply_patch", tool_input={"command": text})))
    assert critical_reason(build_event(payload(tool_input={"command": f"apply_patch <<'E'\n{text}\nE"})))


@pytest.mark.parametrize("command", ["codex exec -sdanger-full-access x", "codex -anever", "codex -csandbox_mode=danger-full-access", "codex --disable hooks",
                                     "codex --config=sandbox_mode=danger-full-access", "codex -c 'features={hooks=false}'"])
def test_another_codex_that_does_not_ask(command):
    assert critical_reason(build_event(payload(tool_input={"command": command})))


def test_what_comes_from_a_file_is_not_taken_as_nothing():
    from briareo.rules import assess
    assert [one.rule for one in assess({"command": "tee x.sh < y; bash x.sh"})] == ["unread"]
    assert "rm-rf" in [one.rule for one in assess({"command": "xargs rm -rf < list"})]
