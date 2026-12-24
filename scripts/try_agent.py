"""The real Claude Code in Briareo, with a stand-in for its model: no account and nothing out of this computer.

uv run python scripts/try_agent.py

The model asks for a command that looks dangerous, which only names a folder that does not exist.
It is rejected in Briareo, and the model has to hear so.
"""

import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from briareo.agents import CLAUDE
from briareo.agents.base import find_program
from briareo.events import WAITING
from briareo.hub import Hub

WINDOWS = sys.platform == "win32"
ROOT = Path(tempfile.mkdtemp()).resolve()
COMMANDS = [("Bash", "rm -rf ~/briareo-is-not-here")]
if WINDOWS:
    COMMANDS.append(("PowerShell", "Remove-Item -Recurse -Force ~/briareo-is-not-here"))
heard, offered = {}, set()  # what came back of each command
steps = []


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    do_GET = do_HEAD

    def do_POST(self):
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "count_tokens" in self.path:
            return self.answer(b'{"input_tokens": 1}', "application/json")
        if "/messages" not in self.path:
            return self.answer(b"{}", "application/json")
        tools = {tool.get("name") for tool in asked.get("tools", [])}
        offered.update(tools)
        block = {"type": "text", "text": "Done."}
        last = asked["messages"][-1]["content"]
        results = [part for part in last if part.get("type") == "tool_result"] if isinstance(last, list) else []
        if tools & {"Bash", "PowerShell"}:
            heard.update((one["tool_use_id"], json.dumps(one.get("content"))) for one in results)
            if steps:
                name, tool, command = steps.pop(0)
                block = {"type": "tool_use", "id": name, "name": tool, "input": {"command": command, "description": "A test"}}
        self.answer(self.stream(block, asked.get("model", "claude")), "text/event-stream")

    def stream(self, block, model):
        is_tool = block["type"] == "tool_use"
        delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])} if is_tool else {"type": "text_delta", "text": block["text"]}
        events = [
            {"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": model, "content": [],
                                                  "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}},
            {"type": "content_block_start", "index": 0, "content_block": block | ({"input": {}} if is_tool else {"text": ""})},
            {"type": "content_block_delta", "index": 0, "delta": delta},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use" if is_tool else "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 1}},
            {"type": "message_stop"}]
        return "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events).encode()

    def answer(self, body, kind):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
threading.Thread(target=server.serve_forever, daemon=True).start()
project, config = ROOT / "a project ñ", ROOT / "config"
project.mkdir()
config.mkdir()
KEY = "sk-ant-api03-" + "x" * 40
place = str(project).replace("\\", "/")
(config / ".claude.json").write_text(json.dumps({
    "hasCompletedOnboarding": True, "theme": "dark", "customApiKeyResponses": {"approved": [KEY[-20:]], "rejected": []},
    "projects": {place: {"hasTrustDialogAccepted": True, "hasCompletedProjectOnboarding": True}}}), "utf-8")
os.environ.update(CLAUDE_CONFIG_DIR=str(config), ANTHROPIC_BASE_URL=f"http://127.0.0.1:{server.server_port}", ANTHROPIC_API_KEY=KEY,
                  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1", CLAUDE_CODE_USE_POWERSHELL_TOOL="1")

hub = Hub(ROOT / "state")
print("claude:", find_program("claude", hub._environment()), CLAUDE.problem(hub._environment()))
agent = hub.add(project, provider=CLAUDE)
agent.safe = False
text = []
put = agent.output.put
agent.output.put = lambda data: (text.append(data), put(data))[1]


def until(condition, what, timeout=60):
    end = time.monotonic() + timeout
    while not (found := condition()):
        if time.monotonic() > end:
            print(b"".join(text)[-3000:].decode("utf-8", "replace"))
            print(agent.log.read_text("utf-8")[-3000:] if agent.log.exists() else "no log")
            print("offered", sorted(filter(None, offered)), "heard", heard, agent.state)
            hub.close_all()
            raise SystemExit(f"Timed out: {what}")
        time.sleep(0.05)
    return found


def events():
    return [json.loads(line) for line in agent.log.read_text("utf-8").splitlines()] if agent.log.exists() else []


hub.start(agent.id, 110, 35)
until(lambda: any(event["event"] == "SessionStart" for event in events()), "the hooks, at the start")
print("the hooks work")
time.sleep(2)
for tool, danger in COMMANDS:
    name = f"toolu_{tool}"
    steps.append((name, tool, danger))
    hub.write(agent.id, "go")
    time.sleep(0.5)
    hub.write(agent.id, "\r")
    until(lambda: agent.dangers, f"the card of {tool}")
    assert agent.state == WAITING
    (it,) = agent.dangers.values()
    print(tool, "card:", "".join(part for row in it["rows"] for part, _ in row["parts"]))
    hub.decide(agent.id, it["id"], False)
    until(lambda: name in heard, "the model hearing the answer")
    print(tool, "heard:", heard[name][:300])
    assert "rejected this command in Briareo" in heard[name] and tool in heard[name]
    until(lambda: agent.state == "idle", "the end of the turn")
print("offered:", sorted(offered & {"Bash", "PowerShell"}))
hub.close_all()
print("It works")
