import base64
import json
import threading
import time

import pytest

from briareo import hub as hub_module
from briareo.events import (
    EXITED, IDLE, NOT_WATCHED, STARTING, WAITING, WORKING, answer_path, append, build_event,
)
from briareo.hub import Hub, Mailbox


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
    page = hub.snapshot()["page"]

    def collected():
        for message in hub.poll(page, 0.05):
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
    """Start an agent with a stand-in for Claude Code. Returns its hub and the agent."""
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
    return hub, agent


@pytest.mark.parametrize("version", ["2.1.295", "2.1.1000", "2.2.0", "10.0.0"])
def test_starts_with_a_recent_claude_code(tmp_path, version):
    _, agent = start_with(tmp_path, f'pwd > "$WITNESS/where"; echo "{version} (Claude Code)"')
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
    hub, agent = start_with(tmp_path, script)
    assert message in hub.snapshot()["agents"][0]["problem"]
    assert agent.process is None and not (agent.folder / "started").exists()


def session(name):
    return build_event({"hook_event_name": name})


def drain(hub, page):
    messages = []
    while batch := hub.poll(page, 0.3):
        messages += batch
    return messages


def test_a_new_page_starts_from_the_snapshot(hub, tmp_path):
    old = hub.snapshot()["page"]
    agent = hub.add(tmp_path)
    append(agent.log, tool("rm -rf ~", "1"))
    until(lambda: agent.dangers)
    left_behind = []
    waiting = threading.Thread(target=lambda: left_behind.extend(hub.poll(old, 5) or hub.poll(old, 5) or []))
    drain(hub, old)
    waiting.start()
    time.sleep(0.1)

    snapshot = hub.snapshot()
    assert [a["id"] for a in snapshot["agents"]] == [agent.id]
    assert [d["id"] for d in snapshot["agents"][0]["dangers"]] == ["1"]
    append(agent.log, tool("rm -rf /", "2"))
    until(lambda: len(agent.dangers) == 2)
    waiting.join(1)
    assert not waiting.is_alive() and left_behind == []
    assert hub.poll(old) is None
    changes = [m for m in drain(hub, snapshot["page"]) if m["kind"] == "agent"]
    assert [d["id"] for d in changes[-1]["agent"]["dangers"]] == ["1", "2"]


def test_a_change_is_in_the_snapshot_or_in_a_message_but_not_in_both(hub, tmp_path):
    taken = []
    reload = threading.Thread(target=lambda: taken.append(hub.snapshot()))
    send = hub.send

    def send_during_a_reload(kind, **data):
        if not reload.ident:
            reload.start()
            reload.join(0.2)
        send(kind, **data)

    hub.send = send_during_a_reload
    agent = hub.add(tmp_path)
    reload.join(5)
    assert [a["id"] for a in taken[0]["agents"]] == [agent.id]
    assert [m for m in drain(hub, taken[0]["page"]) if m["kind"] == "added"] == []


def test_a_page_that_left_with_its_mailbox_full_blocks_nobody(hub, tmp_path):
    hub._mailbox = Mailbox(page=0, size=3)
    agent = hub.add(tmp_path)
    for number in range(9):
        append(agent.log, tool("ls", str(number)))
    until(lambda: len(hub._mailbox._messages) == 3)
    time.sleep(0.3)  # by now the thread that follows the logs is waiting for room
    taken = []
    reload = threading.Thread(target=lambda: taken.append(hub.snapshot()), daemon=True)
    reload.start()
    reload.join(3)
    hub._mailbox.close()  # if it was stuck, let go, so that the test fails instead of hanging
    assert taken and taken[0]["agents"][0]["id"] == agent.id
    append(agent.log, session("Stop"))
    until(lambda: agent.state == IDLE)


def test_usage_is_in_the_snapshot(hub):
    usage = {"session": {"used": 12, "resets": 1}}
    (hub.log_dir / "usage.json").write_text(json.dumps(usage))
    until(lambda: hub.snapshot()["usage"] == usage)


def test_a_reload_does_not_launch_again(hub, tmp_path):
    hub.command = ["sh", "-c", "echo x >> launches; exit 3"]
    agent = hub.add(tmp_path)
    for _ in range(2):
        hub.start(agent.id, 80, 24)
        until(lambda: agent.state == EXITED)
    assert (tmp_path / "launches").read_text() == "x\n"


def test_a_reload_does_not_retry_an_agent_that_could_not_start(tmp_path):
    hub, agent = start_with(tmp_path, 'echo x >> "$WITNESS/checks"; echo "1.0.0"')
    hub.start(agent.id, 80, 24)
    assert (tmp_path / "checks").read_text() == "x\n"
    assert agent.state == EXITED and agent.process is None


def test_a_reload_while_starting_launches_once_with_the_new_size(tmp_path, monkeypatch):
    checking, go_on = threading.Event(), threading.Event()
    monkeypatch.setattr(hub_module, "claude_problem", lambda env: (checking.set(), go_on.wait(5)) and None)
    launches = []
    monkeypatch.setattr(hub_module, "PtyProcess", lambda *args, **options: launches.append(args[3:5]))
    hub = Hub(tmp_path / "log")
    hub._env = {}
    agent, closed = hub.add(tmp_path), hub.add(tmp_path)
    threads = [threading.Thread(target=hub.start, args=(a.id, 80, 24)) for a in (agent, closed)]
    for thread in threads:
        thread.start()
    checking.wait(5)
    hub.start(agent.id, 100, 30)
    hub.resize(agent.id, 120, 40)
    until(lambda: closed.tried)
    hub.close(closed.id)
    go_on.set()
    for thread in threads:
        thread.join(5)
    assert launches == [(120, 40)]  # and nothing for the one closed in the meantime


def test_a_reload_makes_the_program_repaint(hub, tmp_path):
    hub.command = ["sh", "-c", "trap 'stty size' WINCH; echo ready; while :; do sleep 0.05; done"]
    agent, page = hub.add(tmp_path), hub.snapshot()["page"]

    def shown():
        return b"".join(base64.b64decode(m["data"]) for m in drain(hub, page) if m["kind"] == "output")

    hub.start(agent.id, 80, 24)
    assert b"ready" in shown()
    hub.start(agent.id, 80, 24)
    assert shown().split(b"\r\n")[:2] == [b"23 80", b"24 80"]


def test_an_agent_is_starting_until_its_session_starts(hub, tmp_path):
    agent = hub.add(tmp_path)
    hub.start(agent.id, 80, 24)
    assert hub.snapshot()["agents"][0]["state"] == STARTING
    append(agent.log, session("SessionStart"))
    until(lambda: agent.state == IDLE)


def test_a_silent_agent_is_not_watched_until_it_speaks(hub, tmp_path, monkeypatch):
    monkeypatch.setattr(hub_module, "WATCH_TIMEOUT", 0.5)
    agent, not_launched = hub.add(tmp_path), hub.add(tmp_path)
    page = hub.snapshot()["page"]
    time.sleep(0.8)
    assert agent.state == STARTING  # the time counts from the launch
    hub.start(agent.id, 80, 24)
    until(lambda: agent.state == NOT_WATCHED)
    assert not_launched.state == STARTING
    assert [m["agent"]["state"] for m in drain(hub, page) if m["kind"] == "agent"] == [NOT_WATCHED]
    append(agent.log, session("SessionStart"))
    until(lambda: agent.state == IDLE)
    time.sleep(0.4)
    assert agent.state == IDLE


def test_a_closed_agent_stays_exited(hub, tmp_path, monkeypatch):
    monkeypatch.setattr(hub_module, "WATCH_TIMEOUT", 0.5)
    hub.command = ["true"]
    agent = hub.add(tmp_path)
    hub.start(agent.id, 80, 24)
    until(lambda: agent.state == EXITED)
    append(agent.log, session("SessionStart"))
    time.sleep(1)
    assert agent.state == EXITED


@pytest.mark.parametrize("line", ["[]", '{"event": "PreToolUse"}', "[" * 100_000])
def test_an_event_that_cannot_be_handled_does_not_blind_briareo(hub, tmp_path, line):
    agent, other = hub.add(tmp_path), hub.add(tmp_path)
    append(agent.log, session("SessionStart"))
    until(lambda: agent.state == IDLE)
    with agent.log.open("a") as file:
        file.write(line + "\n")
    until(lambda: agent.state == NOT_WATCHED)
    for one in (agent, other):
        append(one.log, tool("rm -rf ~", "1"))
        until(lambda: one.state == WAITING)
