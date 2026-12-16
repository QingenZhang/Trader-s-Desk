"""ULID-style ids: time-ordered, 26 Crockford base32 characters."""

from __future__ import annotations

import os
import time

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_last = [0, 0]


def new_id() -> str:
    ms = int(time.time() * 1000)
    rand = int.from_bytes(os.urandom(10), "big")
    if ms == _last[0]:
        rand = (_last[1] + 1) % (1 << 80)  # keep ids monotonic within one millisecond
    _last[:] = [ms, rand]
    value = (ms << 80) | rand
    chars = []
    for _ in range(26):
        chars.append(_ALPHABET[value & 31])
        value >>= 5
    return "".join(reversed(chars))
