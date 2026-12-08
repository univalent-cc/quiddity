"""Python values in the data model (history/PYTHON.md, PY3)."""

from __future__ import annotations

import calendar
import enum
import ipaddress
import math
import uuid
from collections import OrderedDict
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import PurePosixPath
from typing import NamedTuple

import pytest

import quiddity as q
from quiddity._model import Duration, Instant, Map, Set


def same(a: object, b: object) -> bool:
    return q.digest(a) == q.digest(b)


def test_scalars() -> None:
    assert q.encoding(None).hex() == "01"
    assert q.encoding(False).hex() == "02"
    assert q.encoding(True).hex() == "03"
    assert same(1, 1.0)
    assert same(-0.0, 0)
    assert not same(True, 1)
    assert not same(1, "1")
    assert same(2**70, 2**70)
    assert q.encoding(math.nan) == q.encoding(-math.nan)
    assert not same(math.inf, -math.inf)


def test_text_and_bytes() -> None:
    # Text and bytes are one kind (D17): text is its UTF-8 bytes.
    assert same("é", "é".encode())
    assert same(bytearray(b"ab"), b"ab")
    assert same(memoryview(b"ab"), b"ab")
    # Lone surrogates are kept (spec 2.3); a pair is one code point.
    assert not same("\ud800", "")
    assert same("😀", "😀")


def test_collections() -> None:
    assert same((1, 2), [1, 2])
    assert not same([1, 2], [2, 1])
    assert same({1, 2}, frozenset({2, 1}))
    assert not same({1}, [1])
    assert same({"a": 1, "b": 2}, OrderedDict([("b", 2), ("a", 1)]))
    # Keys keep their kinds.
    assert not same({1: "a"}, {"1": "a"})
    # Keys that become the same value keep both entries (spec 2.1): the
    # vector "map duplicate key".
    both = "sha256:2996e6e26a86d84e41f79d0af9810f427a15df52d5373f30a93e4d380a1eebf6"
    assert str(q.digest({"k": 2, b"k": 1})) == both
    assert str(q.digest({b"k": 1, "k": 2})) == both
    assert same({"k": 2, b"k": 1}, Map([("k", 2), ("k", 1)]))

    # Other keys that become the same value: an enum member and its value, a
    # date and its ISO text, and two NaNs, which a dict holds as two keys.
    class K(enum.Enum):
        A = "k"

    assert str(q.digest({K.A: 2, "k": 1})) == both
    assert same(
        {date(2026, 10, 15): 1, "2026-10-15": 2}, Map([("2026-10-15", 1), ("2026-10-15", 2)])
    )
    assert same({math.nan: 1, float("nan"): 2}, Map([(math.nan, 2), (math.nan, 1)]))


def test_times() -> None:
    utc = datetime(2026, 10, 15, 9, 30, tzinfo=UTC)
    plus2 = datetime(2026, 10, 15, 11, 30, tzinfo=timezone(timedelta(hours=2)))
    assert same(utc, plus2)
    assert same(utc, Instant(calendar.timegm((2026, 10, 15, 9, 30, 0)) * 10**9))
    assert same(timedelta(days=1, microseconds=1), Duration(86_400 * 10**9 + 1000))
    assert same(timedelta(seconds=-1), -(10**9))
    # A naive datetime is read as UTC.
    assert same(datetime(2026, 10, 15, 9, 30), utc)
    assert same(date(2026, 10, 15), "2026-10-15")
    # A time of day is the time since midnight; its tzinfo does not count.
    assert same(time(9, 30, 0, 500_000), Duration(34_200_500_000_000))
    assert same(time(9, 30, tzinfo=timezone(timedelta(hours=2))), timedelta(hours=9, minutes=30))


def test_strings_of_other_types() -> None:
    assert same(Decimal("12.50"), "12.50")
    assert same(Decimal("1E+10"), "1E+10")
    u = uuid.UUID("12345678-1234-5678-1234-567812345678")
    assert same(u, "12345678-1234-5678-1234-567812345678")
    assert same(PurePosixPath("/tmp/a"), "/tmp/a")
    d = q.digest("x")
    assert same(d, str(d))


@pytest.mark.parametrize(
    ("address", "text"),
    [
        ("192.0.2.1", "192.0.2.1"),
        ("2001:0db8:0000:0000:0000:0000:0000:0001", "2001:db8::1"),
        ("::", "::"),
        ("2001:db8:0:1:1:1:1:1", "2001:db8:0:1:1:1:1:1"),
        ("2001:0:0:1:0:0:0:1", "2001:0:0:1::1"),
        # The first of two equally long runs of zeros.
        ("2001:db8:0:0:1:0:0:1", "2001:db8::1:0:0:1"),
        ("2001:DB8::AAAA", "2001:db8::aaaa"),
        # IPv4-mapped: its last 32 bits in dotted decimal; no other address.
        ("::ffff:c000:201", "::ffff:192.0.2.1"),
        ("::192.0.2.1", "::c000:201"),
        ("fe80::1%eth0", "fe80::1%eth0"),
    ],
)
def test_ip_addresses(address: str, text: str) -> None:
    """IP addresses as spec 2.8 writes them, as Rust's do."""
    ip = ipaddress.ip_address(address)
    assert same(ip, text)
    assert q.Identity(type(ip)).digest(ip) == q.digest(text)


class Color(enum.Enum):
    RED = "red"
    GREEN = 2


class Pair(NamedTuple):
    a: int
    b: str


def test_enums_and_named_tuples() -> None:
    assert same(Color.RED, "red")
    assert same(Color.GREEN, 2)
    assert same(Pair(1, "x"), [1, "x"])


def test_errors_say_where() -> None:
    with pytest.raises(q.QuiddityError) as e:
        q.digest({"steps": [1, object()]})
    assert e.value.path == "$.steps[1]"
    assert "object has no data-model value" in e.value.message
    assert isinstance(e.value, ValueError)


def test_model_values_pass_through() -> None:
    assert same(Set([1, 1]), Set([1, 1]))
    assert not same(Set([1, 1]), {1})
    assert same(Map([("a", 1)]), {"a": 1})


def test_digest() -> None:
    d = q.digest([1])
    assert d.bits == 256 and len(d.bytes) == 32
    assert d.mini().bits == 128 and d.micro().bits == 64
    assert q.Digest.parse(str(d.mini())) == d.mini()
    assert q.Digest.parse(str(d).upper().replace("SHA256", "sha256")) == d
    with pytest.raises(ValueError):
        q.Digest.parse("sha256:00")
    with pytest.raises(ValueError):
        d.micro().in_domain("x")
    with pytest.raises(ValueError):
        d.in_domain("")
    assert d.in_domain("a") != d.in_domain("b")
    assert len({d, q.Digest(d.bytes)}) == 1
    assert sorted([d.micro(), d]) == [d.micro(), d]
    with pytest.raises(AttributeError):
        d.x = 1
    import pickle

    assert pickle.loads(pickle.dumps(d)) == d


def test_digest_json() -> None:
    assert q.digest_json("[1.0, 1e0, -0]") == q.digest([1, 1, 0])
    assert q.digest_json("18446744073709551616") == q.digest(2**64)
    assert q.digest_json("18446744073709551617") == q.digest(2**64)  # after rounding
    # A repeated member name keeps both members (spec 2.1).
    assert q.digest_json('{"a": 1}') == q.digest({"a": 1})
    assert q.digest_json('{"a": 1, "a": 2}') == q.digest(Map([("a", 2), ("a", 1)]))
    with pytest.raises(q.QuiddityError):
        q.digest_json("NaN")
