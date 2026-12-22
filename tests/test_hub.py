import base64
import time

import pytest

from briareo import hub as hub_module
from briareo.events import EXITED, WAITING, WORKING, answer_path, append, build_event
from briareo.hub import Hub


def until(condition, timeout=8):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


@pytest.fixture
def hub(tmp_path):
    alarms = []
    hub = Hub(tmp_path / "log", ["sh"], lambda pending, new: alarms.append((pending, bool(new))))
    hub.alarms = alarms
    yield hub
    hub.close_all()


def tool(command, id, name="PreToolUse"):
    return build_event({"hook_event_name": name, "tool_name": "Bash", "tool_use_id": id,
                        "tool_input": {"command": command}})


def test_two_agents_run_separately(hub, tmp_path):
    first, second = hub.add(tmp_path), hub.add(tmp_path)
    for agent in (first, second):
        hub.start(agent.id, 80, 24)
    hub.write(second.id, "echo $((40+2)); stty size; exit 3\n")
    output = {first.id: b"", second.id: b""}

    def collected():
        for message in hub.poll(0.05):
            if message["kind"] == "output":
                output[message["id"]] += base64.b64decode(message["data"])
        return b"42" in output[second.id] and b"24 80" in output[second.id]

    until(collected)
    assert b"42" not in output[first.id]
    until(lambda: second.state == EXITED)
    assert hub.running() == 1


@pytest.mark.parametrize("allow, answer", [(True, "allow"), (False, "deny")])
def test_your_decision_reaches_the_hook(hub, tmp_path, allow, answer):
    agent = hub.add(tmp_path)
    append(agent.log, tool("rm -rf ~", "1"))
    until(lambda: agent.state == WAITING)
    assert hub.alarms[-1] == (1, True)
    # Another command in parallel does not hide the warning.
    append(agent.log, tool("ls", "2"))
    append(agent.log, tool("ls", "2", "PostToolUse"))
    time.sleep(0.4)
    assert agent.state == WAITING and list(agent.dangers) == ["1"]
    hub.decide(agent.id, "1", allow)
    assert answer_path(agent.log, "1").read_text() == answer
    assert agent.state == WORKING and hub.pending() == 0


def test_interrupting_rejects_what_was_pending(hub, tmp_path):
    agent = hub.add(tmp_path)
    append(agent.log, tool("rm -rf ~", "1"))
    until(lambda: agent.dangers)
    append(agent.log, build_event({"hook_event_name": "Interrupt"}))
    until(lambda: not agent.dangers)
    assert answer_path(agent.log, "1").read_text() == "deny"


def start_with(tmp_path, script):
    """Start an agent with a stand-in for Claude Code. Returns the agent and what its terminal shows."""
    programs, folder = tmp_path / "bin", tmp_path / "project"
    programs.mkdir()
    folder.mkdir()
    if script is not None:
        claude = programs / "claude"
        claude.write_text(f'#!/bin/sh\nif [ "$1" != --version ]; then touch started; exit; fi\n{script}\n')
        claude.chmod(0o755)
    hub = Hub(tmp_path / "log")
    hub._env = {"PATH": f"{programs}:/usr/bin:/bin", "WITNESS": str(tmp_path)}
    agent = hub.add(folder)
    hub.start(agent.id, 80, 24)
    until(lambda: agent.state == EXITED)
    shown = b"".join(base64.b64decode(m["data"]) for m in hub.poll() if m["kind"] == "output")
    return agent, shown.decode()


@pytest.mark.parametrize("version", ["2.1.295", "2.1.1000", "2.2.0", "10.0.0"])
def test_starts_with_a_recent_claude_code(tmp_path, version):
    agent, _ = start_with(tmp_path, f'pwd > "$WITNESS/where"; echo "{version} (Claude Code)"')
    assert (agent.folder / "started").exists()
    # The version is asked for outside the project.
    assert (tmp_path / "where").read_text() == "/\n"


@pytest.mark.parametrize("script, message", [
    ("echo '2.1.294 (Claude Code)'", "2.1.294 is too old"),
    ("echo '2.1.99 (Claude Code)'", "2.1.99 is too old"),
    ("echo '1.9.999 (Claude Code)'", "1.9.999 is too old"),
    ("echo unknown", "could not read the version"),
    ("printf '\\377\\n'", "could not read the version"),
    ("echo '2.1.355 (Claude Code)'; exit 1", "could not read the version"),
    ("exec sleep 5", "did not answer in time"),
    (None, "was not found"),
])
def test_does_not_start_without_a_recent_claude_code(tmp_path, monkeypatch, script, message):
    if message == "did not answer in time":
        monkeypatch.setattr(hub_module, "VERSION_TIMEOUT", 0.5)
    agent, shown = start_with(tmp_path, script)
    assert message in shown
    assert agent.process is None and not (agent.folder / "started").exists()
