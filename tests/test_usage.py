import io
import json

import pytest

from briareo import usage
from briareo.channel import Refused
from briareo.usage import merge, read_usage, save, spent, status_main, still_warned, to_warn, told


def limits(session, resets, week=10):
    return {"five_hour": {"used_percentage": session, "resets_at": resets},
            "seven_day": {"used_percentage": week, "resets_at": 600_000}}


def merged(saved, limits, now, before={}):
    return merge(saved, told(limits, now), before, now)


def test_keeps_the_newest_figure():
    first = told(limits(40, 10_000), 5000)
    saved = merge({}, first, {}, 5000)
    assert saved == {"session": {"used": 40, "resets": 10_000}, "week": {"used": 10, "resets": 600_000}}
    assert merged(saved, limits(55, 10_001), 5000, first)["session"]["used"] == 55
    # An idle agent repeats an old figure.
    newer = merged(saved, limits(55, 10_000), 5000)
    assert merge(newer, first, first, 5000) == newer
    # A new session starts from zero, and the old one cannot come back.
    fresh = merged(saved, limits(2, 25_000), 11_000, first)
    assert fresh["session"]["used"] == 2
    assert merged(fresh, limits(40, 10_000), 11_000) == fresh
    assert merged(saved, {}, 5000) == saved


def test_a_limit_that_is_reset_before_its_time_goes_down():
    first = told(limits(27, 10_000, week=94), 5000)
    saved = merge({}, first, {}, 5000)
    after = merged(saved, limits(29, 10_000, week=4), 5000, first)
    assert after == {"session": {"used": 29, "resets": 10_000}, "week": {"used": 4, "resets": 600_000}}
    assert merge(after, first, first, 5000) == after  # another agent that has not replied since
    # And it can be warned about again.
    warned = {"week": [80, 600_000], "session": [80, 10_000]}
    assert still_warned(warned, after) == {}
    assert still_warned(warned, {"week": {"used": 79, "resets": 600_000}}) == warned


@pytest.mark.parametrize("wrong", [
    None, 7, {"used_percentage": -1, "resets_at": 10_000}, {"used_percentage": True, "resets_at": 10_000},
    {"used_percentage": 3, "resets_at": float("inf")}, {"used_percentage": float("nan"), "resets_at": 10_000},
    {"used_percentage": 3, "resets_at": 5000 + 7 * 3600}])  # a session is five hours
def test_a_figure_that_cannot_be_true_is_left_out(wrong):
    assert told({"five_hour": wrong}, 5000) == {}


def test_what_is_kept_for_the_next_time_is_checked(tmp_path):
    path = tmp_path / "usage.json"
    good = {"session": {"used": 1, "resets": 2}}
    save(path, good)
    assert read_usage(path) == good and list(tmp_path.iterdir()) == [path]
    for wrong in ("", "[]", '{"session": 1}', '{"session": {"used": "x", "resets": 1}}', '{"session": {"used": 1}}', '{"other": {}}',
                  '{"session": {"used": 1, "resets": Infinity}}', '{"session": {"used": NaN, "resets": 1}}', "[" * 100_000):
        path.write_text(wrong)
        assert read_usage(path) == {}


@pytest.mark.parametrize("there", [True, False])
def test_your_own_status_line_is_kept(tmp_path, monkeypatch, capsys, there):
    heard = []

    def say(address, event, patience):
        heard.append((address, event))
        if not there:
            raise Refused

    (tmp_path / "settings.json").write_text(json.dumps({"statusLine": {"command": "echo mine"}}))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(usage, "say", say)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"rate_limits": limits(34.5, 10_000), "effort": {"level": "max"}})))
    status_main("address")
    assert heard == [("address", {"event": "Limits", "limits": limits(34.5, 10_000), "effort": "max"})]
    assert capsys.readouterr().out == "mine\n"


def test_the_model_and_the_context_are_told_only_if_they_are_right():
    assert usage.mind({"model": {"id": "x", "display_name": "Opus 5.6 (1M context)"}, "context_window": {"used_percentage": 41.6}}) == {
        "model": "Opus 5.6 (1M context)", "context": 42}
    assert usage.mind({"context_window": {"used_percentage": 100.4}}) == {"context": 100}
    for wrong in (None, "x", True, -1, float("nan"), float("inf"), [], 1e9):
        assert usage.mind({"model": {"display_name": "a\nb"}, "context_window": {"used_percentage": wrong}}) == {}
        assert usage.mind({"model": wrong, "context_window": wrong}) == {}


def test_warns_once_for_each_level_of_each_limit():
    def usage(session, resets=10_000):
        return {"session": {"used": session, "resets": resets}, "week": {"used": 10, "resets": 90_000}}

    assert to_warn(usage(79.9), {}, 5000) == []
    assert to_warn(usage(80), {}, 5000) == [("session", 80, 10_000)]
    told = {"session": [80, 10_000]}
    assert to_warn(usage(94), told, 5000) == [] == to_warn(usage(94, 10_030), told, 5000)
    assert to_warn(usage(96), told, 5000) == [("session", 95, 10_000)] == to_warn(usage(96), {}, 5000)
    assert to_warn(usage(81, 28_000), told, 11_000) == [("session", 80, 28_000)]  # another session
    assert to_warn(usage(99), {}, 10_001) == []  # it has already reset
    for wrong in (float("nan"), float("inf"), "x", None, True):
        assert to_warn(usage(99, wrong), {}, 5000) == [] == to_warn({"session": wrong}, {}, 5000)


def test_what_a_conversation_has_spent():
    tokens = {"input": 10, "output": 5, "reasoning": 1, "cache": {"read": 100, "write": 4}}
    assert spent({"cost": 0.25, "tokens": tokens}) == {"cost": 0.25, "tokens": 120, "cached": 100}
    for wrong in ({}, {"tokens": 3}, {"tokens": tokens, "cost": "x"}, {"tokens": tokens, "cost": float("nan")},
                  {"tokens": tokens | {"input": -1}}, {"tokens": tokens | {"cache": 1}}):
        assert spent(wrong) is None
