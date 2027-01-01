"""Keeps track of the agents: starts them, hears what they do and passes on your answers."""

from __future__ import annotations

import base64
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import history, processes
from .agents import CLAUDE, KINDS, WATCHED, Local, Provider, custom, find, find_command, installed, named, notices_agents, shell, with_local_models
from .card import rows
from .channel import Refused
from .changes import Album, Changes
from .copies import is_there, main_of, make_copy, project_of, root_of, territory, why_no_copy
from .events import (
    ANSWERED, APART, APART_ANSWERED, ASKING, BEGIN, DECIDED, END, EXITED, FAILED, FINISHED, IDLE, LIMITS, NOT_WATCHED, OPEN, READY, RESUMED, STARTING, UNANSWERED, WAITING, WORKING,
    append, checked, conversation_after, critical_reason, default_log_dir, own_programs, state_after,
)
from .listener import Listener, Question
from .logs import delete_all, make_private, size, tidy
from .mailbox import MOST_LINES, Mailbox, Output
from .names import clean, readable, unique, visible
from .presence import away
from .rules import redact
from .saved import MAX_CONVERSATIONS, MOST_PLACES, Conversation, Saved, is_layout, is_setting
from .titles import Titles
from .usage import MODEL, merge, read_usage, save, spent, still_warned, to_warn, told, usage_path
from .yours import MOST_RULES, valid

if sys.platform == "win32":
    from .windows.pty_process import PtyProcess
else:
    from .pty_process import PtyProcess

SYSTEM = "Windows" if sys.platform == "win32" else "macOS"
# Seconds from launch without hearing from an agent until the window says it is not watched.
WATCH_TIMEOUT = 30
# In these states an agent takes what you write as a message, not as the answer to a question.
CAN_ENTER = (IDLE, WORKING, FAILED)
MOST_SENT = 50_000  # characters of a text that goes from one agent to another
PASTE_PAUSE = 0.3  # seconds from the text to its Enter
# Seconds until an agent that waits calls you, in case it stops waiting by itself, and
# between calls for the same reason while you have not looked at it.
CALL_DELAY, CALL_PAUSE = 1, 30
APART_DELAY = 5  # seconds without a tool or another request after which what works apart is over
RETRY_DELAY = 20  # the same for an error, in an agent that then tries again by itself
# What you press to answer when an agent asks in its terminal, whichever it is.
ANSWER_KEYS = frozenset({"\r", "\x1b", "\x03", *"123456789"})
# What an agent runs can also send events, so there is a limit to what is kept of one agent,
# and to how many times in some seconds it can call you about dangerous commands.
MOST_DANGERS, MOST_CALLS = 20, 500
MOST_ALARMS, ALARMS_PERIOD = 5, 10
# Seconds that a dangerous command waits here with the screen locked or off, if its agent can then
# ask by itself, which may reach your phone. And between looks at the screen.
AWAY_TIME, AWAY_PAUSE = 60, 3
TICK = 0.15
# A program that prints too much each time it repaints must not be asked for ever.
MOST_REPAINTS, REPAINTS_PERIOD = 3, 60


# What would put code of somebody else, or that of Briareo, in the programs of an agent.
PATH = os.environ.get("PATH", "")  # before the window adds its own to it
NOT_FOR_AGENTS = ("DYLD_", "PYTHON")


def agent_environment() -> dict[str, str]:
    """The environment for the agents.

    Apps opened from the Finder get a very short PATH, so we ask the user's shell for theirs.
    """
    env = {name: value for name, value in os.environ.items() if not name.startswith(NOT_FOR_AGENTS)}
    env |= {"TERM": "xterm-256color", "COLORTERM": "truecolor"}
    env.setdefault("LANG", "en_US.UTF-8")
    if sys.platform == "win32":
        # The apps get yours there. These are where the agents install themselves, which not always say it.
        env.pop("SHELL", None)  # of the terminal that opened Briareo, if any
        from .windows.processes import path_now

        more = (os.path.normpath(os.path.expanduser(one)) for one in ("~/.local/bin", "~/.opencode/bin", "~/AppData/Roaming/npm"))
        places = [place for part in (PATH, path_now()) for place in part.split(os.pathsep) if place]
        env["PATH"] = os.pathsep.join(dict.fromkeys([*places, *more]))
        return env
    mark = "__BRIAREO__"
    try:
        out = subprocess.run(
            [env.get("SHELL", "/bin/zsh"), "-ilc", f'printf "{mark}%s{mark}" "$PATH"'],
            capture_output=True, text=True, errors="surrogateescape", timeout=5, stdin=subprocess.DEVNULL, env=env,
        ).stdout
        if out.count(mark) == 2:
            env["PATH"] = out.split(mark)[1]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return env


def _same_file(one: str, other: str) -> bool:
    try:
        return os.path.samefile(one, other)
    except OSError:
        return False


def first_state(provider: Provider) -> str:
    """Of an agent that has just opened and can be watched."""
    return STARTING if provider.speaks_first else READY


def shown_path(folder: Path) -> str:
    """How a folder is shown in the window."""
    home = Path.home()
    if folder == home:
        return "~"
    return visible(f"~/{folder.relative_to(home)}" if folder.is_relative_to(home) else str(folder))


def default_name(folder: Path) -> str:
    """The name of its folder, or of the project if it is an isolated copy."""
    folder = project_of(folder) or folder
    return clean(folder.name) or clean(str(folder)) or "agent"


@dataclass
class Offer:
    """An agent that is closed, now or in an earlier run. Nothing is launched until you ask for it.

    It goes on with its conversation. If the agent is not watched Briareo does not know which
    one it was, and there is no session: the agent is opened again and you look for it there.
    """

    folder: Path
    session: str
    name: str
    provider: Provider = CLAUDE
    available: bool = True
    place: int = -1  # in the window, if you moved the agents
    named: bool = False  # whether you chose the name

    def look(self) -> Offer:
        """See whether the folder is there. A drive that does not answer can make this slow."""
        self.available = is_there(self.folder)
        return self


@dataclass
class Choice:
    """A folder to open. You say with which agent and, if another one is at work there, how."""

    folder: Path
    providers: list[Provider]  # those you can pick, apart from typing a command
    provider: Provider | None = None  # the one you picked
    error: str = ""  # what was wrong with the command you typed
    others: list[str] | None = None  # the names of the agents that are there, once there is a need to ask
    problem: str = ""  # why it cannot be an isolated copy, if it cannot
    root: str = ""  # the project it is in, which is what has a mode
    local: list[Local] | None = None  # with the models of this computer, once you have asked for them


class Agent:
    def __init__(self, folder: Path, log_dir: Path, session: str = "", copy: bool = False,
                 provider: Provider = CLAUDE) -> None:
        self.id = uuid.uuid4().hex[:8]
        self.provider = provider
        # What it is when no agent is open in it, if it is a terminal, and the last one that was.
        self.shell = None if provider.agent else provider
        self.inside: Provider | None = None
        self.folder = folder  # where it works
        self.territory = territory(folder)
        # Whether it will work in a new isolated copy of the folder, until it says where that is.
        self.copying = copy
        self.name = default_name(folder)
        self.named = False  # whether you chose the name
        self.titles = Titles()
        self.subject = ""  # what its conversation is about, if it says so
        self.place = -1  # where you put it in the window, or -1 if you did not
        self.mark = secrets.token_hex(16)  # what tells its processes from any other
        self.safe = False  # whether its commands can only write in the project. It lasts until it ends
        self.session = session  # the conversation it is in, once there is one to resume
        self.state = first_state(provider) if provider.watched else NOT_WATCHED if provider.agent else OPEN
        self.log = log_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{self.id}.jsonl"
        self.process: PtyProcess | None = None
        self.output = Output()
        self.repaints: list[float] = []  # when it was asked to repaint after skipping output
        self.size = (80, 24)
        self.tried = False  # an agent is launched once, whether that works or not
        self.launched: float | None = None
        self.writing = ""  # the line that you are writing to it, if it has not said anything yet
        self.over = False  # whether its turn has ended, though its subagents may still be at work
        # What went wrong, or that it ended: a title, what to do, and the button that opens it again.
        self.notice: dict[str, str] | None = None
        self.stale = False  # whether what is known of your computer may have to be looked at again
        # The dangerous commands that wait for you, by the id of the connection that asks. Only its
        # end, your answer or the end of the agent take one away: no event can.
        self.dangers: dict[str, dict] = {}
        self.questions: dict[str, Question] = {}
        self.alarms: list[float] = []  # when it last called you about them
        self.beneath = self.state  # what its state would be without them
        self.calls: dict[str, dict] = {}  # the tool calls that have not ended, by id
        self.asked: dict[str, dict] = {}  # those it is asking you about in the terminal
        # The same, until you press a key that answers. Events can say that a question is over
        # when it is not, and then an Enter of Briareo's would answer it.
        self.prompts: dict[str, None] = {}
        self.spent: dict | None = None  # what its conversation has cost, if it says so
        self.figures: dict = {}  # the last usage that it gave
        self.effort = ""  # how hard its model thinks, if it says so
        self.model, self.context = "", None  # which one it is and how full its context is, in percent
        self.finished = False  # its last turn ended and you have not seen it
        self.reason = ""  # why it waits for you, apart from the dangers: ASKING, FINISHED or nothing
        self.due: float | None = None  # when to call you about it, if that is still to be done
        self.apart: float | None = None  # when to take what works apart as over
        self.turn = ""  # the one that you asked for, if it says which
        self.asked_at = float("-inf")  # when it last asked something in the terminal, without its subagents
        self.answered: deque[str] = deque(maxlen=20)  # what its model has already answered there
        self.called: dict[str, float] = {}  # when it last did for each reason, since you looked
        self.changes: Changes | None = None  # what each of your messages has changed

    def describe(self) -> dict:
        state = FINISHED if self.finished and self.state == IDLE else self.state
        project = default_name(self.folder)
        return {"id": self.id, "name": self.name, "project": "" if self.name.startswith(project) else project, "provider": self.provider.name, "watched": self.provider.watched,
                "terminal": not self.provider.agent, "usage": self.provider.usage, "unsaid": not self.provider.tells_questions, "spent": self.spent,
                **(dict(effort=self.effort, model=self.model, context=self.context) if self.provider.watched and self.state not in (NOT_WATCHED, EXITED)
                   else dict(effort="", model="", context=None)),
                "folder": shown_path(self.folder), "state": state,
                "place": self.place, "copy": "new" if self.copying else "yes" if project_of(self.folder) else "",
                "mode": self.mode(), "notice": self.notice, "dangers": [danger | {"agent": self.name} for danger in self.dangers.values()]}

    def mode(self) -> str:
        """Nothing if it is not known, because whatever says so may not have reached the agent."""
        return "" if not self.provider.watched or self.state == NOT_WATCHED else "safe" if self.safe else "standard"

    def why_waiting(self) -> str:
        return ASKING if self.asked else FAILED if self.state == FAILED else FINISHED if self.finished and self.state == IDLE else ""


class Hub:
    """Everything the window needs: a snapshot when the page loads, then messages with each change.

    Every change to an agent and its message happen under the same lock as the snapshot, so
    a change is either in the snapshot or in a message that comes after it, never in both.
    Nothing done with that lock waits for the page or for a program.
    """

    def __init__(self, log_dir: Path, command: list[str] | None = None,
                 on_alarm: Callable[[int, dict | None], None] = lambda pending, new: None,
                 on_waiting: Callable[[str, str, str], None] = lambda agent, reason, id: None,
                 on_usage: Callable[[str, int, float], None] = lambda limit, level, resets: None,
                 on_busy: Callable[[bool], None] = lambda busy: None) -> None:
        self.log_dir, self.command = log_dir, command
        self.on_alarm, self.on_waiting, self.on_usage, self.on_busy = on_alarm, on_waiting, on_usage, on_busy
        self.viewed: frozenset[str] = frozenset()  # the agents you have in sight, as far as the page has said
        self.agents: dict[str, Agent] = {}
        self._mailbox = Mailbox(page=0)
        self._recent: dict[str, deque[dict]] = {}  # the last lines of the activity of each agent
        self._lock = threading.RLock()
        self._env: dict[str, str] | None = None
        self._gone: float | None = None  # since when you are not there, if a dangerous command waits
        self._looked_at = float("-inf")  # the screen
        self._looking = False  # for an agent that you may have just installed
        self._preparing = threading.Lock()  # to look at the shell and at the program one agent at a time
        self._asking_shell = threading.Lock()  # opening a folder needs the shell too, but not the program
        make_private(log_dir)
        tidy(log_dir)
        self._usage = read_usage(usage_path(log_dir))
        self._saved = Saved(log_dir)
        self._album = Album(log_dir / "changes")
        self.update: dict = {}  # what there is to say of a newer Briareo
        self.quiet = self._saved.quiet()  # whether warnings stay inside the window
        self.choices: dict[str, Choice] = {}
        self.offers: dict[str, Offer] = {}
        for found in self._saved.conversations():
            name = self._free(found.name or default_name(found.folder))
            # Until 1.1 it was not said, but those that you had not named had the name of the folder.
            yours = found.named if found.named is not None else not re.fullmatch(re.escape(default_name(found.folder)) + r"( \d+)?", name)
            self.offers[uuid.uuid4().hex[:8]] = Offer(found.folder, found.session, name, find(found.provider), place=found.place, named=yours).look()
        self._listener = Listener(log_dir / "channel", self._owner, self.hear, self._ended, self._cut, self._saved.yours)
        threading.Thread(target=self._tick, daemon=True).start()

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
            self.viewed = frozenset()  # until the new page says so
            for agent in self.agents.values():
                old, agent.output = agent.output, Output(agent.output.modes())
                old.close()
            for line in (line for lines in self._recent.values() for line in lines):  # the new page has not seen them
                self._mailbox.put_line(line["id"], line | {"old": True})
            return {"page": self._mailbox.page, "usage": self._usage, "offers": self._describe_offers(),
                    "choices": self._describe_choices(), "quiet": self.quiet, "settings": self._saved.settings(), "yours": self._saved.yours(),
                    "update": self.update, "layout": self._saved.layout(), "agents": [agent.describe() for agent in self.agents.values()]}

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
        self._note_activity({
            "id": agent.id, "agent": agent.name, "ts": time.time(), "tool": "", "findings": [],
            "detail": f"Briareo skipped {lost / 1e6:.1f} MB of terminal output: there was too much to show",
        })
        now = time.monotonic()
        agent.repaints = [at for at in agent.repaints if now - at < REPAINTS_PERIOD]
        if len(agent.repaints) < MOST_REPAINTS:
            agent.repaints.append(now)
            self._redraw(agent)

    def _note_activity(self, line: dict) -> None:
        self._recent.setdefault(line["id"], deque(maxlen=MOST_LINES)).append(line)
        self._mailbox.put_line(line["id"], line)

    def _redraw(self, agent: Agent) -> None:
        if agent.process:
            agent.process.redraw(*agent.size)
            with self._lock:  # the size may have changed meanwhile
                agent.process.resize(*agent.size)

    def add(self, folder: Path, session: str = "", name: str = "", copy: bool = False,
            provider: Provider = CLAUDE, place: int = -1, named: bool = False) -> Agent:
        agent = Agent(folder, self.log_dir, session, copy, provider)
        agent.place, agent.named = place, named
        agent.safe = self._is_safe(agent)
        agent.changes = Changes(self._album.place / agent.id, self._environment)
        with self._lock:
            agent.name = self._free(name or agent.name)
            self.agents[agent.id] = agent
            tidy(self.log_dir, [one.log for one in self.agents.values()])
            self.send("added", agent=agent.describe())
            if not provider.watched:
                self._save()  # no event will say that there is something to keep
        return agent

    def history(self) -> int:
        """How much the logs take, in bytes."""
        return size(self.log_dir)

    def stopped(self) -> list[dict]:
        """The dangerous commands of every agent and what you answered."""
        with self._lock:
            names = {agent.log.name: (agent.name, agent.folder) for agent in self.agents.values()}
        found = []
        for one in history.stopped(self.log_dir):
            name, folder = names.get(one["log"].name, ("", None))
            folder = Path(one["folder"]) if one["folder"] else folder
            found.append(history.shown(one, name or (default_name(folder) if folder else "Agent"), shown_path(folder) if folder else ""))
        return found

    def changes(self, agent_id: str) -> dict | None:
        """What each message to an agent has changed in its folder."""
        agent = self.agents.get(agent_id)
        return agent.changes.told() | {"name": agent.name, "folder": shown_path(agent.folder)} if agent else None

    def changed_lines(self, agent_id: str, key: object, number: object) -> dict | None:
        agent = self.agents.get(agent_id)
        return agent.changes.lines(key, number) if agent else None

    def mark_harmless(self, id: object, harmless: object) -> bool:
        return isinstance(id, str) and history.mark(self.log_dir, id, harmless is True)

    def delete_history(self) -> int:
        delete_all(self.log_dir)
        self._recent.clear()
        return self.history()

    def _is_safe(self, agent: Agent) -> bool:
        return agent.provider.can_be_safe and root_of(agent.folder) not in self._saved.standard()

    def set_safe(self, choice_id: str, safe: object) -> None:
        """Say how agents open from now on in the project of a folder that you are opening."""
        with self._lock:
            choice = self.choices.get(choice_id)
            if choice is None or not isinstance(safe, bool):
                return
            others = [one for one in self._saved.standard() if one != choice.root]
            self._saved.save_standard(others if safe else [*others, choice.root])
            self.send("choices", choices=self._describe_choices())

    def _free(self, name: str) -> str:
        """The name, changed if needed so that no two agents or offers look the same."""
        return unique(name, [one.name for one in (*self.agents.values(), *self.offers.values())])

    def open(self, folder: Path) -> None:
        """Ask with which agent to open a folder. It is asked every time."""
        found = installed(self._environment()) or installed(self._environment(again=True))
        choice = Choice(folder, found, root=root_of(folder))  # it can be slow
        with self._lock:
            self.choices[uuid.uuid4().hex[:8]] = choice
            self.send("choices", choices=self._describe_choices())

    def look_again(self, choice_id: str) -> None:
        """See whether there is an agent now, for who had none and has just installed one."""
        with self._lock:
            choice = self.choices.get(choice_id)
            if choice is None or choice.providers or self._looking:
                return
            self._looking = True  # one at a time, however many times you come back
        try:
            found = installed(self._environment(again=True))
        finally:
            self._looking = False
        with self._lock:
            if found and self.choices.get(choice_id) is choice:
                choice.providers = found
                self.send("choices", choices=self._describe_choices())

    def look_local(self, choice_id: str) -> None:
        """See which models there are in this computer. Only when you ask, so nobody else waits for it."""
        choice = self.choices.get(choice_id)
        if choice is None:
            return
        found = with_local_models(choice.providers)
        with self._lock:
            if self.choices.get(choice_id) is choice:
                choice.local = found
                self.send("choices", choices=self._describe_choices())

    def open_terminal(self) -> None:
        """A terminal in your home, as any other app would open it."""
        self.add(Path.home(), name="Terminal", provider=shell(self._environment()))

    def pick(self, choice_id: str, provider_id: str, command: str = "") -> None:
        """Open a folder with one of the agents on offer, or with the command you typed.

        If another agent could overwrite its work, or the other way round, it asks how first.
        """
        with self._lock:
            choice = self.choices.get(choice_id)
            if choice is None or choice.provider:
                return
            provider = next((one for one in (*choice.providers, *(choice.local or ())) if one.id == provider_id), None)
            if provider_id == "other":
                try:
                    provider = custom(command, self._env or {})
                    choice.error = ""
                except ValueError as error:
                    choice.error = str(error)
                    self.send("choices", choices=self._describe_choices())
            if provider_id == "terminal":
                provider = shell(self._env or {})
            if provider is None:
                return
            choice.provider = provider
            place = territory(choice.folder)
            # One that is making its copy is not going to work here. In a terminal the work is yours.
            others = [agent.name for agent in self.agents.values()
                      if provider.agent and agent.provider.agent and agent.state != EXITED and not agent.copying and agent.territory == place]
            if not others:
                del self.choices[choice_id]
                # First, so that the page has its list out of the way when the terminal comes.
                self.send("choices", choices=self._describe_choices())
                self.add(choice.folder, provider=provider)
                return
        problem = why_no_copy(choice.folder, self._environment())  # it can be slow
        with self._lock:
            choice.others, choice.problem = others, problem
            self.send("choices", choices=self._describe_choices())

    def choose(self, choice_id: str, how: str) -> None:
        """Open a folder as you said: in an isolated copy, in the same folder or, at any moment, not at all.

        If the copy fails, the agent says why and ends. It never goes on in the same folder.
        """
        with self._lock:
            choice = self.choices.get(choice_id)
            if choice is None or how not in ("copy", "same", "cancel"):
                return
            if how != "cancel" and choice.others is None or how == "copy" and choice.problem:
                return
            del self.choices[choice_id]
            if how != "cancel":
                self.add(choice.folder, copy=how == "copy", provider=choice.provider)
            self.send("choices", choices=self._describe_choices())

    def rename(self, agent_id: str, name: object) -> None:
        """Change the name of an agent. Without anything to show, it goes back to the one it would have by itself."""
        with self._lock:
            agent = self.agents.get(agent_id)
            if agent is None:
                return
            agent.named = bool(clean(name))
            agent.name = ""  # it does not get in its own way
            agent.name = self._free(clean(name) or agent.subject or default_name(agent.folder))
            self._save()
            self.send("agent", agent=agent.describe())

    def _printed(self, agent: Agent, data: bytes) -> None:
        agent.output.put(data)
        title = agent.titles.put(data)
        if title is None or not agent.provider.agent or (subject := clean(redact(agent.provider.subject(title)))) == agent.subject:
            return
        with self._lock:
            agent.subject = subject
            if agent.id in self.agents and not agent.named:
                agent.name = ""  # it does not get in its own way
                agent.name = self._free(subject or default_name(agent.folder))
                self._save()
                self.send("agent", agent=agent.describe())

    def resume(self, offer_id: str) -> None:
        """Take a conversation up again, in a new agent that is like any other."""
        offer = self.offers.get(offer_id)
        if offer is None:
            return
        offer.look()  # without the lock, so that no warning waits for it
        if not offer.provider.watched and not os.path.isabs(offer.provider.argv[0]):
            offer.provider = next((one for one in installed(self._environment()) if one.id == offer.provider.id), offer.provider)
        with self._lock:
            if offer_id not in self.offers:
                return  # taken or dismissed in the meantime
            if offer.available:
                del self.offers[offer_id]
                self.add(offer.folder, offer.session, offer.name, provider=offer.provider, place=offer.place, named=offer.named)
            self.send("offers", offers=self._describe_offers())

    def forget(self, offer_id: str) -> None:
        """Take one off the list. The agent still has the conversation."""
        with self._lock:
            if self.offers.pop(offer_id, None):
                self._save()
                self.send("offers", offers=self._describe_offers())

    def _offer(self, agent: Agent) -> None:
        """You are closing it, so that you can go back to it."""
        if not agent.session and (agent.shell or agent.provider.watched):
            return  # your terminal, or an agent in which nothing was written
        place = (agent.folder, agent.provider.id, agent.session)
        for id in [id for id, offer in self.offers.items() if (offer.folder, offer.provider.id, offer.session) == place]:
            del self.offers[id]
        self.offers[uuid.uuid4().hex[:8]] = Offer(agent.folder, agent.session, agent.name, agent.provider, place=agent.place, named=agent.named)
        for id in list(self.offers)[:-MAX_CONVERSATIONS]:
            del self.offers[id]
        self.send("offers", offers=self._describe_offers())

    def dismiss(self) -> None:
        """Forget all that is closed. The agents still have their conversations."""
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

    def settings(self) -> dict:
        return self._saved.settings()

    def set(self, name: str, value: object) -> None:
        """Change a setting, now and for next time."""
        with self._lock:
            if is_setting(name, value):
                self._saved.save_setting(name, value)
                self.send("settings", settings=self._saved.settings())

    def add_rule(self, text: object) -> str:
        """Ask you about this too, from the next command on. Returns why not, if it cannot be."""
        rule = valid(text)
        if not rule:
            return "Write at least two letters or numbers."
        with self._lock:
            rules = self._saved.yours()
            if rule.casefold() in (one.casefold() for one in rules):
                return "It is already in the list."
            if len(rules) >= MOST_RULES:
                return f"There is room for {MOST_RULES}. Remove one first."
            self._saved.save_yours([*rules, rule])
            self.send("yours", yours=self._saved.yours())
        return ""

    def remove_rule(self, rule: object) -> None:
        with self._lock:
            self._saved.save_yours([one for one in self._saved.yours() if one != rule])
            self.send("yours", yours=self._saved.yours())

    def _describe_offers(self) -> list[dict]:
        return [{"id": id, "name": offer.name, "folder": shown_path(offer.folder), "copy": bool(project_of(offer.folder)),
                 "provider": offer.provider.name, "talk": bool(offer.session),
                 "available": offer.available} for id, offer in self.offers.items()]

    def _describe_choices(self) -> list[dict]:
        return [{"id": id, "folder": shown_path(choice.folder), "others": choice.others, "problem": choice.problem,
                 "error": choice.error, "provider": choice.provider.name if choice.provider else "",
                 "providers": [{"id": one.id, "name": one.name, "watched": one.watched, "safe": one.can_be_safe} for one in choice.providers],
                 "can_be_local": any(one.id in KINDS for one in choice.providers),
                 "local": None if choice.local is None else [{"id": one.id, "agent": one.id.partition("@")[0], "model": clean(one.found.model), "note": one.note()} for one in choice.local],
                 # Only to who has none, because the others know already what an agent is.
                 "missing": [] if choice.providers else [{"id": one.id, "name": one.name, "about": one.about, "install": one.install} for one in WATCHED],
                 "safe": choice.root not in self._saved.standard(), "noticed": notices_agents(self._env or {})}
                for id, choice in self.choices.items()]

    def _save(self) -> None:
        """Keep what would be offered if Briareo ended now, however that happens.

        That is what was on the window: the offers not taken yet and all the agents,
        including those that ended on their own, because it may not have been your doing.
        """
        found = [*self.offers.values(), *(agent for agent in self.agents.values()
                                          if agent.session or not agent.shell and not agent.provider.watched)]
        # A command that you typed is not kept: whoever changed the file could choose what you open.
        found = {(one.folder, one.provider.id, one.session): Conversation(one.folder, one.session, one.name, one.provider.id, one.place, one.named)
                 for one in found if find(one.provider.id)}
        self._saved.save(list(found.values()))

    def arrange(self, layout: object, ids: object) -> None:
        """You have moved the agents of the window. The ids are those in sight and in their order, if you chose it."""
        if not is_layout(layout) or not isinstance(ids, list) or not all(isinstance(id, str) for id in ids):
            return
        with self._lock:
            for id, agent in self.agents.items():
                agent.place = ids.index(id) if id in ids[:MOST_PLACES] else -1
            self._saved.save_layout(layout)
            self._save()

    def tell_update(self, update: dict) -> None:
        with self._lock:
            self.update = update
            self.send("update", update=update)

    def _follow_place(self, agent: Agent, event: dict) -> None:
        """Learn where an isolated copy is, and notice if the agent goes into one or leaves it.

        An agent can leave its copy and go on in the project, and then the window must not say
        that it is isolated. The folder is also where its conversation can be resumed.
        """
        cwd = event.get("cwd")
        if event.get("subagent") or not isinstance(cwd, str) or not os.path.isabs(cwd):
            return
        place, copied = Path(cwd), project_of(agent.folder)
        entered = event.get("event") == "SessionStart" and project_of(place) and place != agent.folder
        left = copied and not place.is_relative_to(agent.folder)
        if not (agent.copying or entered or left) or not os.path.isdir(place):
            return
        # What the agent runs can also send this, so it only takes the agent to its own project
        # or to a copy of it.
        # The copy of one that was in another worktree is made in the main folder of the repository.
        if territory(main_of(project_of(place) or place)) != territory(main_of(copied or agent.folder)) or not is_there(place):
            if not left:
                return
            place = copied
        if agent.copying or place != agent.folder:
            agent.folder, agent.territory, agent.copying = place, territory(place), False
            self._save()
            self.send("agent", agent=agent.describe())

    def _follow_changes(self, agent: Agent, event: dict) -> None:
        if event.get("subagent"):
            return
        match event.get("event"):
            case "SessionStart":
                agent.changes.opened(agent.folder)
            case "UserPromptSubmit":
                agent.changes.asked(agent.folder, clean(event.get("prompt", "")))
            case "Stop":
                agent.changes.ended(not event.get("running"))
            case "StopFailure" | "Interrupt" | "SessionEnd":
                agent.changes.ended()

    def _follow_conversation(self, agent: Agent, event: dict) -> None:
        session = conversation_after(event, agent.session, agent.provider.valid_session)
        if session == agent.session:
            return
        agent.session, agent.spent = session, None
        taken = [id for id, offer in self.offers.items() if session and (offer.folder, offer.session) == (agent.folder, session)]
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
        if agent.copying and not agent.provider.copies and not self._copied(agent):
            return
        with self._preparing:
            env = self._environment()
            problem = None
            if not os.path.isdir(agent.folder):
                problem = "Its folder is not there any more. If you moved it, choose it again with New agent."
            elif self.command is None:
                problem = agent.provider.problem(env) or agent.provider.blinded(agent.folder, env)
        with self._lock:
            if agent.id not in self.agents:
                return  # closed in the meantime
            if problem:
                agent.stale = True  # you may install or update something before trying again
                self._exited(agent, 1, {"title": "Not started.", "text": problem, "button": "Try again"})
                return
            try:
                self._launch(agent, env)
            except OSError as error:  # such as a folder of yours that you cannot write in, or no terminals left
                agent.stale = True
                about = f" ({visible(str(error.filename))})" if error.filename else ""
                self._exited(agent, 1, {"title": "Not started.", "text": f"{SYSTEM} did not allow it: {error.strerror or error}{about}.", "button": "Try again"})

    def _launch(self, agent: Agent, env: dict[str, str]) -> None:
        with self._lock:
            # The name of the copy is only ours: nothing from you or from the folder is in it.
            copy = f"briareo-{agent.id}" if agent.copying else ""
            argv = self.command or agent.provider.launch(self._listener.address, agent.session, copy, agent.safe)
            # Found before entering the folder, which could have its own program with that name.
            program = find_command(argv[0], env)
            if not program:
                self._exited(agent, 1, {"title": "Not started.", "text": f"{agent.provider.name} was not found. Install it and open it again.", "button": "Try again"})
                agent.stale = True
                return
            agent.launched = time.monotonic()
            agent.process = PtyProcess(
                [*program, *argv[1:]], str(agent.folder), agent.provider.environment(self._listener.address, env), *agent.size,
                on_output=lambda data: self._printed(agent, data),
                on_exit=lambda code: self._exited(agent, code),
                # What you leave running from your own terminal is your business.
                mark=agent.mark if agent.provider.agent else "",
            )

    def _copied(self, agent: Agent) -> bool:
        """Make the isolated copy of an agent that cannot do it, and move the agent there."""
        if not os.path.isdir(agent.folder):
            return True  # which is what the window has to say
        try:
            place = make_copy(agent.folder, f"briareo-{agent.id}", self._environment())
        except ValueError as error:
            with self._lock:
                agent.copying = False
                self._exited(agent, 1, {"title": "No isolated copy.", "text": str(error), "button": "Open without a copy"})
            return False
        with self._lock:
            agent.folder, agent.territory, agent.copying = place, territory(place), False
            if agent.id in self.agents:
                self._save()
                self.send("agent", agent=agent.describe())
        return True

    def _environment(self, again: bool = False) -> dict[str, str]:
        """It can take seconds the first time, so never ask for it with the lock of the agents.

        It is kept, unless what you have just installed could be in a new place.
        """
        with self._asking_shell:
            if self._env is None or again:
                self._env = agent_environment()
            return self._env

    def write(self, agent_id: str, text: str) -> None:
        agent = self.agents.get(agent_id)
        if agent and agent.process:
            agent.process.write(text.encode())
            if agent.state == READY:
                self._first_message(agent, text)
            if agent.prompts and (text in ANSWER_KEYS or text in agent.provider.answers):
                with self._lock:
                    agent.prompts.pop(next(iter(agent.prompts), None), None)
            if agent.asked and text in agent.provider.answers:
                self._answered(agent)

    def _first_message(self, agent: Agent, text: str) -> None:
        """From your first message on, one that said nothing until then has to be heard like any other."""
        with self._lock:
            pasted = text.startswith("\x1b[200~") or len(text) > 1 and text[0] != "\x1b"
            if text == "\r":
                # Its own orders and the options of its menus are not a message.
                line, agent.writing = agent.writing.strip(), ""
                if line and line[0] not in "/!" and not (len(line) == 1 and line.isdigit()) and agent.state == READY:
                    agent.launched = time.monotonic()
                    self._settle(agent, STARTING)
                    self._changed(agent)
            elif text in ("\x7f", "\x08"):
                agent.writing = agent.writing[:-1]
            elif text in ("\x15", "\x03", "\x1b"):
                agent.writing = ""
            elif pasted or text.isprintable():
                agent.writing = (agent.writing + text.removeprefix("\x1b[200~").removesuffix("\x1b[201~"))[:200]

    def quote(self, agent_id: str, text: str) -> str:
        """What another agent would get if you sent it this text of yours."""
        agent = self.agents.get(agent_id)
        # It never starts with the text itself: in some agents a first "!" or "/" is an order.
        return f"From {agent.name} ({agent.provider.name}):\n\n{readable(text)}" if agent else ""

    def hand_over(self, from_id: str, to_id: str, text: str, note: str = "") -> str:
        """Send a text of one agent to another, as if you pasted it. Returns why not, if it cannot be.

        Enter is only pressed if Briareo knows that it will not answer a question by doing so.
        """
        whole = "\n\n".join(filter(None, (self.quote(from_id, text), readable(note))))
        with self._lock:
            agent = self.agents.get(to_id)
            if from_id not in self.agents or agent is None or to_id == from_id or not agent.provider.agent:
                return "That agent is no longer there."
            if agent.process is None or agent.state == EXITED:
                return f"{agent.name} is not running."
            if not readable(text):
                return "There is nothing to send."
            if len(whole) > MOST_SENT:
                return f"That is too long. The most is {MOST_SENT} characters."
            if agent.dangers or agent.asked:
                return f"{agent.name} is waiting for your answer. Answer it first."
            can_enter = CAN_ENTER if agent.provider.tells_questions else (WORKING,)
            enter = agent.provider.watched and agent.state in can_enter and not agent.prompts
            process = agent.process
        process.write(b"\x1b[200~" + whole.encode() + b"\x1b[201~")
        if agent.state == READY:
            self._first_message(agent, whole)
        if enter:
            time.sleep(PASTE_PAUSE)  # together with the text it would be one more line of it
            with self._lock:
                enter = not agent.dangers and not agent.asked and not agent.prompts and agent.state in can_enter
        # If its shell is who reads, it would run the text: the agent is no longer there, or never was.
        if enter and not (agent.shell and process.at_the_shell()):
            process.write(b"\r")
        return ""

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

    def look(self, agent_ids: list[str]) -> None:
        """You have these agents in sight, or none. It only says what not to call you about."""
        with self._lock:
            self.viewed = frozenset(agent_ids)
            for agent in [self.agents[id] for id in agent_ids if id in self.agents]:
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

    def decide(self, agent_id: str, danger_id: str, allow: bool) -> None:
        with self._lock:
            agent = self.agents.get(agent_id)
            if agent is None or danger_id not in agent.dangers:
                return
            danger = agent.dangers.pop(danger_id)
            agent.questions.pop(danger_id).answer(allow)
            self._settle(agent, agent.beneath)
            self._changed(agent)
        # With the command, because the call of a skill has no id and what an agent runs could repeat one.
        self._keep(agent, {"event": DECIDED, "id": danger["call"], "subagent": danger["subagent"], "detail": danger["detail"],
                           "why": danger["why"], "answer": "allow" if allow else "deny",
                           "waited": round(time.monotonic() - danger["since"], 1), "ts": time.time()})

    def close(self, agent_id: str, keep: bool = True) -> PtyProcess | None:
        """Stop an agent. It is kept in the list of what is closed, unless something else takes its place."""
        with self._lock:
            agent = self.agents.pop(agent_id, None)
            self._recent.pop(agent_id, None)
            if agent is None:
                return
            if keep:
                self._offer(agent)
            self._save()
            self._refuse(agent)
            agent.changes.close()
            agent.output.close()
            if agent.process:
                agent.process.terminate()
            self.send("removed", id=agent_id)
            self.on_alarm(self.pending(), None)
            return agent.process

    def close_all(self) -> None:
        """Briareo is quitting, which is not the same as you closing each agent."""
        with self._lock:
            self._saved.close()
        for process in [self.close(agent_id, keep=False) for agent_id in list(self.agents)]:
            if process:
                process.wait_closed()
        self._listener.close()
        self._album.close()

    def show(self, agent_id: str) -> None:
        """Bring an agent to the front of the window, if it is still there."""
        with self._lock:
            if agent_id in self.agents:
                self.send("show", id=agent_id)

    def pending(self) -> int:
        return sum(len(agent.dangers) for agent in self.agents.values())

    def running(self) -> int:
        with self._lock:
            return sum(agent.process is not None and agent.state != EXITED for agent in self.agents.values())

    def _changed(self, agent: Agent, new: dict | None = None) -> None:
        self.send("agent", agent=agent.describe())
        if new:
            now = time.monotonic()
            agent.alarms = [at for at in agent.alarms if now - at < ALARMS_PERIOD]
            if len(agent.alarms) < MOST_ALARMS:
                agent.alarms.append(now)
            else:
                new = None  # it is in the window, and there have just been others
        self.on_alarm(self.pending(), new)
        if (reason := agent.why_waiting()) != agent.reason:
            agent.reason, agent.due = reason, None
            if reason and agent.id not in self.viewed:
                agent.due = max(time.monotonic() + (RETRY_DELAY if reason == FAILED and agent.provider.retries else CALL_DELAY), agent.called.get(reason, float("-inf")) + CALL_PAUSE)

    def _call(self, agent: Agent) -> None:
        """Say once that an agent waits for you, but never over a dangerous command."""
        if agent.due is None or time.monotonic() < agent.due or self.pending():
            return
        agent.due, agent.called[agent.reason] = None, time.monotonic()
        self.on_waiting(agent.name, agent.reason, agent.id)

    def _settle(self, agent: Agent, state: str) -> None:
        """Set the state, unless something still needs an answer. A danger goes first."""
        agent.beneath = WORKING if state in (WAITING, ASKING) else state
        agent.state = WAITING if agent.dangers else ASKING if agent.asked else state

    def _release(self, agent: Agent, over: Callable[[str], bool] = lambda subagent: True) -> None:
        """Who asked in the terminal is no longer there, and its questions go.

        Subagents outlive the turn that launched them, so over says which ones are gone.
        The agent itself is "". The dangers stay: they go when their hook does.
        """
        for calls in (agent.calls, agent.asked):
            for tool_use_id in [id for id, call in calls.items() if over(call["subagent"])]:
                del calls[tool_use_id]

    def _refuse(self, agent: Agent) -> None:
        """The agent is no longer there. Whatever of it still waits gets a no."""
        self._release(agent)
        agent.dangers.clear()
        agent.prompts.clear()
        for question in agent.questions.values():
            question.answer(False)
        agent.questions.clear()

    def _prompted(self, agent: Agent, id: str, asked: dict) -> None:
        """The agent asks this in its terminal."""
        agent.asked[id] = asked
        if not asked["subagent"]:
            agent.asked_at = time.monotonic()
        if asked["tool"] not in ("AskUserQuestion", "question"):  # they approve nothing
            agent.prompts[id] = None
        for kept in (agent.asked, agent.prompts):
            if len(kept) > MOST_CALLS:
                del kept[next(iter(kept))]

    def _ask(self, agent: Agent, event: dict) -> None:
        """Note what the agent asks, under the id of its call, so that others do not hide it."""
        asked = {"subagent": event.get("subagent", ""), "tool": event.get("tool", ""), "detail": event.get("detail", "")}
        if id := event.get("id"):  # not every agent says which call it is about
            self._prompted(agent, id, agent.calls.get(id) or asked)
            return
        if asked["tool"] and asked in agent.asked.values():
            return  # known already, because its hook gave up waiting for you
        same = [id for id, call in agent.calls.items() if id not in agent.asked
                and (call["subagent"], call["tool"]) == (asked["subagent"], asked["tool"])]
        # The contents may differ, because another hook can change them on the way.
        same.sort(key=lambda id: agent.calls[id]["detail"] == asked["detail"])
        # Without its call, it lasts until the next event of any other.
        self._prompted(agent, same[-1] if same else "", asked)

    def _farewell(self, agent: Agent, code: int) -> dict[str, str]:
        """What to say of an agent that is no longer running."""
        name = agent.provider.name
        if agent.shell:
            return {"title": "Ended.", "text": "This terminal is closed.", "button": "Open again"}
        if agent.copying and code:
            return {"title": "No isolated copy.", "button": "Open without a copy",
                    "text": f"{name} could not make it, and says why in the terminal. If it is because you have not "
                            "trusted this folder yet, open it without a copy, accept, and then ask for the copy."}
        text = "Its conversation is kept, and opening it again goes on with it." if agent.session else ""
        if code:
            text = f"It ended with code {code}. If it says why, it is in the terminal. {text}".strip()
            return {"title": f"{name} closed unexpectedly.", "text": text, "button": "Open again"}
        return {"title": f"{name} has ended.", "text": text, "button": "Open again"}

    def reopen(self, agent_id: str) -> None:
        """Put a new agent in the place of one that ended, with the same conversation if there was one."""
        with self._lock:
            old = self.agents.get(agent_id)
            if old is None or old.state != EXITED:
                return
            if old.stale:
                self._env = None
            self.close(agent_id, keep=False)
            # Without its copy if that is what failed. One that never got to run keeps asking for it.
            copy = old.copying and old.process is None
            self.add(old.folder, "" if old.shell else old.session, old.name, copy, old.shell or old.provider, named=old.named)
            self._save()

    def _exited(self, agent: Agent, code: int, notice: dict[str, str] | None = None) -> None:
        with self._lock:
            if agent.id in self.agents:
                self._refuse(agent)
                agent.notice = notice or self._farewell(agent, code)
                agent.state, agent.finished = EXITED, False
                self._changed(agent)

    def _owner(self, line: list[processes.Process]) -> str | None:
        """The agent that a process descends from, given the process and its ancestors."""
        with self._lock:
            running = [agent for agent in self.agents.values() if agent.process and agent.state != EXITED]
            return next((agent.id for one in line for agent in running if agent.process.holds(one)), None)

    def hear(self, agent_id: str, event: object, question: Question) -> bool:
        """Something that descends from an agent says what happens in it. Returns whether you are asked.

        It is usually its hook, but whatever the agent runs can say it too. So no event can
        approve anything nor take a danger away, and what is said of one agent stays in it.
        Raises Refused if it is not taken, and then its hook does not let anything run.
        """
        with self._lock:
            agent = self.agents.get(agent_id)
            if agent is None or not agent.provider.watched and not agent.shell:
                raise Refused("Briareo does not watch this agent.")
            try:
                event = checked(event) | {"ts": time.time()}
            except ValueError as error:
                self._lose(agent)
                raise Refused(f"Briareo could not understand it: {error}.") from None
            if event["event"] in (BEGIN, END) and not self._is_its_shell(agent, question.asker):
                raise Refused("Only the terminal can say this.")
            if event["event"] == LIMITS:
                self._note_limits(agent, event)
                return False
            critical = bool(critical_reason(event)) and event["event"] == "PreToolUse"
            if critical and len(agent.dangers) >= MOST_DANGERS:
                raise Refused("Too many commands of this agent are already waiting for your answer.")
            # Whatever goes wrong with this event, the next ones must still be heard.
            try:
                self._handle(agent, event, question)
            except Exception:
                self._lose(agent, agent.dangers.get(question.id))
            if critical and question.id not in agent.dangers:
                raise Refused("Briareo could not ask you about it.")
        self._keep(agent, event)
        return critical

    def _lose(self, agent: Agent, new: dict | None = None) -> None:
        """Something of an agent has not been understood, so until its next event little is known of it."""
        if agent.provider.watched and agent.state not in (NOT_WATCHED, EXITED):
            self._settle(agent, NOT_WATCHED)
            self._changed(agent, new)

    def _keep(self, agent: Agent, event: dict) -> None:
        try:
            append(agent.log, {name: value for name, value in event.items() if name not in ("card", "prompt")})
        except OSError:
            pass  # without a record, but it has been heard

    def _is_its_shell(self, agent: Agent, asker: list[processes.Process]) -> bool:
        """Whether what asks was run by the shell of the terminal itself, and not by a program in it."""
        if agent.shell is None or agent.process is None or agent.process.root not in asker:
            return False
        if not any(_same_file(processes.program(asker[0]), one) for one in own_programs()):
            return False
        between = {processes.program(one) for one in asker[1:asker.index(agent.process.root)]}
        # The shell copies itself to run some things.
        return between <= {processes.program(agent.process.root), *own_programs()[1:]}

    def _ended(self, agent_id: str, question: Question, event: object) -> None:
        """Who asked about a danger no longer waits. It may say why before it goes."""
        with self._lock:
            agent = self.agents.get(agent_id)
            danger = agent.dangers.pop(question.id, None) if agent else None
            if danger is None:
                return  # you had answered, or the agent ended
            del agent.questions[question.id]
            try:
                event = checked(event) | {"ts": time.time(), "id": danger["call"]}
            except ValueError:
                event = None
            if event and event["event"] == UNANSWERED:
                # An answer here would reach nobody, and the agent asks by itself instead.
                self._prompted(agent, danger["call"], agent.calls.get(danger["call"]) or {
                    "subagent": danger["subagent"], "tool": "", "detail": danger["detail"]})
            self._settle(agent, agent.beneath)
            self._changed(agent)
        if event:
            self._keep(agent, event)

    def _cut(self) -> None:
        """Somebody removed the way in. It is back, but what happened meanwhile is not known."""
        with self._lock:
            for agent in self.agents.values():
                self._lose(agent)

    def _note_limits(self, agent: Agent, event: dict) -> None:
        if agent.provider.usage != "plan":
            return
        effort = event.get("effort", "")
        effort = effort if re.fullmatch("[a-z]*", effort) else agent.effort
        model = model if MODEL.fullmatch(model := event.get("model", "")) else ""
        now = effort, model, event.get("context")
        if now != (agent.effort, agent.model, agent.context):
            agent.effort, agent.model, agent.context = now
            self._changed(agent)
        figures = told(event.get("limits", {}), time.time())
        merged = merge(self._usage, figures, agent.figures, time.time())
        agent.figures |= figures
        if merged != self._usage:
            self._usage = merged
            self.send("usage", usage=merged)
            try:
                save(usage_path(self.log_dir), merged)
            except OSError:
                pass  # it will be said again

    def _hand_back(self) -> None:
        """If you are not there, let the agents that can ask by themselves do it."""
        now = time.monotonic()
        if now - self._looked_at < AWAY_PAUSE:
            return
        self._looked_at = now
        if not self.pending() or not away():
            self._gone = None
            return
        self._gone = self._gone or now
        with self._lock:
            for agent in self.agents.values():
                for id, danger in agent.dangers.items():
                    # What has no call comes from a skill, and nobody would ask about it.
                    if agent.provider.asks_too and danger["call"] and now - max(self._gone, danger["since"]) >= AWAY_TIME:
                        agent.questions[id].leave()

    def _tick(self) -> None:
        """What depends on the time and not on an event."""
        while True:
            try:
                self._hand_back()
            except Exception:
                pass  # it waits a little longer
            with self._lock:
                for agent in self.agents.values():
                    if (agent.state == STARTING and agent.launched is not None
                            and time.monotonic() - agent.launched > WATCH_TIMEOUT):
                        self._settle(agent, NOT_WATCHED)
                        self._changed(agent)
                    # A tool can start before its request is taken as answered, and it takes what it takes.
                    if (agent.apart is not None and time.monotonic() > agent.apart and agent.state not in (WAITING, ASKING)
                            and all(call["subagent"] for call in agent.calls.values())):
                        agent.apart = None
                        if agent.state == WORKING:
                            self._handle(agent, {"event": "Stop", "ts": time.time()}, None)
                    try:
                        self._call(agent)
                    except Exception:
                        pass  # the window shows it anyway, and the rest must go on
                try:
                    self._warn_of_usage()
                    self.on_busy(self._saved.settings()["awake"] and any(agent.state == WORKING for agent in self.agents.values()))
                except Exception:
                    pass  # the same
            time.sleep(TICK)

    def _warn_of_usage(self) -> None:
        """Say once that little is left of a limit, but never over a dangerous command."""
        if self.pending() or not self._saved.settings()["warn_usage"]:
            return
        if (warned := still_warned(self._saved.warned(), self._usage)) != self._saved.warned():
            self._saved.save_warned(warned)
        for limit, level, resets in to_warn(self._usage, self._saved.warned(), time.time()):
            self._saved.save_warned(self._saved.warned() | {limit: [level, resets]})
            self.on_usage(limit, level, resets)

    def _follow_terminal(self, agent: Agent, event: dict, question: Question) -> bool:
        """Notice the agent that you open in a terminal. Returns whether the event is still to be handled."""
        name = event.get("event")
        if agent.state == EXITED:
            return False
        if name == BEGIN and (provider := named(event.get("provider"))):
            self._refuse(agent)
            agent.provider, agent.notice = provider, None
            agent.inside = provider
            agent.session, agent.launched = "", time.monotonic()
            self._settle(agent, first_state(provider) if provider.watched and event.get("watched") is True else NOT_WATCHED)
            agent.writing, agent.over, agent.subject, agent.effort, agent.figures = "", False, "", "", {}
            agent.model, agent.context = "", None
            agent.changes.forget()
            if event.get("told") is True and agent.state == READY:
                self._settle(agent, STARTING)
            cwd = event.get("cwd")
            if isinstance(cwd, str) and os.path.isabs(cwd) and os.path.isdir(cwd):
                agent.folder, agent.territory = Path(cwd), territory(Path(cwd))
                if not agent.named:
                    agent.name = ""  # it does not get in its own way
                    agent.name = self._free(default_name(agent.folder))
            agent.safe = question.safe = event.get("watched") is True and event.get("safe") is not False and self._is_safe(agent)
        elif name == END and agent.provider.agent:
            self._refuse(agent)
            agent.provider, agent.session, agent.finished, agent.notice = agent.shell, "", False, None
            if agent.subject and not agent.named:
                agent.name = ""
                agent.name = self._free(default_name(agent.folder))
            agent.subject = ""
            self._settle(agent, OPEN)
        elif agent.provider.watched:
            return name not in (BEGIN, END)
        elif agent.inside and agent.inside.watched and name in ("UserPromptSubmit", "PreToolUse"):
            agent.provider = agent.inside  # it was only suspended, and it is back
            return True
        else:
            return False
        self._save()
        self._changed(agent)
        return False

    def _shown(self, agent: Agent, event: dict) -> dict:
        """What the card says of a dangerous command. Without all of it, it cannot be taken as whole."""
        card = event.get("card") or {"parts": [[event["detail"], False]], "cut": 0, "unsandboxed": False, "folder": ""}
        place = card["folder"] or event.get("cwd")  # a command can run in another folder
        return {"rows": rows(card), "lines": sum(part.count("\n") for part, _ in card["parts"]) + 1, "cut": card["cut"],
                "unsandboxed": card["unsandboxed"], "safe": agent.safe, "folder": shown_path(Path(place) if place else agent.folder)}

    def _handle(self, agent: Agent, event: dict, question: Question) -> None:
        if agent.shell and not self._follow_terminal(agent, event, question) or agent.state == EXITED:
            return
        new, subagent, name = None, event.get("subagent", ""), event.get("event")
        if name == "PreToolUse" and (reason := critical_reason(event)):
            # Before anything else, so that nothing can get in its way.
            new = {"id": question.id, "call": event.get("id", ""), "of": agent.id, "agent": agent.name, "subagent": subagent,
                   "detail": event["detail"], "why": reason, "since": time.monotonic(), **self._shown(agent, event)}
            agent.dangers[question.id], agent.questions[question.id] = new, question
        if name == "UserPromptSubmit":
            agent.turn = event.get("turn", "")
        if name in (APART, APART_ANSWERED) and event.get("turn", "") != agent.turn:
            return  # not what you asked for: Codex has others that work for it, like the one that reviews its permissions
        if name == APART and (event.get("id") in agent.answered or not subagent and any(not call["subagent"] for call in agent.asked.values())
                              and time.monotonic() - agent.asked_at < 2):
            return  # nobody waits for the one that says it, so it can come late: after its answer, or after what its tool asks you
        if name == APART:
            self._release(agent, lambda asker: not asker)  # it only asks again once its tools have ended
        if name in (APART_ANSWERED, RESUMED, "StopFailure") and event.get("id"):
            agent.answered.append(event["id"])
        if not subagent and name != RESUMED:
            agent.apart = time.monotonic() + APART_DELAY if name == APART_ANSWERED else None
        self._follow_place(agent, event)
        self._follow_conversation(agent, event)
        self._follow_changes(agent, event)
        if name in ("PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionDenied"):
            agent.asked.pop("", None)
        match name:
            case "PreToolUse":
                agent.calls[event.get("id", "")] = {"subagent": subagent, "tool": event["tool"], "detail": event["detail"]}
                if len(agent.calls) > MOST_CALLS:
                    del agent.calls[next(iter(agent.calls))]
                self._note_activity({
                    "id": agent.id, "agent": agent.name, "ts": event["ts"], "tool": event["tool"],
                    "detail": event["detail"][:300], "findings": event["findings"]})
            case "PostToolUse" | "PostToolUseFailure" | "PermissionDenied":
                for calls in (agent.calls, agent.asked):
                    calls.pop(event.get("id", ""), None)
            case "Usage":
                if agent.provider.valid_session(event.get("session")) in ("", agent.session):
                    agent.spent = spent(event) or agent.spent
            case x if x == ANSWERED:
                agent.asked.pop(event.get("id", ""), None)
            case "PermissionRequest":
                self._ask(agent, event)
            case "Notification" if event.get("kind") == "permission_prompt" and not agent.asked:
                self._ask(agent, {})  # the request itself did not reach us
            case "UserPromptSubmit":  # also sent when a subagent reports back, with others still at work
                self._release(agent, lambda asker: not asker)
            case "Stop":
                running = event.get("running", [])
                self._release(agent, lambda asker: asker not in running)
            case "StopFailure" if not subagent:
                self._release(agent, lambda asker: not asker)
                agent.notice = {"title": f"{agent.provider.name} stopped because of an error.",
                                "text": agent.provider.failure(event.get("error", "")) or visible(event.get("detail", ""))}
            case "SubagentStop":
                self._release(agent, lambda asker: asker == subagent)
            case "Interrupt" | "SessionStart" | "SessionEnd" | "Unwatched":
                self._release(agent)
        # What was pending has its own place, so that its state does not outlive it.
        before = agent.beneath
        after = state_after(event, before)
        if name in ("Stop", "Interrupt") and not subagent:
            agent.over = True
        elif not subagent and name != "SubagentStop":
            agent.over = False
        elif name == "SubagentStop" and agent.over and not agent.provider.subagents_wake:
            after = IDLE
        self._settle(agent, after)
        if agent.state != FAILED:
            agent.notice = None
        if name == "Stop":
            agent.finished = agent.state == IDLE and agent.id not in self.viewed
        elif name == "Interrupt" or agent.state != IDLE:
            agent.finished = False
        self._changed(agent, new)
