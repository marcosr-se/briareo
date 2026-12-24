"""Changing one version for another, with pretend apps in a folder of the test."""

import io
import json
import os
import plistlib
import stat
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

from signing import key, sign

from briareo import install, signed
from briareo.files import take, write_file
from briareo.install import MARK, OPENED, PROGRAM, TOP, Problem

MAC = sys.platform == "darwin"
ABOUT = {"CFBundleShortVersionString": "1.2.0", "CFBundleIdentifier": install.IDENTIFIER}


def zipped(**more):
    """More is what to add, by its path. A link is a text with "->" at the start."""
    files = {f"{TOP}/{PROGRAM.as_posix()}": "new"} | ({} if MAC else {f"{TOP}/briareo-hook.exe": "hook"})
    if MAC:
        files |= {f"{TOP}/Contents/Info.plist": plistlib.dumps(ABOUT).decode(), f"{TOP}/Contents/Frameworks/lib": "lib",
                  f"{TOP}/Contents/Resources/lib": "->../Frameworks/lib"}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as made:
        for name, text in (files | more).items():
            entry = zipfile.ZipInfo(name)
            link = text.startswith("->")
            entry.external_attr = ((stat.S_IFLNK | 0o755) if link else stat.S_IFREG | (0o755 if name.endswith(PROGRAM.name) else 0o644)) << 16
            made.writestr(entry, text.removeprefix("->"))
    return out.getvalue()


def test_the_app_comes_out_as_it_was(tmp_path):
    app = install.extract(zipped(), tmp_path)
    assert (app / PROGRAM).read_text() == "new"
    if MAC:
        assert os.access(app / PROGRAM, os.X_OK) and not os.access(app / "Contents" / "Info.plist", os.X_OK)
        assert os.readlink(app / "Contents" / "Resources" / "lib") == "../Frameworks/lib"
        assert (app / "Contents" / "Resources" / "lib").read_text() == "lib"


@pytest.mark.parametrize("more", [
    {"other": "x"}, {f"{TOP}/../../out": "x"}, {"/out": "x"}, {f"{TOP}//out": "x"}, {f"{TOP}/C:x": "x"}, {f"{TOP}/./x": "x"},
    *([{f"{TOP}/a\\b": "x"}, {f"{TOP}/link": "->/etc"}, {f"{TOP}/link": "->../out"}, {f"{TOP}/a/link": "->../../out"}, {f"{TOP}/link": "->.."}] if MAC else [])])
def test_nothing_comes_out_of_its_place(tmp_path, more):
    (tmp_path / "in").mkdir()
    with pytest.raises(Problem):
        install.extract(zipped(**more), tmp_path / "in")
    assert not [path for path in tmp_path.rglob("*") if path.name in ("link", "out", "other")]


def test_nothing_is_written_through_a_link(tmp_path):
    if not MAC:
        pytest.skip("the one for Windows has no links")
    with pytest.raises(OSError):
        install.extract(zipped(**{f"{TOP}/Contents/there": "->Frameworks", f"{TOP}/Contents/there/lib2": "x"}), tmp_path)
    assert not (tmp_path / TOP / "Contents" / "Frameworks" / "lib2").exists()


def test_a_huge_one_is_not_opened(tmp_path, monkeypatch):
    monkeypatch.setattr(install, "MOST_OPEN", 2)
    with pytest.raises(Problem, match="too big"):
        install.extract(zipped(), tmp_path)
    assert os.listdir(tmp_path) == []


def a_briareo(app, says="old"):
    (app / PROGRAM).parent.mkdir(parents=True)
    (app / PROGRAM).write_text(says)
    if MAC:
        (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps(ABOUT))
    else:
        (app / "briareo-hook.exe").write_text("hook")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A folder with the old app, as if Briareo ran from it, and the one of what it keeps."""
    app, state = tmp_path / "apps" / TOP, tmp_path / "state"
    a_briareo(app)
    state.mkdir()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(app / PROGRAM))
    return app.resolve(), state


def left(app):
    return [name for name in os.listdir(app.parent) if name != app.name]


def test_where_it_is_and_whether_it_can_be_changed(home, monkeypatch, tmp_path):
    app, _ = home
    assert install.place() == app and left(app) == []
    if MAC:
        app.parent.chmod(0o500)
        with pytest.raises(Problem, match="permission"):
            install.place()
        app.parent.chmod(0o700)
        for path, why in ((tmp_path / "AppTranslocation" / "x" / TOP, "Applications"), (tmp_path / "loose", "other things")):
            (path / PROGRAM).parent.mkdir(parents=True)
            (path / PROGRAM).write_text("x")
            monkeypatch.setattr(sys, "executable", str(path / PROGRAM))
            with pytest.raises(Problem, match=why):
                install.place()
    else:
        (app / "yours.txt").write_text("mine")
        with pytest.raises(Problem, match="other things"):
            install.place()
    monkeypatch.delattr(sys, "frozen")
    with pytest.raises(Problem, match="from its code"):
        install.place()


def test_it_is_left_ready_with_a_copy_of_the_old_one(home, monkeypatch):
    app, state = home
    started = []
    kept = {}

    def start(command, folder):
        started.append(command)
        kept.update({name: (folder / name).read_bytes() for name in ("update.zip", "update.json")})
        threading.Timer(0.3, (folder / "update.zip").unlink).start()
        return Pretend()

    monkeypatch.setattr(install, "_start", start)
    monkeypatch.setattr(install, "check", lambda app, version: None)
    (app.parent / f"{MARK}left").mkdir()
    (state / "previous").mkdir()
    (state / "previous" / "older").write_text("x")
    install.prepare(zipped(), b"signed", "1.2.0", state)
    ((program, what, plan),) = started
    assert Path(program) == state / "previous" / TOP / PROGRAM and Path(program).read_text() == "old" and what == "--replace"
    assert not (state / "previous" / "older").exists() and (app / PROGRAM).read_text() == "old" and left(app) == []
    assert json.loads(plan) == {"app": str(app), "state": str(state), "version": "1.2.0"}
    assert kept == {"update.zip": zipped(), "update.json": b"signed"} and not (state / "update.zip").exists()


@pytest.mark.parametrize("ended", [True, False])
def test_it_does_not_end_if_nobody_is_there_to_change_it(home, monkeypatch, ended):
    app, state = home
    copy = Pretend(ended)
    monkeypatch.setattr(install, "_start", lambda command, folder: copy)
    monkeypatch.setattr(install, "check", lambda app, version: None)
    monkeypatch.setattr(install, "STARTING", 0.3)
    with pytest.raises(Problem, match="by hand"):
        install.prepare(zipped(), b"signed", "1.2.0", state)
    assert copy.ended and (app / PROGRAM).read_text() == "old" and left(app) == []


@pytest.mark.parametrize("data", [b"", b"not a zip", zipped()[:-30], zipped(**{"other": "x"})])
def test_if_it_cannot_be_nothing_changes(home, monkeypatch, data):
    app, state = home
    monkeypatch.setattr(install, "_start", lambda *args: pytest.fail("it went on"))
    with pytest.raises(Problem):
        install.prepare(data, b"signed", "1.2.0", state)
    assert left(app) == [] and (app / PROGRAM).read_text() == "old" and not (state / "previous").exists()


@pytest.mark.skipif(not MAC, reason="only macOS signs its apps")
def test_a_mac_app_has_to_be_whole_and_that_version(tmp_path):
    app = tmp_path / "Briareo.app"
    (app / PROGRAM).parent.mkdir(parents=True)
    (app / PROGRAM).write_bytes(Path("/usr/bin/true").read_bytes())
    (app / PROGRAM).chmod(0o755)
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": "1.2.0", "CFBundleExecutable": "Briareo", "CFBundleIdentifier": "test.briareo"}))
    (app / "Contents" / "Resources").mkdir()
    (app / "Contents" / "Resources" / "text").write_text("x")
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(app)], check=True, capture_output=True)
    install.check(app, "1.2.0")
    with pytest.raises(Problem):
        install.check(app, "1.3.0")
    (app / "Contents" / "Resources" / "text").write_text("y")
    with pytest.raises(Problem):
        install.check(app, "1.2.0")


class Pretend:
    """The process of an app that has been opened."""

    def __init__(self, ended=False):
        self.ended = ended

    def poll(self):
        return 1 if self.ended else None

    def kill(self):
        self.ended = True

    def wait(self, seconds):
        pass


def leave(state, data=None, version="1.2.0", **more):
    data = zipped(**more) if data is None else data
    (state / "update.zip").write_bytes(data)
    (state / "update.json").write_bytes(sign(signed.write(version, {install.kind(): data})))


@pytest.fixture
def ready(home, monkeypatch):
    app, state = home
    leave(state)
    monkeypatch.setattr(install, "VERSION", "1.0.0")
    monkeypatch.setattr(signed, "KEY", key()[0])
    if MAC:  # these are not signed as macOS wants
        monkeypatch.setattr(install, "check", lambda app, version: None)
    for name, seconds in (("LEAVING", 1), ("MOVING", 0.5), ("OPENING", 0.5)):
        monkeypatch.setattr(install, name, seconds)
    return app, state, json.dumps({"app": str(app), "state": str(state), "version": "1.2.0"})


@pytest.mark.parametrize("wrong", ["another zip", "not signed", "no zip", "nothing", "older", "the same", "not a version", "another folder"])
def test_whoever_asks_it_only_puts_what_is_signed_in_a_briareo(ready, tmp_path, wrong):
    app, state, plan = ready
    said = json.loads(plan)
    if wrong == "another zip":
        (state / "update.zip").write_bytes(zipped(**{f"{TOP}/x": "x"}))
    if wrong == "not signed":
        whole = (state / "update.json").read_bytes()
        (state / "update.json").write_bytes(b"A" + whole[1:] if whole[:1] != b"A" else b"B" + whole[1:])
    if wrong in ("no zip", "nothing"):
        (state / "update.zip").unlink()
    if wrong == "nothing":
        (state / "update.json").unlink()
    if wrong in ("older", "the same", "not a version"):
        said["version"] = {"older": "0.9.0", "the same": "1.0.0", "not a version": "../1.2.0"}[wrong]
        leave(state, version=said["version"])
    if wrong == "another folder":
        yours = tmp_path / "Documents"
        yours.mkdir()
        (yours / "mine").write_text("mine")
        said["app"] = str(yours)
    assert not install.replace(json.dumps(said), lambda *args: pytest.fail("it went on"))
    assert (app / PROGRAM).read_text() == "old" and left(app) == []
    assert wrong != "another folder" or (yours / "mine").read_text() == "mine"


def test_the_new_one_takes_the_place_when_this_one_ends(ready):
    app, state, plan = ready
    write_file(state / OPENED, "1.2.0")  # of another time, which says nothing about this one
    lock, opened = take(state), []

    def open_app(it, folder):
        opened.append((it / PROGRAM).read_text())
        os.close(take(state))  # it is free for the one that opens
        assert install.said_open(state) == ""
        threading.Timer(0.1, write_file, (state / OPENED, "1.2.0")).start()
        return Pretend()

    threading.Timer(0.3, os.close, (lock,)).start()
    start = time.monotonic()
    assert install.replace(plan, open_app)
    assert time.monotonic() - start >= 0.3 and opened == ["new"] and (app / PROGRAM).read_text() == "new"
    assert left(app) == [] and install.went_back(state) == "" and not (state / "update.zip").exists()


@pytest.mark.parametrize("says", ["", "1.1.0"])
def test_the_old_one_comes_back_if_the_new_one_does_not_open(ready, says):
    app, state, plan = ready
    opened = []

    def open_app(it, folder):
        opened.append((it / PROGRAM).read_text())
        if says:
            write_file(state / OPENED, says)
        return Pretend(ended=not says)

    assert not install.replace(plan, open_app)
    assert opened == ["new", "old"] and (app / PROGRAM).read_text() == "old" and left(app) == []
    assert install.went_back(state) == "1.2.0" and install.went_back(state) == ""


def test_nothing_changes_while_briareo_goes_on(ready):
    app, state, plan = ready
    lock = take(state)
    assert not install.replace(plan, lambda *args: pytest.fail("it is still open"))
    os.close(lock)
    assert (app / PROGRAM).read_text() == "old" and left(app) == []


@pytest.mark.parametrize("fails", ["old", TOP])
def test_if_something_cannot_be_moved_the_old_one_is_opened(ready, monkeypatch, fails):
    app, state, plan = ready
    rename, opened = os.rename, []

    def some(one, there):
        if (Path(there) if fails == "old" else Path(one)).name == fails and Path(one).parent != app.parent or fails == "old" and Path(there).name == "old":
            raise PermissionError
        rename(one, there)

    monkeypatch.setattr(install.os, "rename", some)
    assert not install.replace(plan, lambda it, folder: opened.append((it / PROGRAM).read_text()) or Pretend())
    assert opened == ["old"] and left(app) == [] and install.went_back(state) == "1.2.0"


@pytest.mark.parametrize("text", ["", "<b>", "1.2", "1.2.0\n", "x" * 200])
def test_only_a_version_is_read_back(tmp_path, text):
    (tmp_path / "went-back").write_text(text)
    assert install.went_back(tmp_path) == "" and not (tmp_path / "went-back").exists()
