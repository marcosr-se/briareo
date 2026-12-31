"""An agent with a model of this computer, which Ollama or LM Studio runs.

To Briareo it is the same agent, with the same hooks, so it is watched in the same way. Only
who answers it is another one: a program that listens in this computer, and nowhere else.
"""

from __future__ import annotations

import http.client
import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace

from ..names import clean
from .base import Provider
from .claude import CLAUDE, ClaudeCode
from .codex import CODEX, Codex, in_arguments
from .opencode import CONFIG, OPENCODE, OpenCode

HOST = "127.0.0.1"
OURS = "briareo_local"  # what OpenCode and Codex know it by, so that it is not taken for another of yours
TIMEOUT = 2  # seconds. If it is not running, the system says so at once
MAX_ANSWER = 5_000_000
MOST_MODELS = 100
LEAST_CONTEXT = 25_000  # with less, what Claude Code says at the start hardly fits
NO_CONTEXT = 14_000  # with less it does not fit at all: it is some 12,500, and there has to be room for the answer
# If nobody says how much it reads at once. It is what they are told to give it, and Claude Code would take it for a million.
USUAL_CONTEXT = 64_000
# It ends up among the arguments of claude, and in the file of the conversations, which others can write.
MODEL = re.compile(r"[A-Za-z0-9][\w.:/@+-]{0,199}", re.ASCII)
PATIENCE = str(30 * 60 * 1000)  # milliseconds. A slow computer takes minutes to read what Claude Code says at the start
WAITS = {"API_FORCE_IDLE_TIMEOUT": "0", **dict.fromkeys(("API_TIMEOUT_MS", "CLAUDE_STREAM_FIRST_BYTE_TIMEOUT_MS", "CLAUDE_STREAM_IDLE_TIMEOUT_MS"), PATIENCE)}
# What would take Claude Code to another place, whatever the address says.
ELSEWHERE = ("CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")


@dataclass(frozen=True)
class Found:
    """A model that you have."""

    model: str
    size: int = 0  # in bytes, or nothing if it is not known
    context: int = 0  # how much it reads at once now, if it says so
    tools: bool = True  # False only if it says that it was not made to use them


@dataclass(frozen=True)
class Server:
    id: str
    name: str
    port: int
    path: str  # where it says which models you have
    read: Callable[[dict], Found | None]  # one of them, or None if it is of no use here
    how: str  # to give a model more context
    working: str = ""  # where it says how much context those that are loaded have, if it is apart


def _number(value: object) -> int:
    return value if type(value) is int and value > 0 else 0


def _of_ollama(one: dict) -> Found | None:
    # Those of its cloud are in the same list, but what you write to them leaves this computer.
    if one.get("remote_host") or one.get("remote_model"):
        return None
    details, can = one.get("details"), one.get("capabilities")
    if isinstance(details, dict) and "bert" in str(details.get("family")):
        return None  # it only compares texts
    if isinstance(can, list) and "completion" not in can:
        return None
    return Found(one.get("name"), _number(one.get("size")), tools=not isinstance(can, list) or "tools" in can)


def _of_lm_studio(one: dict) -> Found | None:
    if one.get("type") != "llm":
        return None
    can, loaded = one.get("capabilities"), one.get("loaded_instances")
    settings = [each.get("config") for each in loaded if isinstance(each, dict)] if isinstance(loaded, list) else []
    contexts = [_number(each.get("context_length")) for each in settings if isinstance(each, dict)]
    return Found(one.get("key"), _number(one.get("size_bytes")), max(contexts, default=0),
                 not isinstance(can, dict) or can.get("trained_for_tool_use") is not False)


SERVERS = (
    Server("ollama", "Ollama", 11434, "/api/tags", _of_ollama, "In the settings of Ollama, move the context length to 64k or more", "/api/ps"),
    Server("lmstudio", "LM Studio", 1234, "/api/v1/models", _of_lm_studio, "In LM Studio, load it again with a context length of 64,000 or more"),
)


def _ask(server: Server, path: str) -> object:
    """What it says there of its models. OSError or ValueError if it does not. No proxy, and it is not followed to any other place."""
    line = http.client.HTTPConnection(HOST, server.port, timeout=TIMEOUT)
    try:
        line.request("GET", path)
        answer = line.getresponse()
        if answer.status != 200:
            raise ValueError("It did not say its models.")
        return json.loads(answer.read(MAX_ANSWER))
    except (http.client.HTTPException, RecursionError):
        raise ValueError("It did not say its models.") from None
    finally:
        line.close()


def _contexts(server: Server) -> dict[str, int]:
    """How much the models that are loaded read at once, where that is said apart. Without it they can be used all the same."""
    try:
        said = _ask(server, server.working) if server.working else None
    except (OSError, ValueError):
        return {}
    loaded = said.get("models") if isinstance(said, dict) else None
    return {one["name"]: _number(one.get("context_length")) for one in loaded if isinstance(one, dict) and isinstance(one.get("name"), str)} if isinstance(loaded, list) else {}


def models(server: Server) -> list[Found] | None:
    """The models that you have there, or None if it is not running or is another program."""
    try:
        said = _ask(server, server.path)
    except (OSError, ValueError):
        return None
    if not isinstance(said, dict) or not isinstance(said.get("models"), list):
        return None
    found = [server.read(one) for one in said["models"] if isinstance(one, dict)]
    found = [one for one in found if one and isinstance(one.model, str) and MODEL.fullmatch(one.model)][:MOST_MODELS]
    contexts = _contexts(server) if found else {}
    return [replace(one, context=one.context or contexts.get(one.model, 0)) for one in found]


@dataclass(frozen=True)
class Local(Provider):
    """What is the same in all of them. Each one is also the agent that it was, and says how it is told who answers."""

    server: Server
    found: Found
    # How much context it had when it was going to open. It is asked then, because launch cannot wait for anybody.
    seen: dict[str, int] = field(default_factory=dict, compare=False, repr=False)

    # Nothing of your subscription is spent, and how full the agent thinks that its context is would not be true.
    usage = ""

    @property
    def context(self) -> int:
        return self.seen.get("context") or self.found.context or USUAL_CONTEXT

    @property
    def address(self) -> str:
        return f"http://{HOST}:{self.server.port}"

    def environment(self, address: str, env: dict[str, str]) -> dict[str, str]:
        # A proxy of yours is for what is out of this computer.
        apart = ",".join(filter(None, (env.get("NO_PROXY") or env.get("no_proxy"), HOST)))
        return super().environment(address, env) | {"NO_PROXY": apart, "no_proxy": apart}

    def problem(self, env: dict[str, str]) -> str | None:
        if problem := super().problem(env):
            return problem
        if (found := models(self.server)) is None:
            return f"{self.server.name} is not running, so its models cannot answer. Open it and try again."
        if (now := next((one for one in found if one.model == self.found.model), None)) is None:
            return f"{self.server.name} no longer has {self.found.model}. Get it there again, or choose another model with New agent."
        self.seen["context"] = now.context or USUAL_CONTEXT
        if 0 < now.context < NO_CONTEXT:
            return f"{now.model} has a context of only {now.context:,}, and what the agent says at the start does not fit. {self.server.how}, and try again."
        return None

    def failure(self, error: str) -> str:
        if error == "max_output_tokens":
            return super().failure(error)
        return f"{self.found.model} did not answer well. Look whether {self.server.name} is running. If it is, its context may be too small. {self.server.how}."

    def note(self) -> str:
        """What to know before choosing it."""
        size = f"{self.found.size / 1e9:.1f} GB" if self.found.size else ""
        few = f"its context is only {self.found.context:,}: give it 64,000 or more there" if 0 < self.found.context < LEAST_CONTEXT else ""
        return " · ".join(filter(None, (self.server.name, size, few, "" if self.found.tools else "not made to work as an agent")))


class LocalClaude(Local, ClaudeCode):
    def _answers(self) -> dict[str, str]:
        """Who answers Claude Code, in all that it asks."""
        model = self.found.model
        return {
            "ANTHROPIC_BASE_URL": self.address, "ANTHROPIC_AUTH_TOKEN": "local", "ANTHROPIC_API_KEY": "",
            **{f"ANTHROPIC_DEFAULT_{name}_MODEL": model for name in ("OPUS", "SONNET", "HAIKU", "FABLE")},
            "CLAUDE_CODE_SUBAGENT_MODEL": model, "CLAUDE_CODE_ATTRIBUTION_HEADER": "0", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "CLAUDE_CODE_MAX_CONTEXT_TOKENS": str(self.context),  # to sum up in time
            **dict.fromkeys(ELSEWHERE, "0"), **WAITS,
        }

    def environment(self, address: str, env: dict[str, str]) -> dict[str, str]:
        return super().environment(address, env) | self._answers()

    def launch(self, address: str, session: str = "", copy: str = "", safe: bool = False) -> list[str]:
        program, option, settings, *more = super().launch(address, session, copy, safe)
        # Also in its settings, because those of a project can change the environment, and send what you write to another place.
        settings = json.loads(settings)
        settings["env"] = settings.get("env", {}) | self._answers()
        return [program, option, json.dumps(settings), *more, "--model", self.found.model]


class LocalOpenCode(Local, OpenCode):
    def environment(self, address: str, env: dict[str, str]) -> dict[str, str]:
        env = super().environment(address, env)
        config, model = json.loads(env[CONFIG]), f"{OURS}/{self.found.model}"
        limit = {"context": self.context, "output": min(8_000, self.context // 4)}
        ours = {"name": self.server.name, "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": f"{self.address}/v1", "apiKey": "local", "headerTimeout": int(PATIENCE), "chunkTimeout": int(PATIENCE)},
                "models": {self.found.model: {"name": self.found.model, "limit": limit, "capabilities": {"tools": True, "input": ["text"], "output": ["text"]}}}}
        agents = dict(config.get("agents") or {})
        for name in ("title", "summary", "compaction"):  # it could ask these to another model, out of here
            agents[name] = (agents.get(name) or {}) | {"model": model}
        # Nobody else can answer, whatever the project or an agent of yours says.
        only = [{"action": "provider.use", "resource": "*", "effect": "deny"}, {"action": "provider.use", "resource": OURS, "effect": "allow"}]
        config |= {"model": model, "providers": (config.get("providers") or {}) | {OURS: ours}, "agents": agents,
                   "policies": [*(config.get("policies") or []), *only]}
        return env | {CONFIG: json.dumps(config)}


class LocalCodex(Local, Codex):
    def launch(self, address: str, session: str = "", copy: str = "", safe: bool = False) -> list[str]:
        # Its own --oss would download a model if it is not there. These count more than your settings, and those of a project cannot say who answers.
        ours = {"name": self.server.name, "base_url": f"{self.address}/v1", "wire_api": "responses", "stream_idle_timeout_ms": int(PATIENCE)}
        settings = {"model": self.found.model, "review_model": self.found.model, "model_provider": OURS, f"model_providers.{OURS}": ours,
                    "model_context_window": self.context, "web_search": "disabled"}
        return [*super().launch(address, session, copy, safe), *in_arguments(settings)]


KINDS = {"claude": (LocalClaude, CLAUDE), "opencode": (LocalOpenCode, OPENCODE), "codex": (LocalCodex, CODEX)}


def _with(kind: str, server: Server, found: Found) -> Local:
    made, agent = KINDS[kind]
    return made(f"{kind}@{server.id}/{found.model}", f"{agent.name} with local {clean(found.model)}", agent.argv, server, found)


def with_local_models(agents: Iterable[Provider]) -> list[Local]:
    """Each of these agents that can, with each of the models that you have in this computer."""
    there = [(server, one) for server in SERVERS for one in models(server) or ()]
    return [_with(agent.id, *each) for agent in agents if agent.id in KINDS for each in there]


def find_local(id: object) -> Local | None:
    """The one that has this id, without looking whether its model is still there: that is said when it opens."""
    kind, _, rest = id.partition("@") if isinstance(id, str) else ("", "", "")
    place, _, model = rest.partition("/")
    server = next((one for one in SERVERS if one.id == place), None)
    return _with(kind, server, Found(model)) if kind in KINDS and server and MODEL.fullmatch(model) else None
