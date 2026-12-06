"""The data model's tags (spec 3.2), and the few values quiddity holds
internally that Python has no type for:

    Set                set: order does not count, repeats do
    Map                map: a list of (key, value) entries, which may repeat
                       a key (spec 2.1), as JSON text can
    Instant, Duration  integer nanoseconds, kept apart from integers so that
                       identities can accept them as they are

Values are written by ``_value``, as they are walked; none of these is built
for a whole value. A float with an integer value is that integer (spec 2.2).
"""

from __future__ import annotations

import math
from typing import Any

T_NULL, T_FALSE, T_TRUE = 0x01, 0x02, 0x03
T_INT, T_FLOAT = 0x10, 0x11
T_STR = 0x20
T_DIGEST = 0x22
T_LIST, T_SET, T_MAP = 0x30, 0x31, 0x32


class Set:
    """A set of the data model."""

    __slots__ = ("items",)

    def __init__(self, items: list[Any]) -> None:
        self.items = items

    def __repr__(self) -> str:
        return f"Set({self.items!r})"


class Map:
    """A map of the data model, as a list of entries."""

    __slots__ = ("entries",)

    def __init__(self, entries: list[tuple[Any, Any]]) -> None:
        self.entries = entries

    def __repr__(self) -> str:
        return f"Map({self.entries!r})"

    def get(self, key: str) -> Any:
        """The value of the entry with the text key ``key``, or None."""
        for k, v in self.entries:
            if k == key and type(k) is str:
                return v
        return None

    def has(self, key: str) -> bool:
        return any(k == key and type(k) is str for k, _ in self.entries)


class Instant:
    """An instant: integer nanoseconds since 1970-01-01T00:00:00Z (spec 2.6)."""

    __slots__ = ("ns",)

    def __init__(self, ns: int) -> None:
        self.ns = ns

    def __repr__(self) -> str:
        return f"Instant({self.ns})"

    def __eq__(self, other: object) -> bool:
        return type(other) is Instant and other.ns == self.ns

    def __hash__(self) -> int:
        return hash(("instant", self.ns))


class Duration:
    """A duration: integer nanoseconds (spec 2.6)."""

    __slots__ = ("ns",)

    def __init__(self, ns: int) -> None:
        self.ns = ns

    def __repr__(self) -> str:
        return f"Duration({self.ns})"

    def __eq__(self, other: object) -> bool:
        return type(other) is Duration and other.ns == self.ns

    def __hash__(self) -> int:
        return hash(("duration", self.ns))


def normalize(x: float) -> float | int:
    """A float as the data model holds it (spec 2.2): a finite float with an
    integer value is that integer."""
    if math.isfinite(x) and x == int(x):
        return int(x)
    return x


def wtf8(s: str) -> bytes:
    """Text as bytes (spec 2.3): UTF-8, with surrogate pairs combined and
    each lone surrogate written as UTF-8 would write its code point."""
    try:
        return s.encode("utf-8")
    except UnicodeEncodeError:
        pass
    out = []
    i = 0
    n = len(s)
    while i < n:
        c = ord(s[i])
        if 0xD800 <= c < 0xDC00 and i + 1 < n and 0xDC00 <= ord(s[i + 1]) < 0xE000:
            c = 0x10000 + ((c - 0xD800) << 10) + (ord(s[i + 1]) - 0xDC00)
            i += 1
        out.append(chr(c).encode("utf-8", "surrogatepass"))
        i += 1
    return b"".join(out)


def int_bytes(n: int) -> bytes:
    """Minimal two's-complement big-endian bytes (spec 3.4)."""
    length = (n.bit_length() + 8) // 8 if n >= 0 else ((-n - 1).bit_length() + 8) // 8
    return n.to_bytes(length, "big", signed=True)
