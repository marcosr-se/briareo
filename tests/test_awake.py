from briareo import awake


def test_the_system_is_only_asked_when_something_changes(monkeypatch):
    asked, now, plugged = [], [100.0], [True]
    monkeypatch.setattr(awake.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(awake, "plugged_in", lambda: plugged[0])
    monkeypatch.setattr(awake, "hold", lambda: asked.append("hold") or "held")
    monkeypatch.setattr(awake, "release", lambda held: asked.append(held))
    one = awake.Awake()
    one.update(False)
    one.update(True)
    one.update(True)
    assert asked == ["hold"]
    plugged[0] = False
    one.update(True)
    assert asked == ["hold"]  # it does not look at the power every time
    now[0] += awake.CHECK_PAUSE
    one.update(True)
    assert asked == ["hold", "held"]
    plugged[0] = True
    now[0] += awake.CHECK_PAUSE
    one.update(True)
    one.update(False)
    assert asked == ["hold", "held"] * 2
