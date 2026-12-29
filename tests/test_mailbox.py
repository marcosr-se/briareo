import threading
import time

from briareo import mailbox as mailbox_module
from briareo.mailbox import MOST_LINES, MOST_OUTPUT, PIECE, PLAIN, Mailbox, Output


def agent(id, state):
    return {"kind": "agent", "agent": {"id": id, "state": state}}


def line(number):
    return {"agent": "a", "ts": number, "tool": "Bash", "detail": str(number), "findings": []}


def test_only_the_latest_of_each_agent_is_delivered():
    mailbox = Mailbox(1)
    mailbox.put({"kind": "added", "agent": {"id": "a"}})
    mailbox.put(agent("a", "needs you"))
    mailbox.put(agent("b", "idle"))
    for _ in range(10_000):
        mailbox.put(agent("a", "working"))
    assert mailbox.take(0) == [{"kind": "added", "agent": {"id": "a"}}, agent("b", "idle"), agent("a", "working")]
    assert mailbox.take(0) == []


def test_nothing_about_an_agent_comes_after_its_removal():
    mailbox = Mailbox(1)
    mailbox.put({"kind": "added", "agent": {"id": "a"}})
    mailbox.put(agent("a", "needs you"))
    mailbox.put({"kind": "removed", "id": "a"})
    assert mailbox.take(0) == [{"kind": "removed", "id": "a"}]


def test_a_noisy_agent_only_loses_its_own_activity():
    mailbox = Mailbox(1)
    mailbox.put_line("quiet", line(0))
    for number in range(1, MOST_LINES + 11):
        mailbox.put_line("noisy", line(number))
    mailbox.put(agent("quiet", "needs you"))
    change, activity = mailbox.take(0)
    assert change == agent("quiet", "needs you")
    details = [one["detail"] for one in activity["lines"]]
    assert details[0] == "0" and details[-1] == str(MOST_LINES + 10)
    assert details[1].startswith("10 earlier actions") and len(details) == MOST_LINES + 1


def collect(output):
    pieces = []
    while piece := output.take(0):
        pieces.append(piece)
    return pieces


def test_output_that_fits_arrives_as_it_was():
    output = Output()
    data = "ñandú █ \x1b[32mok\r\n".encode() * 20_000
    for start in range(0, len(data), 1024):
        output.put(data[start:start + 1024])
    pieces = collect(output)
    assert b"".join(pieces) == data and max(map(len, pieces)) <= PIECE
    assert output.lost() == 0


def test_what_is_drawn_in_several_writes_arrives_together(monkeypatch):
    monkeypatch.setattr(mailbox_module, "GATHER", 0.5)
    output = Output()
    threading.Timer(0.1, output.put, [b"one "]).start()
    threading.Timer(0.2, output.put, [b"two"]).start()
    assert output.take(5) == b"one two"


def test_a_whole_piece_does_not_wait_for_more(monkeypatch):
    monkeypatch.setattr(mailbox_module, "GATHER", 60)
    output = Output()
    output.put(b"x" * (PIECE + 1))
    assert len(output.take(5)) == PIECE


def test_the_oldest_output_goes_and_the_rest_starts_clean():
    output = Output()
    output.put(b"\x1b[?2004h\x1b[?25l\x1b[?1049h\x1b[?1049l")
    text = "\x1b[38;2;1;2;3mñ█".encode()
    for _ in range(3 * MOST_OUTPUT // (len(text) * 1000)):
        output.put(text * 1000)
        assert len(output._data) <= MOST_OUTPUT
    output.put(b"THE END")
    data = b"".join(collect(output))
    modes = b"\x1b[?2004h\x1b[?25l\x1b[?1049l"
    assert data.startswith(PLAIN + modes + b"\r\n[Briareo skipped some output here]\r\n" + text)
    assert data.endswith(text + b"THE END") and data.count(b"skipped") == 1
    assert output.lost() > MOST_OUTPUT and output.lost() == 0


def test_the_loss_is_told_when_the_output_stops():
    output = Output()
    output.put(b"x" * (MOST_OUTPUT + 1))
    assert output.lost() == 0  # there is still something to show
    shown = b"".join(collect(output)).count(b"x")
    assert 0 < shown < MOST_OUTPUT and output.lost() == MOST_OUTPUT + 1 - shown


def test_closing_lets_go_whoever_waits():
    for box in (Mailbox(1), Output()):
        waiting = threading.Thread(target=box.take, args=(30,), daemon=True)
        waiting.start()
        time.sleep(0.05)
        box.close()
        waiting.join(5)
        assert not waiting.is_alive()


def test_a_new_terminal_is_as_the_one_before():
    old = Output()
    old.put(b"a\x1b[?2004;1006h\x1b[?1049h\x1b[?20")
    assert old.take(0)
    old.put(b"26hb\x1b[?1049l")  # cut in two, and in the middle of a drawing
    new = Output(old.modes())
    assert new.take(0) == b"\x1b[?2004h\x1b[?1006h\x1b[?1049l" and new.modes() == old.modes()
    assert Output(Output().modes()).take(0) == b""
