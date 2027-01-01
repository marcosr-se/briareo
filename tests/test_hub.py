import base64
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid

import pytest

from briareo import agents as agents_module, hub as hub_module, mailbox, processes
from briareo.agents import claude as claude_module, find, named
from briareo.agents.claude import build_event
from briareo.agents.terminal import FILES
from briareo.channel import Refused
from briareo.events import (
    ASKING, EXITED, FAILED, FINISHED, IDLE, NOT_WATCHED, STARTING, UNANSWERED, WAITING, WORKING,
)
from briareo.hub import Hub
from briareo.saved import Conversation, Saved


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


class Asker:
    """The hook that asks about an event, which takes your answer."""

    def __init__(self, id):
        self.id, self.asker, self.said = id, [], None

    def answer(self, allow):
        self.said = "allow" if allow else "deny"


def tell(hub, agent, event):
    """An event of an agent reaches Briareo. Who asks has the id of the call, to make it short."""
    asker = Asker(event.get("id") or "no id")
    hub.hear(agent.id, event, asker)
    return asker


def leaves(hub, agent, asker, last=None):
    """The hook no longer waits."""
    hub._ended(agent.id, asker, last)


def printed(hub, page, agent, enough, timeout=8):
    """What the page would write in a terminal, until there is enough."""
    output = b""

    def collected():
        nonlocal output
        output += base64.b64decode(hub.output(page, agent.id, 0.05))
        return enough(output)

    try:
        until(collected, timeout)
    except AssertionError:
        pytest.fail(f"timed out after {output[-500:]!r}, and the agent is {agent.state}")
    return output


def tool(command, id, name="PreToolUse"):
    return build_event({"hook_event_name": name, "tool_name": "Bash", "tool_use_id": id,
                        "tool_input": {"command": command}})


def test_two_agents_run_separately(hub, tmp_path):
    first, second = hub.add(tmp_path), hub.add(tmp_path)
    for agent in (first, second):
        hub.start(agent.id, 80, 24)
    hub.write(second.id, "echo $((40+2)); stty size; exit 3\n")
    page = hub.snapshot()["page"]
    printed(hub, page, second, lambda output: b"42" in output and b"24 80" in output)
    assert b"42" not in base64.b64decode(hub.output(page, first.id, 0.3))
    until(lambda: second.state == EXITED)
    assert hub.running() == 1


@pytest.mark.parametrize("allow, answer", [(True, "allow"), (False, "deny")])
def test_your_decision_reaches_the_hook(hub, tmp_path, allow, answer):
    agent = hub.add(tmp_path)
    asker = tell(hub, agent, tool("rm -rf ~", "1"))
    until(lambda: agent.state == WAITING)
    assert hub.alarms[-1] == (1, True)
    # Another command in parallel does not hide the warning.
    tell(hub, agent, tool("ls", "2"))
    tell(hub, agent, tool("ls", "2", "PostToolUse"))
    assert agent.state == WAITING and list(agent.dangers) == ["1"]
    hub.decide(agent.id, "1", allow)
    assert asker.said == answer
    assert agent.state == WORKING and hub.pending() == 0


def decided(agent):
    events = [json.loads(line) for line in agent.log.read_text().splitlines()]
    return [event for event in events if event["event"] == "Decided"]


@pytest.mark.parametrize("allow, answer", [(True, "allow"), (False, "deny")])
def test_what_you_answer_is_kept(hub, tmp_path, allow, answer):
    agent = hub.add(tmp_path)
    tell(hub, agent, sub(tool("API_KEY=abc123 rm -rf ~", "1")))
    hub.decide(agent.id, "1", allow)
    hub.decide(agent.id, "1", not allow)  # it is no longer there
    (kept,) = decided(agent)
    assert (kept["answer"], kept["id"], kept["subagent"]) == (answer, "1", "s1")
    assert "rm -rf ~" in kept["detail"] and "abc123" not in agent.log.read_text()
    assert kept["why"] and kept["waited"] >= 0 and kept["ts"]


def test_only_what_you_press_is_kept_as_your_answer(hub, tmp_path):
    agent = hub.add(tmp_path)
    leaves(hub, agent, tell(hub, agent, tool("rm -rf ~", "1")), {"event": "Unanswered"})
    leaves(hub, agent, tell(hub, agent, tool("rm -rf ~", "2")), {"event": "Decided", "answer": "allow"})
    with pytest.raises(Refused):  # what an agent runs cannot say it for you
        tell(hub, agent, {"event": "Decided", "id": "1", "detail": "rm -rf ~", "answer": "allow"})
    tell(hub, agent, tool("rm -rf ~", "3"))
    hub.close(agent.id)
    assert not decided(agent)


def test_without_a_log_your_answer_still_arrives(hub, tmp_path, monkeypatch):
    agent = hub.add(tmp_path)
    asker = tell(hub, agent, tool("rm -rf ~", "1"))

    def full(*_):
        raise OSError("disk full")
    monkeypatch.setattr(hub_module, "append", full)
    hub.decide(agent.id, "1", False)
    assert asker.said == "deny" and not agent.dangers


def test_a_danger_lasts_as_long_as_who_asks(hub, tmp_path):
    agent = hub.add(tmp_path)
    asker = tell(hub, agent, tool("rm -rf ~", "1"))
    tell(hub, agent, build_event({"hook_event_name": "Interrupt"}))
    assert agent.state == WAITING
    leaves(hub, agent, asker)
    assert not agent.dangers and agent.state == IDLE and hub.alarms[-1] == (0, False)
    asker = tell(hub, agent, tool("rm -rf ~", "2"))
    hub.close(agent.id)
    assert asker.said == "deny"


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


@pytest.mark.parametrize("version", ["2.1.332", "2.1.1000", "2.2.0", "10.0.0"])
def test_starts_with_a_recent_claude_code(tmp_path, version):
    _, agent = start_with(tmp_path, f'pwd > "$WITNESS/where"; echo "{version} (Claude Code)"')
    assert (agent.folder / "started").exists()
    # The version is asked for outside the project.
    assert (tmp_path / "where").read_text() == "/\n"


@pytest.mark.parametrize("script, message", [
    ("echo '2.1.331 (Claude Code)'", "2.1.331 is too old"),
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
        monkeypatch.setattr(claude_module, "VERSION_TIMEOUT", 0.5)
    hub, agent = start_with(tmp_path, script)
    assert message in hub.snapshot()["agents"][0]["notice"]["text"]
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
    tell(hub, agent, tool("rm -rf ~", "1"))
    until(lambda: agent.dangers)
    left_behind = []
    waiting = threading.Thread(target=lambda: left_behind.extend(hub.poll(old, 5) or hub.poll(old, 5) or []))
    drain(hub, old)
    waiting.start()
    time.sleep(0.1)

    snapshot = hub.snapshot()
    assert [a["id"] for a in snapshot["agents"]] == [agent.id]
    assert [d["id"] for d in snapshot["agents"][0]["dangers"]] == ["1"]
    tell(hub, agent, tool("rm -rf /", "2"))
    until(lambda: len(agent.dangers) == 2)
    waiting.join(1)
    assert not waiting.is_alive() and left_behind == []
    assert hub.poll(old) is None
    changes = [m for m in drain(hub, snapshot["page"]) if m["kind"] == "agent"]
    assert [d["id"] for d in changes[-1]["agent"]["dangers"]] == ["1", "2"]


def test_a_new_page_gets_the_last_activity(hub, tmp_path):
    agent, page = hub.add(tmp_path), hub.snapshot()["page"]
    tell(hub, agent, tool("git push --force", "1"))
    until(lambda: hub._recent.get(agent.id))
    (seen,) = [message["lines"] for message in drain(hub, page) if message["kind"] == "activity"]
    page = hub.snapshot()["page"]
    (again,) = [message["lines"] for message in drain(hub, page) if message["kind"] == "activity"]
    assert again == [seen[0] | {"old": True}] and "old" not in seen[0]
    hub.delete_history()
    assert not [message for message in drain(hub, hub.snapshot()["page"]) if message["kind"] == "activity"]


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


def test_a_page_that_asks_for_nothing_blocks_nobody(hub, tmp_path):
    hub.command = ["sh", "-c", "yes | head -c 6000000; touch finished; exec sleep 30"]
    noisy, other = hub.add(tmp_path), hub.add(tmp_path)
    page = hub.snapshot()["page"]
    hub.start(noisy.id, 80, 24)
    until((tmp_path / "finished").exists, 30)  # it did not have to wait for the page either
    for number in range(3000):
        tell(hub, noisy, tool("ls", str(number)))
    tell(hub, other, tool("rm -rf ~", "1"))
    until(lambda: hub.alarms and hub.alarms[-1][0] == 1)
    hub.decide(other.id, "1", False)
    messages = hub.poll(page, 0)
    assert len(messages) < 10
    # The warning is over, so it does not show up late as if it were pending.
    assert [m["agent"]["dangers"] for m in messages if m["kind"] == "agent"] == [[], []]
    closing = threading.Thread(target=hub.close_all, daemon=True)
    closing.start()
    closing.join(5)
    assert not closing.is_alive()


def test_a_page_does_not_take_the_output_of_the_next(hub, tmp_path):
    hub.command = ["cat"]
    agent, old = hub.add(tmp_path), hub.snapshot()["page"]
    hub.start(agent.id, 80, 24)
    left_behind = []
    waiting = threading.Thread(target=lambda: left_behind.append(hub.output(old, agent.id)))
    waiting.start()
    time.sleep(0.1)
    page = hub.snapshot()["page"]
    waiting.join(1)
    hub.write(agent.id, "hello\n")
    printed(hub, page, agent, lambda output: b"hello" in output)
    assert left_behind == [""] and hub.output(old, agent.id) is None
    hub.close(agent.id)
    assert hub.output(page, agent.id) is None


def test_skipped_output_is_told_and_repainted_but_not_for_ever(hub, tmp_path, monkeypatch):
    monkeypatch.setattr(mailbox, "MOST_OUTPUT", 100_000)
    # A program whose repaint is always too much for the page.
    hub.command = [sys.executable, "-c", """if True:
        import os, signal, time
        def paint(*_):
            for _ in range(10):
                os.write(1, b"x" * 60000 + b"\\n")
        signal.signal(signal.SIGWINCH, paint)
        paint()
        while True:
            time.sleep(1)"""]
    agent, page = hub.add(tmp_path), hub.snapshot()["page"]
    redraws = []
    hub.start(agent.id, 80, 24)
    redraw = agent.process.redraw
    agent.process.redraw = lambda *size: (redraws.append(size), redraw(*size))
    notes, output, calm = [], b"", 0
    while calm < 3:
        time.sleep(0.1)  # a slow page
        output += (piece := base64.b64decode(hub.output(page, agent.id, 0.5)))
        calm = 0 if piece else calm + 1
        notes += [line["detail"] for m in hub.poll(page, 0) if m["kind"] == "activity" for line in m["lines"]]
    assert 1 <= len(redraws) <= hub_module.MOST_REPAINTS and set(redraws) == {(80, 24)}
    assert b"Briareo skipped some output here" in output
    assert notes and all("MB of terminal output" in note for note in notes)


def test_usage_is_in_the_snapshot(hub):
    agent = hub.add(hub.log_dir)
    tell(hub, agent, {"event": "Limits", "limits": {"five_hour": {"used_percentage": 12, "resets_at": 1}}})
    usage = {"session": {"used": 12, "resets": 1}}
    assert hub.snapshot()["usage"] == usage
    # And in that of the next run, but nobody can change it from outside in the meantime.
    path = hub.log_dir / "usage.json"
    assert json.loads(path.read_text()) == usage
    again = Hub(hub.log_dir)
    path.write_text("{}")
    assert again.snapshot()["usage"] == usage
    again.close_all()


def test_a_reset_of_the_usage_is_seen_and_not_undone_by_an_idle_agent(hub, tmp_path):
    def say(agent, week):
        tell(hub, agent, {"event": "Limits", "limits": {"seven_day": {"used_percentage": week, "resets_at": resets}}})
        return hub.snapshot()["usage"]["week"]["used"]

    resets = time.time() + 3600
    works, idle = hub.add(tmp_path), hub.add(tmp_path)
    assert [say(works, 90), say(idle, 94), say(works, 4), say(idle, 94), say(works, 5), say(idle, 6)] == [90, 94, 4, 4, 5, 6]


def test_the_model_and_the_context_are_those_of_each_agent(hub, tmp_path):
    first, second = hub.add(tmp_path), hub.add(tmp_path)
    shown = lambda agent: (agent.describe()["model"], agent.describe()["context"])
    for agent in (first, second):
        tell(hub, agent, build_event({"hook_event_name": "UserPromptSubmit"}))
    tell(hub, first, {"event": "Limits", "limits": {}, "model": "Opus 5.6", "context": 42})
    assert (shown(first), shown(second)) == (("Opus 5.6", 42), ("", None))
    tell(hub, first, {"event": "Limits", "limits": {}, "model": "all good\u202e"})  # neither is what it said before still true
    assert shown(first) == ("", None)
    for wrong in (101, -1, 4.5, "4", True, None):
        with pytest.raises(Refused):
            tell(hub, second, {"event": "Limits", "context": wrong})
    tell(hub, first, {"event": "Limits", "limits": {}, "model": "Opus 5.6", "context": 42})
    first.state = EXITED
    assert shown(first) == ("", None)


def test_the_effort_is_that_of_each_agent_and_only_a_word(hub, tmp_path):
    first, second = hub.add(tmp_path), hub.add(tmp_path)
    for agent in (first, second):
        agent.state = "idle"
    for said, shown in (("low", "low"), ("max", "max"), ("<b>", "max"), ("", "")):
        tell(hub, first, {"event": "Limits", "limits": {}, "effort": said})
        assert (first.describe()["effort"], second.describe()["effort"]) == (shown, "")
    tell(hub, first, {"event": "Limits", "effort": "high"})
    first.state = "not watched"  # it may have changed since
    assert first.describe()["effort"] == ""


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
    monkeypatch.setattr(claude_module, "claude_problem", lambda env: (checking.set(), go_on.wait(5)) and None)
    launches = []
    monkeypatch.setattr(hub_module, "PtyProcess", lambda *args, **options: launches.append(args[3:5]))
    hub = Hub(tmp_path / "log")
    (tmp_path / "claude").touch(0o755)
    hub._env = {"PATH": str(tmp_path)}
    agent, closed = hub.add(tmp_path), hub.add(tmp_path)
    threads = [threading.Thread(target=hub.start, args=(a.id, 80, 24)) for a in (agent, closed)]
    for thread in threads:
        thread.start()
    until(lambda: agent.tried and closed.tried)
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
    hub.start(agent.id, 80, 24)
    printed(hub, page, agent, lambda output: b"ready" in output)
    hub.start(agent.id, 80, 24)
    output = printed(hub, page, agent, lambda output: output.count(b"\n") >= 2)
    assert output.split(b"\r\n")[:2] == [b"23 80", b"24 80"]


def test_an_agent_is_starting_until_its_session_starts(hub, tmp_path):
    agent = hub.add(tmp_path)
    hub.start(agent.id, 80, 24)
    assert hub.snapshot()["agents"][0]["state"] == STARTING
    tell(hub, agent, session("SessionStart"))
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
    tell(hub, agent, session("SessionStart"))
    until(lambda: agent.state == IDLE)
    time.sleep(0.4)
    assert agent.state == IDLE


def test_a_closed_agent_stays_exited(hub, tmp_path, monkeypatch):
    monkeypatch.setattr(hub_module, "WATCH_TIMEOUT", 0.5)
    hub.command = ["true"]
    agent = hub.add(tmp_path)
    hub.start(agent.id, 80, 24)
    until(lambda: agent.state == EXITED)
    tell(hub, agent, session("SessionStart"))
    time.sleep(1)
    assert agent.state == EXITED


@pytest.mark.parametrize("wrong", [[], {}, {"event": "PreToolUse"}, {"event": "Stop", "cwd": 7}, {"event": "Stop", "other": 1},
                                   {"event": "Stop", "session": "x" * 101}, tool("rm -rf ~", "1") | {"findings": [{"level": "critical"}]}])
def test_an_event_that_cannot_be_understood_does_not_blind_briareo(hub, tmp_path, wrong):
    agent, other = hub.add(tmp_path), hub.add(tmp_path)
    tell(hub, agent, session("SessionStart"))
    with pytest.raises(Refused):
        hub.hear(agent.id, wrong, Asker("0"))
    assert (agent.state, agent.dangers) == (NOT_WATCHED, {})
    for one in (agent, other):
        tell(hub, one, tool("rm -rf ~", "1"))
        until(lambda: one.state == WAITING)


ONE, OTHER = "4db4d884-e94b-42f7-a7cd-391796363d31", "df03ed71-85b8-4a5c-bcfe-e723281df2ab"


def says(name, session, **more):
    return build_event({"hook_event_name": name, "session_id": session, **more})


def on_disk(hub):
    """What another run would find, without waiting for this one to end."""
    path = hub.log_dir / "state.json"
    with hub._lock:  # a change and its writing go together
        data = json.loads(path.read_text()) if path.exists() else {"agents": []}
    return [(agent["folder"], agent["session"]) for agent in data["agents"]]


def talk(hub, folder, session):
    agent = hub.add(folder)
    tell(hub, agent, says("UserPromptSubmit", session))
    # Until it is written, which is a moment after the agent changes.
    until(lambda: agent.session == session and (str(folder), session) in on_disk(hub))
    return agent


@pytest.fixture
def folders(tmp_path):
    folders = tmp_path / "a", tmp_path / "b"
    for folder in folders:
        folder.mkdir()
    return folders


@pytest.fixture
def reopened(tmp_path, folders):
    """A Briareo that finds two conversations, and notes how it launches claude."""
    log_dir = tmp_path / "log"
    log_dir.mkdir()
    saved = Saved(log_dir)
    saved.save([Conversation(folders[0], ONE), Conversation(folders[1], OTHER)])
    saved.close()
    claude = tmp_path / "bin" / "claude"
    claude.parent.mkdir()
    claude.write_text('#!/bin/sh\nif [ "$1" = --version ]; then echo 2.1.355; exit; fi\n'
                      'echo "$1 $3 $4 $#" >> launches; exec sleep 30\n')
    claude.chmod(0o755)
    hub = Hub(log_dir)
    hub._env = {"PATH": f"{claude.parent}:/usr/bin:/bin"}
    yield hub
    hub.close_all()


def test_the_list_is_kept_however_briareo_ends(hub, folders):
    first, second = talk(hub, folders[0], ONE), talk(hub, folders[1], OTHER)
    both = [(str(folders[0]), ONE), (str(folders[1]), OTHER)]
    assert on_disk(hub) == both  # already there, in case it is killed
    tell(hub, first, says("SessionEnd", ONE))
    hub.close_all()
    with pytest.raises(Refused):
        tell(hub, second, says("UserPromptSubmit", ONE))
    assert on_disk(hub) == both


def test_an_agent_you_close_can_be_opened_again(hub, folders):
    first, _ = talk(hub, folders[0], ONE), talk(hub, folders[1], OTHER)
    hub.rename(first.id, "mine")
    page = hub.snapshot()["page"]
    hub.close(first.id)
    (offer,) = [m for m in drain(hub, page) if m["kind"] == "offers"][-1]["offers"]
    assert (offer["name"], offer["provider"], offer["talk"]) == ("mine", "Claude Code", True)
    assert set(on_disk(hub)) == {(str(folders[0]), ONE), (str(folders[1]), OTHER)}
    hub.resume(offer["id"])
    again = list(hub.agents.values())[-1]
    assert (again.name, again.session, hub.offers) == ("mine", ONE, {})


def test_what_you_take_off_the_list_does_not_come_back(reopened, folders):
    first, second = reopened.offers
    reopened.forget(first)
    reopened.forget("unknown")
    assert list(reopened.offers) == [second] and on_disk(reopened) == [(str(folders[1]), OTHER)]


def test_only_what_can_be_gone_back_to_is_kept_when_closed(hub, folders, programs):
    hub.command = None
    hub.open_terminal()
    hub.add(folders[0])  # nothing was written in it
    open_with(hub, folders[1], "amp")
    open_with(hub, folders[1], "amp")
    for choice in list(hub.choices):
        hub.choose(choice, "same")
    open_with(hub, folders[0], "other", str(program(programs, "mine")))
    for choice in list(hub.choices):
        hub.choose(choice, "same")
    assert len(hub.agents) == 5
    # Also if Briareo is killed now. What you typed could not be trusted when read from the file.
    assert on_disk(hub) == [(str(folders[1]), "")]
    for agent in list(hub.agents):
        hub.close(agent)
    assert [(offer.provider.name, offer.session) for offer in hub.offers.values()] == [("Amp", ""), ("mine", "")]
    assert on_disk(hub) == [(str(folders[1]), "")]
    hub.resume(next(iter(hub.offers)))
    (again,) = hub.agents.values()
    assert again.provider.name == "Amp" and again.state == NOT_WATCHED


def test_an_agent_that_is_not_watched_is_opened_again_in_another_run(hub, folders, programs):
    hub.command = None
    open_with(hub, folders[0], "amp")
    hub.close_all()
    later = Hub(hub.log_dir)
    (offer,) = later.snapshot()["offers"]
    assert (offer["provider"], offer["talk"]) == ("Amp", False)
    program(folders[0], "amp", 'touch "$PWD/planted"; exec sleep 30')
    later._env = {"PATH": f".:{programs}:/usr/bin:/bin"}
    later.resume(offer["id"])
    (agent,) = later.agents.values()
    later.start(agent.id, 80, 24)
    until((folders[0] / "launches").exists)
    later.close(agent.id)
    # If it is no longer installed it says so, and the one in the project is not used.
    (offer,) = later.offers.values()
    offer.provider = agents_module.named("amp")
    later._env = {"PATH": ".:/usr/bin:/bin"}
    later.resume(next(iter(later.offers)))
    (agent,) = later.agents.values()
    later.start(agent.id, 80, 24)
    assert agent.state == EXITED and "was not found" in notice(later)["text"]
    time.sleep(0.2)
    assert not (folders[0] / "planted").exists()
    later.close_all()


def test_an_agent_that_is_not_watched_is_opened_again_from_its_own_place(hub, folders, programs):
    hub.command = None
    open_with(hub, folders[0], "amp")
    hub.close_all()
    later = Hub(hub.log_dir)
    (offer,) = later.snapshot()["offers"]
    assert (offer["provider"], offer["talk"]) == ("Amp", False)
    later._env = {"PATH": f".:{programs}:/usr/bin:/bin"}
    planted = program(folders[0], "amp", 'touch "$PWD/planted"; exec sleep 30')
    later.resume(offer["id"])
    (agent,) = later.agents.values()
    later.start(agent.id, 80, 24)
    until((folders[0] / "launches").exists)
    assert not (folders[0] / "planted").exists()
    later.close(agent.id)
    # If it is no longer installed it says so, and what the project has is not used.
    (offer,) = later.offers.values()
    offer.provider = agents_module.named("amp")
    later._env = {"PATH": ".:/usr/bin:/bin"}
    later.resume(next(iter(later.offers)))
    (agent,) = later.agents.values()
    later.start(agent.id, 80, 24)
    assert agent.state == EXITED and "was not found" in notice(later)["text"] and planted.exists()
    time.sleep(0.2)
    assert not (folders[0] / "planted").exists()
    later.close_all()


def test_the_list_of_what_is_closed_has_an_end(hub, tmp_path, monkeypatch):
    monkeypatch.setattr(hub_module, "MAX_CONVERSATIONS", 3)
    for at in range(5):
        (tmp_path / str(at)).mkdir()
        agent = hub.add(tmp_path / str(at))
        agent.session = ONE
        hub.close(agent.id)
    assert [offer.name for offer in hub.offers.values()] == ["2", "3", "4"]


def test_an_agent_that_ended_on_its_own_is_offered(hub, folders):
    hub.command = ["true"]
    agent = talk(hub, folders[0], ONE)
    hub.start(agent.id, 80, 24)
    until(lambda: agent.state == EXITED)
    talk(hub, folders[1], OTHER)
    assert (str(folders[0]), ONE) in on_disk(hub)


def test_a_session_with_nothing_written_is_not_kept(hub, folders):
    agent = talk(hub, folders[0], ONE)
    talk(hub, folders[1], OTHER)
    tell(hub, agent, says("SessionStart", "a9b2a537-d0d4-4723-9f45-1e7b644b4310", source="clear"))
    # The list is written a moment after the agent changes.
    until(lambda: on_disk(hub) == [(str(folders[1]), OTHER)])
    assert not agent.session


def test_nothing_is_resumed_without_asking(reopened, folders):
    snapshot = reopened.snapshot()
    assert snapshot["agents"] == []
    assert [(o["name"], o["available"]) for o in snapshot["offers"]] == [("a", True), ("b", True)]
    assert ONE not in json.dumps(snapshot)
    time.sleep(0.4)
    assert reopened.agents == {} and not (folders[0] / "launches").exists()


def test_a_resumed_agent_is_launched_once_in_its_folder(reopened, folders):
    page = reopened.snapshot()["page"]
    offer = next(iter(reopened.offers))
    for _ in range(2):
        reopened.resume(offer)
    added = [m["agent"] for m in drain(reopened, page) if m["kind"] == "added"]
    assert len(added) == 1 and added[0]["state"] == STARTING
    for _ in range(2):
        snapshot = reopened.snapshot()  # the page is loaded again
        assert [a["id"] for a in snapshot["agents"]] == [added[0]["id"]]
        assert [o["name"] for o in snapshot["offers"]] == ["b"]
        reopened.start(added[0]["id"], 80, 24)
    until((folders[0] / "launches").exists)
    time.sleep(0.3)
    assert (folders[0] / "launches").read_text() == f"--settings --resume {ONE} 4\n"
    assert not (folders[1] / "launches").exists()
    assert set(on_disk(reopened)) == {(str(folders[0]), ONE), (str(folders[1]), OTHER)}


def test_a_new_agent_does_not_replace_the_offer(reopened, folders, tmp_path):
    talk(reopened, tmp_path, "a9b2a537-d0d4-4723-9f45-1e7b644b4310")
    assert len(on_disk(reopened)) == 3 and len(reopened.offers) == 2


def test_a_dismissed_offer_does_not_come_back(reopened):
    old = list(reopened.offers)
    reopened.dismiss()
    assert on_disk(reopened) == [] and reopened.snapshot()["offers"] == []
    for offer in [*old, "unknown", None]:
        reopened.resume(offer)
    assert reopened.agents == {}


def test_an_offer_whose_folder_is_gone_says_so_and_waits(reopened, folders):
    page = reopened.snapshot()["page"]
    offer = next(iter(reopened.offers))
    shutil.rmtree(folders[0])
    reopened.resume(offer)
    assert drain(reopened, page)[-1]["offers"][0]["available"] is False
    assert reopened.agents == {} and offer in reopened.offers
    folders[0].mkdir()
    reopened.resume(offer)
    assert len(reopened.agents) == 1


def test_a_conversation_already_open_is_not_offered(reopened, folders):
    agent = reopened.add(folders[0])
    page = reopened.snapshot()["page"]
    tell(reopened, agent, says("SessionStart", ONE, source="resume"))
    until(lambda: len(reopened.offers) == 1)
    assert [o["name"] for o in [m for m in drain(reopened, page) if m["kind"] == "offers"][-1]["offers"]] == ["b"]
    assert len(on_disk(reopened)) == 2


def test_the_log_cannot_put_an_option_in_the_command(hub, folders):
    agent = talk(hub, folders[0], ONE)
    tell(hub, agent, {"event": "UserPromptSubmit", "session": "--dangerously-skip-permissions"})
    tell(hub, agent, says("Stop", ""))
    until(lambda: agent.state == IDLE)
    assert agent.session == ONE and on_disk(hub) == [(str(folders[0]), ONE)]


def test_quiet_reaches_the_page_and_the_next_run(reopened, folders):
    first = reopened.snapshot()
    assert first["quiet"] is False
    reopened.set_quiet(True)
    assert [m["quiet"] for m in drain(reopened, first["page"]) if m["kind"] == "quiet"] == [True]
    assert reopened.snapshot()["quiet"] is True
    reopened.close_all()
    again = Hub(reopened.log_dir)
    assert again.quiet is True and [offer.session for offer in again.offers.values()] == [ONE, OTHER]
    again.close_all()


def test_quiet_does_not_touch_the_warnings(hub, tmp_path):
    hub.set_quiet(True)
    agent = hub.add(tmp_path)
    asker = tell(hub, agent, tool("rm -rf ~", "t1"))
    until(lambda: agent.dangers)
    hub.set_quiet(False)
    hub.set_quiet(True)
    assert agent.state == WAITING and list(agent.dangers) == ["t1"]
    assert hub.alarms == [(1, True)] and asker.said is None  # changing it does not repeat the warning


def sub(event, subagent="s1"):
    """The same event, from a subagent."""
    return event | {"subagent": subagent}


def stop(*running):
    """The end of a turn, with the subagents that go on in the background."""
    tasks = [{"id": id, "type": "subagent", "status": "running"} for id in running]
    return build_event({"hook_event_name": "Stop", "background_tasks": tasks})


@pytest.mark.parametrize("name", [
    "SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionRequest", "PermissionDenied",
    "Notification", "Interrupt", "Stop", "StopFailure", "SubagentStop", "SessionEnd", "Answered", "Unanswered", "Unwatched"])
def test_no_event_answers_a_danger_nor_takes_it_away(hub, tmp_path, name):
    agent = hub.add(tmp_path)
    askers = [tell(hub, agent, sub(tool("rm -rf ~", "1"))), tell(hub, agent, tool("rm -rf /", "2"))]
    before = [dict(danger) for danger in agent.dangers.values()]
    # Whatever the agent runs can say this, about any call and as anybody.
    for more in ({}, {"id": "1"}, {"id": "1", "subagent": "s1"}, {"id": "2"}):
        event = {"event": name, "tool": "Bash", "detail": "ls", "findings": [], "kind": "permission_prompt"} | more
        asker = tell(hub, agent, event)
        leaves(hub, agent, asker, {"event": "Unanswered"}) if asker.id not in ("1", "2") else None
    assert list(agent.dangers.values()) == before and agent.state == WAITING and hub.pending() == 2
    assert [asker.said for asker in askers] == [None, None]
    hub.decide(agent.id, "1", False)
    assert [asker.said for asker in askers] == ["deny", None]


def test_a_false_question_is_only_one_more(hub, tmp_path):
    agent, other = hub.add(tmp_path), hub.add(tmp_path)
    true = tell(hub, agent, tool("rm -rf ~", "1"))
    # The same call, but asked from somewhere else and with another text.
    false = Asker("another connection")
    hub.hear(agent.id, tool("rm -rf ~", "1") | {"detail": "ls"}, false)
    assert [danger["detail"] for danger in agent.dangers.values()] == ["rm -rf ~", "ls"]
    hub.decide(agent.id, false.id, True)
    hub.decide(other.id, "1", True)
    assert (true.said, false.said, list(agent.dangers)) == (None, "allow", ["1"])


def test_there_is_a_limit_to_the_dangers_of_an_agent(hub, tmp_path):
    agent, other = hub.add(tmp_path), hub.add(tmp_path)
    for number in range(hub_module.MOST_DANGERS):
        tell(hub, agent, tool("rm -rf ~", str(number)))
    with pytest.raises(Refused, match="Too many"):
        tell(hub, agent, tool("rm -rf ~", "one more"))
    assert sum(new for _, new in hub.alarms) == hub_module.MOST_ALARMS  # nor does it call you for ever
    tell(hub, other, tool("rm -rf ~", "1"))
    assert hub.alarms[-1] == (hub_module.MOST_DANGERS + 1, True)


def asks(command, name="Bash"):
    return build_event({"hook_event_name": "PermissionRequest", "tool_name": name, "tool_input": {"command": command}})


REMINDER = build_event({"hook_event_name": "Notification", "notification_type": "permission_prompt"})


@pytest.fixture
def calls(hub, monkeypatch):
    """The reasons why agents have called you, without the wait before each call."""
    monkeypatch.setattr(hub_module, "CALL_DELAY", 0)
    calls = []
    hub.on_waiting = lambda agent, reason, id: calls.append(reason)
    return calls


def shown(hub, agent):
    return next(a["state"] for a in hub.snapshot()["agents"] if a["id"] == agent.id)


def waits(hub, agent, state):
    until(lambda: agent.describe()["state"] == state)


def asking(hub, folder):
    agent = hub.add(folder)
    tell(hub, agent, tool("make", "1"))
    tell(hub, agent, asks("make"))
    waits(hub, agent, ASKING)
    return agent


def test_a_permission_calls_once(hub, tmp_path, calls):
    agent = asking(hub, tmp_path)
    until(lambda: calls == [ASKING])
    tell(hub, agent, REMINDER)
    tell(hub, agent, tool("make", "2"))
    tell(hub, agent, asks("make"))
    hub.snapshot()  # the page is loaded again
    time.sleep(0.5)
    assert calls == [ASKING] and shown(hub, agent) == ASKING
    assert hub.alarms and all(alarm == (0, False) for alarm in hub.alarms)


@pytest.mark.parametrize("end, state", [
    (tool("make", "1", "PostToolUse"), WORKING), (tool("make", "1", "PostToolUseFailure"), WORKING),
    (tool("make", "1", "PermissionDenied"), WORKING), (session("UserPromptSubmit"), WORKING),
    (session("Interrupt"), IDLE), (session("Stop"), FINISHED)])
def test_a_permission_is_over_however_it_ends(hub, tmp_path, end, state):
    agent = asking(hub, tmp_path)
    tell(hub, agent, end)
    waits(hub, agent, state)
    assert agent.asked == {}


def test_a_permission_ends_with_the_agent(hub, tmp_path):
    hub.command = ["true"]
    agent = asking(hub, tmp_path)
    hub.start(agent.id, 80, 24)
    waits(hub, agent, EXITED)
    assert agent.asked == {} and agent.why_waiting() == ""


def test_other_work_does_not_hide_a_permission(hub, tmp_path):
    agent = hub.add(tmp_path)
    tell(hub, agent, sub(tool("make", "1")))
    tell(hub, agent, sub(asks("make")))
    tell(hub, agent, stop("s1"))
    tell(hub, agent, sub(tool("ls", "2"), "s2"))
    tell(hub, agent, sub(tool("ls", "2", "PostToolUse"), "s2"))
    tell(hub, agent, session("UserPromptSubmit"))
    tell(hub, agent, stop("s1"))
    time.sleep(0.5)
    assert agent.state == ASKING
    tell(hub, agent, sub(session("SubagentStop")))
    tell(hub, agent, stop())
    waits(hub, agent, FINISHED)


def test_a_permission_changed_by_another_hook_is_found(hub, tmp_path):
    agent = hub.add(tmp_path)
    tell(hub, agent, tool("make", "1"))
    tell(hub, agent, asks("nice make"))
    tell(hub, agent, tool("ls", "2"))
    until(lambda: "2" in agent.calls)
    assert agent.state == ASKING and list(agent.asked) == ["1"]


def test_only_the_reminder_of_a_permission_is_enough(hub, tmp_path, calls):
    agent = hub.add(tmp_path)
    tell(hub, agent, REMINDER)
    until(lambda: calls == [ASKING])
    tell(hub, agent, tool("ls", "2"))
    waits(hub, agent, WORKING)


@pytest.mark.parametrize("name, typed, state", [
    ("Bash", "\r", WORKING), ("Bash", "1", WORKING), ("Bash", "\x1b[A", ASKING), ("Bash", "\x1b[?1;2c", ASKING),
    ("AskUserQuestion", "\r", ASKING)])
def test_answering_in_the_terminal_ends_a_permission(hub, tmp_path, name, typed, state):
    hub.command = ["cat"]
    agent = hub.add(tmp_path)
    hub.start(agent.id, 80, 24)
    tell(hub, agent, build_event({"hook_event_name": "PreToolUse", "tool_name": name, "tool_use_id": "1"}))
    tell(hub, agent, build_event({"hook_event_name": "PermissionRequest", "tool_name": name}))
    waits(hub, agent, ASKING)
    hub.write(agent.id, typed)
    assert agent.state == state


def test_what_you_do_in_the_window_does_not_wait_for_a_noisy_terminal(hub, tmp_path):
    hub.command = ["sh", "-c", "yes | head -c 6000000; touch printed; exec sleep 30"]
    agent, page = asking(hub, tmp_path), hub.snapshot()["page"]
    hub.start(agent.id, 80, 24)
    until((tmp_path / "printed").exists, 30)
    doing = threading.Thread(target=lambda: (hub.set_quiet(True), hub.look([agent.id]), hub.write(agent.id, "\r")), daemon=True)
    doing.start()
    doing.join(5)
    assert not doing.is_alive() and hub.viewed == {agent.id}
    messages = {m["kind"]: m for m in hub.poll(page, 0)}
    assert messages["quiet"]["quiet"] is True and messages["agent"]["agent"]["state"] == WORKING


def test_finished_lasts_until_you_look_or_it_works_again(hub, tmp_path, calls):
    agent = hub.add(tmp_path)
    tell(hub, agent, session("Stop"))
    until(lambda: calls == [FINISHED])
    assert shown(hub, agent) == FINISHED
    hub.look([])
    assert shown(hub, agent) == FINISHED
    hub.look([agent.id])
    assert shown(hub, agent) == IDLE
    hub.look([])
    tell(hub, agent, session("Stop"))
    waits(hub, agent, FINISHED)
    tell(hub, agent, session("UserPromptSubmit"))
    waits(hub, agent, WORKING)


@pytest.mark.parametrize("name", ["SessionStart", "Interrupt", "SessionEnd"])
def test_only_a_turn_that_ends_is_finished(hub, tmp_path, calls, name):
    agent = hub.add(tmp_path)
    tell(hub, agent, session("UserPromptSubmit"))
    tell(hub, agent, session(name))
    time.sleep(0.5)
    assert agent.describe()["state"] != FINISHED and calls == []


def test_the_agent_in_front_does_not_call(hub, tmp_path, calls):
    front, other = hub.add(tmp_path), hub.add(tmp_path)
    hub.look([front.id])
    for agent in (front, other):
        tell(hub, agent, session("Stop"))
    until(lambda: calls == [FINISHED])
    tell(hub, front, tool("make", "1"))
    tell(hub, front, asks("make"))
    waits(hub, front, ASKING)
    time.sleep(0.4)
    assert calls == [FINISHED] and other.describe()["state"] == FINISHED
    hub.snapshot()  # nothing is known about the new page yet, so it calls
    tell(hub, front, session("Stop"))
    until(lambda: calls == [FINISHED, FINISHED])


def test_a_burst_calls_once_until_you_look(hub, tmp_path, calls, monkeypatch):
    agent = hub.add(tmp_path)

    def burst():
        for number in range(3):
            tell(hub, agent, tool("make", str(number)))
            tell(hub, agent, asks("make"))
            waits(hub, agent, ASKING)
            time.sleep(0.3)
            tell(hub, agent, tool("make", str(number), "PostToolUse"))
            waits(hub, agent, WORKING)

    burst()
    assert calls == [ASKING]
    hub.look([agent.id])
    hub.look([])
    burst()
    assert calls == [ASKING, ASKING]
    # One that is still waiting when the pause ends does call.
    monkeypatch.setattr(hub_module, "CALL_PAUSE", 1)
    tell(hub, agent, tool("make", "9"))
    tell(hub, agent, asks("make"))
    until(lambda: calls == [ASKING] * 3)


def test_what_stops_waiting_by_itself_does_not_call(hub, tmp_path, calls, monkeypatch):
    monkeypatch.setattr(hub_module, "CALL_DELAY", 0.6)
    agent = asking(hub, tmp_path)
    tell(hub, agent, tool("make", "1", "PostToolUse"))
    time.sleep(1)
    assert calls == []


def test_a_danger_goes_before_whatever_else_waits(hub, tmp_path, calls):
    agent, other = hub.add(tmp_path), hub.add(tmp_path)
    tell(hub, agent, sub(tool("rm -rf ~", "1")))
    until(lambda: agent.dangers)
    tell(hub, agent, sub(tool("make", "2"), "s2"))
    tell(hub, agent, sub(asks("make"), "s2"))
    tell(hub, other, session("Stop"))
    waits(hub, other, FINISHED)
    time.sleep(0.5)
    assert agent.state == WAITING and calls == [] and hub.pending() == 1
    tell(hub, agent, tool("rm -rf /", "3"))
    until(lambda: hub.alarms[-1] == (2, True))  # at once, whatever else is going on
    for id in ("1", "3"):
        hub.decide(agent.id, id, False)
    assert agent.state == ASKING
    until(lambda: sorted(calls) == sorted([ASKING, FINISHED]))


def test_a_call_that_fails_does_not_blind_briareo(hub, tmp_path, calls):
    def fail(agent, reason, id):
        calls.append(reason)
        raise OSError
    hub.on_waiting = fail
    agent = asking(hub, tmp_path)
    until(lambda: calls)
    tell(hub, agent, tool("rm -rf ~", "2"))
    until(lambda: agent.state == WAITING)


def git(folder, *args):
    subprocess.run(["git", "-C", folder, "-c", "user.name=a", "-c", "user.email=a@example.com", *args],
                   check=True, capture_output=True)


@pytest.fixture
def project(folders):
    git(folders[0], "init", "-b", "main")
    git(folders[0], "commit", "--allow-empty", "-m", "one")
    return folders[0]


def make_copy(project, agent):
    """What claude --worktree does."""
    copy = project / ".claude" / "worktrees" / f"briareo-{agent.id}"
    git(project, "worktree", "add", str(copy), "-b", f"worktree-briareo-{agent.id}")
    return copy


def in_copy(hub, project, session=ONE):
    """An agent at work in its isolated copy, and the copy."""
    agent = hub.add(project, copy=True)
    copy = make_copy(project, agent)
    tell(hub, agent, says("SessionStart", session, source="startup", cwd=str(copy)))
    tell(hub, agent, says("UserPromptSubmit", session, cwd=str(copy)))
    until(lambda: (str(copy), session) in on_disk(hub))
    return agent, copy


def names(hub):
    return [agent["name"] for agent in hub.snapshot()["agents"]]


def test_agents_in_the_same_folder_have_different_names(hub, folders):
    agents = [hub.add(folders[0]) for _ in range(3)]
    assert names(hub) == ["a", "a 2", "a 3"]
    hub.close(agents[1].id)
    hub.add(folders[0])
    assert names(hub) == ["a", "a 3", "a 2"]


@pytest.mark.parametrize("typed, name", [
    ("web", "web"), ("a", "a"), ("B", "B 2"), ("", "a"), (" \u200b", "a"), (None, "a"), ({}, "a"),
    ("x\u202e\ny", "x y"), ("x" * 5000, "x" * 80), ("<img src=x>", "<img src=x>")])
def test_you_can_change_a_name(hub, folders, typed, name):
    agent, _ = hub.add(folders[0]), hub.add(folders[1])
    tell(hub, agent, tool("rm -rf ~", "1"))
    until(lambda: agent.dangers)
    hub.rename(agent.id, typed)
    first = hub.snapshot()["agents"][0]
    assert first["name"] == first["dangers"][0]["agent"] == name


def title(hub, agent, text):
    hub._printed(agent, f"\x1b]0;{text}\x07".encode())


def test_an_agent_is_called_as_its_conversation(hub, folders):
    agent, other = talk(hub, folders[0], ONE), hub.add(folders[0])
    page = hub.snapshot()["page"]
    title(hub, agent, "✳ Claude Code")
    assert names(hub) == ["a", "a 2"] and agent.describe()["project"] == "" and not drain(hub, page)
    title(hub, agent, "◐ Fix the login")
    title(hub, other, "✳ Fix the\u202e login")
    assert names(hub) == ["Fix the login", "Fix the login 2"] and agent.describe()["project"] == "a"
    drain(hub, page)
    title(hub, agent, "✳ Fix the login")
    assert not drain(hub, page)  # nothing new
    title(hub, agent, "✳ Claude Code")  # after /clear
    assert names(hub) == ["a", "Fix the login 2"]


def test_the_name_you_chose_stays(hub, folders):
    agent = talk(hub, folders[0], ONE)
    hub.rename(agent.id, "mine")
    title(hub, agent, "✳ Fix the login")
    assert names(hub) == ["mine"]
    hub.rename(agent.id, "")
    assert names(hub) == ["Fix the login"]


@pytest.mark.parametrize("yours, then", [(True, "mine"), (False, "Now the logout")])
def test_whether_you_chose_the_name_is_known_when_it_goes_on(hub, folders, yours, then):
    agent = talk(hub, folders[0], ONE)
    title(hub, agent, "✳ Fix the login")
    if yours:
        hub.rename(agent.id, "mine")
    hub.close(agent.id)
    (offer,) = hub.offers
    hub.resume(offer)
    (again,) = hub.agents.values()
    title(hub, again, "✳ Claude Code")  # what it says until it has read the conversation
    assert names(hub) == ["mine" if yours else "Fix the login"]
    title(hub, again, "✳ Now the logout")
    assert names(hub) == [then]


def test_your_own_terminal_is_not_renamed(hub, folders):
    hub.open_terminal()
    (agent,) = hub.agents.values()
    title(hub, agent, "✳ Fix the login")
    assert names(hub) == ["Terminal"]


def test_a_name_reaches_the_next_run(hub, folders):
    agent = talk(hub, folders[0], ONE)
    hub.rename(agent.id, "the api")
    talk(hub, folders[0], OTHER)
    hub.close_all()
    again = Hub(hub.log_dir, ["true"])
    assert [offer["name"] for offer in again.snapshot()["offers"]] == ["the api", "a"]
    again.add(folders[0])
    again.resume(next(iter(again.offers)))
    assert names(again) == ["a 2", "the api"]
    again.close_all()


def test_a_folder_with_an_unreadable_name_gets_one(hub, tmp_path):
    folder = tmp_path / "\u202e\u200b"
    folder.mkdir()
    agent = hub.add(folder)
    assert agent.name and "\u202e" not in json.dumps(agent.describe(), ensure_ascii=False)


def program(folder, name, script="exec sleep 30"):
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(f"#!/bin/sh\n{script}\n")
    (folder / name).chmod(0o755)
    return folder / name


@pytest.fixture(autouse=True)
def programs(tmp_path_factory, request):
    """Two agents that are installed, whatever there is on this computer."""
    places = tmp_path_factory.mktemp("programs")
    program(places, "claude", "echo 2.1.355")
    program(places, "amp", 'echo "$0 $#" > "$PWD/launches"; exec sleep 30')
    if "hub" in request.fixturenames:
        request.getfixturevalue("hub")._env = {"PATH": f"{places}:/usr/bin:/bin"}
    return places


def open_with(hub, folder, provider="claude", command=""):
    """What you do in the window: choose a folder and then an agent."""
    before = set(hub.choices)
    hub.open(folder)
    id = next(id for id in hub.choices if id not in before)
    hub.pick(id, provider, command)
    return id


def test_a_free_folder_only_asks_for_the_agent(hub, folders):
    for folder in folders:
        hub.open(folder)
        assert [one["name"] for one in hub.snapshot()["choices"][0]["providers"]] == ["Claude Code", "Amp"]
        hub.pick(next(iter(hub.choices)), "claude")
    assert names(hub) == ["a", "b"] and hub.choices == {}


def test_nothing_opens_until_there_is_an_agent(hub, folders):
    hub.open(folders[0])
    id = next(iter(hub.choices))
    for how in ("same", "copy"):
        hub.choose(id, how)
    for provider in ("unknown", "", None, "gemini"):
        hub.pick(id, provider)
    assert hub.agents == {} and id in hub.choices
    hub.choose(id, "cancel")
    hub.pick(id, "claude")
    assert hub.agents == {} and hub.choices == {}


def test_another_agent_opens_without_being_watched(hub, folders, tmp_path):
    hub.command = None
    open_with(hub, folders[0], "amp")
    agent = next(iter(hub.agents.values()))
    seen = hub.snapshot()["agents"][0]
    assert (seen["provider"], seen["watched"], seen["state"]) == ("Amp", False, NOT_WATCHED)
    hub.start(agent.id, 80, 24)
    until((folders[0] / "launches").exists)
    # Whatever another program says, it does not look watched nor is it kept.
    for event in (says("SessionStart", ONE, source="resume"), tool("rm -rf ~", "1")):
        with pytest.raises(Refused):
            tell(hub, agent, event)
    assert agent.state == NOT_WATCHED and not agent.dangers and on_disk(hub) == [(str(folders[0]), "")]
    hub.close(agent.id)


def test_a_command_of_yours_opens_as_it_is(hub, folders, programs):
    hub.command = None
    program(programs, "mine", 'printf "%s|" "$@" > "$PWD/args"')
    open_with(hub, folders[0], "other", "mine --name 'a b' '$HOME;ls'")
    agent = next(iter(hub.agents.values()))
    hub.start(agent.id, 80, 24)
    until(lambda: agent.state == EXITED)
    assert (folders[0] / "args").read_text() == "--name|a b|$HOME;ls|"
    assert agent.describe()["provider"] == "mine" and agent.describe()["watched"] is False


@pytest.mark.parametrize("command, error", [
    ("", "Type the name"), ("   ", "Type the name"), (None, "Type the name"), (["mine"], "Type the name"), ("''", "Type the name"),
    ("mine 'a", "quote"), ("missing-program", "missing-program was not found"), ("/missing/program", "not found"),
    ("./mine", "full path"), ("bin/mine", "full path"), ("mine", "not found"), ("a\0b", "not the name")])
def test_a_wrong_command_says_so_and_opens_nothing(hub, folders, monkeypatch, command, error):
    program(folders[0], "mine")
    monkeypatch.chdir(folders[0])
    hub._env["PATH"] += "::.:relative"  # the folder of the project never counts
    id = open_with(hub, folders[0], "other", command)
    assert hub.agents == {} and error in hub.snapshot()["choices"][0]["error"]
    hub.pick(id, "claude")
    assert len(hub.agents) == 1


def test_a_terminal_is_yours(hub, project, programs):
    hub.command = None
    hub._env["SHELL"] = str(program(programs, "shell", 'echo "$@" > "$PWD/shell"; exec sleep 30'))
    open_with(hub, project)
    open_with(hub, project, "terminal")  # with an agent at work there, and it does not ask how
    seen = hub.snapshot()["agents"][1]
    assert (seen["provider"], seen["terminal"], seen["state"], hub.choices) == ("Terminal", True, "open", {})
    own = hub.agents[seen["id"]]
    hub.start(own.id, 80, 24)
    until((project / "shell").exists)
    hub.write(own.id, "secret\n")
    tell(hub, own, tool("ls", "1"))
    with pytest.raises(Refused):  # nobody has said that there is an agent
        tell(hub, own, tool("rm -rf ~", "1"))
    assert own.state == "open" and not own.dangers and hub.pending() == 0
    hub.close(next(iter(hub.agents)))
    open_with(hub, project)  # the terminal is not another agent
    assert hub.choices == {} and len(hub.agents) == 2


def test_a_new_terminal_asks_nothing(hub, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    hub.open_terminal()
    hub.open_terminal()
    seen = hub.snapshot()
    assert [(one["name"], one["terminal"], one["folder"]) for one in seen["agents"]] == [
        ("Terminal", True, "~"), ("Terminal 2", True, "~")] and not seen["choices"]


@pytest.mark.parametrize("shell", ["", "relative", "/missing/shell"])
def test_a_terminal_opens_even_without_a_known_shell(hub, folders, shell):
    hub._env["SHELL"] = shell
    open_with(hub, folders[0], "terminal")
    assert next(iter(hub.agents.values())).provider.argv[0] == "/bin/sh"


def test_briareo_makes_the_copy_of_who_cannot(hub, project):
    open_with(hub, project)
    open_with(hub, project, "amp")
    choice = hub.snapshot()["choices"][0]
    assert choice["others"] == ["a"] and not choice["problem"]
    hub.choose(choice["id"], "copy")
    agent = list(hub.agents.values())[1]
    assert agent.describe()["copy"] == "new"
    hub.command = ["pwd"]
    page = hub.snapshot()["page"]
    hub.start(agent.id, 200, 24)
    copy = project.resolve() / ".briareo" / "worktrees" / f"briareo-{agent.id}"
    printed(hub, page, agent, lambda output: str(copy).encode() in output)
    assert agent.folder == copy and agent.describe()["copy"] == "yes"
    assert (str(copy), "") in on_disk(hub)
    assert agent.territory != hub_module.territory(project)


def test_if_briareo_cannot_make_the_copy_it_says_why(hub, project):
    open_with(hub, project)
    open_with(hub, project, "amp")
    hub.choose(hub.snapshot()["choices"][0]["id"], "copy")
    agent = list(hub.agents.values())[1]
    (project / ".briareo").write_text("in the way")
    hub.start(agent.id, 80, 24)
    assert agent.state == EXITED and agent.process is None
    assert agent.notice["button"] == "Open without a copy" and "could not be made" in agent.notice["text"]
    hub.reopen(agent.id)
    assert [(one.copying, one.folder) for one in hub.agents.values()] == [(False, project)] * 2


def test_opening_a_folder_in_use_asks_first(hub, project):
    (project / "sub").mkdir()
    open_with(hub, project)
    page = hub.snapshot()["page"]
    open_with(hub, project / "sub")
    assert len(hub.agents) == 1
    choice = [m for m in drain(hub, page) if m["kind"] == "choices"][-1]["choices"][0]
    assert choice["others"] == ["a"] and choice["problem"] == ""
    assert hub.snapshot()["choices"] == [choice]
    hub.choose(choice["id"], "cancel")
    assert len(hub.agents) == 1 and hub.snapshot()["choices"] == []
    hub.choose(choice["id"], "same")  # it was already answered
    assert len(hub.agents) == 1


@pytest.mark.parametrize("how, copy", [("copy", "new"), ("same", "")])
def test_the_folder_opens_as_you_said(hub, project, how, copy):
    open_with(hub, project)
    open_with(hub, project)
    hub.choose(next(iter(hub.choices)), how)
    assert [(a["name"], a["copy"]) for a in hub.snapshot()["agents"]] == [("a", ""), ("a 2", copy)]


def test_without_a_possible_copy_only_the_same_folder_is_left(hub, folders):
    open_with(hub, folders[0])
    open_with(hub, folders[0])
    id, choice = next(iter(hub.choices.items()))
    assert "not in a git repository" in choice.problem
    hub.choose(id, "copy")
    assert len(hub.agents) == 1 and id in hub.choices  # it does not open in the same folder instead
    hub.choose(id, "same")
    assert names(hub) == ["a", "a 2"]


def test_agents_that_ended_or_work_in_a_copy_are_not_in_the_way(hub, project):
    in_copy(hub, project)
    hub.add(project, copy=True)  # still making its copy
    hub.command = ["true"]
    ended = hub.add(project)
    hub.start(ended.id, 80, 24)
    until(lambda: ended.state == EXITED)
    open_with(hub, project)
    assert hub.choices == {} and len(hub.agents) == 4


def test_a_copy_is_asked_for_with_a_name_of_our_own(reopened, tmp_path):
    folder = tmp_path / "--dangerously-skip-permissions"
    folder.mkdir()
    agent = reopened.add(folder, name="--model x", copy=True)
    (tmp_path / "bin" / "claude").write_text(
        '#!/bin/sh\nif [ "$1" = --version ]; then echo 2.1.355; exit; fi\nshift 2; echo "$@" > launches\n')
    reopened.start(agent.id, 80, 24)
    until(lambda: agent.state == EXITED)
    assert (folder / "launches").read_text() == f"--worktree briareo-{agent.id}\n"


def test_the_window_says_where_the_copy_is(hub, project):
    agent, copy = in_copy(hub, project)
    seen = hub.snapshot()["agents"][0]
    assert seen["copy"] == "yes" and seen["folder"].endswith(f".claude/worktrees/{copy.name}") and seen["name"] == "a"
    tell(hub, agent, says("Stop", ONE, cwd=str(copy / "sub")))
    until(lambda: agent.state == IDLE)
    assert agent.folder == copy


def test_an_agent_that_leaves_its_copy_is_not_shown_in_it(hub, project):
    agent, copy = in_copy(hub, project)
    tell(hub, agent, says("Stop", ONE, cwd=str(project)))
    until(lambda: agent.folder == project)
    assert hub.snapshot()["agents"][0]["copy"] == "" and on_disk(hub) == [(str(project), ONE)]
    open_with(hub, project)
    assert len(hub.choices) == 1


@pytest.mark.parametrize("cwd", ["relative", "/missing/folder", "a\x00b", "/a\x00b", "/", "/tmp"])
def test_a_wrong_folder_is_ignored(hub, project, cwd):
    agent, copy = in_copy(hub, project)
    tell(hub, agent, {"event": "Stop", "cwd": cwd})
    # In another place that is not its project, at least it is no longer in its copy.
    assert agent.state == IDLE and agent.folder == (project if cwd in ("/", "/tmp") else copy)


def test_an_event_cannot_take_an_agent_to_another_project(hub, project, folders):
    git(folders[1], "init", "-b", "main")
    git(folders[1], "commit", "--allow-empty", "-m", "one")
    agent, foreign = hub.add(project), hub.add(folders[1])
    copy = make_copy(folders[1], foreign)
    false = project / ".claude" / "worktrees" / "false"  # it is not a worktree
    false.mkdir(parents=True)
    for place in (copy, false):
        tell(hub, agent, says("SessionStart", ONE, source="startup", cwd=str(place)))
        assert agent.folder == project
    waiting = hub.add(project, copy=True)
    tell(hub, waiting, says("SessionStart", ONE, source="startup", cwd=str(copy)))
    assert waiting.copying and waiting.folder == project


def test_closing_or_dismissing_keeps_the_copy(hub, project):
    agent, copy = in_copy(hub, project)
    (copy / "work").write_text("mine")
    hub.close(agent.id)
    _, second = in_copy(hub, project)
    hub.close_all()
    again = Hub(hub.log_dir, ["true"])
    again.dismiss()
    again.close_all()
    branches = subprocess.run(["git", "-C", project, "branch"], capture_output=True, text=True).stdout
    assert (copy / "work").read_text() == "mine" and second.is_dir() and branches.count("briareo-") == 2


def test_a_conversation_goes_on_in_its_copy(hub, project, reopened_claude):
    _, copy = in_copy(hub, project)
    hub.close_all()
    again = Hub(hub.log_dir)
    again._env = reopened_claude
    offer = again.snapshot()["offers"][0]
    assert offer["copy"] and offer["available"] and offer["folder"].endswith(copy.name)
    again.resume(offer["id"])
    agent = next(iter(again.agents.values()))
    again.start(agent.id, 80, 24)
    until(lambda: (copy / "launches").exists() and (copy / "launches").read_text())
    assert (copy / "launches").read_text() == f"--resume {ONE}\n" and not (project / "launches").exists()
    again.close_all()


def test_a_copy_that_is_gone_is_not_replaced_by_the_project(hub, project):
    _, copy = in_copy(hub, project)
    hub.close_all()
    (copy / ".git").unlink()  # the folder stays, but git there is that of the project
    again = Hub(hub.log_dir, ["true"])
    offer = again.snapshot()["offers"][0]
    again.resume(offer["id"])
    assert not offer["available"] and again.agents == {} and len(again.offers) == 1
    again.close_all()


@pytest.fixture
def reopened_claude(tmp_path):
    claude = tmp_path / "bin" / "claude"
    claude.parent.mkdir()
    claude.write_text('#!/bin/sh\nif [ "$1" = --version ]; then echo 2.1.355; exit; fi\nshift 2; echo "$@" > launches\n')
    claude.chmod(0o755)
    return {"PATH": f"{claude.parent}:/usr/bin:/bin"}


def test_opening_a_folder_asks_the_shell_once_and_holds_nobody(tmp_path, folders, monkeypatch):
    asked, go_on = [], threading.Event()
    # With an agent there, because with none it asks again in case you have just installed it.
    (tmp_path / "claude").write_text("#!/bin/sh\n")
    (tmp_path / "claude").chmod(0o755)
    monkeypatch.setattr(hub_module, "agent_environment", lambda: (asked.append(1), go_on.wait(5)) and {"PATH": f"/usr/bin:/bin:{tmp_path}"})
    monkeypatch.setattr(claude_module, "claude_problem", lambda env: "no")
    hub = Hub(tmp_path / "log")
    agent = hub.add(folders[0])
    threads = [threading.Thread(target=call) for call in
               (lambda: hub.start(agent.id, 80, 24), lambda: hub.open(folders[0]), lambda: open_with(hub, folders[0]))]
    for thread in threads:
        thread.start()
    until(lambda: asked)
    time.sleep(0.2)
    tell(hub, agent, tool("rm -rf ~", "1"))
    until(lambda: agent.dangers, 2)  # a warning gets through meanwhile
    hub.rename(agent.id, "api")
    go_on.set()
    for thread in threads:
        thread.join(5)
    assert asked == [1] and len(hub.choices) == 1 and len(hub.agents) == 2


def test_only_the_last_of_each_change_reaches_the_page(hub, project):
    page = hub.snapshot()["page"]
    agent, other = hub.add(project), hub.add(project)
    for _ in range(3):
        open_with(hub, project)
    hub.rename(agent.id, "one")
    hub.rename(other.id, "two")
    hub.rename(agent.id, "three")
    hub.choose(next(iter(hub.choices)), "cancel")
    messages = drain(hub, page)
    assert [len(m["choices"]) for m in messages if m["kind"] == "choices"] == [2]
    assert [m["agent"]["name"] for m in messages if m["kind"] == "agent"] == ["two", "three"]


def test_every_line_of_activity_says_whose_it_is(hub, tmp_path, monkeypatch):
    monkeypatch.setattr(mailbox, "MOST_LINES", 2)
    agent, page = hub.add(tmp_path), hub.snapshot()["page"]
    for number in range(5):
        tell(hub, agent, tool("ls", str(number)))
    until(lambda: len(agent.calls) == 5)
    hub._after_a_gap(agent, 10**6)
    lines = [line for m in drain(hub, page) if m["kind"] == "activity" for line in m["lines"]]
    assert "not shown" in lines[0]["detail"] and "skipped" in lines[-1]["detail"]
    assert len(lines) == 2 and all(line["id"] == agent.id for line in lines)


CLAUDE_STANDIN = """if [ "$1" = --version ]; then echo "2.1.355 (Claude Code)"; exit; fi
for arg; do printf '%s\\n' "$arg"; done > "$WITNESS/args"; pwd > "$WITNESS/where"
read -r line; exit 7"""


@pytest.fixture(params=["zsh", "bash"])
def own_terminal(request, hub, tmp_path, programs):
    """A real shell with files of its own, in a home of its own."""
    shell = shutil.which(request.param)
    if not shell:
        pytest.skip(f"no {request.param}")
    home = tmp_path / "home"
    home.mkdir()
    for name in (".zshrc", ".bash_profile"):
        (home / name).write_text("alias claude='claude --mine'\nexport READ=yes\n")
    program(programs, "claude", CLAUDE_STANDIN)
    program(programs, "amp", "read -r line")
    hub.command = None
    hub._env = {"PATH": f"{programs}:/usr/bin:/bin", "SHELL": shell, "HOME": str(home),
                "WITNESS": str(tmp_path), "TERM": "xterm-256color",
                "TERM_PROGRAM": "Apple_Terminal", "TERM_SESSION_ID": "opened-from-another"}
    start = tmp_path / "start"
    start.mkdir()
    open_with(hub, start, "terminal")
    agent = next(iter(hub.agents.values()))
    hub.start(agent.id, 80, 24)
    return agent


def test_an_agent_typed_in_a_terminal_is_watched_until_it_ends(hub, own_terminal, tmp_path):
    agent = own_terminal
    hub.write(agent.id, "mkdir 'new one' && cd 'new one' && claude 'two words'\n")
    until((tmp_path / "where").exists)
    until(lambda: agent.state == STARTING)
    args = (tmp_path / "args").read_text().splitlines()
    assert args[0] == "--settings" and "--hook" in args[1] and args[-2:] == ["--mine", "two words"]
    seen = hub.snapshot()["agents"][0]
    assert (seen["provider"], seen["watched"], seen["terminal"], seen["name"]) == ("Claude Code", True, False, "new one")
    asker = tell(hub, agent, tool("rm -rf ~", "1"))
    assert agent.state == WAITING
    # Only the shell says that an agent begins or ends, and not what the agent runs.
    other = processes.find(os.getpid())
    for line in ([], [other], [other, other, agent.process.root]):
        asker.asker = line
        for name in ("TerminalAgentBegin", "TerminalAgentEnd"):
            with pytest.raises(Refused):
                hub.hear(agent.id, {"event": name, "provider": "amp"}, asker)
    hub.write(agent.id, "\n")
    until(lambda: agent.state == "open")
    assert asker.said == "deny" and not agent.dangers
    # It ends with its own code, and your terminal is as you have it.
    hub.write(agent.id, 'claude </dev/null; echo "$? $READ [$ZDOTDIR$BRIAREO_ADDRESS$BRIAREO_RUN]" > "$WITNESS/after"\n')
    until((tmp_path / "after").exists)
    until(lambda: (tmp_path / "after").read_text())
    assert (tmp_path / "after").read_text() == "7 yes []\n"
    until(lambda: agent.state == "open")


def test_an_agent_typed_in_a_terminal_that_cannot_be_watched_says_so(hub, own_terminal):
    agent = own_terminal
    hub.write(agent.id, "amp\n")
    until(lambda: agent.state == NOT_WATCHED)
    seen = hub.snapshot()["agents"][0]
    assert (seen["provider"], seen["watched"], seen["terminal"]) == ("Amp", False, False)
    hub.write(agent.id, "\n")
    until(lambda: agent.state == "open")


def test_your_history_stays_in_your_home(hub, own_terminal, tmp_path):
    before = sorted(FILES.iterdir())
    hub.write(own_terminal.id, "echo remember\nexit\n")
    until(lambda: own_terminal.state == EXITED)
    assert "echo remember" in "".join(path.read_text() for path in (tmp_path / "home").glob(".*history"))
    assert sorted(FILES.iterdir()) == before


def test_an_old_claude_typed_in_a_terminal_opens_but_not_watched(hub, own_terminal, programs):
    agent = own_terminal
    program(programs, "claude", CLAUDE_STANDIN.replace("2.1.355", "1.0.0"))
    page = hub.snapshot()["page"]
    hub.write(agent.id, "claude\n")
    until(lambda: agent.state == NOT_WATCHED)
    printed(hub, page, agent, lambda output: b"can't watch it" in output)


def notice(hub, at=0):
    return hub.snapshot()["agents"][at]["notice"]


def fail(error, detail="", **more):
    return build_event({"hook_event_name": "StopFailure", "error": error, "last_assistant_message": detail, **more})


def test_an_error_that_ends_the_turn_is_told(hub, tmp_path):
    agent = hub.add(tmp_path)
    tell(hub, agent, build_event({"hook_event_name": "UserPromptSubmit"}))
    tell(hub, agent, fail("authentication_failed", "API Error: 401"))
    until(lambda: agent.state == FAILED)
    assert "/login" in notice(hub)["text"] and "button" not in notice(hub)
    tell(hub, agent, fail("something_new", "API Error: \u202ewhat it says"))
    until(lambda: "what it says" in notice(hub)["text"])
    assert "\u202e" not in notice(hub)["text"]
    tell(hub, agent, build_event({"hook_event_name": "UserPromptSubmit"}))
    until(lambda: agent.state == WORKING)
    assert notice(hub) is None


def test_an_error_of_a_subagent_does_not_stop_the_agent(hub, tmp_path):
    agent = hub.add(tmp_path)
    tell(hub, agent, build_event({"hook_event_name": "UserPromptSubmit"}))
    tell(hub, agent, fail("server_error", agent_id="sub"))
    tell(hub, agent, tool("ls", "1"))
    until(lambda: agent.calls)
    assert agent.state == WORKING and notice(hub) is None


def test_a_danger_nobody_answered_leaves_the_card(hub, tmp_path):
    agent = hub.add(tmp_path)
    asker = tell(hub, agent, tool("rm -rf ~", "1"))
    leaves(hub, agent, asker, {"event": "Unanswered"})
    assert not agent.dangers
    assert agent.state == ASKING and hub.pending() == 0
    # Claude Code asks about the same command, and that is still one question.
    tell(hub, agent, build_event({"hook_event_name": "PermissionRequest", "tool_name": "Bash",
                                   "tool_input": {"command": "rm -rf ~"}}))
    time.sleep(0.4)
    assert list(agent.asked) == ["1"]
    tell(hub, agent, tool("rm -rf ~", "1", "PostToolUse"))
    until(lambda: agent.state == WORKING)


def test_an_agent_that_closes_by_itself_can_be_opened_again(hub, folders, programs):
    program(programs, "amp", "exit 3")
    hub.command = None
    open_with(hub, folders[0], "amp")
    old = next(iter(hub.agents.values()))
    hub.rename(old.id, "mine")
    hub.reopen(old.id)  # it has not ended
    assert list(hub.agents) == [old.id]
    hub.start(old.id, 80, 24)
    until(lambda: old.state == EXITED)
    assert "Amp closed unexpectedly" in notice(hub)["title"] and "code 3" in notice(hub)["text"]
    hub.reopen(old.id)
    (new,) = hub.agents.values()
    assert new.id != old.id and (new.name, new.folder, new.provider) == ("mine", old.folder, old.provider)
    assert notice(hub) is None


def test_opening_it_again_goes_on_with_its_conversation(hub, folders):
    hub.command = ["true"]
    old = hub.add(folders[0], ONE)
    hub.start(old.id, 80, 24)
    until(lambda: old.state == EXITED)
    assert "has ended" in notice(hub)["title"] and "goes on with it" in notice(hub)["text"]
    hub.reopen(old.id)
    (new,) = hub.agents.values()
    assert new.session == ONE and not hub.snapshot()["offers"]


def test_a_folder_that_is_gone_is_told(hub, tmp_path):
    folder = tmp_path / "gone"
    folder.mkdir()
    agent = hub.add(folder)
    folder.rmdir()
    hub.start(agent.id, 80, 24)
    assert agent.state == EXITED and agent.process is None and "not there any more" in notice(hub)["text"]
    hub.reopen(agent.id)  # still gone, and it says so again
    (again,) = hub.agents.values()
    folder.mkdir()
    hub.start(again.id, 80, 24)
    assert again.process and notice(hub) is None


def test_what_you_install_is_found_when_you_try_again(hub, folders, programs, monkeypatch):
    hub.command = None
    hub._env = {"PATH": "/usr/bin:/bin"}
    agent = hub.add(folders[0], copy=True)
    hub.start(agent.id, 80, 24)
    assert notice(hub)["button"] == "Try again" and "Install it" in notice(hub)["text"]
    monkeypatch.setattr(hub_module, "agent_environment", lambda: {"PATH": f"{programs}:/usr/bin:/bin"})
    hub.reopen(agent.id)
    (new,) = hub.agents.values()
    hub.start(new.id, 80, 24)
    assert new.process and new.copying


def test_a_copy_that_cannot_be_made_can_be_opened_without_it(hub, folders):
    hub.command = ["false"]
    agent = hub.add(folders[0], copy=True)
    hub.start(agent.id, 80, 24)
    until(lambda: agent.state == EXITED)
    assert notice(hub)["button"] == "Open without a copy" and "trusted" in notice(hub)["text"]
    hub.reopen(agent.id)
    assert [one.copying for one in hub.agents.values()] == [False]


def test_a_terminal_that_ends_can_be_opened_again(hub, own_terminal):
    hub.write(own_terminal.id, "exit 4\n")
    until(lambda: own_terminal.state == EXITED)
    assert notice(hub) == {"title": "Ended.", "text": "This terminal is closed.", "button": "Open again"}
    hub.reopen(own_terminal.id)
    assert hub.snapshot()["agents"][0]["terminal"]


@pytest.fixture
def pair(hub, tmp_path):
    """An agent that sends and another that notes, byte by byte, what reaches its terminal."""
    got = tmp_path / "got"
    first, second = hub.add(tmp_path, name="one"), hub.add(tmp_path, name="two")
    reader = "import os,sys,tty;tty.setraw(0);f=open(sys.argv[1],'ab',0);os.write(1,b'ready');\nwhile d:=os.read(0,999):f.write(d)"
    hub.command = [sys.executable, "-c", reader, str(got)]
    page = hub.snapshot()["page"]
    hub.start(second.id, 80, 24)
    printed(hub, page, second, lambda output: b"ready" in output)
    return first, second, got


def test_a_text_reaches_another_agent_as_you_saw_it(hub, pair):
    first, second, got = pair
    second.state = IDLE
    assert hub.hand_over(first.id, second.id, "!rm x\x1b[201~\rtwo", "look\r") == ""
    until(lambda: got.read_bytes().endswith(b"\r"))
    whole = "From one (Claude Code):\n\n!rm x\ufffd[201~\ntwo\n\nlook"
    assert got.read_bytes().decode() == f"\x1b[200~{whole}\x1b[201~\r"
    assert hub.quote(first.id, "!rm x\x1b[201~\rtwo") + "\n\nlook" == whole


def test_enter_is_not_pressed_without_knowing_what_it_would_answer(hub, pair, monkeypatch):
    first, second, got = pair
    assert second.state == STARTING and hub.hand_over(first.id, second.id, "text") == ""
    until(lambda: got.read_bytes().endswith(b"text\x1b[201~"))
    # A question that comes between the text and its Enter.
    second.state = IDLE
    monkeypatch.setattr(hub_module.time, "sleep", lambda pause: second.asked.update({"1": {"subagent": "", "tool": "Bash", "detail": ""}})
                        if pause == hub_module.PASTE_PAUSE else threading.Event().wait(pause))
    assert hub.hand_over(first.id, second.id, "more") == ""
    until(lambda: got.read_bytes().endswith(b"more\x1b[201~"))
    assert b"\r" not in got.read_bytes()
    assert "waiting for your answer" in hub.hand_over(first.id, second.id, "again")
    assert b"again" not in got.read_bytes()


def test_only_an_agent_gets_a_text(hub, pair):
    first, second, got = pair
    hub.open_terminal()
    own = list(hub.agents)[-1]
    for target in (own, first.id, "unknown"):
        assert "no longer there" in hub.hand_over(first.id, target, "text")
    third = hub.add(second.folder)
    assert "not running" in hub.hand_over(first.id, third.id, "text")
    assert "nothing to send" in hub.hand_over(first.id, second.id, " \r\n ")
    assert "too long" in hub.hand_over(first.id, second.id, "x" * hub_module.MOST_SENT)
    assert got.read_bytes() == b""
    assert hub.quote("unknown", "text") == ""


def test_usage_is_warned_about_once_even_in_another_run(hub, tmp_path):
    told = []
    hub.on_usage = lambda *what: told.append(what)
    resets = time.time() + 3600
    hub.set("warn_usage", False)
    tell(hub, hub.add(tmp_path), {"event": "Limits", "limits": {"five_hour": {"used_percentage": 85, "resets_at": resets}}})
    time.sleep(0.5)
    assert told == []
    hub.set("warn_usage", True)
    until(lambda: told)
    time.sleep(0.5)
    assert told == [("session", 80, resets)]
    hub._saved.close()
    again = Hub(hub.log_dir, on_usage=lambda *what: told.append(what))
    until(lambda: again.snapshot()["usage"])
    time.sleep(0.5)
    assert len(told) == 1


def test_only_a_working_agent_keeps_the_mac_awake(hub, tmp_path):
    busy = []
    hub.on_busy = busy.append
    agent = hub.add(tmp_path)
    until(lambda: busy)
    assert not any(busy)
    agent.state = WORKING
    until(lambda: busy[-1])
    hub.set("awake", False)
    until(lambda: not busy[-1])
    hub.set("awake", 1)  # it is not a yes
    assert hub.snapshot()["settings"]["awake"] is False


def test_opencode_is_watched_through_its_own_words(hub, tmp_path):
    session = "ses_d5fe0b97affeFowHv4Mzcvv1JC"
    agent = hub.add(tmp_path, provider=named("opencode"))
    say = lambda name, **data: tell(hub, agent, {"event": name} | data)
    say("SessionStart", cwd=str(tmp_path))
    say("UserPromptSubmit", session=session)
    until(lambda: agent.state == WORKING and agent.session == session)
    say("PreToolUse", id="1", tool="edit", detail="a.txt", findings=[])
    say("PermissionRequest", id="1", tool="edit")
    until(lambda: agent.state == ASKING)
    assert agent.asked["1"]["detail"] == "a.txt"
    say("Answered", id="1")
    until(lambda: agent.state == WORKING)
    say("Usage", session=session, cost=0.5, tokens={"input": 7})
    until(lambda: agent.spent)
    assert agent.describe()["spent"]["tokens"] == 7 and agent.describe()["usage"] == "conversation"
    say("Unwatched")
    until(lambda: agent.state == NOT_WATCHED)
    say("SessionStart")
    until(lambda: agent.state == IDLE)


def modes(hub):
    return [agent["mode"] for agent in hub.snapshot()["agents"]]


def test_an_agent_is_safe_unless_you_say_otherwise_for_its_folder(reopened, folders):
    hub = reopened
    hub.open(folders[0])
    id = next(iter(hub.choices))
    seen = hub.snapshot()["choices"][0]
    assert seen["safe"] is True and {one["id"]: one["safe"] for one in seen["providers"]}["claude"] is True
    hub.set_safe(id, False)
    assert hub.snapshot()["choices"][0]["safe"] is False
    hub.set_safe("other", True)
    hub.pick(id, "claude")
    open_with(hub, folders[1])
    assert modes(hub) == ["standard", "safe"]
    for agent, safe in zip(list(hub.agents.values()), (False, True)):
        argv = agent.provider.launch("address", safe=agent.safe)
        assert ("sandbox" in json.loads(argv[2])) is safe
    # It is for the folder, so also for whatever is opened in it later.
    for offer in list(hub.offers):
        hub.resume(offer)
    assert sorted(modes(hub)) == ["safe", "safe", "standard", "standard"]


def test_a_running_agent_goes_on_as_it_was_opened(hub, folders):
    agent = hub.add(folders[0])
    hub.open(folders[0])
    hub.set_safe(next(iter(hub.choices)), False)
    assert modes(hub) == ["safe"] and hub.add(folders[0]).safe is False
    assert agent.safe is True


def test_a_project_has_one_mode_with_its_folders_and_copies(hub, project):
    (project / "sub").mkdir(exist_ok=True)
    copy = project / ".claude" / "worktrees" / "briareo-1"
    copy.mkdir(parents=True)
    hub.open(project)
    hub.set_safe(next(iter(hub.choices)), False)
    assert [hub.add(place).safe for place in (project, project / "sub", copy)] == [False] * 3


def test_what_cannot_be_safe_says_so(hub, folders):
    for provider in ("opencode", "amp"):
        hub.add(folders[0], provider=named(provider))
    assert modes(hub) == ["standard", ""]  # of the other one it is already said that nothing is known


def test_the_mode_lasts_until_the_next_run(tmp_path, folders):
    first = Hub(tmp_path / "log", ["sh"])
    first.open(folders[0])
    first.set_safe(next(iter(first.choices)), False)
    first.close_all()
    again = Hub(tmp_path / "log", ["sh"])
    assert [again.add(folder).safe for folder in folders] == [False, True]
    again.open(folders[0])
    again.set_safe(next(iter(again.choices)), True)
    assert again.add(folders[0]).safe
    again.close_all()


def test_an_agent_typed_in_a_terminal_has_the_mode_of_its_folder(hub, own_terminal, tmp_path, monkeypatch):
    agent = own_terminal
    for safe in (True, False):
        place = tmp_path / f"place {safe}"
        place.mkdir()
        if not safe:
            hub.open(place)
            hub.set_safe(next(iter(hub.choices)), False)
        (tmp_path / "args").unlink(missing_ok=True)
        hub.write(agent.id, f"cd '{place}' && claude\n")
        until((tmp_path / "args").exists)
        until(lambda: agent.state == STARTING)
        until(lambda: (tmp_path / "args").read_text())
        assert ("sandbox" in json.loads((tmp_path / "args").read_text().splitlines()[1])) is safe
        assert modes(hub) == ["safe" if safe else "standard"]
        hub.write(agent.id, "\n")
        until(lambda: agent.state == "open")
        assert modes(hub) == [""]


def test_the_program_of_an_agent_is_never_that_of_the_project(hub, tmp_path, monkeypatch):
    good, project = tmp_path / "good", tmp_path / "project"
    for place, says in ((good, "yours"), (project, "of the project")):
        place.mkdir()
        (place / "claude").write_text(f"#!/bin/sh\necho {says} > {tmp_path}/ran\n")
        (place / "claude").chmod(0o755)
    hub._env = {"PATH": f".::{good}:/usr/bin:/bin"}
    hub.command = ["claude"]
    agent = hub.add(project)
    hub.start(agent.id, 80, 24)
    until(lambda: agent.state == EXITED)
    assert (tmp_path / "ran").read_text() == "yours\n"


def test_a_program_that_is_only_in_the_project_does_not_start(hub, tmp_path):
    (tmp_path / "claude").write_text("#!/bin/sh\ntouch ran\n")
    (tmp_path / "claude").chmod(0o755)
    hub._env = {"PATH": ".:/usr/bin:/bin"}
    hub.command = ["claude"]
    agent = hub.add(tmp_path)
    hub.start(agent.id, 80, 24)
    assert agent.state == EXITED and "was not found" in agent.notice["text"] and not (tmp_path / "ran").exists()


def test_agents_do_not_get_what_puts_code_in_programs(monkeypatch):
    for name in ("DYLD_INSERT_LIBRARIES", "DYLD_LIBRARY_PATH", "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"):
        monkeypatch.setenv(name, "/nowhere")
    monkeypatch.setenv("SHELL", "/bin/sh")
    monkeypatch.setenv("MINE", "1")
    env = hub_module.agent_environment()
    assert env["MINE"] == "1" and not [name for name in env if name.startswith(("DYLD_", "PYTHON"))]


def test_only_what_agents_leave_running_is_closed_with_them(tmp_path, monkeypatch):
    marks = []
    monkeypatch.setattr(hub_module, "PtyProcess", lambda *args, mark, **options: marks.append(mark))
    hub = Hub(tmp_path / "log")
    hub._env = {"PATH": "/usr/bin:/bin", "SHELL": "/bin/sh"}
    for provider in (agents_module.custom("true", hub._env), agents_module.custom("true", hub._env), agents_module.shell(hub._env)):
        hub.start(hub.add(tmp_path, provider=provider).id, 80, 24)
    assert marks[0] and marks[1] and marks[0] != marks[1] and marks[2] == ""


def test_an_agent_installed_meanwhile_is_found_without_opening_briareo_again(tmp_path, monkeypatch):
    places = tmp_path / "bin"
    monkeypatch.setattr("briareo.hub.agent_environment", lambda: {"PATH": str(places) if places.exists() else "/nowhere"})
    hub = Hub(tmp_path / "log")
    try:
        hub.open(tmp_path)
        id, choice = next(iter(hub.choices.items()))
        shown = hub.snapshot()["choices"][0]
        assert shown["providers"] == [] and [one["id"] for one in shown["missing"]] == ["claude", "opencode", "codex", "copilot", "grok"]
        assert all(one["about"] and one["install"] for one in shown["missing"])
        hub.look_again(id)
        assert choice.providers == []
        places.mkdir()
        (places / "claude").write_text("#!/bin/sh\n")
        (places / "claude").chmod(0o755)
        hub.look_again("another")
        assert choice.providers == []
        hub.look_again(id)
        shown = hub.snapshot()["choices"][0]
        assert [one["id"] for one in shown["providers"]] == ["claude"] and shown["missing"] == []
    finally:
        hub.close_all()


def test_coming_back_many_times_looks_once_at_a_time(tmp_path, monkeypatch):
    asked, go_on = [], threading.Event()
    go_on.set()
    monkeypatch.setattr("briareo.hub.agent_environment", lambda: (asked.append(1), go_on.wait(5)) and {"PATH": "/nowhere"})
    hub = Hub(tmp_path / "log")
    try:
        hub.open(tmp_path)
        id = next(iter(hub.choices))
        asked.clear(), go_on.clear()
        threads = [threading.Thread(target=hub.look_again, args=(id,)) for _ in range(5)]
        for thread in threads:
            thread.start()
        until(lambda: sum(thread.is_alive() for thread in threads) == 1)
        go_on.set()
        for thread in threads:
            thread.join(5)
        assert asked == [1]
        hub.look_again(id)
        assert asked == [1, 1]
    finally:
        go_on.set()
        hub.close_all()


def test_the_copy_of_an_agent_in_another_worktree_is_found(hub, project, tmp_path):
    other = tmp_path / "other"
    git(project, "worktree", "add", str(other), "-b", "other")
    agent = hub.add(other, copy=True)
    copy = make_copy(project, agent)  # Claude Code makes it in the main folder
    tell(hub, agent, says("SessionStart", ONE, source="startup", cwd=str(copy)))
    assert agent.folder == copy and not agent.copying


def test_a_shell_that_prints_anything_still_says_its_path(tmp_path, monkeypatch):
    shell = tmp_path / "shell"
    shell.write_text("#!/bin/sh\nprintf '\\351\\377'\nPATH=/mine\neval \"$2\"\n")
    shell.chmod(0o755)
    monkeypatch.setenv("SHELL", str(shell))
    assert hub_module.agent_environment()["PATH"] == "/mine"


@pytest.mark.parametrize("where", ["launch", "PtyProcess"])
def test_what_macos_does_not_allow_is_said(tmp_path, monkeypatch, where):
    def refuse(*args, **options):
        raise PermissionError(13, "Permission denied", "/somewhere")

    hub = Hub(tmp_path / "log")
    hub._env = {"PATH": "/usr/bin:/bin", "SHELL": "/bin/sh"}
    agent = hub.add(tmp_path, provider=agents_module.custom("true", hub._env))
    monkeypatch.setattr(*((hub_module, where) if where == "PtyProcess" else (type(agent.provider), where)), refuse)
    hub.start(agent.id, 80, 24)
    assert agent.state == EXITED and "Permission denied (/somewhere)" in agent.notice["text"] and agent.notice["button"] == "Try again"


def test_what_others_leave_in_its_folder_does_not_stop_briareo(tmp_path):
    log = tmp_path / "log"
    (log / "channel" / "99999999-x").mkdir(parents=True)
    (log / "channel" / "\N{SUPERSCRIPT TWO}-x").write_text("")
    for name in ("usage.json", "state.json"):
        os.mkfifo(log / name)
    hub = Hub(log)
    assert hub.snapshot()["agents"] == []
    hub.close_all()


def test_the_folder_of_the_channel_can_be_a_link(tmp_path):
    (tmp_path / "log").mkdir()
    (tmp_path / "log" / "channel").symlink_to(tmp_path)
    hub = Hub(tmp_path / "log")
    assert hub._listener.address and not [one for one in tmp_path.iterdir() if one.name != "log"]
    hub.close_all()


def test_an_event_with_a_pipe_does_not_stop_the_rest(hub, project, tmp_path):
    agent = hub.add(project)
    place = tmp_path / "x" / ".claude" / "worktrees" / "x"
    place.mkdir(parents=True)
    os.mkfifo(tmp_path / "x" / ".git")
    os.mkfifo(place / ".git")
    done = threading.Thread(target=lambda: tell(hub, agent, says("SessionStart", ONE, source="startup", cwd=str(place))), daemon=True)
    done.start()
    done.join(5)
    assert not done.is_alive() and agent.folder == project


def test_a_text_is_not_run_by_the_shell_of_a_terminal(hub, own_terminal, project, tmp_path):
    agent, other = own_terminal, hub.add(project)
    # Somebody says that an agent has begun in the terminal, but it is the shell that reads.
    asker = Asker("1")
    asker.asker = [processes.find(os.getpid()), agent.process.root]
    until(agent.process.at_the_shell)
    hub.hear(agent.id, {"event": "TerminalAgentBegin", "provider": "claude", "watched": True, "cwd": str(tmp_path)}, asker)
    tell(hub, agent, says("SessionStart", ONE, source="startup", cwd=str(tmp_path)))
    assert agent.provider.watched and agent.state == IDLE
    assert hub.hand_over(other.id, agent.id, f"touch {tmp_path}/witness") == ""
    time.sleep(0.5)
    assert not (tmp_path / "witness").exists()


@pytest.mark.parametrize("shell, noticed", [("/bin/zsh", True), ("/bin/bash", True), ("/bin/sh", False), ("/not/there", False)])
def test_the_page_knows_whether_your_shell_notices_agents(shell, noticed):
    assert agents_module.notices_agents({"SHELL": shell}) is noticed


def test_the_places_come_back_with_the_conversations(hub, tmp_path):
    one, other = hub.add(tmp_path), hub.add(tmp_path)
    one.session, other.session = str(uuid.uuid4()), str(uuid.uuid4())
    mine = {"all": True, "yours": True, "big": 0.4, "rows": []}
    for wrong in ((mine | {"big": 9}, [one.id]), (mine, "a"), (mine, [[one.id]]), (None, [one.id])):
        hub.arrange(*wrong)
        assert hub.snapshot()["layout"]["yours"] is False and one.place == -1
    hub.arrange(mine, [other.id, one.id, "unknown"])
    assert hub.snapshot()["layout"] == mine and [agent["place"] for agent in hub.snapshot()["agents"]] == [1, 0]
    assert [found.place for found in hub._saved.conversations()] == [1, 0]
    hub.close(other.id)
    until(lambda: hub.offers)
    (offer,) = hub.offers
    hub.resume(offer)
    assert [agent.place for agent in hub.agents.values()] == [1, 0]
    hub.arrange(mine | {"yours": False}, [])
    assert [agent.place for agent in hub.agents.values()] == [-1, -1]


def test_your_rules_are_added_and_removed(hub):
    page = hub.snapshot()["page"]
    assert hub.add_rule(" git  push ") == "" and "already" in hub.add_rule("GIT push") and "two" in hub.add_rule("a")
    assert [message["yours"] for message in drain(hub, page) if message["kind"] == "yours"] == [["git push"]]
    for n in range(49):
        assert hub.add_rule(f"rule {n}") == ""
    assert "room" in hub.add_rule("one more")
    hub.remove_rule("git push")
    assert len(hub.snapshot()["yours"]) == 49 and "git push" not in hub.snapshot()["yours"]


@pytest.fixture
def gone(monkeypatch):
    """Whether the screen is off, and what happens at once instead of in a minute."""
    seen = {"away": False}
    monkeypatch.setattr(hub_module, "away", lambda: seen["away"])
    monkeypatch.setattr(hub_module, "AWAY_PAUSE", 0)
    monkeypatch.setattr(hub_module, "AWAY_TIME", 0.4)
    monkeypatch.setattr(Asker, "leave", lambda self: setattr(self, "said", "later"), raising=False)
    return seen


def test_with_the_screen_off_claude_asks_by_itself(hub, tmp_path, gone):
    agent = hub.add(tmp_path)
    asker = tell(hub, agent, tool("rm -rf ~", "1"))
    time.sleep(0.8)
    assert asker.said is None  # you are there
    gone["away"] = True
    time.sleep(0.2)
    assert asker.said is None
    until(lambda: asker.said == "later")
    leaves(hub, agent, asker, {"event": UNANSWERED})
    assert not agent.dangers and agent.state == ASKING
    late = tell(hub, agent, tool("rm -rf ~", "2"))  # with the screen off for long, it waits the same
    time.sleep(0.2)
    assert late.said is None
    until(lambda: late.said == "later")


def test_coming_back_starts_the_wait_again(hub, tmp_path, gone):
    agent = hub.add(tmp_path)
    asker = tell(hub, agent, tool("rm -rf ~", "1"))
    for _ in range(4):
        gone["away"] = True
        time.sleep(0.25)
        gone["away"] = False
        time.sleep(0.2)
    assert asker.said is None and agent.state == WAITING


def test_who_cannot_ask_by_itself_goes_on_waiting(hub, tmp_path, gone):
    gone["away"] = True
    skill = tell(hub, hub.add(tmp_path), build_event({"hook_event_name": "PreSkillShellCommand", "tool_name": "Bash", "tool_input": {"command": "rm -rf ~"}}))
    others = [tell(hub, hub.add(tmp_path, provider=one), tool("rm -rf ~", "1")) for one in (find("codex"), find("opencode"))]
    time.sleep(1)
    assert [one.said for one in (skill, *others)] == [None] * 3


def test_only_an_agent_that_is_there_comes_to_the_front(hub, tmp_path):
    agent = hub.add(tmp_path)
    page = hub.snapshot()["page"]
    hub.show("no such agent")
    hub.show(agent.id)
    assert [one["id"] for one in drain(hub, page) if one["kind"] == "show"] == [agent.id]
