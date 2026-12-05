"""JSON text read as spec 2.7 reads it, for ``digest_json``."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from . import _value
from ._errors import QuiddityError
from ._model import Map, normalize

_MIN, _MAX = -(2**63), 2**64 - 1


def parse(text: str | bytes | bytearray) -> Any:
    """JSON text as source values, for an identity to read: ``json.loads``,
    with numbers as spec 2.7 reads them, so that a JSON document has the
    same digest in every language. An integer from -2^63 to 2^64 - 1 is that
    integer, any other number is the nearest binary64 value, and ``1.0`` and
    ``1e0`` are the integer 1.

    An object with a repeated member name keeps every member, as a ``Map``
    (spec 2.1), which a ``dict`` cannot hold. ``NaN`` and ``Infinity``,
    which are not JSON, raise ``QuiddityError``.

    >>> parse('{"n": 1.0, "big": 18446744073709551617}')
    {'n': 1, 'big': 18446744073709551616}
    """

    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any] | Map:
        out = dict(items)
        return out if len(out) == len(items) else Map(items)

    return _loads(text, pairs)


def encode(text: str | bytes | bytearray) -> bytes:
    """The encoding of JSON text, read as :func:`parse` reads it. Each object
    is written as soon as the parser has read it, so no object is held: only
    its encoded entries, until they are sorted.

    >>> encode('{"k": 1, "k": 2}') == encode('{"k": 2, "k": 1}')
    True
    """

    def pairs(items: list[tuple[str, Any]]) -> _value.Encoded:
        out = bytearray()
        _value.write_map([(_value.encode(k), _value.encode(v)) for k, v in items], out)
        return _value.Encoded(bytes(out))

    return _value.encode(_loads(text, pairs))


def _loads(text: str | bytes | bytearray, pairs: Callable[[list[tuple[str, Any]]], Any]) -> Any:
    """``json.loads`` with spec 2.7's numbers, and objects as ``pairs`` makes them."""

    def integer(t: str) -> int | float:
        if len(t) <= 21:
            n = int(t)
            if _MIN <= n <= _MAX:
                return n
        return normalize(float(t))

    def constant(name: str) -> Any:
        raise QuiddityError(f"{name} is not JSON")

    try:
        return json.loads(
            text,
            parse_int=integer,
            parse_float=lambda t: normalize(float(t)),
            parse_constant=constant,
            object_pairs_hook=pairs,
        )
    except QuiddityError:
        raise
    except ValueError as e:
        raise QuiddityError(f"not JSON: {e}") from None
