import os
import subprocess
import sys

import pytest

from briareo import copies
from briareo.copies import is_there, main_of, make_copy, project_of, territory, why_no_copy

ENV = {**({"PATH": "/usr/bin:/bin"} if sys.platform != "win32" else os.environ), "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}


def git(folder, *args):
    subprocess.run(["git", "-C", folder, "-c", "user.name=a", "-c", "user.email=a@example.com", *args],
                   check=True, capture_output=True, env=ENV)


@pytest.fixture
def project(tmp_path):
    project = tmp_path / "project"
    (project / "sub").mkdir(parents=True)
    git(project, "init", "-b", "main")
    git(project, "commit", "--allow-empty", "-m", "one")
    return project


@pytest.fixture
def copy(project):
    copy = project / ".claude" / "worktrees" / "briareo-1"
    git(project, "worktree", "add", str(copy), "-b", "worktree-briareo-1")
    return copy


def test_a_copy_is_known_by_its_path(project, copy):
    assert project_of(copy) == project
    assert project_of(project) is None and project_of(copy.parent) is None and project_of(copy / "sub") is None


def test_the_same_files_are_the_same_territory(tmp_path, project, copy):
    (tmp_path / "alias").symlink_to(project)
    same = territory(project)
    assert territory(tmp_path / "alias") == same == territory(project / "sub")
    if os.path.exists(tmp_path / "PROJECT"):  # upper case makes no difference on this disk
        assert territory(tmp_path / "PROJECT") == same
    assert len({same, territory(copy), territory(tmp_path), territory(tmp_path / "missing")}) == 4
    assert territory(copy / ".git") == territory(copy)


def test_says_why_there_cannot_be_a_copy(tmp_path, project):
    empty, broken = tmp_path / "empty", tmp_path / "broken"
    git(tmp_path, "init", str(empty))
    broken.mkdir()
    (broken / ".git").write_text("nothing")
    assert why_no_copy(project, ENV) == why_no_copy(project / "sub", ENV) == ""
    assert "not in a git repository" in why_no_copy(tmp_path, ENV)
    assert "no commits" in why_no_copy(empty, ENV)
    assert "could not read" in why_no_copy(broken, ENV)
    assert "not found" in why_no_copy(project, ENV | {"PATH": str(tmp_path)})


@pytest.fixture
def loaded(tmp_path):
    """A repository that names a program wherever its configuration can, and lacks its last commit."""
    script, ran = tmp_path / "script", tmp_path / "ran"
    script.write_text(f"#!/bin/sh\ntouch '{ran.as_posix()}'\nexit 1\n", newline="\n")
    script.chmod(0o755)
    loaded, hooks = tmp_path / "loaded", tmp_path / "hooks"
    git(tmp_path, "init", "-b", "main", str(loaded))
    hooks.mkdir()
    for hook in ("reference-transaction", "post-checkout", "pre-auto-gc", "post-index-change", "fsmonitor-watchman"):
        (hooks / hook).symlink_to(script)
    (tmp_path / "included").write_text(f"[core]\n\tsshCommand = {script.as_posix()}\n")
    for key, value in {
        "core.repositoryformatversion": "1", "extensions.partialClone": "origin", "remote.origin.promisor": "true",
        "remote.origin.url": "ssh://localhost/x", "remote.origin.uploadpack": script, "include.path": tmp_path / "included",
        "protocol.allow": "always", "protocol.ext.allow": "always", "core.fsmonitor": script, "core.hooksPath": hooks,
        "core.pager": script, "core.gitProxy": script, "core.askPass": script, "credential.helper": script,
        "alias.rev-parse": f"!{script}",
    }.items():
        git(loaded, "config", key, str(value).replace("\\", "/"))
    (loaded / ".git" / "refs" / "heads" / "main").write_text("1" * 40 + "\n")
    return loaded, script, ran


@pytest.mark.parametrize("url", ["ssh://localhost/x", "ext::{script}", "{loaded}", "git://localhost/x"])
@pytest.mark.parametrize("barrier", [None, "GIT_NO_LAZY_FETCH", "GIT_ALLOW_PROTOCOL"])
def test_looking_for_a_commit_runs_nothing_of_the_project(loaded, monkeypatch, url, barrier):
    """With everything in place, and with only one of the barriers, as each must be enough."""
    folder, script, ran = loaded
    git(folder, "config", "remote.origin.url", url.format(script=script.as_posix(), loaded=folder.as_posix()))
    if barrier:
        monkeypatch.setattr(copies, "NO_FETCH", {barrier: copies.NO_FETCH[barrier]})
    reason = why_no_copy(folder, ENV)
    assert not ran.exists() and "last commit is missing" in reason


def test_a_link_to_another_repository_runs_nothing_either(tmp_path, loaded):
    folder, _, ran = loaded
    linked = tmp_path / "linked"
    linked.mkdir()
    (linked / ".git").write_text(f"gitdir: {folder.as_posix()}/.git\n")
    assert "last commit is missing" in why_no_copy(linked, ENV) and not ran.exists()


def test_git_variables_from_outside_do_not_change_the_answer(tmp_path, project):
    outside = {"GIT_DIR": str(tmp_path), "GIT_ALLOW_PROTOCOL": "ssh", "GIT_NO_LAZY_FETCH": "0", "GIT_TRACE": str(tmp_path / "trace")}
    assert why_no_copy(project, ENV | outside) == "" and not (tmp_path / "trace").exists()


def test_a_copy_must_still_be_one(tmp_path, project, copy):
    assert is_there(copy) and is_there(project) and not is_there(tmp_path / "missing")
    # Left behind without git: an agent there would work on the project.
    (copy / ".git").rename(tmp_path / "git-file")
    assert not is_there(copy)
    (copy / ".git").write_text(f"gitdir: {tmp_path}/missing\n")
    assert not is_there(copy)
    (copy / ".git").unlink()
    (copy / ".git").mkdir()
    assert not is_there(copy)


def test_a_copy_cannot_lead_somewhere_else(tmp_path, project, copy):
    elsewhere = tmp_path / "elsewhere"
    git(project, "worktree", "add", str(elsewhere), "-b", "other")
    (copy.parent / "briareo-2").symlink_to(elsewhere)
    assert is_there(elsewhere) and not is_there(copy.parent / "briareo-2")


def test_a_copy_has_the_last_commit_and_its_own_branch(project):
    (project / "file").write_text("one")
    git(project, "add", "file")
    git(project, "commit", "-m", "two")
    (project / "file").write_text("not committed")
    copy = make_copy(project / "sub", "briareo-1", ENV)
    assert copy == project.resolve() / ".briareo" / "worktrees" / "briareo-1"
    assert (copy / "file").read_text() == "one" and (project / "file").read_text() == "not committed"
    assert is_there(copy) and project_of(copy) == project.resolve()
    said = subprocess.run(["git", "-C", project, "status", "--porcelain"], env=ENV, capture_output=True, text=True).stdout
    assert ".briareo" not in said
    with pytest.raises(ValueError, match="already exists"):
        make_copy(project, "briareo-1", ENV)
    assert (copy / "file").exists()  # the one that was there is not undone


def test_making_a_copy_runs_nothing_of_the_project(tmp_path, project):
    witness = tmp_path / "witness"
    witness.mkdir()

    def program(name):
        path = tmp_path / name
        path.write_text(f"#!/bin/sh\ntouch '{witness.as_posix()}/{name}'\ncat\n", newline="\n")
        path.chmod(0o755)
        return path.as_posix()

    (project / ".gitattributes").write_text("a filter=one\nb filter=two\nc filter=x=y.z\nd filter=\n")
    for name in "abcd":
        (project / name).write_text(name)
    git(project, "add", ".")
    git(project, "commit", "-m", "two")
    for hook in ("post-checkout", "reference-transaction", "post-index-change"):
        path = project / ".git" / "hooks" / hook
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"#!/bin/sh\ntouch '{witness.as_posix()}/{hook}'\n", newline="\n")
        path.chmod(0o755)
    git(project, "config", "filter.one.smudge", program("smudge"))
    git(project, "config", "filter.one.required", "true")
    git(project, "config", "filter.x=y.z.smudge", program("odd"))
    with (project / ".git" / "config").open("a") as config:
        config.write(f'[filter ""]\n\tsmudge = {program("nameless")}\n')
    git(project, "config", "core.fsmonitor", program("fsmonitor"))
    git(project, "config", "hook.new.command", program("configured"))
    git(project, "config", "hook.new.event", "post-checkout")
    # And one that only exists on the branch of the copy.
    (project / ".git" / "extra").write_text(f'[filter "two"]\n\tprocess = {program("process")}\n\trequired = true\n')
    git(project, "config", "includeIf.onbranch:briareo-*.path", "extra")
    for one in witness.iterdir():
        one.unlink()

    copy = make_copy(project, "briareo-1", ENV)
    assert [(copy / name).read_text() for name in "abcd"] == ["a", "b", "c", "d"]
    assert list(witness.iterdir()) == []
    # Git alone does run them, so this test would notice.
    subprocess.run(["git", "-C", project, "worktree", "add", str(tmp_path / "other"), "-b", "briareo-2"], env=ENV, capture_output=True)
    assert {"smudge", "nameless", "process", "reference-transaction"} & {one.name for one in witness.iterdir()}


def test_a_copy_is_not_made_through_a_link(tmp_path, project):
    (tmp_path / "elsewhere").mkdir()
    (project / ".briareo").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(ValueError, match="link"):
        make_copy(project, "briareo-1", ENV)
    assert list((tmp_path / "elsewhere").iterdir()) == []


def test_a_copy_that_fails_leaves_nothing(project, monkeypatch):
    run = copies._run

    def fail(folder, env, settings, *args):
        if args[0] == "reset":
            raise ValueError("no")
        return run(folder, env, settings, *args)

    monkeypatch.setattr(copies, "_run", fail)
    with pytest.raises(ValueError):
        make_copy(project, "briareo-1", ENV)
    assert not (project / ".briareo" / "worktrees" / "briareo-1").exists()
    assert "briareo-1" not in subprocess.run(["git", "-C", project, "branch"], env=ENV, capture_output=True, text=True).stdout


def test_a_worktree_knows_its_repository(tmp_path, project, copy):
    (copy / "sub").mkdir()
    other = tmp_path / "other"
    git(project, "worktree", "add", str(other), "-b", "other")
    assert [main_of(place) for place in (project, project / "sub", copy, copy / "sub", other)] == [project] * 5
    assert main_of(tmp_path) == tmp_path


def test_a_project_does_not_pass_for_a_worktree_of_another(tmp_path, project, copy):
    false = tmp_path / "false"
    false.mkdir()
    for text in ((copy / ".git").read_text(), "gitdir: /missing", "gitdir: a\0b", "", "x" * 10_000):
        (false / ".git").write_text(text)
        assert main_of(false) == false


@pytest.mark.skipif(sys.platform == "win32", reason="there are no such pipes")
def test_a_pipe_in_place_of_a_file_of_git_does_not_stop_briareo(tmp_path):
    place = tmp_path / ".claude" / "worktrees" / "briareo-1"
    place.mkdir(parents=True)
    os.mkfifo(place / ".git")
    assert not is_there(place) and main_of(place) == place
