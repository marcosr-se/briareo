import base64
import time

import pytest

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
