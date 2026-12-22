import os
import subprocess

import pytest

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


def test_looking_for_a_commit_runs_nothing_of_the_project(tmp_path, project):
    script = tmp_path / "script"
    script.write_text(f"#!/bin/sh\ntouch {tmp_path}/ran\n")
    script.chmod(0o755)
    for key in ("core.fsmonitor", "core.pager", "core.sshCommand", "alias.rev-parse"):
        git(project, "config", key, str(script))
    assert why_no_copy(project, ENV) == "" and not (tmp_path / "ran").exists()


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
