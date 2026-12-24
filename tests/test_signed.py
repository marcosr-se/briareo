"""Only what the author has signed is taken for good."""

import base64
import hashlib
import json

import pytest
from signing import block, key, raw, sign

from briareo import signed

PUBLIC = key()[0]
TEXT = signed.write("1.2.0", {"windows": b"for windows", "apple": b"for apple"})


def read(whole, version="1.2.0", kind="windows"):
    return signed.read(whole, version, kind, PUBLIC)


def test_what_is_signed_is_read():
    assert read(sign(TEXT)) == (11, hashlib.sha256(b"for windows").hexdigest())
    assert read(sign(TEXT), kind="apple") == (9, hashlib.sha256(b"for apple").hexdigest())


@pytest.mark.parametrize(("version", "kind"), [("1.1.0", "windows"), ("1.2.1", "windows"), ("1.2.0", "intel"), ("1.2.0", "other")])
def test_it_is_only_good_for_that_version_and_that_computer(version, kind):
    assert read(sign(TEXT), version, kind) is None


def test_nothing_else_is(monkeypatch):
    good = sign(TEXT)
    signature = base64.b64decode(good.partition(b"\n")[0])
    number = int.from_bytes(signature)
    b64 = base64.b64encode
    wrong = {
        "nothing": b"", "only the text": TEXT, "no signature": b"\n" + TEXT, "not base64": b"@@@@\n" + TEXT,
        "another text": good.replace(b'"size": 11', b'"size": 12'), "a space more": good + b" ",
        "one bit": b64(bytes([signature[0], signature[1] ^ 1]) + signature[2:]) + b"\n" + TEXT,
        "zeros": b64(bytes(256)) + b"\n" + TEXT, "a one": b64((1).to_bytes(256)) + b"\n" + TEXT,
        "short": b64(signature[1:]) + b"\n" + TEXT, "long": b64(b"\0" + signature) + b"\n" + TEXT,
        "for something else": b64(raw(block(TEXT, b""))) + b"\n" + TEXT,
        # With less filling and rubbish at the end, which is how signatures were forged in others.
        "rubbish at the end": b64(raw((b"\0\1" + b"\xff" * 8 + b"\0" + signed._SHA256 + hashlib.sha256(signed.PURPOSE + TEXT).digest()).ljust(256, b"\7"))) + b"\n" + TEXT,
        "signed but not JSON": sign(b"{"), "signed but a list": sign(b"[]"), "too long": sign(TEXT + b" " * signed.MOST_TEXT),
    }
    if (more := number + PUBLIC) < 1 << 2048:
        wrong["the same with the key added"] = b64(more.to_bytes(256)) + b"\n" + TEXT
    assert {name: read(one) for name, one in wrong.items() if read(one) is not None} == {}
    assert signed.read(good, "1.2.0", "windows", PUBLIC + 2) is None
    monkeypatch.setattr(signed, "KEY", 0)  # without a key nothing is good
    assert signed.read(good, "1.2.0", "windows") is None


@pytest.mark.parametrize("change", [
    {"size": 0}, {"size": -1}, {"size": True}, {"size": "11"}, {"size": signed.MOST_SIZE + 1}, {"sha256": 7}])
def test_what_makes_no_sense_is_not_taken_even_if_it_is_signed(change):
    said = json.loads(TEXT)
    said["files"]["windows"] |= change
    assert read(sign(json.dumps(said).encode())) is None


def test_the_real_key_is_strong():
    assert signed.KEY.bit_length() == 4096 and signed.KEY % 2 and signed.EXPONENT == 65537
