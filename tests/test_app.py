import asyncio

from briareo.app import Console
from briareo.events import EXITED, append, build_event
from briareo.pty_session import PtySession
from briareo.terminal import key_bytes


def text(agent):
    return "\n".join(agent.session.screen.display)


async def until(condition, timeout=5):
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.02)


def test_secuencias_que_pyte_no_entiende():
    session = PtySession(["true"], "/")
    for chunk in (b"\x1b[>4;2m\x1b[?u\x1b[4:0mho", b"la\x1b[", b"38:2::255:0:0mX"):
        session.feed(chunk)
    assert session.screen.display[0].startswith("holaX")
    assert not session.screen.buffer[0][0].underscore
    assert session.screen.buffer[0][4].fg == "ff0000"


def test_teclas():
    assert key_bytes("up", None) == b"\x1b[A"
    assert key_bytes("up", None, True) == b"\x1bOA"
    assert key_bytes("ctrl+c", "\x03") == b"\x03"
    assert key_bytes("ñ", "ñ") == "ñ".encode()


async def test_dos_agentes(tmp_path):
    app = Console([tmp_path, tmp_path], tmp_path / "log", ["sh"])
    async with app.run_test(size=(110, 35)) as pilot:
        first, second = app.agents
        assert app.active is second
        await pilot.press(*"echo $((40+2))", "enter")
        await until(lambda: "42" in text(second))
        assert "42" not in text(first)

        await pilot.press("ctrl+b", "1")
        assert app.active is first
        await pilot.press("ctrl+c", "ctrl+q")
        assert app.is_running

        append(first.log, build_event({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                       "tool_input": {"command": "echo [/x] | rm -rf ~"}}))
        await until(lambda: first.alerts == 1)

        await pilot.press("ctrl+c", *"exit 3", "enter")
        await until(lambda: first.state == EXITED)
        assert first.session.exit_code == 3

        await pilot.press("ctrl+b", "x")
        await until(lambda: app.agents == [second])
        await pilot.press("ctrl+b", "q")
    await asyncio.sleep(0)
