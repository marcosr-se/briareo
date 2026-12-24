"""A key only for the tests, and what the author does with the real one."""

import base64
import functools
import hashlib
import random

from briareo import signed


@functools.cache
def key() -> tuple[int, int]:
    """The public number and the private one. Always the same, so it is worth nothing."""
    some = random.Random(7)

    def prime() -> int:
        while True:
            one = some.getrandbits(1024) | 1 << 1023 | 1 << 1022 | 1
            if all(one % small for small in range(3, 2000, 2)) and one % signed.EXPONENT != 1 and pow(2, one - 1, one) == 1:
                return one

    p, q = prime(), prime()
    return p * q, pow(signed.EXPONENT, -1, (p - 1) * (q - 1))


def block(text: bytes, purpose: bytes = signed.PURPOSE) -> bytes:
    right = signed._SHA256 + hashlib.sha256(purpose + text).digest()
    return b"\0\1" + b"\xff" * (256 - 3 - len(right)) + b"\0" + right


def raw(whole: bytes) -> bytes:
    public, private = key()
    return pow(int.from_bytes(whole), private, public).to_bytes(256)


def sign(text: bytes) -> bytes:
    return base64.b64encode(raw(block(text))) + b"\n" + text
