"""Keeps track of the agents: starts them, follows their logs and passes on your answers."""

from __future__ import annotations

import base64
import os
import queue
import re
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from .events import (
    EXITED, IDLE, WORKING, LogReader, critical_reason, settings_for, state_after, write_answer,
)
from .pty_process import PtyProcess
from .usage import read_usage, usage_path

# The first version that can block a command when the hook that checks it fails.
MINIMUM_VERSION = (2, 1, 295)
VERSION_TIMEOUT = 10


def default_log_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(base) / "briareo"


def agent_environment() -> dict[str, str]:
    """The environment for the agents.

    Apps opened from the Finder get a very short PATH, so we ask the user's shell for theirs.
    """
    env = {**os.environ, "TERM": "xterm-256color", "COLORTERM": "truecolor"}
    env.setdefault("LANG", "en_US.UTF-8")
    mark = "__BRIAREO__"
    try:
        out = subprocess.run(
            [env.get("SHELL", "/bin/zsh"), "-ilc", f'printf "{mark}%s{mark}" "$PATH"'],
            capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL,
        ).stdout
        if out.count(mark) == 2:
            env["PATH"] = out.split(mark)[1]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return env


def claude_problem(env: dict[str, str]) -> str | None:
    """Why agents cannot start with the installed Claude Code, or None if they can."""
    try:
        # Outside the project, so that nothing in its folder takes part.
        done = subprocess.run(["claude", "--version"], env=env, cwd="/", stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, errors="replace", timeout=VERSION_TIMEOUT)
    except FileNotFoundError:
        return "Claude Code was not found. Install it from https://code.claude.com/docs and open Briareo again."
    except subprocess.TimeoutExpired:
        return "Claude Code did not answer in time when asked for its version. Open the folder again to retry."
    except OSError as error:
        return f"Claude Code could not be run: {error.strerror}."
    found = re.match(r"([0-9]+)\.([0-9]+)\.([0-9]+)\b", done.stdout)
    if done.returncode or not found:
        return 'Briareo could not read the version of Claude Code. Check what "claude --version" says in Terminal.'
    if tuple(map(int, found.groups())) < MINIMUM_VERSION:
        minimum = ".".join(map(str, MINIMUM_VERSION))
        return (f"Claude Code {found[0]} is too old: Briareo needs {minimum} or later. "
                'Run "claude update" in Terminal and open the folder again.')
    return None


class Agent:
    def __init__(self, folder: Path, log_dir: Path) -> None:
        self.id = uuid.uuid4().hex[:8]
        self.folder = folder
        self.name = folder.name or str(folder)
        self.state = IDLE
        self.log = log_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{self.id}.jsonl"
        self.reader = LogReader(self.log)
        self.process: PtyProcess | None = None
        self.dangers: dict[str, dict] = {}

    def describe(self) -> dict:
        home = Path.home()
        folder = f"~/{self.folder.relative_to(home)}" if self.folder.is_relative_to(home) else str(self.folder)
        return {"id": self.id, "name": self.name, "folder": folder, "state": self.state,
                "dangers": list(self.dangers.values())}


class Hub:
    """Everything the window needs. Messages for it wait in a queue until it asks."""

    def __init__(self, log_dir: Path, command: list[str] | None = None,
                 on_alarm: Callable[[int, dict | None], None] = lambda pending, new: None) -> None:
        self.log_dir, self.command, self.on_alarm = log_dir, command, on_alarm
        self.agents: dict[str, Agent] = {}
        self._messages: queue.Queue[dict] = queue.Queue(maxsize=2000)
        self._lock = threading.RLock()
        self._env: dict[str, str] | None = None
        log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        threading.Thread(target=self._follow_logs, daemon=True).start()

    def send(self, kind: str, **data) -> None:
        self._messages.put({"kind": kind, **data})

    def poll(self, timeout: float = 1.0) -> list[dict]:
        try:
            messages = [self._messages.get(timeout=timeout)]
        except queue.Empty:
            return []
        while len(messages) < 200:
            try:
                messages.append(self._messages.get_nowait())
            except queue.Empty:
                break
        return messages

    def add(self, folder: Path) -> Agent:
        agent = Agent(folder, self.log_dir)
        with self._lock:
            self.agents[agent.id] = agent
        self.send("added", agent=agent.describe())
        return agent

    def start(self, agent_id: str, cols: int, rows: int) -> None:
        agent = self.agents.get(agent_id)
        if agent is None or agent.process:
            return
        if self._env is None:
            self._env = agent_environment()
        if self.command is None and (problem := claude_problem(self._env)):
            text = f"Agent not started. {problem}\r\n"
            self.send("output", id=agent.id, data=base64.b64encode(text.encode()).decode())
            self._exited(agent, 1)
            return
        argv = self.command or ["claude", "--settings", settings_for(agent.log)]
        agent.process = PtyProcess(
            argv, str(agent.folder), self._env, cols, rows,
            on_output=lambda data: self.send("output", id=agent.id, data=base64.b64encode(data).decode()),
            on_exit=lambda code: self._exited(agent, code),
        )

    def write(self, agent_id: str, text: str) -> None:
        agent = self.agents.get(agent_id)
        if agent and agent.process:
            agent.process.write(text.encode())

    def resize(self, agent_id: str, cols: int, rows: int) -> None:
        agent = self.agents.get(agent_id)
        if agent and agent.process and cols > 1 and rows > 1:
            agent.process.resize(cols, rows)

    def decide(self, agent_id: str, tool_use_id: str, allow: bool) -> None:
        with self._lock:
            agent = self.agents.get(agent_id)
            if agent is None or tool_use_id not in agent.dangers:
                return
            del agent.dangers[tool_use_id]
            write_answer(agent.log, tool_use_id, allow)
            if not agent.dangers:
                agent.state = WORKING
            self._changed(agent)

    def close(self, agent_id: str) -> None:
        with self._lock:
            agent = self.agents.pop(agent_id, None)
            if agent is None:
                return
            self._release(agent)
            if agent.process:
                agent.process.terminate()
            self.send("removed", id=agent_id)
            self.on_alarm(self.pending(), None)

    def close_all(self) -> None:
        for agent_id in list(self.agents):
            self.close(agent_id)

    def pending(self) -> int:
        return sum(len(agent.dangers) for agent in self.agents.values())

    def running(self) -> int:
        return sum(agent.process is not None and agent.state != EXITED for agent in self.agents.values())

    def _changed(self, agent: Agent, new: dict | None = None) -> None:
        self.send("agent", agent=agent.describe())
        self.on_alarm(self.pending(), new)

    def _release(self, agent: Agent) -> None:
        """The turn is over: any hook still waiting gets a no."""
        for tool_use_id in agent.dangers:
            write_answer(agent.log, tool_use_id, False)
        agent.dangers.clear()

    def _exited(self, agent: Agent, code: int) -> None:
        with self._lock:
            if agent.id in self.agents:
                self._release(agent)
                agent.state = EXITED
                self._changed(agent)

    def _follow_logs(self) -> None:
        usage: dict = {}
        while True:
            with self._lock:
                for agent in self.agents.values():
                    for event in agent.reader.read_new():
                        self._handle(agent, event)
            latest = read_usage(usage_path(self.log_dir))
            if latest and latest != usage:
                usage = latest
                self.send("usage", usage=usage)
            time.sleep(0.15)

    def _handle(self, agent: Agent, event: dict) -> None:
        if agent.state == EXITED:
            return
        new = None
        match event.get("event"):
            case "PreToolUse":
                if reason := critical_reason(event):
                    new = {"id": event.get("id", ""), "agent": agent.name, "detail": event["detail"], "why": reason}
                    agent.dangers[new["id"]] = new
                self.send("activity", agent=agent.name, ts=event["ts"], tool=event["tool"],
                          detail=event["detail"][:300], findings=event["findings"])
            case "PostToolUse" | "PostToolUseFailure" | "PermissionDenied":
                agent.dangers.pop(event.get("id", ""), None)
            case "UserPromptSubmit" | "Interrupt" | "Stop" | "SessionStart" | "SessionEnd":
                self._release(agent)
        state = state_after(event, agent.state)
        # A command running in parallel must not hide one that still needs an answer.
        if not agent.dangers or new:
            agent.state = state
        self._changed(agent, new)
