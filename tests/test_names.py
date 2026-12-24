import os
import subprocess
import sys
import unicodedata

import pytest

from briareo import names
from briareo.names import MAX_NAME, as_dropped, clean, unique, visible


@pytest.mark.parametrize("text, name", [
    ("api", "api"), ("  my   api \n", "my api"), ("a\nb\tc", "a b c"), ("a\x00\x1b[2J\x7f\x9fb", "a[2Jb"),
    ("safe\u202egnp.exe", "safegnp.exe"), ("a\u200b\u2066\u2069\ufeff\u00adb", "ab"), ("a\u2028b\ue000\udcff", "ab"),
    ("a\u3164\u2800\ufe0f\U000e0041b", "ab"), (unicodedata.normalize("NFD", "ñandú"), "ñandú"), ("🚀 ñ", "🚀 ñ"),
    ("<b>x</b>", "<b>x</b>"), ("", ""), (" \u200b\u3164\n", ""), ("\u0301", ""), (None, ""), (7, ""), (["a"], ""),
])
def test_a_name_hides_nothing(text, name):
    assert clean(text) == name


def test_a_name_is_cut():
    assert clean("x" * 10**6) == "x" * MAX_NAME


def test_names_do_not_repeat():
    assert unique("api", []) == "api"
    assert unique("api", ["API", "api 2"]) == "api 3"
    long = "x" * MAX_NAME
    assert unique(long, [long]) == "x" * (MAX_NAME - 2) + " 2"


def test_a_path_shows_what_it_hides():
    assert visible("/a/\u202eb\n c") == "/a/\ufffdb\ufffd c"


def test_what_is_sent_has_nothing_that_a_terminal_would_obey():
    text = "\r\none\x1b[201~\r\ttwo  \r\n\u202ethree\x03\x7f\n\n"
    clean_text = names.readable(text)
    assert clean_text == "one\ufffd[201~\n    two\n\ufffdthree\ufffd\ufffd"
    assert names.readable(clean_text) == clean_text


@pytest.mark.parametrize(("path", "on_a_mac"), [
    ("/a/b-1_2.png", "/a/b-1_2.png"), ("/a b/ñ 100%.png", "/a\\ b/ñ\\ 100%.png"), ("/a/$(x)`y`;&|'\"!*.txt", "/a/\\$\\(x\\)\\`y\\`\\;\\&\\|\\'\\\"\\!\\*.txt"),
    ("/a/10.30\u202fAM.png", "/a/10.30\u202fAM.png"), ("/a/👨\u200d👩.png", "/a/👨\u200d👩.png"), ("/a/back\\slash", "/a/back\\\\slash"),
    ("/a/x\ny", ""), ("/a/\x1b[201~", ""), ("/a/\u2028", ""), ("/a/\udcff", "")])
def test_a_dropped_path_is_one_word_for_the_shell(path, on_a_mac):
    assert as_dropped(path, windows=False) == on_a_mac
    if on_a_mac and sys.platform != "win32":
        for shell in ("/bin/sh", "/bin/zsh"):
            if os.path.exists(shell):
                assert subprocess.run([shell, "-c", f"printf %s {on_a_mac}"], capture_output=True).stdout.decode() == path


@pytest.mark.parametrize(("path", "on_windows"), [
    ("C:\\a\\b.png", "C:\\a\\b.png"), ("C:\\a b\\ñ.png", '"C:\\a b\\ñ.png"'), ("C:\\a&b;c.txt", '"C:\\a&b;c.txt"'),
    ("C:\\it's $(x)`.txt", "'C:\\it''s $(x)`.txt'"), ("C:\\a\u201db c", "'C:\\a\u201db c'"), ("C:\\$a\u2019b.txt", "'C:\\$a\u2019\u2019b.txt'"), ("C:\\it's.txt", '"C:\\it\'s.txt"'), ("C:\\a\nb", "")])
def test_a_dropped_path_on_windows(path, on_windows):
    assert as_dropped(path, windows=True) == on_windows
