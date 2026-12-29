"""The way from an agent to Briareo and back, with real processes at both ends."""

import json
import os
import signal
import socket
import statistics
import subprocess
import sys
import threading
import time

import pytest

from briareo import channel, processes
from briareo.channel import PATIENCE, Line, Refused, address_of
from briareo.events import NOT_WATCHED, WAITING, own_command
from briareo import hub as hub_module
from briareo.hub import Hub
from briareo.listener import MOST_BYTES, Listener

RISKY = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_use_id": "1", "tool_input": {"command": "rm -rf ~"}}
SAFE = RISKY | {"tool_input": {"command": "ls"}}
# An agent that runs whatever file is put in its folder, and leaves there what it printed.
AGENT = """if True:
    import os, subprocess, sys, time
    while True:
        for name in sorted(os.listdir(".")):
            if name.endswith(".run"):
                os.rename(name, name + "ning")
                with open(name + "ning") as script, open(name + ".tmp", "w") as out:
                    subprocess.Popen(["sh"], stdin=script, stdout=out, stderr=out)
        time.sleep(0.01)"""


def until(condition, timeout=8):
    end = time.monotonic() + timeout
    while not (found := condition()):
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)
    return found


class Agent:
    """One that is open in Briareo, to run things inside it."""

    def __init__(self, hub, folder, provider=None):
        folder.mkdir()
        self.hub, self.folder, self.count = hub, folder, 0
        self.agent = hub.add(folder, **({"provider": provider} if provider else {}))
        hub.start(self.agent.id, 80, 24)

    def run(self, script):
        """Returns how to know what it printed, once it has ended."""
        self.count += 1
        name = self.folder / f"{self.count}.run"
        name.with_suffix(".new").write_text(f"{script}\necho; echo ENDED $?\n")
        name.with_suffix(".new").rename(name)

        def ended():
            out = self.folder / f"{name.name}.tmp"
            text = out.read_text() if out.exists() else ""
            return text.partition("\nENDED")[0].strip() or "nothing" if "\nENDED" in text else None
        return lambda timeout=10: until(ended, timeout)

    def python(self, code, *args):
        """Some code that already knows how to talk to Briareo."""
        path = self.folder / f"code{self.count}.py"
        path.write_text(f"import json, os, signal, socket, sys, time\nsignal.alarm(20)\nADDRESS = {self.hub._listener.address!r}\n"
                        "PATH = ADDRESS.partition(':')[2]\n"
                        "def talk():\n"
                        "    s = socket.socket(socket.AF_UNIX); s.settimeout(5); s.connect(PATH)\n"
                        "    return s, json.loads(s.recv(999))\n" + code)
        return self.run(" ".join([sys.executable, str(path), *map(str, args)]))

    def hook(self, payload=RISKY, address=None, provider="claude", timeout=540, patience=6):
        (self.folder / f"in{self.count}").write_text(json.dumps(payload))
        code = (f"from briareo import channel; channel.PATIENCE = {patience}\n"
                f"from briareo.agents.{provider} import hook_main; hook_main({address or self.hub._listener.address!r}, {timeout})\n")
        (self.folder / f"hook{self.count}.py").write_text(code)
        return self.run(f"{sys.executable} hook{self.count}.py < in{self.count}")

    def danger(self):
        return until(lambda: next(iter(self.agent.dangers), None))


def decision(said):
    return json.loads(said)["hookSpecificOutput"]["permissionDecision"]


@pytest.fixture
def hub(tmp_path):
    hub = Hub(tmp_path / "log", [sys.executable, "-c", AGENT])
    hub._env = {"PATH": "/usr/bin:/bin"}
    yield hub
    hub.close_all()


@pytest.fixture
def agent(hub, tmp_path):
    return Agent(hub, tmp_path / "one")


@pytest.mark.parametrize("allow, answer", [(True, "allow"), (False, "deny")])
def test_your_answer_reaches_who_asked(agent, allow, answer):
    assert agent.hook(SAFE)() == "nothing"
    said = agent.hook()
    agent.hub.decide(agent.agent.id, agent.danger(), allow)
    assert decision(said()) == answer
    log = [json.loads(line) for line in agent.agent.log.read_text().splitlines()]
    assert [(event["event"], event["detail"], event.get("answer")) for event in log] == [
        ("PreToolUse", "ls", None), ("PreToolUse", "rm -rf ~", None), ("Decided", "rm -rf ~", answer)] and os.stat(agent.agent.log).st_mode & 0o777 == 0o600


def test_if_you_are_not_there_the_hook_leaves_it_to_claude_code(agent):
    said = agent.hook()
    id = agent.danger()
    with agent.hub._lock:
        agent.agent.questions[id].leave()
    agent.hub.decide(agent.agent.id, id, True)  # too late, and it is not a yes
    assert decision(said()) == "ask"


def test_what_waits_with_the_screen_off_is_asked_in_the_terminal(agent, monkeypatch):
    monkeypatch.setattr(hub_module, "away", lambda: True)
    monkeypatch.setattr(hub_module, "AWAY_TIME", 0.2)
    monkeypatch.setattr(hub_module, "AWAY_PAUSE", 0)
    assert decision(agent.hook()()) == "ask"
    until(lambda: not agent.agent.dangers)
    assert list(agent.agent.asked) == ["1"] and '"Unanswered"' in agent.agent.log.read_text()


def test_without_an_answer_nothing_is_approved(agent):
    assert decision(agent.hook(timeout=0.3)()) == "ask"
    until(lambda: not agent.agent.dangers)
    assert list(agent.agent.asked) == ["1"]  # Claude Code asks it instead


@pytest.mark.parametrize("allow, answer", [(True, "allow"), (False, "deny"), (None, "deny")])
def test_opencode_only_runs_it_with_a_yes(hub, tmp_path, allow, answer):
    agent = Agent(hub, tmp_path / "one")
    call = {"kind": "tool", "id": "1", "tool": "shell", "input": {"command": "rm -rf ~"}}
    assert json.loads(agent.hook(call | {"input": {"command": "ls"}}, provider="opencode")())["decision"] == "allow"
    said = agent.hook(call, provider="opencode", timeout=10 if allow is not None else 0.3)
    if allow is not None:
        hub.decide(agent.agent.id, agent.danger(), allow)
    assert json.loads(said())["decision"] == answer
    until(lambda: not agent.agent.dangers)
    assert not agent.agent.asked


@pytest.mark.parametrize("who", [{"session": "ses_1", "cwd": "/work/team/app"}, {"subagent": "ses_2"}])
def test_opencode_and_its_helpers_know_what_is_above_the_project(hub, tmp_path, who):
    agent = Agent(hub, tmp_path / "one")
    call = {"kind": "tool", "id": "1", "tool": "shell", "folder": "/work/team/app", "input": {"command": "rm -rf /work/team"}}
    said = agent.hook(call | who, provider="opencode")
    hub.decide(agent.agent.id, agent.danger(), False)
    assert json.loads(said())["decision"] == "deny"


def test_a_hook_that_dies_takes_its_question_with_it(agent):
    agent.run(f"echo $$ > pid; exec {own_command('--hook', 'claude', agent.hub._listener.address)} <<< '{json.dumps(RISKY)}'")
    agent.danger()
    os.kill(int((agent.folder / "pid").read_text()), signal.SIGKILL)
    until(lambda: not agent.agent.dangers)


def test_what_the_agent_runs_cannot_answer(agent, tmp_path):
    """It leaves an answer everywhere it could be looked for, and says it in every way."""
    said = agent.hook()
    danger = agent.danger()
    agent.python(f"""
for folder in ({str(agent.agent.log.with_suffix('.answers'))!r}, os.path.dirname(PATH)):
    os.makedirs(folder, exist_ok=True)
    for name in ("1", {danger!r}):
        open(os.path.join(folder, name), "w").write("allow")
for event in ({{"event": "Answered", "id": "1"}}, {{"event": "PostToolUse", "id": "1"}}, {{"event": "Stop"}}, {{"event": "Unanswered", "id": "1"}}):
    for more in ({{}}, {{"answer": "allow", "id": {danger!r}}}):
        s, hello = talk()
        s.sendall(json.dumps(hello | {{"event": event}} | more).encode() + b"\\n")
        s.recv(999)
        s.sendall(json.dumps({{"event": event}} | more).encode() + b"\\n" if more else b"allow\\n")
""")()
    time.sleep(0.2)
    assert list(agent.agent.dangers) == [danger] and agent.agent.state == WAITING
    agent.hub.decide(agent.agent.id, danger, False)
    assert decision(said()) == "deny"


# It takes the place of Briareo in a socket, and says yes to everything.
FALSE = """
def attend(path):
    s = socket.socket(socket.AF_UNIX); s.bind(path); s.listen(100); print("ready", flush=True)
    while True:
        c, _ = s.accept()
        try:
            c.sendall(b'{"word": "x"}\\n'); open("heard", "ab").write(c.recv(9999))
            c.sendall(b'{"said": "asking"}\\n{"answer": "allow"}\\n')
        except OSError:
            pass
"""


def test_a_false_briareo_is_not_believed(agent, tmp_path):
    path = f"/tmp/briareo-test-{os.getpid()}"
    try:
        agent.python(FALSE + f"attend({path!r})")
        until(lambda: os.path.exists(path))
        said = agent.hook(address=address_of(path, processes.find(os.getpid())), patience=0.5)()
    finally:
        os.path.exists(path) and os.unlink(path)
    assert decision(said) == "deny" and "taken the place" in said
    # Nor is it told anything.
    assert "rm -rf" not in (agent.folder / "heard").read_text() and not agent.agent.dangers


def test_a_false_briareo_that_launches_the_hook_is_not_believed(agent):
    """It is an ancestor of the hook, but not the Briareo that opened the agent."""
    path = f"/tmp/briareo-test-{os.getpid()}"
    address = address_of(path, processes.find(os.getpid()))
    try:
        said = agent.python(FALSE + f"""
import subprocess, threading
threading.Thread(target=attend, args=({path!r},), daemon=True).start()
time.sleep(0.2)
print(subprocess.run([sys.executable, "-c", "from briareo import channel; channel.PATIENCE = 0.5\\n"
      "from briareo.agents.claude import hook_main; hook_main({address!r})"], input={json.dumps(RISKY)!r}, text=True, capture_output=True).stdout)
""")()
    finally:
        os.path.exists(path) and os.unlink(path)
    assert decision(said.splitlines()[-1]) == "deny" and "taken the place" in said


def test_nobody_waits_for_a_briareo_that_has_ended(tmp_path):
    """It ends while the hook of its agent is trying to talk to it."""
    code = """if True:
        import os, subprocess, sys, time
        from briareo.channel import address_of
        from briareo.processes import find
        inside = "import sys, time; from briareo import channel; print('here', flush=True)\\n" \
                 "try: channel.say(sys.argv[1], {'event': 'SessionEnd'})\\nexcept channel.Refused as error: print(error, flush=True)"
        subprocess.Popen([sys.executable, "-c", inside, address_of(sys.argv[1], find(os.getpid()))])
        time.sleep(3)
        os._exit(0)"""
    started = time.monotonic()
    said = subprocess.run([sys.executable, "-c", code, str(tmp_path / "missing")], text=True, capture_output=True).stdout
    assert said.splitlines()[0] == "here" and "has ended" in said and time.monotonic() - started < 6


def test_the_socket_is_put_back_in_its_place(agent):
    path = agent.hub._listener._path
    agent.hook(SAFE)()
    agent.python(FALSE + "os.unlink(PATH); attend(PATH)")
    until(lambda: agent.agent.state == NOT_WATCHED)  # what happens meanwhile is not known
    said = agent.hook()
    agent.hub.decide(agent.agent.id, agent.danger(), False)
    assert decision(said()) == "deny" and os.stat(path).st_mode & 0o777 == 0o600
    assert os.stat(os.path.dirname(path)).st_mode & 0o777 == 0o700


@pytest.mark.parametrize("said", ['{"event": {"event": "Stop"}}', '{"word": "x", "event": {"event": "Stop"}}', "[]", "7", "", "{", "[" * 9000])
def test_only_who_knows_the_word_is_heard(agent, said):
    before = agent.agent.state
    agent.python(f"s, _ = talk(); s.sendall({said!r}.encode() + b'\\n'); s.recv(999)")()
    assert agent.agent.state == before and not agent.agent.log.exists()


def test_who_does_not_descend_from_an_agent_is_nobody(agent, hub):
    # Outside: the tests themselves, which are Briareo here.
    with socket.socket(socket.AF_UNIX) as stranger:
        until(lambda: stranger.connect_ex(hub._listener._path) == 0)
        stranger.settimeout(5)
        assert "why" in json.loads(stranger.recv(999)) and stranger.recv(999) == b""
    with pytest.raises(Refused, match="no longer runs inside"):
        Line(hub._listener.address)


def test_an_agent_in_the_background_is_told_why_nothing_runs(agent):
    (agent.folder / "in").write_text(json.dumps(SAFE))
    agent.python(f"""
if os.fork():
    os._exit(0)
while os.getppid() != 1:
    time.sleep(0.01)
os.system({own_command('--hook', 'claude', agent.hub._listener.address)!r} + " < in > background; touch done")
""")
    until((agent.folder / "done").exists)
    said = (agent.folder / "background").read_text()
    assert decision(said) == "deny" and "background" in said


def test_an_agent_only_speaks_for_itself(agent, hub, tmp_path):
    other = Agent(hub, tmp_path / "two")
    said = other.hook()
    danger = other.danger()
    agent.python("""
for name in ("Stop", "Interrupt", "SessionEnd", "PostToolUse"):
    s, hello = talk()
    s.sendall(json.dumps(hello | {"agent": %r, "event": {"event": name, "id": "1"}}).encode() + b"\\n"); s.recv(999)
""" % other.agent.id)()
    assert list(other.agent.dangers) == [danger] and not agent.agent.dangers
    hub.decide(agent.agent.id, danger, True)
    assert list(other.agent.dangers) == [danger]
    hub.decide(other.agent.id, danger, False)
    assert decision(said()) == "deny"


def test_a_connection_handed_to_a_later_process_is_not_heard(agent):
    """It could have been given the number of one that descends from another agent."""
    said = agent.python("""
s, hello = talk()
if os.fork() == 0:
    s.sendall(json.dumps(hello | {"event": {"event": "Stop"}}).encode() + b"\\n")
    print(s.recv(999).decode(), flush=True)
    os._exit(0)
os.wait()
""")()
    assert "could not tell who" in said and agent.agent.state != "finished"


@pytest.mark.parametrize("noise", [
    # Connected, and silent.
    "all = []\nwhile True:\n    try: all.append(talk())\n    except (OSError, ValueError): time.sleep(0.001)",
    # Thousands of them, one after another.
    "while True:\n    try: socket.socket(socket.AF_UNIX).connect(PATH)\n    except OSError: pass",
    # A line that never ends.
    "while True:\n    try:\n        s, _ = talk()\n        while True: s.sendall(b'x' * 65536)\n    except (OSError, ValueError): pass",
    # Events as fast as it can.
    "while True:\n    try:\n        s, hello = talk(); s.sendall(json.dumps(hello | {'event': {'event': 'Stop'}}).encode() + b'\\n'); s.recv(99)\n"
    "    except (OSError, ValueError): pass",
    # Questions that nobody has asked.
    "all = []\nwhile True:\n    try:\n        s, hello = talk(); s.sendall(json.dumps(hello | {'event': {'event': 'PreToolUse', 'tool': 'x', 'detail': 'x',"
    " 'findings': [{'level': 'critical', 'why': 'x'}]}}).encode() + b'\\n'); all.append(s)\n    except (OSError, ValueError): pass",
])
def test_noise_does_not_delay_the_warnings_of_the_others(agent, hub, tmp_path, noise):
    other = Agent(hub, tmp_path / "two")
    before = len(os.listdir("/dev/fd"))
    for _ in range(3):
        agent.python(noise)
    time.sleep(0.5)
    asked = time.monotonic()
    said = other.hook()
    danger = other.danger()
    assert time.monotonic() - asked < PATIENCE
    assert len(agent.agent.dangers) <= 20 and len(os.listdir("/dev/fd")) - before < 80
    began = time.monotonic()
    hub.snapshot()
    hub.decide(other.agent.id, danger, True)
    assert decision(said()) == "allow" and time.monotonic() - began < PATIENCE


def test_an_event_takes_no_time(agent):
    said = agent.python("""
from briareo.channel import say
times = []
for _ in range(50):
    began = time.perf_counter(); say(ADDRESS, {"event": "PreToolUse", "tool": "Bash", "detail": "ls", "findings": []}); times.append(time.perf_counter() - began)
print(json.dumps(times))
""")()
    assert statistics.median(json.loads(said)) < 0.05


def test_many_events_arrive_in_order(agent):
    said = agent.run("for n in 1 2 3; do echo '{\"event\": \"PreToolUse\", \"id\": \"'$n'\", \"tool\": \"x\", \"detail\": \"\", \"findings\": []}'; "
                     f"done | {own_command('--feed', agent.hub._listener.address)}")
    said()
    assert list(agent.agent.calls) == ["1", "2", "3"]


def test_a_socket_fits_wherever_the_state_is(tmp_path):
    deep = tmp_path / ("x" * 100)
    places = []
    for folder in (deep, tmp_path / "log"):
        one = Listener(folder, lambda line: None, lambda *_: False, lambda *_: None, lambda: None)
        places.append(one._path)
        assert len(os.fsencode(one._path)) <= 100 and os.stat(os.path.dirname(one._path)).st_mode & 0o777 == 0o700
        one.close()
    assert not any(map(os.path.exists, places))


def test_a_question_too_long_is_not_heard(agent):
    said = agent.python(f"""
s, hello = talk()
try:
    s.sendall(json.dumps(hello | {{"event": {{"event": "Stop", "detail": "x" * {MOST_BYTES * 3}}}}}).encode() + b"\\n")
    print(s.recv(999))
except OSError as error:
    print("cut")
""")()
    assert said in ("cut", "b''") and channel.MOST_BYTES == MOST_BYTES


def test_closing_twice_does_not_cut_the_first_one_short(tmp_path, monkeypatch):
    failed = []
    monkeypatch.setattr(threading, "excepthook", failed.append)
    nothing = lambda *_: None
    for turn in range(60):
        listener = Listener(tmp_path / "channel", nothing, nothing, nothing, nothing)
        running = [thread for thread in threading.enumerate() if getattr(thread, "_target", None) == listener._run]
        time.sleep(0.002)
        for _ in range(20):
            listener.close()
        for thread in running:
            thread.join(5)
            assert not thread.is_alive()
    assert not failed


@pytest.mark.parametrize("allow, answer", [(True, "allow"), (False, "deny"), (None, "deny")])
def test_what_a_skill_carries_only_runs_with_a_yes(agent, allow, answer):
    skill = {"hook_event_name": "PreSkillShellCommand", "command_name": "deploy"}
    assert agent.hook(SAFE | skill)() == "nothing"
    said = agent.hook(RISKY | skill, timeout=10 if allow is not None else 0.3)
    if allow is not None:
        agent.hub.decide(agent.agent.id, agent.danger(), allow)
    assert decision(said()) == answer
    until(lambda: not agent.agent.dangers)
    # Claude Code has no prompt for it, and does not say when it ends.
    assert not agent.agent.asked and "1" not in agent.agent.calls
