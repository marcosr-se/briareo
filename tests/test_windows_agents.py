"""Briareo and an agent on Windows, from the window to the hook and back. The other systems skip it."""

import json
import os
import subprocess
import sys
import time

import pytest

if sys.platform != "win32":
    pytest.skip("only for Windows", allow_module_level=True)

from briareo.agents import custom, installed, shell
from briareo.agents.base import find_command, find_program
from briareo.agents.claude import CLAUDE, ClaudeCode, settings_for
from briareo.agents.opencode import OPENCODE
from briareo.copies import make_copy, why_no_copy
from briareo.events import IDLE, WAITING, WORKING
from briareo.hub import Hub

PYTHON = sys._base_executable
# It does with its hooks what Claude Code does with them.
AGENT = r"""
import json, subprocess, sys
settings = json.loads(sys.argv[sys.argv.index("--settings") + 1])
def tell(name, **more):
    hook = settings["hooks"][name][0]["hooks"][0]
    done = subprocess.run([hook["command"], *hook["args"]], input=json.dumps({"hook_event_name": name, "cwd": ".", **more}, ensure_ascii=False).encode(), capture_output=True)
    return done.stdout.decode() or done.stderr.decode()
tell("SessionStart", source="startup", session_id="11111111-2222-3333-4444-555555555555")
print("ready", flush=True)
for number, line in enumerate(sys.stdin):
    tool, _, command = line.strip().partition(" ")
    said = tell("PreToolUse", tool_name=tool, tool_use_id=str(number), tool_input={"command": command})
    said = json.loads(said)["hookSpecificOutput"]["permissionDecision"] if said else "nothing"
    tell("PostToolUse", tool_name=tool, tool_use_id=str(number))
    print("SAID", said, flush=True)
"""


def until(condition, timeout=20):
    end = time.monotonic() + timeout
    while not (found := condition()):
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)
    return found


@pytest.fixture
def hub(tmp_path):
    hub = Hub(tmp_path / "state")
    yield hub
    hub.close_all()


@pytest.fixture
def agent(hub, tmp_path):
    folder = tmp_path / "a project ñ"
    folder.mkdir()
    (tmp_path / "agent.py").write_text(AGENT, "utf-8")

    class Pretended(ClaudeCode):
        def problem(self, env):
            return None

        def launch(self, *args, **more):
            return [PYTHON, "-X", "utf8", str(tmp_path / "agent.py"), *super().launch(*args, **more)[1:]]

    agent = hub.add(folder, provider=Pretended("claude", "Claude Code", ("claude",)))
    agent.text = ""
    put = agent.output.put
    agent.output.put = lambda data: (setattr(agent, "text", agent.text + data.decode("utf-8", "replace")), put(data))[1]
    hub.start(agent.id, 100, 30)
    if "\x1b[c" in agent.text:
        hub.write(agent.id, "\x1b[?1;2c")
    until(lambda: agent.state == IDLE)
    until(lambda: "ready" in agent.text)
    return agent


@pytest.mark.parametrize("allow, answer", [(True, "allow"), (False, "deny")])
@pytest.mark.parametrize("command", ["PowerShell Remove-Item -Recurse $env:USERPROFILE\\Documents", "Bash rm -rf ~ # ñ"])
def test_your_answer_reaches_the_agent(hub, agent, command, allow, answer):
    hub.write(agent.id, "PowerShell Get-ChildItem\r")
    until(lambda: "SAID nothing" in agent.text)
    hub.write(agent.id, f"{command}\r")
    until(lambda: agent.state == WAITING)
    (danger,) = agent.dangers.values()
    assert "".join(part for part, _ in danger["rows"][0]["parts"]) == command.partition(" ")[2]
    hub.decide(agent.id, danger["id"], allow)
    try:
        until(lambda: f"SAID {answer}" in agent.text, 8)
    except AssertionError:
        raise AssertionError(repr((agent.state, agent.text[-900:], agent.log.read_text("utf-8")[-700:])))
    until(lambda: agent.state == WORKING)
    assert hub.running() == 1


def test_the_figures_of_the_usage_arrive_through_any_shell(hub, agent, tmp_path):
    settings = json.loads(settings_for("4.1:briareo-none"))
    assert "sandbox" not in settings and not CLAUDE.can_be_safe
    command, said = settings["statusLine"]["command"], json.dumps({"rate_limits": {}})
    git = "C:\\Program Files\\Git\\bin\\bash.exe"
    for one in (["powershell", "-NoProfile", "-Command", command], [git, "-c", command]):
        done = subprocess.run(one, input=said, capture_output=True, text=True)
        assert (done.returncode, done.stderr) == (0, ""), (one, done)


def test_finds_the_real_program_and_never_a_script(tmp_path):
    npm, real = tmp_path / "npm", tmp_path / "npm" / "node_modules" / "x" / "bin"
    real.mkdir(parents=True)
    (real / "tool.exe").touch()
    (npm / "tool.cmd").write_text('@ECHO off\r\n"%dp0%\\node_modules\\x\\bin\\tool.exe"   %*\r\n')
    (npm / "other.cmd").write_text("@echo off\r\nnode x.js %*\r\n")
    env = {"PATH": f".;{npm}"}
    assert os.path.samefile(find_program("tool", env), real / "tool.exe")
    (npm / "script.cmd").write_text('@ECHO off\r\nendLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\\node_modules\\x\\it.js" %*\r\n')
    (npm / "node_modules" / "x" / "it.js").touch()
    (npm / "node.exe").touch()
    assert [os.path.basename(one) for one in find_command("script", env)] == ["node.exe", "it.js"]
    assert find_program("other", env) is None and find_program("missing", env) is None
    provider = custom(f'"{PYTHON}" -c "print(1)" C:\\a\\b', {})
    assert provider.argv == (PYTHON, "-c", "print(1)", "C:\\a\\b")


def test_what_is_not_installed_says_so(tmp_path):
    env = {"PATH": str(tmp_path)}
    assert "not found" in CLAUDE.problem(env) and "not found" in OPENCODE.problem(env)
    assert installed(env) == [] and "claude.ai/install.ps1" in CLAUDE.install


def test_your_own_terminal(hub, tmp_path):
    hub._env = None
    env = hub._environment()
    terminal = hub.add(tmp_path, name="Terminal", provider=shell(env))
    assert os.path.basename(terminal.provider.argv[0]).lower() in ("pwsh.exe", "powershell.exe")
    hub.start(terminal.id, 100, 30)
    time.sleep(1)
    hub.write(terminal.id, "\x1b[?1;2c")
    hub.write(terminal.id, "echo hi > it.txt; exit 3\r")
    until(lambda: terminal.state == "exited", 40)
    assert (tmp_path / "it.txt").exists()


def test_an_isolated_copy(tmp_path):
    project = tmp_path / "project"
    env = dict(os.environ)
    git = lambda *args: subprocess.run(["git", "-C", str(project), "-c", "user.name=a", "-c", "user.email=a@example.com", *args], check=True, capture_output=True)
    project.mkdir()
    git("init", "-b", "main")
    assert "no commits" in why_no_copy(project, env)
    (project / "a.txt").write_text("a")
    git("add", ".")
    git("commit", "-m", "one")
    assert why_no_copy(project, env) == ""
    copy = make_copy(project, "briareo-1", env)
    assert (copy / "a.txt").read_text() == "a" and copy.parent.name == "worktrees"


def test_the_settings_of_opencode_are_right_for_windows(tmp_path):
    env = OPENCODE.environment("4.1:briareo-x", {})
    (plugin,) = json.loads(env["OPENCODE_CONFIG_CONTENT"])["plugins"]
    assert os.path.isdir(plugin["package"]) and plugin["options"]["hook"][0] == sys.executable


def a_program(place):
    """One that leaves a witness when it runs, to put where it should not be found."""
    import shutil
    shutil.copy(os.path.join(os.environ["SystemRoot"], "System32", "whoami.exe"), place)


def test_the_programs_of_the_folder_are_never_the_ones_that_run(tmp_path, monkeypatch):
    for name in ("git.exe", "claude.exe", "opencode.exe", "powershell.exe", "bash.exe", "node.exe"):
        a_program(tmp_path / name)
    monkeypatch.chdir(tmp_path)
    nothing = {"PATH": ".;;" + str(tmp_path / "nothing"), "SystemRoot": os.environ["SystemRoot"]}
    assert why_no_copy(tmp_path, nothing) == "this folder is not in a git repository"
    (tmp_path / ".git").mkdir()
    assert why_no_copy(tmp_path, nothing) == "git was not found"
    assert "not found" in CLAUDE.problem(nothing) and "not found" in OPENCODE.problem(nothing)
    assert os.path.dirname(shell(nothing).argv[0]) != str(tmp_path)


@pytest.mark.parametrize("place", ["cmd", "mingw64\\bin"])
def test_your_status_line_runs_as_claude_does(tmp_path, monkeypatch, place):
    from briareo.usage import own_status_line

    (tmp_path / "settings.json").write_text(json.dumps({"statusLine": {"type": "command", "command": "cat | tr a-z A-Z; planted"}}))
    (tmp_path / "planted.bat").write_text("@echo it was run> ran.txt")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("PATH", f"C:\\Program Files\\Git\\{place};{os.environ['PATH']}")
    monkeypatch.chdir(tmp_path)
    assert own_status_line("hello ñ").startswith("HELLO")
    assert not (tmp_path / "ran.txt").exists()


def test_a_copy_is_not_made_through_a_junction(tmp_path):
    project, elsewhere = tmp_path / "project", tmp_path / "elsewhere"
    project.mkdir()
    elsewhere.mkdir()
    for args in (["init"], ["-c", "user.name=a", "-c", "user.email=a@example.com", "commit", "--allow-empty", "-m", "one"]):
        subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(project / ".briareo"), str(elsewhere)], check=True, capture_output=True)
    with pytest.raises(ValueError, match="link"):
        make_copy(project, "briareo-1", dict(os.environ))
    assert list(elsewhere.iterdir()) == []
