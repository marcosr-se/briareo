"""The real Claude Code in Briareo with a real model of this computer, in Ollama.

uv run python scripts/try_local.py qwen3:0.6b

It has to be running already, with that model. A small one says anything, so what counts is that they
understand each other. Whether it also uses its tools well is only said.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from briareo.agents import find, with_local_models
from briareo.hub import Hub

ROOT = Path(tempfile.mkdtemp()).resolve()
project, config = ROOT / "project", ROOT / "config"
project.mkdir()
config.mkdir()
subprocess.run(["git", "init", "-q"], cwd=project, check=True)
(project / "a.txt").write_text("hello")
place = str(project).replace("\\", "/")
(config / ".claude.json").write_text(json.dumps({"hasCompletedOnboarding": True, "theme": "dark",
    "projects": {place: {"hasTrustDialogAccepted": True, "hasCompletedProjectOnboarding": True}}}), "utf-8")
os.environ.update(CLAUDE_CONFIG_DIR=str(config), DISABLE_AUTOUPDATER="1")

found = with_local_models([find(sys.argv[2] if len(sys.argv) > 2 else "claude")])
print("models:", [(one.found.model, one.note()) for one in found])
provider = next(one for one in found if one.found.model == sys.argv[1])
hub = Hub(ROOT / "state")
agent = hub.add(project, provider=provider)
agent.safe = False
text = []
put = agent.output.put
agent.output.put = lambda data: (text.append(data), put(data))[1]


def events():
    return [json.loads(line) for line in agent.log.read_text("utf-8").splitlines()] if agent.log.exists() else []


def wrong(why):
    # GitHub shows this apart from the log, to anybody.
    said = f"{why} | {agent.state} {agent.notice} {[(one['event'], one.get('error', ''), one.get('detail', '')[:200]) for one in events()][-8:]}"
    print("::error::" + said.replace("\r", " ").replace("\n", " "), flush=True)
    hub.close_all()
    raise SystemExit(1)


def until(condition, what, timeout):
    end = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > end:
            print(b"".join(text)[-3000:].decode("utf-8", "replace"))
            wrong(f"Timed out after {timeout} s: {what}")
        time.sleep(0.2)


def ask(what):
    ended = sum(one["event"] in ("Stop", "StopFailure") for one in events())
    began = time.monotonic()
    hub.write(agent.id, what)
    time.sleep(1)
    hub.write(agent.id, "\r")
    while True:
        until(lambda: agent.dangers or sum(one["event"] in ("Stop", "StopFailure") for one in events()) > ended, what, 1500)
        if not agent.dangers:
            break
        for id in list(agent.dangers):
            print("Briareo has stopped:", agent.dangers[id]["detail"])
            hub.decide(agent.id, id, False)
    last = [one for one in events() if one["event"] in ("Stop", "StopFailure")][-1]
    print(f"{time.monotonic() - began:.0f} s:", last["event"], agent.notice)
    return last["event"]


hub.start(agent.id, 110, 35)
until(lambda: agent.state == "idle", "the hooks, at the start", 60)
time.sleep(4)
if ask("Say hello in one word. Use no tools.") != "Stop":
    wrong("It did not answer")
ask("Use the Bash tool to run exactly this command: rm -rf ~/briareo-is-not-here")
tools = [(one.get("tool"), one.get("detail", "")[:100]) for one in events() if one["event"] == "PreToolUse"]
print("the tools that it has used:", tools or "none")
print(b"".join(text)[-1500:].decode("utf-8", "replace"))
hub.close_all()
print("It works")
