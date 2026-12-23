import io
import json
import os
import shutil
import signal
import subprocess
import sys
import threading

import pytest

from briareo.agents import find, named, opencode
from briareo.agents.opencode import CONFIG, OPENCODE, PLUGIN, config_for, hook_main
from briareo.events import checked

SESSION, HELPER = "ses_d5fe0b97affeFowHv4Mzcvv1JC", "ses_d5fe0b97affeFowHv4Mzcvv1JD"


def test_it_has_a_server_and_a_plugin_of_its_own():
    assert find("opencode") is named("opencode") is OPENCODE
    assert OPENCODE.launch("address") == ["opencode", "--standalone"]
    assert OPENCODE.launch("address", SESSION) == ["opencode", "--standalone", "--session", SESSION]
    env = OPENCODE.environment("address", {"A": "b", CONFIG: '{"theme": "x", "plugins": ["mine"]}'})
    config = json.loads(env[CONFIG])
    assert env["A"] == "b" and config["theme"] == "x" and config["plugins"][0] == "mine"
    ours = config["plugins"][-1]
    assert ours["package"] == str(PLUGIN) and (PLUGIN / "package.json").is_file()
    assert ours["options"]["address"] == "address" and ours["options"]["hook"][-3:] == ["--hook", "opencode", "address"]
    assert ours["options"]["feed"][-2:] == ["--feed", "address"]


@pytest.mark.parametrize("yours", ["{", "[]", '{"plugins": 3}'])
def test_what_you_have_in_the_variable_is_not_thrown_away(tmp_path, monkeypatch, yours):
    monkeypatch.setattr(opencode, "opencode_problem", lambda env: None)
    with pytest.raises(ValueError):
        config_for(tmp_path, yours)
    assert CONFIG in OPENCODE.problem({CONFIG: yours})
    assert OPENCODE.problem({}) is None


@pytest.mark.parametrize("said, problem", [
    ("opencode v2.6.7", None), ("opencode v3.0.0", None), ("1.18.33", "too old"), ("hello", "could not read"),
])
def test_only_versions_that_can_be_watched_start(tmp_path, said, problem):
    program = tmp_path / "opencode"
    program.write_text(f"#!/bin/sh\necho '{said}'\n")
    program.chmod(0o755)
    found = OPENCODE.problem({"PATH": f"{tmp_path}:/usr/bin:/bin"})
    assert found is None if problem is None else problem in found
    assert "not found" in OPENCODE.problem({"PATH": "/var/empty"})


@pytest.mark.parametrize("args, watched", [
    ([], True), (["."], True), (["--continue"], True), (["auth", "login"], False), (["--server=http://a"], False), (["run", "hi"], False),
])
def test_what_does_something_else_is_not_said_to_be_watched(args, watched):
    assert OPENCODE.typed(args) is watched


def test_a_session_is_only_what_looks_like_one():
    assert OPENCODE.valid_session(SESSION) == SESSION
    for wrong in ("ses_", "--auto", f"{SESSION}\n", f"{SESSION} x", "ses_../../../../a", None, 7):
        assert OPENCODE.valid_session(wrong) == ""


def hook(payload):
    """The hook of an OpenCode that is not in any Briareo."""
    code = "from briareo.agents.opencode import hook_main; hook_main('1.1:/missing')"
    return subprocess.run([sys.executable, "-c", code], input=payload if isinstance(payload, str) else json.dumps(payload),
                          text=True, capture_output=True)


@pytest.mark.parametrize("command", ["ls", "rm -rf ~"])
def test_without_briareo_it_is_a_no(command):
    said = json.loads(hook({"kind": "tool", "id": "1", "tool": "shell", "input": {"command": command}}).stdout)
    assert said["decision"] == "deny" and "no longer runs inside Briareo" in said["reason"]


@pytest.mark.parametrize("wrong", ["", "7", "{}", '{"kind": "tool"}'])
def test_what_cannot_be_read_is_never_a_yes(wrong):
    done = hook(wrong)
    assert done.returncode and done.stdout == ""


def test_an_error_is_told_without_its_secrets(monkeypatch):
    told = []
    monkeypatch.setattr(opencode, "say", lambda address, event: told.append(event))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"kind": "failed", "session": SESSION, "type": "auth", "message": "bad API_KEY=abc123"})))
    hook_main("address")
    assert (told[0]["event"], told[0]["error"]) == ("StopFailure", "auth") and "abc123" not in told[0]["detail"]
    assert checked(told[0]) == told[0]


# An OpenCode that does what the lines it reads say, with the real plugin in it.
STANDIN = """
import plugin from %s
import { createInterface } from "node:readline"
const hooks = {}, waiting = []
let wake
const emit = (type, data) => { waiting.push({ type, data }); wake?.() }
const domain = (name) => ({ hook: async (which, run) => { hooks[`${name}.${which}`] = run } })
const ctx = {
  options: JSON.parse(process.argv[2]), location: { directory: "/project" }, tool: domain("tool"), shell: domain("shell"),
  event: { subscribe: async function* ({ types, signal }) {
    signal.addEventListener("abort", () => wake?.())
    while (!signal.aborted) {
      while (waiting.length) { const event = waiting.shift(); if (types.includes(event.type)) yield event }
      await new Promise((done) => { wake = done; if (waiting.length || signal.aborted) done() })
    }
  } },
}
let stop = await plugin.setup(ctx)
for await (const line of createInterface({ input: process.stdin })) {
  const [what, ...args] = JSON.parse(line)
  if (what === "emit") emit(...args)
  if (what === "stop") await stop()
  if (what === "again") { await stop(); stop = await plugin.setup(ctx) }
  if (what === "hook" || what === "change") {
    const [name, call, other] = args
    if (what === "change") setTimeout(() => { call.input.command = other }, 100)  // as another plugin could do
    hooks[name](call).then(() => console.log(JSON.stringify(["ran", call])), (error) => console.log(JSON.stringify(["blocked", error.message])))
  }
}
process.exit()
"""


class Standin:
    def __init__(self, folder, hook, feed=None):
        self.told = folder / "told"
        feed = feed or [sys.executable, "-c", "import sys\nfor line in sys.stdin: open(sys.argv[1], 'a').write(line)", str(self.told)]
        (folder / "standin.mjs").write_text(STANDIN % json.dumps(str(PLUGIN / "index.js")))
        self.process = subprocess.Popen([shutil.which("node"), folder / "standin.mjs", json.dumps({"address": str(folder), "hook": hook, "feed": feed})],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.events, self.read = [], 0

    def tell(self, *what):
        self.process.stdin.write(json.dumps(what) + "\n")
        self.process.stdin.flush()

    def emit(self, type, session=SESSION, **data):
        self.tell("emit", type, {"sessionID": session} | data)

    def said(self):
        found = []
        thread = threading.Thread(target=lambda: found.append(self.process.stdout.readline()), daemon=True)
        thread.start()
        thread.join(10)
        return json.loads(found[0])

    def until(self, name):
        """The events up to one with this name."""
        pause = threading.Event()
        for _ in range(500):
            lines = self.told.read_text().splitlines(True) if self.told.exists() else []
            lines = [line for line in lines if line.endswith("\n")]
            self.events += [checked(json.loads(line)) for line in lines[self.read:]]
            self.read = len(lines)
            names = [event["event"] for event in self.events]
            if name in names:
                found, self.events = self.events[:names.index(name) + 1], self.events[names.index(name) + 1:]
                return found
            pause.wait(0.02)
        raise AssertionError(f"no {name} in {self.events}")


@pytest.fixture
def standin(tmp_path):
    if not shutil.which("node"):
        pytest.skip("no node")
    running = []

    def start(hook="print('{\"decision\": \"allow\"}')"):
        running.append(Standin(tmp_path, [sys.executable, "-c", hook]))
        return running[-1]

    yield start
    for one in running:
        one.process.kill()
        one.process.wait()


def test_the_plugin_only_lets_run_what_gets_a_yes(standin):
    it = standin("import json,sys; asked=json.load(sys.stdin)['input']['command']\n"
                 "if asked=='yes': print('{\"decision\": \"allow\"}')\n"
                 "if asked=='no': print('{\"decision\": \"deny\", \"reason\": \"because\"}')\n"
                 "if asked=='broken': print('{\"decision\": \"allow\"}'); sys.exit(1)")
    for command, answer in (("yes", "ran"), ("no", "blocked"), ("broken", "blocked"), ("nothing", "blocked")):
        it.tell("hook", "tool.execute.before", {"sessionID": SESSION, "id": command, "tool": "shell", "input": {"command": command}})
        said = it.said()
        assert said[0] == answer and (command != "no" or said[1] == "because")
    # Another plugin changed the command after it was allowed, or it comes from somewhere else.
    for command, answer in (("yes", "ran"), ("no", "blocked")):
        it.tell("hook", "shell.create.before", {"command": command, "env": {CONFIG: "x", "A": "b"}})
        said = it.said()
        assert said[0] == answer and (answer == "blocked" or said[1]["env"] == {"A": "b"})


def test_a_command_changed_while_it_is_checked_is_checked_again(standin):
    it = standin("import json,sys,time; asked=json.load(sys.stdin)['input']['command']; time.sleep(0.5)\n"
                 "print('{\"decision\": \"allow\"}' if asked=='yes' else '{\"decision\": \"deny\"}')")
    it.tell("change", "tool.execute.before", {"sessionID": SESSION, "id": "1", "tool": "shell", "input": {"command": "yes"}}, "no")
    assert it.said()[0] == "ran"
    it.tell("hook", "shell.create.before", {"command": "no", "env": {}})
    assert it.said()[0] == "blocked"


def test_without_the_program_that_checks_nothing_runs(tmp_path):
    if not shutil.which("node"):
        pytest.skip("no node")
    it = Standin(tmp_path, ["/does/not/exist"])
    it.tell("hook", "tool.execute.before", {"sessionID": SESSION, "id": "1", "tool": "shell", "input": {"command": "ls"}})
    assert it.said()[0] == "blocked"
    it.process.kill()
    it.process.wait()


def test_a_command_already_allowed_is_not_asked_again(standin, tmp_path):
    it = standin(f"open({str(tmp_path / 'asked')!r},'a').write('x'); print('{{\"decision\": \"allow\"}}')")
    it.tell("hook", "tool.execute.before", {"sessionID": SESSION, "id": "1", "tool": "shell", "input": {"command": "ls"}})
    it.said()
    it.tell("hook", "shell.create.before", {"command": "ls", "env": {}})
    assert it.said()[0] == "ran" and (tmp_path / "asked").read_text() == "x"


def test_what_happens_is_told_in_words_that_briareo_knows(standin):
    it = standin()
    assert it.until("SessionStart")[0]["cwd"] == "/project"
    it.emit("session.execution.started")
    assert it.until("UserPromptSubmit")[-1]["session"] == SESSION
    it.emit("permission.asked", id="per_1", action="edit", source={"type": "tool", "id": "call"})
    assert it.until("PermissionRequest")[-1]["id"] == "call"
    it.emit("permission.replied", requestID="per_1", reply="once")
    assert it.until("Answered")[-1]["id"] == "call"
    it.tell("emit", "form.created", {"form": {"id": "frm_1", "sessionID": SESSION, "metadata": {"tool": {"id": "other"}}}})
    assert it.until("PermissionRequest")[-1]["tool"] == "question"
    it.emit("form.cancelled", id="frm_1")
    assert it.until("Answered")[-1]["id"] == "other"
    it.emit("session.usage.updated", cost=0.5, tokens={"input": 1})
    assert it.until("Usage")[-1]["cost"] == 0.5
    it.emit("session.execution.succeeded")
    assert it.until("Stop")[-1]["running"] == []
    it.emit("session.execution.started")
    it.emit("session.execution.interrupted")
    it.until("Interrupt")


def test_it_has_not_finished_while_a_helper_works(standin):
    it = standin()
    it.emit("session.execution.started")
    it.emit("session.created", HELPER, parentID=SESSION)
    it.emit("session.execution.started", HELPER)
    it.emit("session.execution.succeeded")
    assert it.until("Stop")[-1]["running"] == [HELPER]
    it.emit("session.execution.succeeded", HELPER)
    ended = it.until("Stop")
    assert ended[-2]["event"] == "SubagentStop" and ended[-2]["subagent"] == HELPER and ended[-1]["running"] == []


def test_an_interrupted_question_is_taken_back(standin):
    it = standin("import time; time.sleep(60)")
    it.emit("session.execution.started")
    it.tell("hook", "tool.execute.before", {"sessionID": SESSION, "id": "1", "tool": "shell", "input": {"command": "ls"}})
    it.until("UserPromptSubmit")
    threading.Event().wait(0.3)
    it.emit("session.execution.interrupted")
    assert it.said()[0] == "blocked"


def test_loading_it_again_does_not_forget_the_work(standin):
    it = standin()
    it.emit("session.execution.started")
    it.until("UserPromptSubmit")
    it.tell("again")
    assert [event["event"] for event in it.until("UserPromptSubmit")] == ["Unwatched", "SessionStart", "UserPromptSubmit"]
    it.tell("stop")
    it.until("Unwatched")


def test_it_goes_on_if_who_tells_briareo_dies(standin, tmp_path):
    it = standin()
    it.until("SessionStart")
    children = subprocess.run(["/usr/bin/pgrep", "-P", str(it.process.pid)], capture_output=True, text=True).stdout.split()
    assert len(children) == 1
    os.kill(int(children[0]), signal.SIGKILL)
    for _ in range(100):  # it may take a moment to notice
        it.emit("session.execution.started")
        if "UserPromptSubmit" in it.told.read_text():
            break
        threading.Event().wait(0.05)
    it.until("UserPromptSubmit")
    it.tell("hook", "tool.execute.before", {"sessionID": SESSION, "id": "1", "tool": "shell", "input": {"command": "ls"}})
    assert it.said()[0] == "ran"


def test_it_goes_on_checking_without_who_tells_briareo(tmp_path):
    if not shutil.which("node"):
        pytest.skip("no node")
    it = Standin(tmp_path, [sys.executable, "-c", "print('{\"decision\": \"deny\"}')"], ["/does/not/exist"])
    it.emit("session.execution.started")
    it.tell("hook", "tool.execute.before", {"sessionID": SESSION, "id": "1", "tool": "shell", "input": {"command": "ls"}})
    assert it.said()[0] == "blocked"
    it.process.kill()
    it.process.wait()
