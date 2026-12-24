import os
import subprocess
import sys

import pytest

from briareo import copies
from briareo.copies import _disarmed, make_copy

ENV = {**({"PATH": "/usr/bin:/bin"} if sys.platform != "win32" else os.environ), "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}


def git(folder, *args, **more):
    return subprocess.run(["git", "-C", folder, "-c", "user.name=a", "-c", "user.email=a@example.com", *args],
                          check=True, capture_output=True, text=True, encoding="utf-8", env=ENV, **more).stdout.strip()


@pytest.fixture
def project(tmp_path):
    project = tmp_path / "project"
    git(tmp_path, "init", "-b", "main", str(project))
    git(project, "commit", "--allow-empty", "-m", "one")
    return project


def test_the_hooks_in_the_settings_are_disarmed_too():
    """Only the newest git runs these, so a test with the git of this computer may not notice."""
    found = _disarmed(["hook.a.b.command", "hook.a.b.event", "filter.x.smudge", "core.editor"])
    assert found["hook.a.b.enabled"] == "false" and found["filter.x.smudge"] == ""
    assert found.keys() - copies.INERT.keys() == {"hook.a.b.enabled", "filter.x.smudge", "filter.x.clean", "filter.x.process", "filter.x.required"}


def test_a_copy_that_is_not_where_it_should_is_undone(project, monkeypatch):
    monkeypatch.setattr(copies, "is_there", lambda folder: False)
    with pytest.raises(ValueError, match="not made where"):
        make_copy(project, "briareo-1", ENV)
    assert not (project / ".briareo" / "worktrees" / "briareo-1").exists() and "briareo-1" not in git(project, "branch")


def test_a_project_cannot_hide_a_git_folder_in_its_files(project):
    """The disk of a Mac takes this name for .git, and the project says that it does not matter."""
    git(project, "config", "core.protectHFS", "false")
    file = git(project, "hash-object", "-w", "--stdin", input="x")
    inside = git(project, "mktree", input=f"100644 blob {file}\tconfig\n")
    tree = git(project, "mktree", input=f"040000 tree {inside}\t.g\u200cit\n")
    git(project, "update-ref", "HEAD", git(project, "commit-tree", tree, "-m", "two"))
    with pytest.raises(ValueError, match="Could not reset"):
        make_copy(project, "briareo-1", ENV)
