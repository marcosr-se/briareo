"""Commands are only text here: nothing runs them."""

import pytest

from briareo import rules
from briareo.rules import assess


def found(command, **more):
    return [one.rule for one in assess({"command": command} | more, "/Users/me/proj")]


def test_what_is_too_long_to_read_is_said(monkeypatch):
    monkeypatch.setattr(rules, "_MOST_WORK", 1000)
    assert found("echo a;" * 1000 + "rm -rf ~") == ["unread"]
    assert found("rm -rf ~;" + "eval ls;" * 80) == ["rm-root", "unread"]  # and what was found until then stays


def test_a_mistake_in_the_rules_is_said(monkeypatch):
    def fail(*_):
        raise RuntimeError

    monkeypatch.setattr(rules._Reader, "call", fail)
    assert found("ls") == ["unread"]


@pytest.mark.parametrize("word", ["export", "declare", "local", "readonly", "typeset"])
def test_a_variable_counts_however_it_is_given(word):
    assert found(f"{word} D=~/Documents; rm -rf $D") == ["rm-main-folder"]


def test_what_openssl_decodes_is_not_run_unseen():
    assert found("openssl enc -aes-256-cbc -d -in a | sh") == ["base64-and-run"]


@pytest.mark.parametrize("command", [
    "apply_patch '*** Begin Patch\n*** Update File: ~/.zshrc\n*** End Patch'",
    "apply_patch <<'EOF'\n*** Begin Patch\n*** Update File: ~/.zshrc\n*** End Patch\nEOF"])
def test_a_patch_from_the_shell_is_read_too(command):
    assert "shell-startup" in found(command)


def test_where_popd_goes_is_not_known():
    assert found("pushd ~; popd; rm -rf *") == ["rm-rf"]


def test_what_prints_nothing_adds_nothing():
    assert found("rm -rf ~/$(true)") == ["rm-root"]
