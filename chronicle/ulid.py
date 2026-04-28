"""Tiny ULID generator.

Stdlib only. ULID = 48-bit ms timestamp + 80-bit randomness, lexicographically
sortable. We use the canonical Crockford base32 alphabet.

Why ULID over UUID4: chunk IDs are used as primary keys; lexicographic
sortability gives free time-ordering without an additional sort key.
"""

from __future__ import annotations

import os
import time

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32


def _encode(value: int, length: int) -> str:
    out = []
    for _ in range(length):
        out.append(_ALPHABET[value & 0x1F])
        value >>= 5
    return "".join(reversed(out))


def generate_ulid() -> str:
    """Return a 26-char ULID string."""
    ts_ms = int(time.time() * 1000) & ((1 << 48) - 1)
    rand = int.from_bytes(os.urandom(10), "big")
    return _encode(ts_ms, 10) + _encode(rand, 16)


__all__ = ["generate_ulid"]
