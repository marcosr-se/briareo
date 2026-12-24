"""What you ask Briareo to stop, apart from what it stops by itself."""

import time

import pytest

from briareo import card
from briareo.events import critical_reason
from briareo.rules import places
from briareo.yours import apply, find, valid


@pytest.mark.parametrize("rule, text", [
    ("git push", "git push"), ("git push", "GIT  Push origin"), ("git push", "cd a && git -C /x push"), ("git push", "git \\\n  push"),
    ("git push", "echo hi\ngit push"), ("notes.md", "cat src/notes.md"), ("notes.md", 'cat "notes.md"'), (".env", "cat a/.env"),
    ("npm publish", "npm test; npm run x; npm publish --tag b"), ("--force", "git push --force"), ("año", "ls Año")])
def test_a_rule_counts(rule, text):
    start, end = find(rule, text)
    assert text[start:end].split()[0].lower() == rule.split()[0].lower() and text[start:end].lower().endswith(rule.split()[-1].lower())


@pytest.mark.parametrize("rule, text", [
    ("git push", "git status; push"), ("git push", "git status\npush"), ("git push", "push git"), ("git push", "digit push"), ("git push", "git pushed"),
    ("notes.md", "notes.mdx"), ("notes.md", "notesxmd"), ("git push", ""), ("a(b", "ab")])
def test_a_rule_does_not_count(rule, text):
    assert find(rule, text) is None


@pytest.mark.parametrize("typed, kept", [("  git   push ", "git push"), ("x\u200b", ""), ("a", ""), ("--", ""), ("", ""), (None, ""), (["git"], ""), ("rm", "rm")])
def test_what_a_rule_can_be(typed, kept):
    assert valid(typed) == kept


def test_a_long_text_takes_little():
    start = time.monotonic()
    for text in ("git " * 250_000, ";" * 1_000_000, "git;" * 100_000, "git \\\n" * 100_000):
        assert find("git git git push now", text) is None
    assert time.monotonic() - start < 3


def test_what_a_tool_writes_does_not_count():
    seen = places({"file_path": "/a/notes.md", "content": "git push", "old_string": "x"})
    assert seen == ["/a/notes.md"]
    assert places({"edits": [{"path": "b.py", "newText": "git push"}]}) == ["b.py"]
    assert places({"command": ["git", "push"]}) == ["git push"] and places({"url": "https://a.b"}) == ["https://a.b"]
    assert places({"patch": "*** Begin Patch\n*** Update File: a/notes.md\n+git push\n*** End Patch"}) == ["a/notes.md"]


def the_event(findings=()):
    return {"event": "PreToolUse", "findings": list(findings)}


def test_it_asks_and_says_which_rule_it_was():
    event = the_event()
    apply(["git push", "npm publish"], event, {"command": "ls; git push"}, "/tmp", "Bash")
    assert critical_reason(event) == "You asked Briareo to stop here: “git push”."
    assert event["card"]["parts"] == [["ls; ", False], ["git push", True]] and card.right(event["card"])


def test_without_a_rule_nothing_changes():
    event = the_event()
    apply(["git push"], event, {"command": "ls"}, "/tmp", "Bash")
    assert event == the_event()


def test_it_goes_with_what_briareo_stops_by_itself():
    own = {"rule": "rm-root", "level": "critical", "why": "Deletes it all."}
    event = the_event([own])
    apply(["rm", "home"], event, {"command": "rm -rf ~ && echo home"}, "/tmp", "Bash")
    assert critical_reason(event).startswith("Deletes it all. You asked") and "“rm”, “home”" in critical_reason(event)
    assert "".join(text for text, _ in event["card"]["parts"]) == "rm -rf ~ && echo home"


def test_many_rules_do_not_fill_the_card():
    event = the_event()
    apply([f"r{n}" for n in range(9)], event, {"command": " ".join(f"r{n}" for n in range(9))}, None, "Bash")
    assert critical_reason(event).endswith("“r2” and 6 more.") and len(critical_reason(event)) < 1000
