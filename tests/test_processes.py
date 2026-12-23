import os
import socket
import subprocess
import sys

from briareo import processes
from briareo.processes import Process, find, lineage, program, speaker


def test_a_process_is_known_by_its_number_and_when_it_started():
    me = find(os.getpid())
    assert me and Process.read(str(me)) == me and find(1 << 30) is None
    line = lineage(me)
    assert line[:2] == [me, find(os.getppid())]
    # The same number, but it was given to another one.
    assert lineage(Process(me.pid, me.started - 1)) == [] == lineage(None)
    assert os.path.samefile(program(me), subprocess.run(
        ["/bin/ps", "-o", "comm=", "-p", str(me.pid)], capture_output=True, text=True).stdout.strip())


def test_what_is_left_by_its_parent_no_longer_descends_from_it():
    code = """if True:
        import os, sys, time
        from briareo.processes import find, lineage
        above = find(os.getppid())
        print(above in lineage(find(os.getpid())))
        sys.stdout.flush()
        if os.fork():
            os._exit(0)
        while os.getppid() != 1:
            time.sleep(0.01)
        print(above in lineage(find(os.getpid())))"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=10)
    assert done.stdout.split() == ["True", "False"]


def test_the_speaker_is_who_holds_the_other_end_and_not_who_opened_it():
    ours, theirs = socket.socketpair()
    code = "import socket,sys; s=socket.socket(fileno=int(sys.argv[1])); s.send(b'x'); sys.stdin.read()"
    assert speaker(ours) == find(os.getpid())
    child = subprocess.Popen([sys.executable, "-c", code, str(theirs.fileno())], pass_fds=[theirs.fileno()], stdin=subprocess.PIPE)
    ours.recv(1)
    assert speaker(ours) == find(child.pid)
    child.communicate()
    assert speaker(ours) is None  # it is no longer there, whatever its number is now
    theirs.close()
    assert speaker(ours) is None


def test_a_parent_that_ends_while_it_is_looked_at_is_not_believed(monkeypatch):
    child, other = Process(10, 5), Process(9, 9)
    looks = {10: [(child, 9), (child, 1)], 9: [(other, 1)]}  # its parent ended, and that number is now of another one
    monkeypatch.setattr(processes, "_look", lambda pid: looks[pid].pop(0))
    assert lineage(child) == [child]
