"""La consola: lista de agentes, terminal activa y registro de actividad."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from rich.markup import escape
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import ContentSwitcher, Input, Label, RichLog, Static

from .coloso import ALERT, WATCHING
from .events import (
    EXITED, IDLE, WAITING, WORKING, LogReader, settings_for, state_after, update_dangers,
)
from .pty_session import PtySession
from .rules import CRITICAL
from .terminal import Terminal

DOTS = {WORKING: "[#2BD46F]●[/]", WAITING: "[#FFB454]◆[/]", IDLE: "[#6B7F78]○[/]", EXITED: "[#6B7F78]×[/]"}
HELP = "ctrl+b y luego:  c nuevo   n/p cambiar   1-9 ir a   l registro   x cerrar   q salir"


def notify_mac(title: str, message: str) -> None:
    """Notificación del sistema. Los textos van como argumentos, nunca como código."""
    if sys.platform != "darwin":
        return
    script = "on run argv\ndisplay notification (item 2 of argv) with title (item 1 of argv)\nend run"
    subprocess.Popen(["/usr/bin/osascript", "-e", script, title, message], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Agent:
    def __init__(self, cwd: Path, log_dir: Path, command: list[str] | None = None) -> None:
        self.id = "a" + uuid.uuid4().hex[:8]
        self.cwd = cwd
        self.state = IDLE
        self.alerts = 0
        self.dangers: dict[str, str] = {}
        self.log = log_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{self.id}.jsonl"
        self.reader = LogReader(self.log)
        argv = command or ["claude", "--settings", settings_for(self.log)]
        self.session = PtySession(argv, str(cwd))

    @property
    def name(self) -> str:
        return self.cwd.name or str(self.cwd)


class AskFolder(ModalScreen[Path | None]):
    BINDINGS = [("escape", "dismiss(None)", "Cancelar")]

    def __init__(self, initial: Path) -> None:
        super().__init__()
        self.initial = initial

    def compose(self) -> ComposeResult:
        with Vertical(id="ask"):
            yield Label("¿En qué carpeta trabaja el nuevo agente?")
            yield Input(str(self.initial))
            yield Label("", id="error")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        path = Path(event.value).expanduser()
        if path.is_dir():
            self.dismiss(path.resolve())
        else:
            self.query_one("#error", Label).update("Esa carpeta no existe.")


class Console(App):
    CSS = """
    Screen { background: #0B1311; color: #D6E2DD; }
    #side { width: 28; border-right: solid #1E2F2A; padding: 0 1; }
    #coloso { height: 10; margin: 1 0; }
    #danger { color: #FFB454; margin-bottom: 1; display: none; }
    #title { color: #2BD46F; text-style: bold; margin-bottom: 1; }
    #main { width: 1fr; }
    #terms { height: 1fr; }
    #log { height: 10; border-top: solid #1E2F2A; background: #0B1311; }
    #help { height: 1; color: #6B7F78; }
    AskFolder { align: center middle; }
    #ask { width: 70; height: auto; padding: 1 2; background: #12201C; border: round #2BD46F; }
    #error { color: #FF6B6B; }
    """
    TITLE = "Briareo"
    ENABLE_COMMAND_PALETTE = False
    # Sin esto, ctrl+q cerraría la consola en vez de llegar al agente.
    BINDINGS = [Binding("ctrl+q", "noop", show=False)]

    def __init__(self, folders: list[Path], log_dir: Path, command: list[str] | None = None) -> None:
        super().__init__()
        self.folders, self.log_dir, self.command = folders, log_dir, command
        self.agents: list[Agent] = []
        self.active: Agent | None = None

    def compose(self) -> ComposeResult:
        with Horizontal():
            with Vertical(id="side"):
                yield Static(WATCHING, id="coloso")
                yield Static(id="danger", markup=False)
                yield Static("briareo", id="title")
                yield Static(id="list")
            with Vertical(id="main"):
                yield ContentSwitcher(id="terms")
                yield RichLog(id="log", wrap=True, markup=True, min_width=0, max_lines=2000)
        yield Static(HELP, id="help")

    async def on_mount(self) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.query_one("#log").can_focus = False
        self.set_tab_title("Briareo")
        for folder in self.folders:
            await self.add_agent(folder)
        self.set_interval(0.3, self.poll)

    async def add_agent(self, folder: Path) -> None:
        agent = Agent(folder, self.log_dir, self.command)
        terminal = Terminal(agent.session, id=agent.id)
        agent.session.on_output = terminal.refresh
        agent.session.on_exit = lambda: self.agent_exited(agent)
        self.agents.append(agent)
        await self.query_one("#terms").mount(terminal)
        agent.session.start()
        self.show(agent)

    def show(self, agent: Agent) -> None:
        self.active = agent
        self.query_one("#terms", ContentSwitcher).current = agent.id
        self.query_one(f"#{agent.id}").focus()
        self.refresh_list()

    def refresh_list(self) -> None:
        lines = []
        for number, agent in enumerate(self.agents, 1):
            name = escape(agent.name[:18])
            name = f"[bold]{name}[/]" if agent is self.active else name
            alerts = f" [#FF6B6B]!{agent.alerts}[/]" if agent.alerts else ""
            lines.append(f"{DOTS[agent.state]} {number} {name}{alerts}\n    [#6B7F78]{agent.state}[/]")
        self.query_one("#list", Static).update("\n".join(lines) or "ctrl+b c para empezar")

    def refresh_coloso(self) -> None:
        """Verde mientras vigila; con una cabeza naranja si hay algo crítico pendiente."""
        pending = [(agent, why) for agent in self.agents for why in agent.dangers.values()]
        danger = self.query_one("#danger", Static)
        danger.display = bool(pending)
        if pending:
            agent, why = pending[0]
            more = f" (+{len(pending) - 1})" if len(pending) > 1 else ""
            danger.update(f"⚠ {agent.name}{more}: {why}")
        self.query_one("#coloso", Static).update(ALERT if pending else WATCHING)
        self.set_tab_title("⚠ Briareo" if pending else "Briareo")

    def set_tab_title(self, title: str) -> None:
        if self._driver and not self.is_headless:
            self._driver.write(f"\x1b]0;{title}\x07")

    def agent_exited(self, agent: Agent) -> None:
        agent.state = EXITED
        agent.dangers.clear()
        self.refresh_list()
        self.refresh_coloso()

    def poll(self) -> None:
        changed = False
        for agent in self.agents:
            for event in agent.reader.read_new():
                changed = True
                before = agent.state
                if agent.session.alive:
                    agent.state = state_after(event, before)
                    if update_dangers(event, agent.dangers):
                        self.warn(agent)
                if agent.state == WAITING != before and agent is not self.active:
                    self.notify(f"{agent.name} necesita tu permiso", markup=False)
                    self.bell()
                if event.get("event") == "PreToolUse":
                    self.write_event(agent, event)
        if changed:
            self.refresh_list()
            self.refresh_coloso()

    def warn(self, agent: Agent) -> None:
        self.bell()
        why = next(reversed(agent.dangers.values()))
        notify_mac(f"{agent.name} quiere ejecutar algo peligroso", why)

    def write_event(self, agent: Agent, event: dict) -> None:
        log = self.query_one("#log", RichLog)
        clock = time.strftime("%H:%M:%S", time.localtime(event["ts"]))
        detail = escape(" ".join(event["detail"].split())[:200])
        log.write(f"[#6B7F78]{clock}[/] [bold]{escape(agent.name)}[/] {escape(event['tool'])}  {detail}")
        findings = event["findings"]
        agent.alerts += bool(findings)
        for finding in findings:
            color = "#FF6B6B" if finding["level"] == CRITICAL else "#FFB454"
            log.write(f"   [{color}]▲ {finding['rule']}[/] {escape(finding['why'])}")

    async def on_terminal_command(self, message: Terminal.Command) -> None:
        key = message.key
        if key == "c":
            start = self.active.cwd if self.active else Path.cwd()
            self.push_screen(AskFolder(start), self.folder_chosen)
        elif key in ("n", "p") and self.active:
            step = 1 if key == "n" else -1
            index = self.agents.index(self.active) + step
            self.show(self.agents[index % len(self.agents)])
        elif key.isdigit() and 0 < int(key) <= len(self.agents):
            self.show(self.agents[int(key) - 1])
        elif key == "l":
            log = self.query_one("#log")
            log.display = not log.display
        elif key == "x" and self.active:
            await self.close_active()
        elif key == "q":
            self.exit()

    async def folder_chosen(self, folder: Path | None) -> None:
        if folder:
            await self.add_agent(folder)
        elif not self.agents:
            self.exit()

    async def close_active(self) -> None:
        agent = self.active
        agent.session.terminate()
        self.agents.remove(agent)
        await self.query_one(f"#{agent.id}").remove()
        self.active = None
        self.refresh_coloso()
        if self.agents:
            self.show(self.agents[0])
        else:
            self.refresh_list()
            self.push_screen(AskFolder(agent.cwd), self.folder_chosen)

    def action_noop(self) -> None:
        if self.active:
            self.active.session.write(b"\x11")

    def on_unmount(self) -> None:
        self.set_tab_title("")
        for agent in self.agents:
            agent.session.terminate()


def default_log_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(base) / "briareo"
