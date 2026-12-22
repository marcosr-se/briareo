"""Keeps track of the agents: starts them, follows their logs and passes on your answers."""

from __future__ import annotations

import base64
import os
import re
import subprocess
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .events import (
    EXITED, NOT_WATCHED, STARTING, WAITING, WORKING,
    LogReader, conversation_after, critical_reason, settings_for, state_after, write_answer,
)
from .pty_process import PtyProcess
from .saved import Saved
from .usage import read_usage, usage_path

# The first version that can block a command when the hook that checks it fails.
MINIMUM_VERSION = (2, 1, 295)
VERSION_TIMEOUT = 10
# Seconds from launch without hearing from an agent until the window says it is not watched.
WATCH_TIMEOUT = 30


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


def label(folder: Path) -> dict:
    """How a folder is shown in the window."""
    home = Path.home()
    short = f"~/{folder.relative_to(home)}" if folder.is_relative_to(home) else str(folder)
    return {"name": folder.name or str(folder), "folder": short}


@dataclass
class Offer:
    """A conversation from an earlier run. Nothing is launched until you ask for it."""

    folder: Path
    session: str
    available: bool = True

    def look(self) -> Offer:
        """See whether the folder is there. A drive that does not answer can make this slow."""
        self.available = os.path.isdir(self.folder)
        return self


class Agent:
    def __init__(self, folder: Path, log_dir: Path, session: str = "") -> None:
        self.id = uuid.uuid4().hex[:8]
        self.folder = folder
        self.name = label(folder)["name"]
        self.session = session  # the conversation it is in, once there is one to resume
        self.state = STARTING
        self.log = log_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{self.id}.jsonl"
        self.reader = LogReader(self.log)
        self.process: PtyProcess | None = None
        self.size = (80, 24)
        self.tried = False  # an agent is launched once, whether that works or not
        self.launched: float | None = None
        self.problem = ""  # why it could not start
        self.dangers: dict[str, dict] = {}

    def describe(self) -> dict:
        return {"id": self.id, **label(self.folder), "state": self.state,
                "problem": self.problem, "dangers": list(self.dangers.values())}


class Mailbox:
    """The messages for one load of the page. They wait here until it asks.

    A full mailbox makes the sender wait, but only while there is a page to empty it.
    """

    def __init__(self, page: int, size: int = 2000) -> None:
        self.page, self._size = page, size
        self._messages: deque[dict] = deque()
        self._closed = False
        self._change = threading.Condition()

    def put(self, message: dict) -> None:
        with self._change:
            self._change.wait_for(lambda: self._closed or len(self._messages) < self._size)
            if not self._closed:
                self._messages.append(message)
                self._change.notify_all()

    def take(self, timeout: float, most: int = 200) -> list[dict]:
        with self._change:
            self._change.wait_for(lambda: self._closed or self._messages, timeout)
            taken = [self._messages.popleft() for _ in range(min(most, len(self._messages)))]
            self._change.notify_all()
            return taken

    def close(self) -> None:
        with self._change:
            self._closed = True
            self._messages.clear()
            self._change.notify_all()


class Hub:
    """Everything the window needs: a snapshot when the page loads, then messages with each change.

    Every change to an agent and its message happen under the same lock as the snapshot, so
    a change is either in the snapshot or in a message that comes after it, never in both.
    """

    def __init__(self, log_dir: Path, command: list[str] | None = None,
                 on_alarm: Callable[[int, dict | None], None] = lambda pending, new: None) -> None:
        self.log_dir, self.command, self.on_alarm = log_dir, command, on_alarm
        self.agents: dict[str, Agent] = {}
        self._mailbox = Mailbox(page=0)
        self._usage: dict = {}
        self._lock = threading.RLock()
        self._env: dict[str, str] | None = None
        log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._saved = Saved(log_dir)
        self.quiet = self._saved.quiet()  # whether warnings stay inside the window
        self.offers = {uuid.uuid4().hex[:8]: Offer(*found).look() for found in self._saved.conversations()}
        threading.Thread(target=self._follow_logs, daemon=True).start()

    def send(self, kind: str, **data) -> None:
        self._mailbox.put({"kind": kind, **data})

    def snapshot(self) -> dict:
        """All a page needs to draw itself, and the number it must give to poll.

        The page gets a new mailbox, so a call left behind by the previous page cannot
        take its messages.
        """
        # Before the lock, because a sender waiting for room may be holding it.
        self._mailbox.close()
        with self._lock:
            self._mailbox.close()
            self._mailbox = Mailbox(self._mailbox.page + 1)
            return {"page": self._mailbox.page, "usage": self._usage, "offers": self._describe_offers(),
                    "quiet": self.quiet, "agents": [agent.describe() for agent in self.agents.values()]}

    def poll(self, page: int, timeout: float = 1.0) -> list[dict] | None:
        """The next messages, or None if another page has taken over since."""
        mailbox = self._mailbox
        return mailbox.take(timeout) if mailbox.page == page else None

    def add(self, folder: Path, session: str = "") -> Agent:
        agent = Agent(folder, self.log_dir, session)
        with self._lock:
            self.agents[agent.id] = agent
            self.send("added", agent=agent.describe())
        return agent

    def resume(self, offer_id: str) -> None:
        """Take a conversation up again, in a new agent that is like any other."""
        offer = self.offers.get(offer_id)
        if offer is None:
            return
        offer.look()  # without the lock, so that no warning waits for it
        with self._lock:
            if offer_id not in self.offers:
                return  # taken or dismissed in the meantime
            if offer.available:
                del self.offers[offer_id]
                self.add(offer.folder, offer.session)
            self.send("offers", offers=self._describe_offers())

    def dismiss(self) -> None:
        """Forget the conversations on offer. Claude Code still has them."""
        with self._lock:
            self.offers.clear()
            self._save()
            self.send("offers", offers=[])

    def set_quiet(self, quiet: bool) -> None:
        """Remember it for next time too. The warnings themselves do not change."""
        with self._lock:
            self.quiet = quiet
            self._saved.save_quiet(quiet)
            self.send("quiet", quiet=quiet)

    def _describe_offers(self) -> list[dict]:
        return [{"id": id, **label(offer.folder), "available": offer.available} for id, offer in self.offers.items()]

    def _save(self) -> None:
        """Keep what would be offered if Briareo ended now, however that happens.

        That is what was on the window: the offers not taken yet and the agents not closed,
        including those that ended on their own, because it may not have been your doing.
        """
        found = [(offer.folder, offer.session) for offer in self.offers.values()]
        found += [(agent.folder, agent.session) for agent in self.agents.values() if agent.session]
        self._saved.save(list(dict.fromkeys(found)))

    def _follow_conversation(self, agent: Agent, event: dict) -> None:
        session = conversation_after(event, agent.session)
        if session == agent.session:
            return
        agent.session = session
        taken = [id for id, offer in self.offers.items() if (offer.folder, offer.session) == (agent.folder, session)]
        for id in taken:  # you got there on your own, with /resume
            del self.offers[id]
        self._save()
        if taken:
            self.send("offers", offers=self._describe_offers())

    def start(self, agent_id: str, cols: int, rows: int) -> None:
        """The page has a terminal ready. After a reload the agent is only asked to repaint it."""
        with self._lock:
            agent = self.agents.get(agent_id)
            if agent is None:
                return
            agent.size = (cols, rows)
            tried, agent.tried = agent.tried, True
        if tried:
            if agent.process:
                agent.process.redraw(cols, rows)
            return
        if self._env is None:
            self._env = agent_environment()
        problem = claude_problem(self._env) if self.command is None else None
        with self._lock:
            if agent.id not in self.agents:
                return  # closed in the meantime
            if problem:
                agent.problem = f"Agent not started. {problem}"
                self._exited(agent, 1)
                return
            resume = ["--resume", agent.session] if agent.session else []
            argv = self.command or ["claude", "--settings", settings_for(agent.log), *resume]
            agent.launched = time.monotonic()
            agent.process = PtyProcess(
                argv, str(agent.folder), self._env, *agent.size,
                on_output=lambda data: self.send("output", id=agent.id, data=base64.b64encode(data).decode()),
                on_exit=lambda code: self._exited(agent, code),
            )

    def write(self, agent_id: str, text: str) -> None:
        agent = self.agents.get(agent_id)
        if agent and agent.process:
            agent.process.write(text.encode())

    def resize(self, agent_id: str, cols: int, rows: int) -> None:
        with self._lock:
            agent = self.agents.get(agent_id)
            if agent and cols > 1 and rows > 1:
                agent.size = (cols, rows)
                if agent.process:
                    agent.process.resize(cols, rows)

    def decide(self, agent_id: str, tool_use_id: str, allow: bool) -> None:
        with self._lock:
            agent = self.agents.get(agent_id)
            if agent is None or tool_use_id not in agent.dangers:
                return
            del agent.dangers[tool_use_id]
            write_answer(agent.log, tool_use_id, allow)
            if not agent.dangers and agent.state == WAITING:
                agent.state = WORKING
            self._changed(agent)

    def close(self, agent_id: str) -> None:
        with self._lock:
            agent = self.agents.pop(agent_id, None)
            if agent is None:
                return
            self._save()
            self._release(agent)
            if agent.process:
                agent.process.terminate()
            self.send("removed", id=agent_id)
            self.on_alarm(self.pending(), None)

    def close_all(self) -> None:
        """Briareo is quitting, which is not the same as you closing each agent."""
        with self._lock:
            self._saved.close()
        for agent_id in list(self.agents):
            self.close(agent_id)

    def pending(self) -> int:
        return sum(len(agent.dangers) for agent in self.agents.values())

    def running(self) -> int:
        return sum(agent.process is not None and agent.state != EXITED for agent in self.agents.values())

    def _changed(self, agent: Agent, new: dict | None = None) -> None:
        self.send("agent", agent=agent.describe())
        self.on_alarm(self.pending(), new)

    def _release(self, agent: Agent, over: Callable[[str], bool] = lambda subagent: True) -> None:
        """Who asked is no longer there: any hook still waiting gets a no.

        Subagents outlive the turn that launched them, so over says which ones are gone.
        The agent itself is "".
        """
        gone = [id for id, danger in agent.dangers.items() if over(danger["subagent"])]
        for tool_use_id in gone:
            write_answer(agent.log, tool_use_id, False)
            del agent.dangers[tool_use_id]
        if gone and not agent.dangers and agent.state == WAITING:
            agent.state = WORKING

    def _exited(self, agent: Agent, code: int) -> None:
        with self._lock:
            if agent.id in self.agents:
                self._release(agent)
                agent.state = EXITED
                self._changed(agent)

    def _follow_logs(self) -> None:
        while True:
            latest = read_usage(usage_path(self.log_dir))
            with self._lock:
                for agent in self.agents.values():
                    self._follow(agent)
                if latest and latest != self._usage:
                    self._usage = latest
                    self.send("usage", usage=latest)
            time.sleep(0.15)

    def _follow(self, agent: Agent) -> None:
        # Whatever goes wrong with one agent, the others must still be followed.
        lost = False
        try:
            events = agent.reader.read_new()
        except Exception:
            events, lost = [], True
        for event in events:
            try:
                self._handle(agent, event)
            except Exception:
                lost = True
        silent = (agent.state == STARTING and agent.launched is not None
                  and time.monotonic() - agent.launched > WATCH_TIMEOUT)
        if (lost or silent) and agent.state not in (NOT_WATCHED, EXITED):
            agent.state = NOT_WATCHED
            self._changed(agent)

    def _handle(self, agent: Agent, event: dict) -> None:
        self._follow_conversation(agent, event)
        if agent.state == EXITED:
            return
        new, subagent = None, event.get("subagent", "")
        match event.get("event"):
            case "PreToolUse":
                if reason := critical_reason(event):
                    new = {"id": event.get("id", ""), "agent": agent.name, "subagent": subagent,
                           "detail": event["detail"], "why": reason}
                    agent.dangers[new["id"]] = new
                self.send("activity", agent=agent.name, ts=event["ts"], tool=event["tool"],
                          detail=event["detail"][:300], findings=event["findings"])
            case "PostToolUse" | "PostToolUseFailure" | "PermissionDenied":
                agent.dangers.pop(event.get("id", ""), None)
            case "UserPromptSubmit":  # also sent when a subagent reports back, with others still at work
                self._release(agent, lambda asker: not asker)
            case "Stop":
                running = event.get("running", [])
                self._release(agent, lambda asker: asker not in running)
            case "SubagentStop":
                self._release(agent, lambda asker: asker == subagent)
            case "Interrupt" | "SessionStart" | "SessionEnd":
                self._release(agent)
        state = state_after(event, agent.state)
        # A command running in parallel must not hide one that still needs an answer.
        if not agent.dangers or new:
            agent.state = state
        self._changed(agent, new)
