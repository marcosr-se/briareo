import unicodedata

import pytest

from briareo.names import MAX_NAME, clean, unique, visible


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
