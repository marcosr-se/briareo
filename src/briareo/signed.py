"""What the author of Briareo has signed about a version: how big each download is and its fingerprint.

The key that signs is not on GitHub, so whoever got into the account there could publish something,
but not make Briareo install it. RSA because checking it takes a few lines and nothing from others.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re

# The public half. The other one never leaves the computer of the author, and is locked there.
KEY = int(
    "c9e8a594b0237093d2e00a17e0583b03eb303e14f6cb612f30f87d9558937616dc5143a9fda3895b818e574904bb55b58f1de5578c7fdedeeeb89ff8167d6cd6"
    "88eadb06e58613cc98c0fa7753e646b4f08aa21a7e64c114257d5e164cc55870b1f26c6a0e22dac92a75eb119c9ef2c1c33f73b685ca5a613d58ea9763223d16"
    "4b04ddd6a257235f0e11582f337f3b0bbe22a7c1b55ea2246a23d4d48f50b8819b008d8128c42349ad925ff0a26a5684832cf00ed91485876ef8105234e3e372"
    "024cf90dde9d8b8d3511592558a860b37efef225b5fa948d8a2b59fdc32214b25f5710595578b4b1ee2010ea9ce5c47ae1124c7ff434254071505b9401ba59c3"
    "f4d030dadc08b723bc93d4de47b031f0ca508324daa3cbb87c52bfb39a4e6a7e78c9d954940bd1399d7cac1b44bfbe42f0b158dfffaabeabd8800957b1420134"
    "ddee85e9d1465e15fa3801884731781520970a149b3a106a31efc94ac4794f37ebe01b7fcb7aa54cb458873bba7a8fd9478f3508508409ced4da8e6235ff9ff4"
    "6c0e4cbe53e4a4d8f8c1158f87a7c26d4b2445afdadce6b405ad25282df861307f183f334446a5982e0ee21f7594cdddabe1f9891becb75df61c6571532ebccb"
    "e9cbed9f2201890c41e115c8919409b15daf90e9e33ea4ee0cf76c31f7afea29ec14ba5e765281553dd8c41c52550ce3c8471fdbd8c7a48da8a5121ffae4c6ad", 16)
EXPONENT = 65537
MOST_TEXT = 20_000  # bytes, of what is signed and its signature
MOST_SIZE = 300_000_000  # of a download
KINDS = ("apple", "intel", "windows")
VERSION = re.compile(r"(?:0|[1-9][0-9]{0,3})(?:\.(?:0|[1-9][0-9]{0,3})){2}")
# So that a signature made for anything else is not good for this.
PURPOSE = b"Briareo update 1\n"
_SHA256 = bytes.fromhex("3031300d060960864801650304020105000420")  # what goes before the fingerprint, in RFC 8017


def numbers(version: str) -> tuple[int, ...]:
    return tuple(int(number) for number in version.split("."))


def is_signed(text: bytes, signature: bytes, key: int) -> bool:
    size = (key.bit_length() + 7) // 8
    if size < 256 or len(signature) != size or (number := int.from_bytes(signature)) >= key:
        return False
    # The whole block has to be the only right one. Taking it apart to look for the fingerprint is how others got it wrong.
    right = _SHA256 + hashlib.sha256(PURPOSE + text).digest()
    return pow(number, EXPONENT, key).to_bytes(size) == b"\0\1" + b"\xff" * (size - 3 - len(right)) + b"\0" + right


def write(version: str, files: dict[str, bytes]) -> bytes:
    """What has to be signed."""
    return json.dumps({"version": version, "files": {
        kind: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()} for kind, data in sorted(files.items())}}).encode()


def read(whole: bytes, version: str, kind: str, key: int | None = None) -> tuple[int, str] | None:
    """The size and the fingerprint of a download, or None if the author did not sign them for that version."""
    signature, _, text = whole[:MOST_TEXT].partition(b"\n")
    try:
        if not is_signed(text, base64.b64decode(signature, validate=True), KEY if key is None else key):
            return None
        said = json.loads(text)
        size, sha256 = said["files"][kind]["size"], said["files"][kind]["sha256"]
    except (binascii.Error, ValueError, KeyError, TypeError, RecursionError):
        return None
    if said["version"] != version or type(size) is not int or not 0 < size <= MOST_SIZE or not isinstance(sha256, str):
        return None
    return size, sha256
