import os
import shlex
import subprocess
import sys
import time

import pytest

from briareo import changes
from briareo.changes import Album, Changes

ENV = {**({"PATH": "/usr/bin:/bin"} if sys.platform != "win32" else os.environ), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


def git(folder, *args):
    return subprocess.run(["git", "-C", folder, "-c", "user.name=a", "-c", "user.email=a@example.com", *args],
                          check=True, capture_output=True, env=ENV).stdout.decode().strip()


@pytest.fixture
def project(tmp_path):
    project = tmp_path / "project"
    (project / "sub").mkdir(parents=True)
    git(project, "init", "-b", "main")
    git(project, "config", "core.autocrlf", "false")
    for name in ("a.txt", "b.txt", "sub/c.txt"):
        (project / name).write_bytes(b"one\ntwo\nthree\n")
    git(project, "add", ".")
    git(project, "commit", "-m", "one")
    return project


class Look:
    """The changes of a folder since now, without waiting for any thread."""

    def __init__(self, folder, place):
        self.it = Changes(place, lambda: ENV)
        self.it._open(folder, 0)

    def __call__(self, number=0):
        said = self.it.told()
        assert not said["problem"]
        return {one["path"]: (one["kind"], one["lines"]) for one in said["messages"][number]["files"]}

    def lines(self, name, number=0):
        message = self.it.told()["messages"][number]
        return self.it.lines(message["key"], [one["path"] for one in message["files"]].index(name))

    def added(self, name):
        return [line["text"] for line in self.lines(name)["lines"] if line["kind"] == "added"]


@pytest.fixture
def look(tmp_path):
    count = iter(range(100))
    return lambda folder: Look(folder, tmp_path / "state" / str(next(count)))


def test_says_what_has_changed(project, look):
    seen, inside = look(project), look(project / "sub")
    assert seen() == {}
    (project / "a.txt").write_bytes(b"one\n2\nthree\nfour\n")
    (project / "b.txt").unlink()
    (project / "new ñ.txt").write_bytes(b"hello\n")
    (project / "ignored.log").write_text("x")
    (project / ".gitignore").write_bytes(b"*.log\n")
    expected = {"a.txt": ("changed", (2, 1)), "b.txt": ("deleted", (0, 3)), "new ñ.txt": ("new", (1, 0)), ".gitignore": ("new", (1, 0))}
    assert seen() == inside() == expected
    git(project, "add", ".")
    git(project, "commit", "-m", "two")  # it makes no difference whether the agent keeps them in git
    assert seen() == expected


def test_what_was_already_there_is_not_a_change(project, look):
    (project / "a.txt").write_bytes(b"yours\n")
    (project / "yours").write_bytes(b"yours\n")
    assert look(project)() == {}


def test_each_message_has_its_own(project, look):
    it = look(project).it
    it._ask(project, "First", 1)
    (project / "a.txt").write_bytes(b"1\n")
    it._end(True)
    (project / "b.txt").write_bytes(b"yours, between one and the other\n")
    it._ask(project, "Second", 2)
    (project / "a.txt").write_bytes(b"2\n")
    (project / "new").write_bytes(b"new\n")

    def said():
        return [(one["text"], one["over"], sorted(file["path"] for file in one["files"])) for one in it.told()["messages"]]

    assert said() == [("", True, ["a.txt", "b.txt", "new"]), ("Second", False, ["a.txt", "new"]), ("First", True, ["a.txt"])]
    it._end(False)  # its subagents go on
    (project / "later").write_bytes(b"x\n")
    it._ask(project, "", 3)  # and one of them comes back
    it._end(True)
    it._end(True)
    (project / "nobody").write_bytes(b"x\n")
    assert said()[1:] == [("Second", True, ["a.txt", "later", "new"]), ("First", True, ["a.txt"])]
    it._ask(project, "Third", 4)
    it._ask(project, "Fourth", 5)  # written before the other one ended
    assert [one[:2] for one in said()[1:3]] == [("Fourth", False), ("Third", True)]


def test_says_what_has_changed_inside_a_file(project, look):
    seen = look(project)
    (project / "a.txt").write_bytes(b"one\n2\nthree\n")
    said = seen.lines("a.txt")
    assert [(line["kind"], line["text"], line.get("before"), line.get("after")) for line in said["lines"]] == [
        ("gap", "", None, None), ("same", "one", 1, 1), ("removed", "two", 2, None), ("added", "2", None, 2), ("same", "three", 3, 3)]
    assert not said["more"] and not said["binary"]


def test_only_what_it_has_said_can_be_asked_for(project, look):
    seen = look(project)
    (project / "a.txt").write_bytes(b"other\n")
    key = seen.it.told()["messages"][0]["key"]
    assert seen.it.lines(key, 0)
    for wrong in ((key, 1), (key, -1), (key, True), (key, "0"), ("--output=x-HEAD", 0), (None, 0)):
        assert seen.it.lines(*wrong) is None


def test_a_file_that_moves(project, look):
    (project / "a.txt").write_bytes(b"".join(b"line %d\n" % n for n in range(40)))
    seen = look(project)
    (project / "a.txt").rename(project / "z.txt")
    with (project / "z.txt").open("ab") as file:
        file.write(b"more\n")
    (one,) = seen.it.told()["messages"][0]["files"]
    assert (one["path"], one["old"], one["kind"], one["lines"]) == ("z.txt", "a.txt", "moved", (1, 0))
    assert seen.added("z.txt") == ["more"]


def test_looking_changes_nothing_of_the_project(project, look):
    def all_of_it():
        return {str(file): (file.stat().st_mtime_ns, file.read_bytes()) for file in sorted(project.rglob("*")) if file.is_file()}

    seen = look(project)
    (project / "a.txt").write_bytes(b"other\n")
    (project / "new").write_bytes(b"new\n")
    before = all_of_it()
    seen()
    seen.lines("new")
    assert all_of_it() == before


def test_the_photos_go_with_the_agent_and_with_briareo(tmp_path, project):
    base = tmp_path / "state" / "changes"
    (base / "killed" / "objects").mkdir(parents=True)
    (base / "killed" / "objects" / "x").write_text("x")
    (base / "killed" / "objects" / "x").chmod(0o444)
    album, other = Album(base), Album(base)
    assert sorted(base.iterdir()) == sorted([album.place, other.place])  # that of another Briareo stays
    it = Changes(album.place / "one", lambda: ENV)
    it.opened(project)
    it.asked(project, "Hello")
    end = time.monotonic() + 20
    while len(it.told()["messages"]) < 2:
        assert time.monotonic() < end
        time.sleep(0.01)
    assert it.place.exists()
    it.close()
    while it.place.exists():
        assert time.monotonic() < end
        time.sleep(0.01)
    album.close()
    other.close()
    assert list(base.iterdir()) == []


@pytest.fixture
def armed(tmp_path, project):
    """A project with everything that git can run when it looks at files. Each one leaves a file."""
    ran = tmp_path / "ran"
    ran.mkdir()

    def program(name):
        return f"echo x > {shlex.quote((ran / name).as_posix())}; cat"

    (project / ".gitattributes").write_text("*.txt filter=one diff=two\n*.dat filter=three\n")
    for name, value in {"filter.one.clean": program("clean"), "filter.one.smudge": program("smudge"), "filter.one.required": "true",
                        "filter.three.process": program("process"), "diff.two.textconv": program("textconv"), "diff.two.command": program("command"),
                        "diff.external": program("external"), "core.fsmonitor": program("fsmonitor"), "core.pager": program("pager"),
                        "core.attributesFile": str(project / ".gitattributes"), "core.sshCommand": program("ssh")}.items():
        git(project, "config", name, value)
    hooks = project / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    for name in ("post-index-change", "fsmonitor-watchman", "query-watchman", "reference-transaction"):
        (hooks / name).write_text(f"#!/bin/sh\n{program(name)}\n")
        (hooks / name).chmod(0o755)
    return project, ran


def work(project):
    (project / "a.txt").write_bytes(b"other\n")
    (project / "x.dat").write_bytes(b"other\n")


def test_nothing_that_the_project_chooses_runs(armed, look):
    project, ran = armed
    seen = look(project)
    work(project)
    assert seen() == {"a.txt": ("changed", (1, 3)), "x.dat": ("new", (1, 0))}
    assert seen.added("a.txt") == seen.added("x.dat") == ["other"]
    assert list(ran.iterdir()) == []
    subprocess.run(["git", "-C", project, "diff"], env=ENV, capture_output=True, stdin=subprocess.DEVNULL)
    assert list(ran.iterdir()), "it was not armed"


def test_nor_what_it_chooses_while_git_is_looking(armed, look, monkeypatch):
    """There is no moment to put a program in between, because git is not reading the settings of the project."""
    project, ran = armed
    config, kept = project / ".git" / "config", (project / ".git" / "config").read_text()
    config.write_text("[core]\n\trepositoryformatversion = 0\n\tbare = false\n")
    real = changes._run

    def run(git, env, *args, given=b""):
        if "GIT_WORK_TREE" in env:
            config.write_text(kept)
        return real(git, env, *args, given=given)

    monkeypatch.setattr(changes, "_run", run)
    seen = look(project)
    work(project)
    assert "a.txt" in seen() and seen.added("a.txt") == ["other"]
    assert config.read_text() == kept and list(ran.iterdir()) == []


def test_a_submodule_or_another_repository_inside_is_not_entered(tmp_path, project, look):
    inner = project / "inner"
    git(project, "init", str(inner))
    git(inner, "commit", "--allow-empty", "-m", "one")
    git(inner, "config", "core.fsmonitor", f"echo x > {shlex.quote((tmp_path / 'ran').as_posix())}")
    git(project, "init", str(project / "empty"))
    seen = look(project)
    (inner / "file").write_text("x")
    assert seen() == {}
    git(project, "add", "inner")
    git(project, "commit", "-m", "two")
    seen = look(project)
    (inner / "file").write_text("y")
    git(inner, "commit", "--allow-empty", "-m", "two")
    (tmp_path / "ran").unlink(missing_ok=True)  # that was git, in this test
    assert seen() == {}
    assert not (tmp_path / "ran").exists()


def test_a_line_cannot_pass_for_another(project, look):
    seen = look(project)
    (project / "a.txt").write_text("if admin:\u202e # end\x1b[2J\n\tok" + "x" * 5000 + "\n", encoding="utf-8")
    added = seen.added("a.txt")
    assert added[0] == "if admin:\N{REPLACEMENT CHARACTER} # end\N{REPLACEMENT CHARACTER}[2J"
    assert added[1].startswith("\tok") and len(added[1]) == changes.LONGEST_LINE + 1


def test_a_line_that_looks_like_the_words_of_git(project, look):
    seen = look(project)
    (project / "a.txt").write_bytes(b"++ b/other\n-- a/other\n@@ -1 +1 @@\ndiff --git a/x b/x\n")
    assert seen.added("a.txt") == ["++ b/other", "-- a/other", "@@ -1 +1 @@", "diff --git a/x b/x"]


def test_what_is_too_much_is_cut(project, look, monkeypatch):
    monkeypatch.setattr(changes, "MOST_FILES", 3)
    monkeypatch.setattr(changes, "MOST_LINES", 4)
    seen = look(project)
    for n in range(5):
        (project / f"new{n}").write_bytes(b"x\n" * 10)
    assert len(seen()) == 3 and seen.it.told()["more"]
    said = seen.lines("new0")
    assert len(said["lines"]) == 4 and said["more"]


def test_what_did_not_fit_is_not_a_change_later(project, look, monkeypatch):
    monkeypatch.setattr(changes, "MOST_FILES", 8)
    monkeypatch.setattr(changes, "MOST_COPIES", 25)
    monkeypatch.setattr(changes, "MOST_LARGE", 3)
    for n in range(10):
        (project / f"new{n}").write_bytes(b"123456789\n")
    seen = look(project)
    seen.it._ask(project, "Look around", 1)
    seen.it._end(True)
    assert seen(0) == seen(1) == {} and seen.it.told()["more"]
    (project / "new3").write_bytes(b"1\n")  # of this one there was only a note
    (project / "new9").write_bytes(b"1\n")  # and this one is not looked at
    (project / "a.txt").write_bytes(b"1\n")
    assert list(seen()) == ["a.txt", "new3"]


def test_a_large_file_is_not_copied(project, look, monkeypatch):
    monkeypatch.setattr(changes, "MOST_COPY", 1000)
    seen = look(project)
    for name in ("a.txt", "new.txt"):
        (project / name).write_bytes(os.urandom(500_000).hex().encode())
    assert seen() == {"a.txt": ("changed", None), "new.txt": ("new", None)}
    assert seen.lines("new.txt") == {"lines": [], "more": False, "binary": True}
    assert seen.it._desk.size() < 10_000


def test_what_takes_too_much_starts_again(project, look, monkeypatch):
    it = look(project).it
    it._ask(project, "First", 1)
    monkeypatch.setattr(changes, "MOST_KEPT", 0)
    it._ask(project, "Second", 2)
    assert [one["text"] for one in it.told()["messages"]] == ["", "Second"]


def test_a_folder_that_takes_too_long_is_left_alone(project, look, monkeypatch):
    it = look(project).it
    monkeypatch.setattr(changes, "TOO_SLOW", -1)
    assert "too large" in it.told()["problem"] and not it.place.exists()
    monkeypatch.undo()
    it._ask(project, "Hello", 1)
    assert "too large" in it.told()["problem"]


def test_what_is_not_text(project, look):
    seen = look(project)
    (project / "a.png").write_bytes(b"\0\1\2" * 100)
    assert seen() == {"a.png": ("new", None)}
    assert seen.lines("a.png") == {"lines": [], "more": False, "binary": True}


def test_names_that_look_like_something_else(project, look):
    seen = look(project)
    names = ["-x", "[a]", "sp ace", *(["*", ":(top)a", "a\nb"] if sys.platform != "win32" else [])]
    for name in names:
        (project / name).write_bytes(b"x\n")
    assert set(seen()) == {name.replace("\n", "\N{REPLACEMENT CHARACTER}") for name in names}
    for name in seen():
        assert seen.added(name) == ["x"]


def test_the_ends_of_the_lines_are_not_a_change(project, look):
    git(project, "config", "core.autocrlf", "true")
    seen = look(project)
    (project / "a.txt").write_bytes(b"one\r\ntwo\r\nthree\r\n")
    assert seen() == {}


def test_a_change_made_at_the_same_time_as_the_list_of_git(project, look):
    """The same size and the same time as when git looked: only the time of its list tells that it has to look again."""
    file, index = project / "a.txt", project / ".git" / "index"
    os.utime(file, ns=(10**18, 10**18))
    git(project, "add", "a.txt")
    git(project, "commit", "--allow-empty", "-m", "two")
    git(project, "config", "core.trustctime", "false")
    file.write_bytes(b"ONE\ntwo\nthree\n")
    os.utime(file, ns=(10**18, 10**18))
    os.utime(index, ns=(10**18, 10**18))
    seen = look(project)
    file.write_bytes(b"one\ntwo\nthree\n")
    assert seen() == {"a.txt": ("changed", (1, 1))}


def test_with_a_part_of_the_index_somewhere_else_or_without_commits(tmp_path, project, look):
    git(project, "update-index", "--split-index")
    seen = look(project)
    (project / "a.txt").write_bytes(b"other\n")
    assert set(seen()) == {"a.txt"}
    empty = tmp_path / "empty"
    git(tmp_path, "init", str(empty))
    (empty / "yours").write_bytes(b"x\n")
    seen = look(empty)
    (empty / "new").write_bytes(b"x\n")
    assert seen() == {"new": ("new", (1, 0))}


def test_a_file_in_the_place_of_a_folder(project, look):
    seen = look(project)
    (project / "sub" / "c.txt").unlink()
    (project / "sub").rmdir()
    (project / "sub").write_bytes(b"x\n")
    (project / "a.txt").unlink()
    (project / "a.txt").mkdir()
    (project / "a.txt" / "in").write_bytes(b"x\n")
    assert {name: kind for name, (kind, _) in seen().items()} == {"sub": "new", "sub/c.txt": "deleted", "a.txt": "deleted", "a.txt/in": "new"}
    assert seen.added("a.txt") == [] and seen.added("a.txt/in") == ["x"]
    assert [line["text"] for line in seen.lines("a.txt")["lines"] if line["kind"] == "removed"] == ["one", "two", "three"]


def test_says_why_it_cannot(tmp_path, project):
    for number, (folder, env, why) in enumerate(((tmp_path, ENV, "in a git repository"), (project, ENV | {"PATH": str(tmp_path)}, "not found"))):
        if sys.platform == "win32" and why == "not found":
            continue
        it = Changes(tmp_path / "state" / str(number), lambda env=env: env)
        it.opened(folder)
        end = time.monotonic() + 20
        while not it.told()["problem"]:
            assert time.monotonic() < end
            time.sleep(0.01)
        assert why in it.told()["problem"] and it.told()["messages"] == []


@pytest.mark.skipif(sys.platform == "win32", reason="there are no links or pipes without asking for them")
def test_a_link_is_not_followed_and_nothing_strange_stops_it(tmp_path, project, look):
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "c.txt").write_text("secret\n")
    seen = look(project)
    (project / "link").symlink_to(secret / "c.txt")
    os.mkfifo(project / "pipe")
    (project / "sub").rename(tmp_path / "away")
    (project / "sub").symlink_to(secret)
    (project / "closed").write_bytes(b"x\n")
    (project / "closed").chmod(0)
    assert {name: kind for name, (kind, _) in seen().items()} == {"link": "new", "sub": "new", "sub/c.txt": "deleted", "closed": "new"}
    assert seen.added("link") == [str(secret / "c.txt")] and seen.added("sub") == [str(secret)]


def test_a_repository_of_the_other_kind(tmp_path, look):
    project = tmp_path / "other"
    git(tmp_path, "init", "--object-format=sha256", str(project))
    (project / "a").write_bytes(b"one\n")
    git(project, "add", ".")
    git(project, "commit", "-m", "one")
    seen = look(project)
    (project / "a").write_bytes(b"two\n")
    (project / "b").write_bytes(b"two\n")
    assert seen() == {"a": ("changed", (1, 1)), "b": ("new", (1, 0))}
    (project / "a").unlink()
    assert seen()["a"] == ("deleted", (0, 1))


@pytest.fixture
def hub(tmp_path):
    from briareo.hub import Hub

    hub = Hub(tmp_path / "hub")
    hub._env = ENV
    yield hub
    hub.close_all()


def until(done):
    end = time.monotonic() + 20
    while not (found := done()):
        assert time.monotonic() < end
        time.sleep(0.01)
    return found


def test_the_messages_of_an_agent_reach_the_window_but_not_the_disk(tmp_path, project, hub):
    agent = hub.add(project)

    def says(name, **more):
        event = {"event": name, "ts": time.time(), **more}
        with hub._lock:
            hub._handle(agent, event, None)
        hub._keep(agent, event)

    def files(number):
        return [one["path"] for one in hub.changes(agent.id)["messages"][number]["files"]]

    says("SessionStart", cwd=str(project), source="startup")
    says("UserPromptSubmit", prompt="A secret plan")
    until(lambda: len(hub.changes(agent.id)["messages"]) == 2)
    (project / "a.txt").write_bytes(b"other\n")
    says("SubagentStop", subagent="one")
    says("Stop", subagent="one")  # what is said of a subagent is not the end of the message
    says("Stop")
    until(lambda: hub.changes(agent.id)["messages"][1]["over"])
    (project / "b.txt").write_bytes(b"yours\n")
    said = hub.changes(agent.id)
    assert said["name"] == agent.name and said["messages"][1]["text"] == "A secret plan"
    assert files(0) == ["a.txt", "b.txt"] and files(1) == ["a.txt"]
    assert hub.changed_lines(agent.id, said["messages"][1]["key"], 0)["lines"]
    assert hub.changes("nobody") is None and hub.changed_lines("nobody", "", 0) is None
    assert "UserPromptSubmit" in agent.log.read_text("utf-8")
    kept = [file for file in (tmp_path / "hub").rglob("*") if file.is_file()]
    # Windows lets nobody read the file that says whose the folder is, but it does say that it is empty.
    assert not any(file.stat().st_size if file.name == "lock" else b"secret plan" in file.read_bytes() for file in kept)
    place = agent.changes.place
    assert place.exists()
    hub.close(agent.id)
    until(lambda: not place.exists())


def test_a_copy_is_looked_at_where_it_is(project, hub):
    from briareo.copies import make_copy

    agent = hub.add(project)
    copy = make_copy(project, "briareo-1", ENV)
    for folder in (project, copy):
        agent.folder = folder
        with hub._lock:
            hub._handle(agent, {"event": "UserPromptSubmit", "ts": 0, "prompt": folder.name}, None)
    until(lambda: [one["text"] for one in hub.changes(agent.id)["messages"]] == ["", "briareo-1"])
    (copy / "a.txt").write_bytes(b"other\n")
    (project / "b.txt").write_bytes(b"other\n")
    assert [one["path"] for one in hub.changes(agent.id)["messages"][1]["files"]] == ["a.txt"]
