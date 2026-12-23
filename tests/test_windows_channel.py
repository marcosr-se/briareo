"""The way from an agent to Briareo on Windows, with real processes at both ends. The other systems skip it."""

import ctypes
import json
import os
import subprocess
import sys
import threading
import time

import pytest

if sys.platform != "win32":
    pytest.skip("only for Windows", allow_module_level=True)

from briareo import channel
from briareo.channel import Line, Refused, say
from briareo.listener import Listener
from briareo.processes import find
from briareo.windows import pipe
from briareo.windows.pty_process import PtyProcess

PYTHON = sys._base_executable
ENV = {name: os.environ[name] for name in ("SystemRoot", "PATH", "TEMP")} | {"PYTHONPATH": os.pathsep.join(sys.path)}


def until(condition, timeout=10):
    end = time.monotonic() + timeout
    while not (found := condition()):
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)
    return found


class Briareo:
    """The least of it: agents that run some code, and what they say."""

    def __init__(self, folder):
        self.folder, self.agents, self.heard, self.waiting, self.ended = folder, {}, [], [], []
        self.listener = Listener(folder, self.owner, self.hear, lambda *said: self.ended.append(said), lambda: None)
        self.address = self.listener.address

    def owner(self, line):
        return next((name for one in line for name, process in list(self.agents.items()) if process.holds(one)), None)

    def hear(self, owner, event, question):
        self.heard.append((owner, event))
        if event.get("ask"):
            self.waiting.append(question)
        if event.get("refuse"):
            raise Refused("no")
        return bool(event.get("ask"))

    def run(self, name, code):
        """What it printed, once it has ended."""
        script, out = self.folder / f"{name}.py", self.folder / f"{name}.out"
        script.write_text(f"import subprocess, sys, time\nsys.stdout = open({str(out)!r}, 'w')\nADDRESS = {self.address!r}\n"
                          f"from briareo.channel import Line, Refused, say\n{code}\n", "utf-8")
        done = threading.Event()
        self.agents[name] = PtyProcess([PYTHON, str(script)], str(self.folder), ENV, 80, 24, lambda data: None, lambda code: done.set(), name)
        return lambda: done.wait(20) and out.read_text().strip()


@pytest.fixture
def briareo(tmp_path):
    it = Briareo(tmp_path)
    yield it
    for process in it.agents.values():
        process.terminate()
    for process in it.agents.values():
        process.wait_closed()
    it.listener.close()


@pytest.mark.parametrize("allow, answer", [(True, "allow"), (False, "deny")])
def test_your_answer_reaches_who_asked(briareo, allow, answer):
    said = briareo.run("one", "with Line(ADDRESS) as line: print(line.tell({'ask': 1, 'x': 'ñ' * 100000}), line.answer(15))")
    until(lambda: briareo.waiting)[0].answer(allow)
    assert said() == f"True {answer}"
    ((owner, event),) = briareo.heard
    assert owner == "one" and len(event["x"]) == 100000


def test_each_agent_is_known_also_by_what_it_leaves_behind(briareo):
    # The one in the middle ends first, so nothing links the last one with the agent but the job.
    last = "import sys; from briareo.channel import say; import time; time.sleep(0.5); say(sys.argv[1], {'from': 'last'})"
    middle = f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {last!r}, sys.argv[1]], creationflags=8)"
    briareo.run("one", f"subprocess.run([sys.executable, '-c', {middle!r}, ADDRESS]); time.sleep(20)")
    briareo.run("two", "say(ADDRESS, {'from': 'two'}); time.sleep(20)")
    until(lambda: len(briareo.heard) == 2)
    assert sorted((owner, event["from"]) for owner, event in briareo.heard) == [("one", "last"), ("two", "two")]


def test_who_is_in_no_agent_is_nobody(briareo):
    with pytest.raises(Refused, match="does not know this agent"):
        Line(briareo.address)
    assert not briareo.heard


def test_what_briareo_refuses_and_who_gives_up(briareo):
    assert briareo.run("one", "try: say(ADDRESS, {'refuse': 1})\nexcept Refused as error: print(error)")() == "no"
    assert briareo.run("two", "with Line(ADDRESS) as line:\n    line.tell({'ask': 1}); print(repr(line.answer(0.3))); line.give_up({'event': 'late'})")() == "''"
    until(lambda: briareo.ended)
    assert briareo.ended[0][0] == "two" and briareo.ended[0][2] == {"event": "late"}


def test_who_is_killed_no_longer_asks(briareo):
    briareo.run("one", "with Line(ADDRESS) as line: line.tell({'ask': 1}); line.answer(60)")
    until(lambda: briareo.waiting)
    briareo.agents["one"].terminate()
    until(lambda: briareo.ended)
    assert briareo.ended[0][2] is None


def test_many_at_once(briareo):
    code = ("import threading\nall = [threading.Thread(target=say, args=(ADDRESS, {'n': n})) for n in range(12)]\n"
            "[one.start() for one in all]; [one.join() for one in all]; print('done')")
    said = [briareo.run(name, code) for name in ("one", "two", "three")]
    assert [one() for one in said] == ["done"] * 3 and len(briareo.heard) == 36


def test_somebody_else_in_the_place_of_briareo_is_noticed(briareo, monkeypatch):
    # With the right name, but made by another process.
    code = ("import asyncio, sys; from briareo.windows import pipe\n"
            "async def attend(reader, writer): writer.write(b'{\"word\": \"x\"}\\n'); await asyncio.sleep(5)\n"
            "async def main():\n    global it\n    it = await pipe.serve('briareo-test-false', attend, 1000); print('on', flush=True); await asyncio.sleep(30)\n"
            "asyncio.run(main())")
    false = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert false.stdout.readline() == "on\n"
        with pytest.raises(Refused, match="taken the place"):
            Line(f"{find(os.getpid())}:briareo-test-false", 1)
    finally:
        false.kill()


def test_without_briareo_nobody_waits(briareo):
    started = time.monotonic()
    with pytest.raises(Refused, match="no longer runs inside"):
        Line("4.1:briareo-none")
    with pytest.raises(Refused, match="does not answer"):
        Line(f"{find(os.getpid())}:briareo-none", 0.3)
    assert time.monotonic() - started < 3


def test_only_you_can_use_the_pipe(briareo):
    until(lambda: hasattr(briareo.listener, "_server"))
    connection = pipe.Connection(briareo.listener._path)
    advapi, descriptor, text = ctypes.WinDLL("advapi32"), ctypes.c_void_p(), ctypes.c_wchar_p()
    try:
        # SE_KERNEL_OBJECT, and its permissions.
        assert advapi.GetSecurityInfo(ctypes.c_void_p(connection._pipe), 6, 4, None, None, None, None, ctypes.byref(descriptor)) == 0
        assert advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, 4, ctypes.byref(text), None)
        # The system writes LA for its own administrator, which is who runs the tests in GitHub.
        assert text.value in (f"D:P(A;;FA;;;{pipe._you()})", "D:P(A;;FA;;;LA)")
        # The first one with a name has to be the first one.
        with pytest.raises(OSError):
            pipe._Server(pipe.PLACE + briareo.listener._path)
    finally:
        connection.close()


def test_silence_is_not_waited_for_ever(briareo, monkeypatch):
    from briareo import listener
    monkeypatch.setattr(listener, "TALK_TIME", 0.2)
    briareo.owner = lambda line: "me"
    briareo.listener._owner = briareo.owner
    line = Line(briareo.address)
    assert channel._who(line._socket) == find(os.getpid())
    with pytest.raises(Refused):
        time.sleep(0.5)
        line.tell({})
    line._socket.close()
