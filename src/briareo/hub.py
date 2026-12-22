"""Keeps track of the agents: starts them, follows their logs and passes on your answers."""

from __future__ import annotations

import base64
import os
import re
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .events import (
    ASKING, EXITED, FINISHED, IDLE, NOT_WATCHED, STARTING, WAITING, WORKING,
    LogReader, conversation_after, critical_reason, settings_for, state_after, write_answer,
)
from .mailbox import Mailbox, Output
from .pty_process import PtyProcess
from .saved import Saved
from .usage import read_usage, usage_path

# The first version that can block a command when the hook that checks it fails.
MINIMUM_VERSION = (2, 1, 295)
VERSION_TIMEOUT = 10
# Seconds from launch without hearing from an agent until the window says it is not watched.
WATCH_TIMEOUT = 30
# Seconds until an agent that waits calls you, in case it stops waiting by itself, and
# between calls for the same reason while you have not looked at it.
CALL_DELAY, CALL_PAUSE = 1, 30
# What answers a permission in Claude Code's prompt: Enter, or the number of an option.
ANSWERS = {"\r", *"123456789"}
# A program that prints too much each time it repaints must not be asked for ever.
MOST_REPAINTS, REPAINTS_PERIOD = 3, 60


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
        self.output = Output()
        self.repaints: list[float] = []  # when it was asked to repaint after skipping output
        self.size = (80, 24)
        self.tried = False  # an agent is launched once, whether that works or not
        self.launched: float | None = None
        self.problem = ""  # why it could not start
        self.dangers: dict[str, dict] = {}
        self.calls: dict[str, dict] = {}  # the tool calls that have not ended, by id
        self.asked: dict[str, dict] = {}  # those Claude Code is asking you about in the terminal
        self.finished = False  # its last turn ended and you have not seen it
        self.reason = ""  # why it waits for you, apart from the dangers: ASKING, FINISHED or nothing
        self.due: float | None = None  # when to call you about it, if that is still to be done
        self.called: dict[str, float] = {}  # when it last did for each reason, since you looked

    def describe(self) -> dict:
        state = FINISHED if self.finished and self.state == IDLE else self.state
        return {"id": self.id, **label(self.folder), "state": state,
                "problem": self.problem, "dangers": list(self.dangers.values())}

    def why_waiting(self) -> str:
        return ASKING if self.asked else FINISHED if self.finished and self.state == IDLE else ""


class Hub:
    """Everything the window needs: a snapshot when the page loads, then messages with each change.

    Every change to an agent and its message happen under the same lock as the snapshot, so
    a change is either in the snapshot or in a message that comes after it, never in both.
    Nothing done with that lock waits for the page or for a program.
    """

    def __init__(self, log_dir: Path, command: list[str] | None = None,
                 on_alarm: Callable[[int, dict | None], None] = lambda pending, new: None,
                 on_waiting: Callable[[str, str], None] = lambda agent, reason: None) -> None:
        self.log_dir, self.command = log_dir, command
        self.on_alarm, self.on_waiting = on_alarm, on_waiting
        self.viewed: str | None = None  # the agent you have in front, as far as the page has said
        self.agents: dict[str, Agent] = {}
        self._mailbox = Mailbox(page=0)
        self._usage: dict = {}
        self._lock = threading.RLock()
        self._env: dict[str, str] | None = None
        self._preparing = threading.Lock()  # to look at the shell and at claude one agent at a time
        log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._saved = Saved(log_dir)
        self.quiet = self._saved.quiet()  # whether warnings stay inside the window
        self.offers = {uuid.uuid4().hex[:8]: Offer(*found).look() for found in self._saved.conversations()}
        threading.Thread(target=self._follow_logs, daemon=True).start()

    def send(self, kind: str, **data) -> None:
        self._mailbox.put({"kind": kind, **data})

    def snapshot(self) -> dict:
        """All a page needs to draw itself, and the number it must give to poll.

        The page gets a new mailbox and new outputs, so a call left behind by the previous
        page cannot take what is in them.
        """
        with self._lock:
            self._mailbox.close()
            self._mailbox = Mailbox(self._mailbox.page + 1)
            self.viewed = None  # until the new page says so
            for agent in self.agents.values():
                agent.output.close()
                agent.output = Output()
            return {"page": self._mailbox.page, "usage": self._usage, "offers": self._describe_offers(),
                    "quiet": self.quiet, "agents": [agent.describe() for agent in self.agents.values()]}

    def poll(self, page: int, timeout: float = 1.0) -> list[dict] | None:
        """The next messages, or None if another page has taken over since."""
        mailbox = self._mailbox
        return mailbox.take(timeout) if mailbox.page == page else None

    def output(self, page: int, agent_id: str, timeout: float = 10.0) -> str | None:
        """The next output of an agent in base64, or None if there will be no more for this page.

        It travels apart from the messages. The page asks again once its terminal has digested
        the last piece, so what does not fit waits here, where there is a limit.
        """
        with self._lock:
            agent = self.agents.get(agent_id)
            if agent is None or self._mailbox.page != page:
                return None
            output = agent.output
        if lost := output.lost():
            self._after_a_gap(agent, lost)
        return base64.b64encode(output.take(timeout)).decode()

    def _after_a_gap(self, agent: Agent, lost: int) -> None:
        """The output has stopped, and part of it was skipped: say so and have the screen repainted."""
        self._mailbox.put_line(agent.id, {
            "agent": agent.name, "ts": time.time(), "tool": "", "findings": [],
            "detail": f"Briareo skipped {lost / 1e6:.1f} MB of terminal output: there was too much to show",
        })
        now = time.monotonic()
        agent.repaints = [at for at in agent.repaints if now - at < REPAINTS_PERIOD]
        if len(agent.repaints) < MOST_REPAINTS:
            agent.repaints.append(now)
            self._redraw(agent)

    def _redraw(self, agent: Agent) -> None:
        if agent.process:
            agent.process.redraw(*agent.size)
            with self._lock:  # the size may have changed meanwhile
                agent.process.resize(*agent.size)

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
            self._redraw(agent)
            return
        with self._preparing:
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
                on_output=lambda data: agent.output.put(data),
                on_exit=lambda code: self._exited(agent, code),
            )

    def write(self, agent_id: str, text: str) -> None:
        agent = self.agents.get(agent_id)
        if agent and agent.process:
            agent.process.write(text.encode())
            if agent.asked and text in ANSWERS:
                self._answered(agent)

    def _answered(self, agent: Agent) -> None:
        """You have probably answered a permission in the terminal.

        No event says so until the command ends, which can take long. The rest is left to
        the events: a question may be followed by another, and it ends as soon as you answer.
        """
        with self._lock:
            first = next(iter(agent.asked), None)
            if first is not None and agent.asked[first].get("tool") not in ("AskUserQuestion", ""):
                del agent.asked[first]
                self._settle(agent, WORKING if agent.state == ASKING else agent.state)
                self._changed(agent)

    def look(self, agent_id: str | None) -> None:
        """You have this agent in front, or none. It only says what not to call you about."""
        with self._lock:
            self.viewed = agent_id
            agent = self.agents.get(agent_id)
            if agent is None:
                return
            agent.due = None
            agent.called.clear()
            if agent.finished:
                agent.finished = False
                self._changed(agent)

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
            if agent.state == WAITING:
                self._settle(agent, WORKING)
            self._changed(agent)

    def close(self, agent_id: str) -> None:
        with self._lock:
            agent = self.agents.pop(agent_id, None)
            if agent is None:
                return
            self._save()
            self._release(agent)
            agent.output.close()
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
        with self._lock:
            return sum(agent.process is not None and agent.state != EXITED for agent in self.agents.values())

    def _changed(self, agent: Agent, new: dict | None = None) -> None:
        self.send("agent", agent=agent.describe())
        self.on_alarm(self.pending(), new)
        if (reason := agent.why_waiting()) != agent.reason:
            agent.reason, agent.due = reason, None
            if reason and agent.id != self.viewed:
                agent.due = max(time.monotonic() + CALL_DELAY, agent.called.get(reason, float("-inf")) + CALL_PAUSE)

    def _call(self, agent: Agent) -> None:
        """Say once that an agent waits for you, but never over a dangerous command."""
        if agent.due is None or time.monotonic() < agent.due or self.pending():
            return
        agent.due, agent.called[agent.reason] = None, time.monotonic()
        self.on_waiting(agent.name, agent.reason)

    def _settle(self, agent: Agent, state: str) -> None:
        """Set the state, unless something still needs an answer. A danger goes first."""
        agent.state = WAITING if agent.dangers else ASKING if agent.asked else state

    def _release(self, agent: Agent, over: Callable[[str], bool] = lambda subagent: True) -> None:
        """Who asked is no longer there: its questions go, and any hook still waiting gets a no.

        Subagents outlive the turn that launched them, so over says which ones are gone.
        The agent itself is "".
        """
        for tool_use_id in [id for id, danger in agent.dangers.items() if over(danger["subagent"])]:
            write_answer(agent.log, tool_use_id, False)
            del agent.dangers[tool_use_id]
        for calls in (agent.calls, agent.asked):
            for tool_use_id in [id for id, call in calls.items() if over(call["subagent"])]:
                del calls[tool_use_id]

    def _ask(self, agent: Agent, event: dict) -> None:
        """Note what Claude Code asks, under the id of its call, so that others do not hide it."""
        asked = {"subagent": event.get("subagent", ""), "tool": event.get("tool", ""), "detail": event.get("detail", "")}
        same = [id for id, call in agent.calls.items() if id not in agent.asked
                and (call["subagent"], call["tool"]) == (asked["subagent"], asked["tool"])]
        # The contents may differ, because another hook can change them on the way.
        same.sort(key=lambda id: agent.calls[id]["detail"] == asked["detail"])
        # Without its call, it lasts until the next event of any other.
        agent.asked[same[-1] if same else ""] = asked

    def _exited(self, agent: Agent, code: int) -> None:
        with self._lock:
            if agent.id in self.agents:
                self._release(agent)
                agent.state, agent.finished = EXITED, False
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
                for agent in self.agents.values():
                    try:
                        self._call(agent)
                    except Exception:
                        pass  # the window shows it anyway, and the logs must still be followed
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
        new, subagent, name = None, event.get("subagent", ""), event.get("event")
        if name in ("PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionDenied"):
            agent.asked.pop("", None)
        match name:
            case "PreToolUse":
                agent.calls[event.get("id", "")] = {"subagent": subagent, "tool": event["tool"], "detail": event["detail"]}
                if reason := critical_reason(event):
                    new = {"id": event.get("id", ""), "agent": agent.name, "subagent": subagent,
                           "detail": event["detail"], "why": reason}
                    agent.dangers[new["id"]] = new
                self._mailbox.put_line(agent.id, {
                    "agent": agent.name, "ts": event["ts"], "tool": event["tool"],
                    "detail": event["detail"][:300], "findings": event["findings"]})
            case "PostToolUse" | "PostToolUseFailure" | "PermissionDenied":
                for calls in (agent.dangers, agent.calls, agent.asked):
                    calls.pop(event.get("id", ""), None)
            case "PermissionRequest":
                self._ask(agent, event)
            case "Notification" if event.get("kind") == "permission_prompt" and not agent.asked:
                self._ask(agent, {})  # the request itself did not reach us
            case "UserPromptSubmit":  # also sent when a subagent reports back, with others still at work
                self._release(agent, lambda asker: not asker)
            case "Stop":
                running = event.get("running", [])
                self._release(agent, lambda asker: asker not in running)
            case "SubagentStop":
                self._release(agent, lambda asker: asker == subagent)
            case "Interrupt" | "SessionStart" | "SessionEnd":
                self._release(agent)
        # What was pending has its own place, so that its state does not outlive it.
        before = WORKING if agent.state in (WAITING, ASKING) else agent.state
        self._settle(agent, state_after(event, before))
        if name == "Stop":
            agent.finished = agent.state == IDLE and agent.id != self.viewed
        elif name == "Interrupt" or agent.state != IDLE:
            agent.finished = False
        self._changed(agent, new)
