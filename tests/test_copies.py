import os
import subprocess

import pytest

from briareo import copies
from briareo.copies import is_there, project_of, territory, why_no_copy

ENV = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}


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
    script.write_text(f"#!/bin/sh\ntouch '{ran}'\nexit 1\n")
    script.chmod(0o755)
    loaded, hooks = tmp_path / "loaded", tmp_path / "hooks"
    git(tmp_path, "init", "-b", "main", str(loaded))
    hooks.mkdir()
    for hook in ("reference-transaction", "post-checkout", "pre-auto-gc", "post-index-change", "fsmonitor-watchman"):
        (hooks / hook).symlink_to(script)
    (tmp_path / "included").write_text(f"[core]\n\tsshCommand = {script}\n")
    for key, value in {
        "core.repositoryformatversion": "1", "extensions.partialClone": "origin", "remote.origin.promisor": "true",
        "remote.origin.url": "ssh://localhost/x", "remote.origin.uploadpack": script, "include.path": tmp_path / "included",
        "protocol.allow": "always", "protocol.ext.allow": "always", "core.fsmonitor": script, "core.hooksPath": hooks,
        "core.pager": script, "core.gitProxy": script, "core.askPass": script, "credential.helper": script,
        "alias.rev-parse": f"!{script}",
    }.items():
        git(loaded, "config", key, str(value))
    (loaded / ".git" / "refs" / "heads" / "main").write_text("1" * 40 + "\n")
    return loaded, script, ran


@pytest.mark.parametrize("url", ["ssh://localhost/x", "ext::{script}", "{loaded}", "git://localhost/x"])
@pytest.mark.parametrize("barrier", [None, "GIT_NO_LAZY_FETCH", "GIT_ALLOW_PROTOCOL"])
def test_looking_for_a_commit_runs_nothing_of_the_project(loaded, monkeypatch, url, barrier):
    """With everything in place, and with only one of the barriers, as each must be enough."""
    folder, script, ran = loaded
    git(folder, "config", "remote.origin.url", url.format(script=script, loaded=folder))
    if barrier:
        monkeypatch.setattr(copies, "NO_FETCH", {barrier: copies.NO_FETCH[barrier]})
    reason = why_no_copy(folder, ENV)
    assert not ran.exists() and "last commit is missing" in reason


def test_a_link_to_another_repository_runs_nothing_either(tmp_path, loaded):
    folder, _, ran = loaded
    linked = tmp_path / "linked"
    linked.mkdir()
    (linked / ".git").write_text(f"gitdir: {folder}/.git\n")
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
