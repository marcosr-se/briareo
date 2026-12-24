"""Whether there is a newer version, without asking GitHub."""

import threading
import time
import tomllib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

import briareo
from briareo import updates

HERE = "https://github.com/marcosr-se/briareo/releases"


def test_the_version_is_that_of_the_project():
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text("utf-8"))["project"]
    assert briareo.VERSION == project["version"]


@pytest.mark.parametrize(("code", "to", "version"), [
    (302, f"{HERE}/tag/v1.2.3", "1.2.3"), (302, f"{HERE}/tag/v01.2.3", "1.2.3"), (301, f"{HERE}/tag/v10.0.12", "10.0.12"),
    (302, HERE, ""), (302, f"{HERE}/tag/v1.2", ""), (302, f"{HERE}/tag/<b>1.2.3", ""), (302, f"{HERE}/tag/v99999.1.1", ""),
    (302, None, ""), (200, None, ""), (404, f"{HERE}/tag/v1.2.3", ""), (500, None, "")])
def test_only_a_version_is_taken_from_the_answer(code, to, version):
    asked = []

    class Answer(BaseHTTPRequestHandler):
        def do_HEAD(self):
            asked.append((self.path, dict(self.headers)))
            self.send_response(code)
            if to:
                self.send_header("Location", to)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Answer)
    threading.Thread(target=server.handle_request, daemon=True).start()
    try:
        assert updates.last(f"http://127.0.0.1:{server.server_port}/latest") == version
    finally:
        server.server_close()
    ((path, headers),) = asked  # it does not go where it is sent
    assert path == "/latest" and headers["User-Agent"] == "Briareo" and headers.keys() <= {"Host", "User-Agent", "Connection", "Accept-Encoding"}


def test_nothing_happens_if_there_is_no_answer():
    assert updates.last("http://127.0.0.1:9/latest") == "" and updates.last("nothing") == ""


@pytest.mark.parametrize(("version", "told"), [("", False), ("1.0.0", False), ("0.9.9", False), ("1.0.1", True), ("1.10.0", True), ("2.0.0", True)])
def test_it_only_tells_of_a_newer_one(monkeypatch, version, told):
    monkeypatch.setattr(updates, "VERSION", "1.0.0")
    found = []
    updates.Updates(lambda: True, found.append, lambda: version).look()
    assert found == ([version] if told else [])


def test_it_asks_again_later_and_only_if_you_want():
    asked, wanted = [], [False]
    one = updates.Updates(lambda: wanted[0], lambda version: None, lambda: asked.append(1) or "")
    one.start(0, 0.01)
    time.sleep(0.1)
    assert not asked
    wanted[0] = True
    end = time.monotonic() + 5
    while len(asked) < 3 and time.monotonic() < end:
        time.sleep(0.01)
    one.stop()
    assert len(asked) >= 3
