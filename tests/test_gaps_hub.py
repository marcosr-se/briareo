from types import SimpleNamespace

import pytest

from briareo import hub as hub_module
from briareo.agents import shell
from briareo.agents.claude import build_event
from briareo.events import IDLE, STARTING, WAITING
from briareo.hub import Hub


@pytest.fixture
def hub(tmp_path):
    alarms = []
    hub = Hub(tmp_path / "log", ["sh"], lambda pending, new: alarms.append((pending, bool(new))))
    hub.alarms, hub._env = alarms, {"PATH": "/usr/bin:/bin"}
    yield hub
    hub.close_all()


class Asker:
    def __init__(self, id):
        self.id, self.asker, self.said, self.safe = id, [], None, None

    def answer(self, allow):
        self.said = "allow" if allow else "deny"


def tell(hub, agent, event):
    asker = Asker(event.get("id") or "no id")
    hub.hear(agent.id, event, asker)
    return asker


def call(name, id="1", **given):
    return build_event({"hook_event_name": name, "tool_name": "Bash", "tool_use_id": id, "tool_input": given})


def test_a_danger_is_shown_even_if_the_rest_of_its_event_fails(hub, tmp_path, monkeypatch):
    def fail(*_):
        raise RuntimeError

    agent = hub.add(tmp_path)
    monkeypatch.setattr(hub, "_follow_place", fail)
    asker = tell(hub, agent, call("PreToolUse", command="rm -rf ~"))
    assert agent.state == WAITING and hub.alarms[-1] == (1, True)
    hub.decide(agent.id, "1", False)
    assert asker.said == "deny"


@pytest.mark.parametrize("asked", [True, False])
def test_the_card_says_when_a_command_asks_to_leave_the_sandbox(hub, tmp_path, asked):
    agent = hub.add(tmp_path)
    tell(hub, agent, call("PreToolUse", command="rm -rf ~", dangerouslyDisableSandbox=asked))
    (danger,) = hub.snapshot()["agents"][0]["dangers"]
    assert danger["unsandboxed"] is asked


@pytest.mark.parametrize("wrong", [None, 0, "", []])
def test_only_a_clear_no_turns_safe_mode_off(hub, tmp_path, wrong):
    hub.open(tmp_path)
    id = next(iter(hub.choices))
    hub.set_safe(id, wrong)
    assert hub.add(tmp_path).safe is True
    hub.set_safe(id, False)
    assert hub.add(tmp_path).safe is False


def test_enter_is_not_pressed_until_you_have_answered(hub, tmp_path, monkeypatch):
    """An event says that the question is over, but what the agent runs could have sent it."""
    monkeypatch.setattr(hub_module, "PASTE_PAUSE", 0)
    first, second, written = hub.add(tmp_path), hub.add(tmp_path), []
    second.process = SimpleNamespace(write=written.append, terminate=lambda: None, wait_closed=lambda: None, root=None)
    tell(hub, second, call("PreToolUse", command="make"))
    tell(hub, second, call("PermissionRequest", id="", command="make"))
    tell(hub, second, {"event": "PostToolUse", "id": "1"})
    second.state = IDLE
    assert not second.asked and hub.hand_over(first.id, second.id, "text") == ""
    hub.write(second.id, "x")  # it answers nothing
    assert hub.hand_over(first.id, second.id, "text") == "" and b"\r" not in written
    hub.write(second.id, "1")
    assert hub.hand_over(first.id, second.id, "text") == "" and written[-1] == b"\r"


def test_a_new_agent_in_a_terminal_does_not_inherit_the_dangers_of_the_last(hub, tmp_path, monkeypatch):
    """The last one can be suspended, and still waiting for you."""
    monkeypatch.setattr(hub, "_is_its_shell", lambda *_: True)
    agent = hub.add(tmp_path, provider=shell({}))
    start = {"event": "TerminalAgentBegin", "provider": "claude", "cwd": str(tmp_path), "watched": True}
    tell(hub, agent, start)
    asker = tell(hub, agent, call("PreToolUse", command="rm -rf ~"))
    assert agent.dangers
    tell(hub, agent, start)
    assert asker.said == "deny" and not agent.dangers and agent.state == STARTING
