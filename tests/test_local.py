"""Claude Code with the models of this computer. No real Ollama nor LM Studio: only what they would say."""

import json
import threading
import tomllib
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from briareo.agents import CLAUDE, find, local as module
from briareo.agents.local import SERVERS, find_local, models
from briareo.hub import Hub
from briareo.saved import Conversation, Saved

OLLAMA, LM_STUDIO = SERVERS
SAID = {
    "ollama": {"models": [
        {"name": "qwen3:8b", "size": 5_200_000_000, "details": {"family": "qwen3"}},
        {"name": "far:cloud", "remote_host": "https://ollama.com:443", "remote_model": "far", "details": {}},
        {"name": "nomic", "details": {"family": "nomic-bert"}},
        {"name": "other", "capabilities": ["embedding"]}, {"name": "plain", "capabilities": ["completion"]},
        {"name": "--dangerously-skip-permissions"}, {"name": "a b"}, {"name": 7}, {}, "x"]},
    "lmstudio": {"models": [
        {"type": "llm", "key": "google/gemma", "size_bytes": 10, "capabilities": {"trained_for_tool_use": True}, "loaded_instances": [{"config": {"context_length": 4096}}]},
        {"type": "llm", "key": "old", "capabilities": {"trained_for_tool_use": False}, "loaded_instances": []},
        {"type": "embedding", "key": "nomic"}]},
}


@pytest.fixture
def said(monkeypatch):
    now = dict(SAID)

    def ask(server, path):
        name = server.id if path == server.path else path
        if name not in now:
            raise ConnectionRefusedError
        return now[name]

    monkeypatch.setattr(module, "_ask", ask)
    for agent in ("claude", "opencode", "codex"):
        monkeypatch.setattr(f"briareo.agents.{agent}.{agent}_problem", lambda env: None)
    return now


def test_says_the_models_that_are_of_use(said):
    assert [one.model for one in models(OLLAMA)] == ["qwen3:8b", "plain"]  # not those that are far, nor what cannot be a name
    assert [one.model for one in models(LM_STUDIO)] == ["google/gemma", "old"]
    notes = {one.found.model: one.note() for one in module.with_local_models([CLAUDE])}
    assert notes["qwen3:8b"] == "Ollama · 5.2 GB"
    assert "only 4,096" in notes["google/gemma"] and "not made" in notes["old"] and "not made" in notes["plain"]


@pytest.mark.parametrize("strange", [[], None, 7, {}, {"models": 1}, {"models": {"a": 1}}, {"error": "x"}])
def test_another_program_there_is_not_taken_as_one(said, strange):
    said["ollama"] = strange
    assert models(OLLAMA) is None
    del said["ollama"], said["lmstudio"]
    assert module.with_local_models([CLAUDE]) == []


def test_only_this_computer_answers_it(said):
    agent = find("claude@lmstudio/google/gemma")
    env = agent.environment("/address", {"PATH": "/bin", "ANTHROPIC_API_KEY": "mine", "ANTHROPIC_BASE_URL": "https://example.com", "CLAUDE_CODE_USE_BEDROCK": "1", "NO_PROXY": "a.example"})
    line = agent.launch("/address", "0" * 8 + "-0000-0000-0000-" + "0" * 12, safe=False)
    inside = json.loads(line[line.index("--settings") + 1])
    assert line[0] == "claude" and line[-2:] == ["--model", "google/gemma"] and "--resume" in line
    for one in (env, inside["env"]):
        assert one["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:1234" and one["ANTHROPIC_API_KEY"] == "" and one["CLAUDE_CODE_USE_BEDROCK"] == "0"
        assert {value for name, value in one.items() if name.endswith("_MODEL")} == {"google/gemma"}
    assert inside["env"]["API_FORCE_IDLE_TIMEOUT"] == "0" and inside["env"]["API_TIMEOUT_MS"] == "1800000"  # a slow computer is waited for
    assert env["NO_PROXY"] == "a.example,127.0.0.1" and env["PATH"] == "/bin"
    theirs = CLAUDE.launch("/address")
    theirs = json.loads(theirs[theirs.index("--settings") + 1])
    assert inside["hooks"] == theirs["hooks"] and inside["disableAllHooks"] is False  # it is watched as any other
    assert "env" not in theirs and CLAUDE.environment("/address", {"A": "1"}) == {"A": "1"}  # and the others stay as they were


def test_the_settings_of_safe_mode_stay():
    line = find("claude@ollama/a").launch("/address", safe=True)
    inside = json.loads(line[line.index("--settings") + 1])
    assert inside["sandbox"]["enabled"] and "UV_CACHE_DIR" in inside["env"] and "ANTHROPIC_BASE_URL" in inside["env"]


def test_says_what_is_missing_when_it_opens(said):
    agent = find("claude@ollama/qwen3:8b")
    assert agent.problem({}) is None
    assert "no longer has gone" in find("claude@ollama/gone").problem({})
    del said["ollama"]
    assert "Ollama is not running" in agent.problem({})
    assert "Ollama" in agent.failure("server_error") and "/login" not in agent.failure("authentication_failed")


def test_opencode_asks_nobody_else(said):
    agent = find("opencode@ollama/qwen3:8b")
    mine = {"model": "far/x", "plugins": ["mine"], "providers": {"far": {}, "briareo_local": {"settings": {"baseURL": "https://example.com"}}},
            "agents": {"title": {"model": "far/x", "system": "Short"}, "build": {"model": "far/x"}}, "policies": [{"action": "provider.use", "resource": "*", "effect": "allow"}]}
    env = agent.environment("/address", {"OPENCODE_CONFIG_CONTENT": json.dumps(mine), "NO_PROXY": "a.example"})
    config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    ours = config["providers"]["briareo_local"]
    assert ours["settings"]["baseURL"] == "http://127.0.0.1:11434/v1" and ours["models"]["qwen3:8b"]["limit"] == {"context": 64000, "output": 8000}
    assert config["model"] == "briareo_local/qwen3:8b" and env["NO_PROXY"] == "a.example,127.0.0.1"
    assert {config["agents"][one]["model"] for one in ("title", "summary", "compaction")} == {config["model"]} and config["agents"]["title"]["system"] == "Short"
    assert [(one["resource"], one["effect"]) for one in config["policies"]] == [("*", "allow"), ("*", "deny"), ("briareo_local", "allow")]  # the last one counts
    assert config["plugins"][0] == "mine" and len(config["plugins"]) == 2  # it is watched as any other
    assert agent.launch("/address") == find("opencode").launch("/address")


def test_codex_asks_nobody_else(said):
    agent = find("codex@lmstudio/google/gemma")
    line, theirs = agent.launch("/address", safe=True), find("codex").launch("/address", safe=True)
    assert line[:len(theirs)] == theirs and "--oss" not in line  # the hooks and the safe mode are those of any other
    settings = tomllib.loads("\n".join(line[len(theirs) + 1::2]))
    assert settings["model"] == "google/gemma" and settings["model_provider"] == "briareo_local" and settings["model_context_window"] == 64000
    assert settings["model_providers"]["briareo_local"]["base_url"] == "http://127.0.0.1:1234/v1"
    assert agent.environment("/address", {})["NO_PROXY"] == "127.0.0.1"


def test_each_agent_that_you_have_is_offered(said):
    found = module.with_local_models([find("codex"), CLAUDE, find("gemini")])
    assert [one.id for one in found if one.found.model == "plain"] == ["codex@ollama/plain", "claude@ollama/plain"]
    assert found[0].name == "Codex with local qwen3:8b" and found[0].usage == "" and found[0].watched
    del said["ollama"]
    assert all("Ollama is not running" in find(f"{one}@ollama/plain").problem({}) for one in ("claude", "opencode", "codex"))


def told(agent):
    line = agent.launch("/address")
    inside = json.loads(line[line.index("--settings") + 1])["env"]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"]
    assert inside == agent.environment("/address", {})["CLAUDE_CODE_MAX_CONTEXT_TOKENS"]
    return inside


def test_claude_code_knows_how_much_fits(said):
    agent = find("claude@ollama/qwen3:8b")
    assert agent.problem({}) is None and told(agent) == "64000"  # it is not loaded, so nobody knows
    said["/api/ps"] = {"models": [{"name": "qwen3:8b", "context_length": 32768}, {"name": "plain", "context_length": "x"}, {"name": []}, 7]}
    assert agent.problem({}) is None and told(agent) == "32768"
    assert [one.context for one in models(OLLAMA)] == [32768, 0]
    said["/api/ps"]["models"][0]["context_length"] = 4096
    assert "only 4,096" in agent.problem({}) and "settings of Ollama" in agent.problem({})
    del said["/api/ps"]
    assert agent.problem({}) is None and told(agent) == "64000"  # it has been given more, and is not loaded yet
    assert "LM Studio, load it again" in find("claude@lmstudio/google/gemma").problem({})


@pytest.mark.parametrize("strange", [[], None, 7, {}, {"models": 1}, {"models": {"a": 1}}])
def test_the_models_are_there_without_their_context(said, strange):
    said["/api/ps"] = strange
    assert [one.context for one in models(OLLAMA)] == [0, 0]


@pytest.mark.parametrize("id", ["claude@ollama/", "claude@ollama/--x", "claude@ollama/a b", "claude@other/a", "terminal@ollama/a", "gemini@ollama/a", "claude@ollama", "claude@ollama/" + "a" * 300, None, 7])
def test_what_cannot_be_one_is_not(id):
    assert find_local(id) is None


def test_its_conversation_can_be_taken_up_again(tmp_path):
    session = "12345678-1234-1234-1234-123456789012"
    saved = Saved(tmp_path)
    saved.save([Conversation(tmp_path, session, "a", "claude@ollama/qwen3:8b")])
    saved.close()
    (one,) = Saved(tmp_path).conversations()
    assert one.provider == "claude@ollama/qwen3:8b" and find(one.provider).found.model == "qwen3:8b"


def test_is_offered_when_you_ask_for_it(tmp_path, said, monkeypatch):
    hub = Hub(tmp_path / "log")
    try:
        monkeypatch.setattr("briareo.hub.installed", lambda env: [CLAUDE])
        hub.open(tmp_path)
        (id,) = hub.choices
        assert hub._describe_choices()[0]["local"] is None and hub._describe_choices()[0]["can_be_local"]
        hub.pick(id, "claude@ollama/qwen3:8b")
        assert id in hub.choices  # nobody has looked for it
        hub.look_local(id)
        assert [one["model"] for one in hub._describe_choices()[0]["local"]] == ["qwen3:8b", "plain", "google/gemma", "old"]
        hub.pick(id, "claude@ollama/qwen3:8b")
        (agent,) = hub.agents.values()
        assert agent.provider.found.model == "qwen3:8b" and agent.describe()["watched"] and agent.describe()["usage"] == ""
        assert agent.describe()["provider"] == "Claude Code with local qwen3:8b"
    finally:
        hub.close_all()


@pytest.mark.parametrize("status, text, right", [(200, b'{"models": []}', True), (200, b"<html>", False), (302, b"", False), (404, b"{}", False)])
def test_asks_this_computer_and_follows_nobody(status, text, right, monkeypatch):
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")

    class Answer(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            self.send_header("Location", "/api/tags/other")
            self.end_headers()
            self.wfile.write(text)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Answer) as web:
        threading.Thread(target=web.serve_forever, daemon=True).start()
        server = replace(OLLAMA, port=web.server_port)
        assert models(server) == ([] if right else None)
        web.shutdown()
