import io
import json

from briareo.usage import merge, read_usage, spent, status_main, to_warn


def limits(session, resets, week=10):
    return {"five_hour": {"used_percentage": session, "resets_at": resets},
            "seven_day": {"used_percentage": week, "resets_at": 900_000}}


def test_keeps_the_newest_figure():
    saved = merge({}, limits(40, 10_000))
    assert saved == {"session": {"used": 40, "resets": 10_000}, "week": {"used": 10, "resets": 900_000}}
    # An idle agent repeats an old figure.
    assert merge(saved, limits(25, 10_000)) == saved
    assert merge(saved, limits(55, 10_001))["session"]["used"] == 55
    # A new session starts from zero, and the old one cannot come back.
    fresh = merge(saved, limits(2, 28_000))
    assert fresh["session"]["used"] == 2
    assert merge(fresh, limits(40, 10_000)) == fresh
    assert merge(saved, {}) == saved


def test_saves_and_keeps_your_own_status_line(tmp_path, monkeypatch, capsys):
    (tmp_path / "settings.json").write_text(json.dumps({"statusLine": {"command": "echo mine"}}))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"rate_limits": limits(34.5, 10_000)})))
    status_main(tmp_path / "usage.json")
    assert read_usage(tmp_path / "usage.json")["session"]["used"] == 34.5
    assert capsys.readouterr().out == "mine\n"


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
