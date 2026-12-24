"""Whether there is a newer version and getting it, from a server of our own instead of GitHub."""

import threading
import time
import tomllib
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from signing import key, sign

import briareo
from briareo import install, signed, updates

HERE = "https://github.com/marcosr-se/briareo/releases"


def test_the_version_is_that_of_the_project():
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text("utf-8"))["project"]
    assert briareo.VERSION == project["version"]


@contextmanager
def server(answers):
    """Each path with its code, its headers and what it gives."""
    asked = []

    class Answer(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append((self.command, self.path, dict(self.headers)))
            code, headers, body = answers.get(self.path, (404, {}, b""))
            self.send_response(code)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command == "GET":
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

        do_HEAD = do_GET

        def log_message(self, *args):
            pass

    it = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    threading.Thread(target=it.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{it.server_port}", asked
    finally:
        it.shutdown()
        it.server_close()


@pytest.mark.parametrize(("code", "to", "version"), [
    (302, f"{HERE}/tag/v1.2.3", "1.2.3"), (301, f"{HERE}/tag/v10.0.12", "10.0.12"), (302, f"{HERE}/tag/v01.2.3", ""),
    (302, HERE, ""), (302, f"{HERE}/tag/v1.2", ""), (302, f"{HERE}/tag/<b>1.2.3", ""), (302, f"{HERE}/tag/v1.2.3<b>", ""),
    (302, f"{HERE}/tag/v99999.1.1", ""), (302, "https://example.invalid/releases/tag/v1.2.3", ""),
    (302, None, ""), (200, None, ""), (404, f"{HERE}/tag/v1.2.3", ""), (500, None, "")])
def test_only_a_version_is_taken_from_the_answer(code, to, version):
    with server({"/latest": (code, {"Location": to} if to else {}, b"")}) as (here, asked):
        assert updates.last(f"{here}/latest") == version
    ((how, path, headers),) = asked  # it does not go where it is sent
    assert (how, path) == ("HEAD", "/latest") and headers["User-Agent"] == "Briareo"
    assert headers.keys() <= {"Host", "User-Agent", "Connection", "Accept-Encoding"}


def test_nothing_happens_if_there_is_no_answer():
    assert updates.last("http://127.0.0.1:9/latest") == "" and updates.last("nothing") == ""


@pytest.fixture
def one(monkeypatch, tmp_path):
    """Updates that have found the version 1.2.0, and all that they have said."""
    monkeypatch.setattr(updates, "VERSION", "1.0.0")
    monkeypatch.setattr(signed, "KEY", key()[0])
    monkeypatch.setattr(install, "kind", lambda: "apple")
    monkeypatch.setattr(install, "place", lambda: tmp_path / "Briareo.app")
    said = []
    it = updates.Updates(lambda: True, said.append, tmp_path, lambda: "1.2.0")
    it.look()
    assert said == [{"version": "1.2.0", "stage": "out", "text": "", "percent": 0}]
    return it, said


@pytest.mark.parametrize(("version", "told"), [("", False), ("1.0.0", False), ("0.9.9", False), ("1.0.1", True), ("1.10.0", True), ("2.0.0", True)])
def test_it_only_tells_of_a_newer_one(one, tmp_path, version, told):
    said = []
    updates.Updates(lambda: True, said.append, tmp_path, lambda: version).look()
    assert [it["version"] for it in said] == ([version] if told else [])


def test_it_says_why_it_has_to_be_by_hand(one, tmp_path, monkeypatch):
    def cannot():
        raise install.Problem("Because.")

    monkeypatch.setattr(install, "place", cannot)
    said = []
    it = updates.Updates(lambda: True, said.append, tmp_path, lambda: "1.2.0")
    it.look()
    it.get()
    assert [(one["stage"], one["text"]) for one in said] == [("by hand", "Because.")] and not it.put()


def test_it_asks_again_later_and_only_if_you_want(tmp_path):
    asked, wanted = [], [False]
    it = updates.Updates(lambda: wanted[0], lambda said: None, tmp_path, lambda: asked.append(1) or "")
    it.start(0, 0.01)
    time.sleep(0.1)
    assert not asked
    wanted[0] = True
    end = time.monotonic() + 5
    while len(asked) < 3 and time.monotonic() < end:
        time.sleep(0.01)
    it.end()
    assert len(asked) >= 3


APP = bytes(range(256)) * 4000
SIGNED = sign(signed.write("1.2.0", {"apple": APP}))
GOOD = {"/v1.2.0/update.json": (200, {}, SIGNED), "/v1.2.0/Briareo-v1.2.0-apple.zip": (200, {}, APP)}


def got(one, monkeypatch, answers):
    it, said = one
    with server(answers) as (here, asked):
        monkeypatch.setattr(updates, "FILES", here)
        it.get()
    return said[-1], [path for _, path, _ in asked]


def test_what_is_signed_is_got_and_put_when_you_say(one, monkeypatch, tmp_path):
    put = []
    monkeypatch.setattr(install, "prepare", lambda *args: put.append(args))
    it, said = one
    assert not it.put() and not put
    last, _ = got(one, monkeypatch, GOOD)
    assert last["stage"] == "ready" and not put
    assert [one["percent"] for one in said if one["stage"] == "loading"] == sorted({one["percent"] for one in said if one["stage"] == "loading"})
    it.look()  # the one of every day
    assert said[-1]["stage"] == "ready"
    assert it.put() and put == [(APP, SIGNED, "1.2.0", tmp_path)] and said[-1]["stage"] == "installing"


@pytest.mark.parametrize(("change", "why"), [
    ({"/v1.2.0/update.json": (404, {}, b"")}, "only be installed by hand"),
    ({"/v1.2.0/update.json": (500, {}, b"")}, "could not be downloaded"),
    ({"/v1.2.0/update.json": (200, {}, SIGNED[:-1])}, "not signed by the author"),
    ({"/v1.2.0/update.json": (200, {}, sign(signed.write("1.1.0", {"apple": APP})))}, "not signed by the author"),
    ({"/v1.2.0/update.json": (200, {}, SIGNED + b" " * signed.MOST_TEXT)}, "could not be downloaded"),
    ({"/v1.2.0/Briareo-v1.2.0-apple.zip": (200, {}, APP[:-1] + b"x")}, "not what the author signed"),
    ({"/v1.2.0/Briareo-v1.2.0-apple.zip": (200, {}, APP[:-1])}, "could not be downloaded"),
    ({"/v1.2.0/Briareo-v1.2.0-apple.zip": (200, {}, APP + b"x")}, "could not be downloaded"),
    ({"/v1.2.0/Briareo-v1.2.0-apple.zip": (302, {"Location": "http://example.invalid/"}, b"")}, "could not be downloaded"),
    ({"/v1.2.0/Briareo-v1.2.0-apple.zip": (302, {"Location": "file:///etc/hosts"}, b"")}, "could not be downloaded"),
])
def test_nothing_else_is_installed(one, monkeypatch, change, why):
    last, asked = got(one, monkeypatch, GOOD | change)
    assert last["stage"] == "problem" and why in last["text"] and not one[0].put()
    if "update.json" in next(iter(change)):
        assert asked == ["/v1.2.0/update.json"]  # the rest is not even downloaded
    assert got(one, monkeypatch, GOOD)[0]["stage"] == "ready"  # it can be tried again


def test_the_download_can_be_stopped(one, monkeypatch):
    it, said = one
    tell = it._tell
    monkeypatch.setattr(it, "_tell", lambda now: (tell(now), it.cancel() if now["percent"] else None))
    assert got(one, monkeypatch, GOOD)[0]["stage"] == "out" and not it.put()


def test_what_fails_when_putting_it_is_told(one, monkeypatch):
    def fails(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(install, "prepare", fails)
    assert got(one, monkeypatch, GOOD)[0]["stage"] == "ready"
    assert not one[0].put() and one[1][-1] == {"version": "1.2.0", "stage": "problem", "percent": 0, "text": "It could not be installed: No space left on device."}


def test_the_one_that_did_not_work_is_not_offered_as_new(one, tmp_path):
    said = []
    it = updates.Updates(lambda: True, said.append, tmp_path, lambda: "1.2.0")
    it.went_back("1.2.0")
    it.look()
    assert len(said) == 1 and said[0]["stage"] == "problem" and "1.2.0 did not open here, so this is again 1.0.0." == said[0]["text"]
