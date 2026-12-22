import os
import threading
import time

from briareo.pty_process import PtyProcess


def test_closing_frees_whoever_writes_to_a_program_that_does_not_read():
    ready = threading.Event()
    program = "trap '' HUP; stty raw -echo; echo ready; exec sleep 8"
    process = PtyProcess(["sh", "-c", program], "/", dict(os.environ), 80, 24,
                         on_output=lambda data: ready.set(), on_exit=lambda code: None)
    assert ready.wait(5)
    writing = threading.Thread(target=process.write, args=(b"x" * 200_000,), daemon=True)
    writing.start()
    time.sleep(0.3)
    assert writing.is_alive()
    process.terminate()
    writing.join(3)
    assert not writing.is_alive()


def test_a_long_text_arrives_whole():
    output, ended = [], threading.Event()
    program = "stty raw -echo; echo ready; head -c 100000 | cksum"
    process = PtyProcess(["sh", "-c", program], "/", dict(os.environ), 80, 24,
                         on_output=output.append, on_exit=lambda code: ended.set())
    while not output:
        time.sleep(0.01)
    process.write(b"0123456789" * 10_000)
    assert ended.wait(10)
    assert b" 100000" in b"".join(output)
