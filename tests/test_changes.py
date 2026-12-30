import os
import shlex
import subprocess
import sys

import pytest

from briareo import changes
from briareo.changes import changed, head_of, lines_of, start_of
from briareo.copies import make_copy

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


@pytest.fixture
def look(tmp_path):
    place = tmp_path / "state"

    def look(folder, since=""):
        said = changed(folder, ENV, place, since)
        assert list(place.iterdir()) == []  # nothing is left behind
        return {one["path"]: (one["kind"], one["lines"]) for one in said["files"]}

    look.place = place
    return look


def test_says_what_has_changed(project, look):
    assert look(project) == {}
    (project / "a.txt").write_bytes(b"one\n2\nthree\nfour\n")
    (project / "b.txt").unlink()
    (project / "new ñ.txt").write_bytes(b"hello\n")
    (project / "ignored.log").write_text("x")
    (project / ".gitignore").write_bytes(b"*.log\n")
    expected = {"a.txt": ("changed", (2, 1)), "b.txt": ("deleted", (0, 3)), "new ñ.txt": ("new", (1, 0)), ".gitignore": ("new", (1, 0))}
    assert look(project) == look(project / "sub") == expected
    git(project, "add", ".")  # it makes no difference whether they are staged
    assert look(project) == expected


def test_says_what_has_changed_inside_a_file(project, look):
    (project / "a.txt").write_bytes(b"one\n2\nthree\n")
    said = lines_of(project, ENV, look.place, "a.txt")
    assert [(line["kind"], line["text"], line.get("before"), line.get("after")) for line in said["lines"]] == [
        ("gap", "", None, None), ("same", "one", 1, 1), ("removed", "two", 2, None), ("added", "2", None, 2), ("same", "three", 3, 3)]
    assert not said["more"] and not said["binary"]


def test_a_file_that_moves(project, look):
    (project / "a.txt").write_bytes(b"".join(b"line %d\n" % n for n in range(40)))
    git(project, "commit", "-am", "two")
    (project / "a.txt").rename(project / "z.txt")
    with (project / "z.txt").open("ab") as file:
        file.write(b"more\n")
    (one,) = changed(project, ENV, look.place)["files"]
    assert (one["path"], one["old"], one["kind"], one["lines"]) == ("z.txt", "a.txt", "moved", (1, 0))
    assert [line["text"] for line in lines_of(project, ENV, look.place, "z.txt", "a.txt")["lines"] if line["kind"] != "same"][1:] == ["more"]


def test_what_is_already_in_a_commit_since_another(project, look):
    first = head_of(project, ENV)
    (project / "a.txt").write_bytes(b"other\n")
    git(project, "commit", "-am", "two")
    assert look(project) == {}
    assert look(project, first) == {"a.txt": ("changed", (1, 3))}
    assert look(project, "f" * 40) == look(project, "--output=x") == {}  # one that is not there


def test_an_isolated_copy_since_it_left_the_project(project, look):
    copy = make_copy(project, "briareo-1", ENV)
    first = head_of(project, ENV)
    (copy / "a.txt").write_bytes(b"other\n")
    git(copy, "commit", "-am", "in the copy")
    (project / "b.txt").write_bytes(b"other\n")
    git(project, "commit", "-am", "in the project")
    assert start_of(copy, ENV) == first and start_of(project, ENV) == ""
    assert look(copy, start_of(copy, ENV)) == {"a.txt": ("changed", (1, 3))}
    assert look(project) == {}  # the copy is not a change of the project


def test_looking_changes_nothing_of_the_project(project, look):
    (project / "a.txt").write_bytes(b"other\n")
    (project / "new").write_bytes(b"new\n")

    def all_of_it():
        return {str(file): (file.stat().st_mtime_ns, file.read_bytes()) for file in sorted(project.rglob("*")) if file.is_file()}

    before = all_of_it()
    look(project)
    lines_of(project, ENV, look.place, "new")
    assert all_of_it() == before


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
    (project / "a.txt").write_bytes(b"other\n")
    (project / "x.dat").write_bytes(b"other\n")
    return project, ran


def test_nothing_that_the_project_chooses_runs(armed, look):
    project, ran = armed
    seen = look(project)
    assert seen["a.txt"] == ("changed", (1, 3)) and seen["x.dat"] == ("new", (1, 0))
    assert lines_of(project, ENV, look.place, "a.txt")["lines"] and lines_of(project, ENV, look.place, "x.dat")["lines"]
    start_of(project, ENV)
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
    assert "a.txt" in look(project)
    assert config.read_text() == kept and list(ran.iterdir()) == []


def test_a_submodule_or_another_repository_inside_is_not_entered(tmp_path, project, look):
    inner = project / "inner"
    git(project, "init", str(inner))
    git(inner, "commit", "--allow-empty", "-m", "one")
    git(inner, "config", "core.fsmonitor", f"echo x > {shlex.quote((tmp_path / 'ran').as_posix())}")
    assert look(project) == {}
    git(project, "add", "inner")
    git(project, "commit", "-m", "two")
    (inner / "file").write_text("x")
    assert look(project) == {}
    assert not (tmp_path / "ran").exists()


def test_a_line_cannot_pass_for_another(project, look):
    (project / "a.txt").write_text("if admin:\u202e # end\x1b[2J\n\tok" + "x" * 5000 + "\n", encoding="utf-8")
    added = [line["text"] for line in lines_of(project, ENV, look.place, "a.txt")["lines"] if line["kind"] == "added"]
    assert added[0] == "if admin:\N{REPLACEMENT CHARACTER} # end\N{REPLACEMENT CHARACTER}[2J"
    assert added[1].startswith("\tok") and len(added[1]) == changes.LONGEST_LINE + 1


def test_a_line_that_looks_like_the_words_of_git(project, look):
    (project / "a.txt").write_bytes(b"++ b/other\n-- a/other\n@@ -1 +1 @@\ndiff --git a/x b/x\n")
    added = [line["text"] for line in lines_of(project, ENV, look.place, "a.txt")["lines"] if line["kind"] == "added"]
    assert added == ["++ b/other", "-- a/other", "@@ -1 +1 @@", "diff --git a/x b/x"]


def test_what_is_too_much_is_cut(project, look, monkeypatch):
    monkeypatch.setattr(changes, "MOST_FILES", 3)
    monkeypatch.setattr(changes, "MOST_LINES", 4)
    for n in range(5):
        (project / f"new{n}").write_bytes(b"x\n" * 10)
    said = changed(project, ENV, look.place)
    assert len(said["files"]) == 3 and said["more"]
    said = lines_of(project, ENV, look.place, "new0")
    assert len(said["lines"]) == 4 and said["more"]


def test_what_is_not_text(project, look):
    (project / "a.png").write_bytes(b"\0\1\2" * 100)
    assert look(project) == {"a.png": ("new", None)}
    assert lines_of(project, ENV, look.place, "a.png") == {"lines": [], "more": False, "binary": True}


def test_names_that_look_like_something_else(project, look):
    for name in ("-x", "[a]", "sp ace"):
        (project / name).write_bytes(b"x\n")
    assert set(look(project)) == {"-x", "[a]", "sp ace"}
    for name in ("-x", "[a]", "sp ace"):
        assert [line["text"] for line in lines_of(project, ENV, look.place, name)["lines"] if line["kind"] == "added"] == ["x"]


def test_the_ends_of_the_lines_are_not_a_change(project, look):
    git(project, "config", "core.autocrlf", "true")
    (project / "a.txt").write_bytes(b"one\r\ntwo\r\nthree\r\n")
    assert look(project) == {}


def test_a_change_made_at_the_same_time_as_the_list_of_git(project, look):
    """The same size and the same time as when git looked: only the time of its list tells that it has to look again."""
    file, index = project / "a.txt", project / ".git" / "index"
    os.utime(file, ns=(10**18, 10**18))
    git(project, "add", "a.txt")
    git(project, "commit", "--allow-empty", "-m", "two")
    file.write_bytes(b"ONE\ntwo\nthree\n")
    os.utime(file, ns=(10**18, 10**18))
    os.utime(index, ns=(10**18, 10**18))
    git(project, "config", "core.trustctime", "false")
    assert look(project) == {"a.txt": ("changed", (1, 1))}


def test_what_a_program_keeps_somewhere_else_is_not_a_change(project, look):
    """As Git LFS does: git has a note and the disk has the file."""
    program = f"{shlex.quote(sys.executable)} -c " + shlex.quote("import sys; sys.stdin.read(); print('note')")
    git(project, "config", "filter.big.clean", program)
    (project / ".gitattributes").write_bytes(b"*.big filter=big\n")
    (project / "x.big").write_bytes(b"a lot\n")
    os.utime(project / "x.big", ns=(10**18, 10**18))  # with the time of its list, git would look again
    git(project, "add", ".")
    git(project, "commit", "-m", "two")
    assert git(project, "show", "HEAD:x.big") == "note"
    assert "x.big" not in look(project)


def test_without_the_index_or_with_a_part_somewhere_else(project, look):
    (project / "a.txt").write_bytes(b"other\n")
    git(project, "update-index", "--split-index")
    assert set(look(project)) == {"a.txt"}
    (project / ".git" / "index").unlink()
    assert set(look(project)) == {"a.txt"}


def test_a_file_in_the_place_of_a_folder(project, look):
    (project / "sub" / "c.txt").unlink()
    (project / "sub").rmdir()
    (project / "sub").write_bytes(b"x\n")
    (project / "a.txt").unlink()
    (project / "a.txt").mkdir()
    (project / "a.txt" / "in").write_bytes(b"x\n")
    assert {"sub", "a.txt/in", "a.txt", "sub/c.txt"} >= set(look(project)) >= {"sub", "a.txt/in"}


def test_says_why_it_cannot(tmp_path, project, look):
    empty = tmp_path / "empty"
    git(tmp_path, "init", str(empty))
    for folder, env, why in ((tmp_path, ENV, "not in a git repository"), (empty, ENV, "no commits"),
                             (project, ENV | {"PATH": str(tmp_path)}, "not found")):
        if sys.platform == "win32" and why == "not found":
            continue
        with pytest.raises(ValueError, match=why):
            changed(folder, env, look.place)


@pytest.mark.skipif(sys.platform == "win32", reason="there are no links or pipes without asking for them")
def test_a_link_is_not_followed_and_a_pipe_does_not_stop_it(tmp_path, project, look):
    (tmp_path / "secret").write_text("secret\n")
    (project / "link").symlink_to(tmp_path / "secret")
    os.mkfifo(project / "pipe")
    assert set(look(project)) == {"link"}
    assert "secret\n" not in [line["text"] for line in lines_of(project, ENV, look.place, "link")["lines"]]
    assert any(str(tmp_path) in line["text"] for line in lines_of(project, ENV, look.place, "link")["lines"])


def test_a_repository_of_the_other_kind(tmp_path, look):
    project = tmp_path / "other"
    git(tmp_path, "init", "--object-format=sha256", str(project))
    (project / "a").write_bytes(b"one\n")
    git(project, "add", ".")
    git(project, "commit", "-m", "one")
    (project / "a").write_bytes(b"two\n")
    (project / "b").write_bytes(b"two\n")
    assert look(project) == {"a": ("changed", (1, 1)), "b": ("new", (1, 0))}
