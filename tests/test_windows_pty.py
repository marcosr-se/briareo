"""The terminals on Windows, with real programs. The other systems skip it."""

import json
import os
import re
import subprocess
import sys
import time

import pytest

if sys.platform != "win32":
    pytest.skip("only for Windows", allow_module_level=True)

from briareo.processes import find, lineage
from briareo.windows import pty_process
from briareo.windows.processes import end as end_process
from briareo.windows.pty_process import PtyProcess

# The Python of a virtual environment only starts another one, which would be one process more.
PYTHON = sys._base_executable
ENV = {name: os.environ[name] for name in ("SystemRoot", "PATH", "TEMP")}


class Terminal:
    def __init__(self, code, cwd, *args, env=ENV, argv=None):
        self.said, self.code = b"", None
        self.process = PtyProcess(argv or [PYTHON, "-X", "utf8", "-c", code, *args], str(cwd), env, 80, 24, self._hear, self._end, "m1")

    def _hear(self, data):
        self.said += data
        if b"\x1b[c" in data:  # the console asks which terminal it is in, and the page answers
            self.process.write(b"\x1b[?1;2c")

    def _end(self, code):
        self.code = code

    @property
    def text(self):
        return re.sub(r"\x1b(\[[0-9;?]*[a-zA-Z]|\][^\x07\x1b]*(\x07|\x1b\\))", "", self.said.decode("utf-8", "replace"))

    def wait(self, find_it, most=15):
        end = time.monotonic() + most
        while not find_it(self) and time.monotonic() < end:
            time.sleep(0.02)
        assert find_it(self), (self.text, self.code)


@pytest.fixture
def terminal(tmp_path):
    made = []

    def make(code="", *args, cwd=tmp_path, **more):
        made.append(Terminal(code, cwd, *args, **more))
        return made[-1]
    yield make
    for one in made:
        one.process.terminate()
    for one in made:
        one.process.wait_closed()


def test_runs_where_and_with_what_it_is_told(terminal, tmp_path):
    folder = tmp_path / "with space ñ"
    folder.mkdir()
    args = ["a b", 'say "hi"', "back\\", "%PATH%", "^&|", ""]
    it = terminal("import json, os, sys; open('it', 'w', encoding='utf-8').write(json.dumps([os.getcwd(), sys.argv[1:], os.environ.get('MINE'),"
                  "'HOME_OF_TESTS' in os.environ, os.environ['BRIAREO_AGENT'], sys.stdin.isatty(), sys.stdout.isatty()])); print('ñ 😀 end'); sys.exit(7)",
                  *args, cwd=folder, env=ENV | {"MINE": "é=1"})
    it.wait(lambda one: one.code is not None)
    said = json.loads((folder / "it").read_text("utf-8"))
    assert os.path.samefile(said[0], folder) and said[1:] == [args, "é=1", False, "m1", True, True]
    assert it.code == 7 and "ñ 😀 end" in it.text


def test_you_can_type_and_change_the_size(terminal):
    it = terminal("import os\nwhile True:\n    said = input('> ')\n    print('got', said, os.get_terminal_size())")
    it.wait(lambda one: "> " in one.text)
    it.process.resize(100, 30)
    it.process.write("hola ñ\r".encode())
    it.wait(lambda one: "got hola ñ" in one.text and "columns=100, lines=30" in one.text)
    assert it.process.root == find(it.process.pid) and it.code is None


def test_a_lot_of_output_arrives_whole(terminal):
    it = terminal("for one in range(20000): print(f'line {one}')")
    it.wait(lambda one: one.code == 0, 40)
    assert "line 19999" in it.text


@pytest.mark.parametrize("stubborn", [False, True])
def test_closing_leaves_nothing_behind(terminal, tmp_path, stubborn, monkeypatch):
    monkeypatch.setattr(pty_process, "GRACE", 0.7)
    deaf = "import ctypes; ctypes.WinDLL('kernel32').SetConsoleCtrlHandler(None, True); " if stubborn else ""
    child = "import time; time.sleep(60)"
    # One in the same console, one without any and one whose parent has already ended.
    between = f"import subprocess, sys; print(subprocess.Popen([sys.executable, '-c', {child!r}], creationflags=8).pid)"
    it = terminal(f"{deaf}import subprocess, sys, time\n"
                  f"found = [subprocess.Popen([sys.executable, '-c', {child!r}], creationflags=flags).pid for flags in (0, 8, 0x200)]\n"
                  f"found.append(int(subprocess.run([sys.executable, '-c', {between!r}], capture_output=True, text=True).stdout))\n"
                  "open('pids', 'w').write(' '.join(map(str, found))); print('ready'); time.sleep(60)")
    it.wait(lambda one: "ready" in one.text)
    pids = [int(one) for one in (tmp_path / "pids").read_text().split()]
    assert all(find(pid) for pid in pids) and not it.process.at_the_shell()
    start = time.monotonic()
    it.process.terminate()
    assert time.monotonic() - start < 0.3  # it does not wait
    it.process.wait_closed()
    assert [find(pid) for pid in (*pids, it.process.pid)] == [None] * 5
    it.wait(lambda one: one.code is not None, 3)
    it.process.write(b"x")
    it.process.resize(10, 10)


def test_nothing_is_left_if_briareo_is_killed(tmp_path):
    code = ("import os, sys, time; from briareo.windows.pty_process import PtyProcess\n"
            "it = PtyProcess([sys.argv[1], '-c', 'import time; time.sleep(60)'], '.', dict(os.environ), 80, 24, lambda data: None, lambda code: None)\n"
            "print(it.pid, flush=True); time.sleep(60)")
    briareo = subprocess.Popen([sys.executable, "-c", code, PYTHON], stdout=subprocess.PIPE, text=True, cwd=tmp_path)
    pid = int(briareo.stdout.readline())
    assert find(pid)
    # The one of a virtual environment only starts the real one, which is its child.
    for one in reversed(lineage(find(pid))[1:]):
        if briareo.pid in [above.pid for above in lineage(one)]:
            end_process(one.pid, one.started)
    end = time.monotonic() + 8
    while find(pid) and time.monotonic() < end:
        time.sleep(0.05)
    assert find(pid) is None


def test_what_cannot_start_says_so(tmp_path):
    for argv, folder in (([str(tmp_path / "no.exe")], tmp_path), ([PYTHON], tmp_path / "no"), ([str(tmp_path / "x.cmd"), "a&b"], tmp_path)):
        with pytest.raises(OSError):
            PtyProcess(argv, str(folder), ENV, 80, 24, print, print)


def test_a_shell_with_nothing_running(terminal):
    it = terminal(argv=[os.path.join(os.environ["SystemRoot"], "System32", "cmd.exe"), "/d", "/q"])
    it.wait(lambda one: ">" in one.text)
    assert it.process.at_the_shell()
    it.process.write(b"exit 3\r")
    it.wait(lambda one: one.code == 3)
