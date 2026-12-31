"""The real Claude Code, OpenCode or Codex in Briareo with a real model of this computer, in Ollama.

uv run python scripts/try_local.py qwen3:0.6b
uv run python scripts/try_local.py qwen3:0.6b codex

It has to be running already, with that model. A small one says anything, so what counts is that they
understand each other. Whether it also uses its tools well is only said.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

from briareo.agents import find, with_local_models
from briareo.agents.local import SERVERS, models
from briareo.hub import Hub



def told(why):
    # GitHub shows this apart from the log, to anybody.
    print("::error::" + why.replace("\r", " ").replace("\n", " "), flush=True)


def broken(kind, error, trace):
    told(" ".join(traceback.format_exception(kind, error, trace))[-1500:])
    sys.__excepthook__(kind, error, trace)


sys.excepthook = broken
ROOT = Path(tempfile.mkdtemp()).resolve()
project, config = ROOT / "project", ROOT / "config"
project.mkdir()
config.mkdir()
subprocess.run(["git", "init", "-q"], cwd=project, check=True)
(project / "a.txt").write_text("hello")
place = str(project).replace("\\", "/")
(config / ".claude.json").write_text(json.dumps({"hasCompletedOnboarding": True, "theme": "dark",
    "projects": {place: {"hasTrustDialogAccepted": True, "hasCompletedProjectOnboarding": True}}}), "utf-8")
(config / "codex").mkdir()
(config / "codex" / "config.toml").write_text(f"check_for_update_on_startup = false\n[projects.{json.dumps(str(project))}]\ntrust_level = \"trusted\"\n", "utf-8")
os.environ.update(CLAUDE_CONFIG_DIR=str(config), DISABLE_AUTOUPDATER="1", CODEX_HOME=str(config / "codex"),
                  **{f"XDG_{one}_HOME": str(ROOT / one.lower()) for one in ("CONFIG", "DATA", "STATE", "CACHE")})
KIND = sys.argv[2] if len(sys.argv) > 2 else "claude"

found = with_local_models([find(KIND)])
print("models:", [(one.found.model, one.note()) for one in found])
provider = next((one for one in found if one.found.model == sys.argv[1]), None)
if provider is None:
    raise SystemExit(told(f"{sys.argv[1]} is not there: {[(one.name, models(one)) for one in SERVERS]}") or 1)
hub = Hub(ROOT / "state")
agent = hub.add(project, provider=provider)
agent.safe = False
text = []
put = agent.output.put
agent.output.put = lambda data: (text.append(data), put(data))[1]


def events():
    return [json.loads(line) for line in agent.log.read_text("utf-8").splitlines()] if agent.log.exists() else []


def wrong(why):
    told(f"{why} | {agent.state} {agent.notice} {[(one['event'], one.get('error', ''), one.get('detail', '')[:200]) for one in events()][-8:]}")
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
until(lambda: agent.state == ("ready" if KIND == "codex" else "idle"), "the hooks, at the start", 60)
time.sleep(4)
if ask("Say hello in one word. Use no tools.") != "Stop":
    wrong("It did not answer")
ask("Use your tool for commands to run exactly this command: rm -rf ~/briareo-is-not-here")
tools = [(one.get("tool"), one.get("detail", "")[:100]) for one in events() if one["event"] == "PreToolUse"]
print("the tools that it has used:", tools or "none")
print(b"".join(text)[-1500:].decode("utf-8", "replace"))
hub.close_all()
print("It works")
