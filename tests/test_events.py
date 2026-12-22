import json
import stat
import subprocess
import sys

from briareo.events import (
    HOOK_EVENTS, IDLE, WAITING, WORKING, LogReader, settings_for, state_after, update_dangers,
)


def run_hook(log, payload):
    return subprocess.run([sys.executable, "-m", "briareo.events", str(log)],
                          input=json.dumps(payload), text=True, capture_output=True, check=True)


def test_hook_registra_y_pide_confirmacion(tmp_path):
    log = tmp_path / "a.jsonl"
    call = {"hook_event_name": "PreToolUse", "tool_name": "Bash"}
    assert run_hook(log, call | {"tool_input": {"command": "ls"}}).stdout == ""
    out = run_hook(log, call | {"tool_input": {"command": "rm -rf ~"}}).stdout
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "ask"
    assert [e["detail"] for e in LogReader(log).read_new()] == ["ls", "rm -rf ~"]
    assert stat.S_IMODE(log.stat().st_mode) == 0o600


def test_lector_espera_lineas_completas(tmp_path):
    log = tmp_path / "a.jsonl"
    reader = LogReader(log)
    assert reader.read_new() == []
    log.write_text('{"a": 1}\n{"a": ')
    assert reader.read_new() == [{"a": 1}]
    with log.open("a") as file:
        file.write("2}\n")
    assert reader.read_new() == [{"a": 2}]


def test_estados():
    assert state_after({"event": "UserPromptSubmit"}, IDLE) == WORKING
    assert state_after({"event": "Notification", "kind": "permission_prompt"}, WORKING) == WAITING
    assert state_after({"event": "Notification", "kind": "idle_prompt"}, IDLE) == IDLE
    assert state_after({"event": "Stop"}, WORKING) == IDLE


def test_ajustes_validos(tmp_path):
    assert set(json.loads(settings_for(tmp_path / "a b"))["hooks"]) == set(HOOK_EVENTS)


def test_peligro_hasta_que_se_resuelve():
    risky = {"event": "PreToolUse", "id": "1", "findings": [{"level": "critico", "why": "x"}]}
    dangers = {}
    assert update_dangers(risky, dangers)
    # Otro comando en paralelo no apaga el aviso.
    assert not update_dangers({"event": "PreToolUse", "id": "2", "findings": []}, dangers)
    update_dangers({"event": "PostToolUse", "id": "2"}, dangers)
    assert dangers == {"1": "x"}
    for end in ({"event": "PostToolUse", "id": "1"}, {"event": "PostToolUseFailure", "id": "1"},
                {"event": "Interrupt"}, {"event": "Stop"}):
        update_dangers(risky, dangers)
        update_dangers(end, dangers)
        assert dangers == {}
