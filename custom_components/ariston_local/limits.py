"""What the gateway accepts for each parameter (self-contained, stdlib only).

The body (field 5001) of a Menu/Par reply lists, for every code read:

    entry { 1: code  2: min  3: max  4: allowed values (bitmask, enums only) }

in raw units, signed. A 0 is left out, protobuf-style. Bit n of the mask means
raw value n can be written: the season mode has 0x27 = 0, 1, 2, 5. A value can be
reported without being writable (a zone reads 0 when off; its mask is 2 and 3).
"""
from __future__ import annotations

from dataclasses import dataclass

try:
    from . import kura
except ImportError:  # imported standalone, by the tests and tools/
    import kura

# what a parameter with no real limit reports (the int16 range)
_UNBOUNDED = (-32768, 32767)


@dataclass(frozen=True)
class Limits:
    min: int = 0
    max: int = 0
    allowed: frozenset[int] | None = None  # None = not an enum, or not reported

    @property
    def bounded(self) -> bool:
        """Whether min/max is a usable range."""
        return self.min < self.max and (self.min, self.max) != _UNBOUNDED


def _allowed(mask: bytes) -> frozenset[int] | None:
    # Only one-byte masks have been seen; the byte order of a longer one is
    # unknown, so don't guess.
    if len(mask) != 1 or not mask[0]:
        return None
    return frozenset(n for n in range(8) if mask[0] >> n & 1)


def decode_reply_body_hex(body_hex: str) -> dict[str, Limits]:
    """Decode a Menu/Par reply body into {code: Limits}."""
    out: dict[str, Limits] = {}
    for field, wire, entry in kura._read_fields(bytes.fromhex(body_hex or "")):
        if field != 1 or wire != 2:
            continue
        code, lo, hi, allowed = None, 0, 0, None
        for num, kind, val in kura._read_fields(entry):
            if num == 1 and kind == 2:
                code = val.decode("utf-8", "replace")
            elif num == 2 and kind == 0:
                lo = kura._signed_varint(val)
            elif num == 3 and kind == 0:
                hi = kura._signed_varint(val)
            elif num == 4 and kind == 2:
                allowed = _allowed(val)
        if code:
            out[code] = Limits(lo, hi, allowed)
    return out
