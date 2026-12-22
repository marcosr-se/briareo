import io
import json

from briareo.usage import merge, read_usage, status_main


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
