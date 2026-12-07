"""``quiddity.explain``: a digest, and the value it hashed, read back from its
encoding (history/PYTHON.md PY4)."""

import dataclasses
import datetime as dt
import json
import math
import pathlib
import struct
from typing import Annotated, Any

import pytest

import quiddity as q
from quiddity import _explain

PATH = pathlib.Path(__file__).resolve().parents[2] / "test-vectors" / "quiddity-v1.json"


def reencode(v: tuple[Any, ...]) -> bytes:
    """A value as ``_explain.parse`` gives it, encoded again (spec 3)."""
    kind = v[0]
    if kind == "null":
        return b"\x01"
    if kind == "bool":
        return b"\x03" if v[1] else b"\x02"
    if kind == "int":
        n: int = v[1]
        length = (n.bit_length() + 8) // 8 if n >= 0 else ((-n - 1).bit_length() + 8) // 8
        b = n.to_bytes(length, "big", signed=True)
        return b + len(b).to_bytes(8, "big") + b"\x10"
    if kind == "float":
        return struct.pack(">d", v[1]) + b"\x11"
    if kind == "string":
        s: bytes = v[1]
        return s + len(s).to_bytes(8, "big") + b"\x20"
    if kind == "digest":
        d: bytes = v[1]
        return d + b"\x22"
    if kind == "map":
        body = b"".join(reencode(k) + reencode(x) for k, x in v[1])
        return body + len(v[1]).to_bytes(8, "big") + b"\x32"
    body = b"".join(reencode(x) for x in v[1])
    return body + len(v[1]).to_bytes(8, "big") + (b"\x30" if kind == "list" else b"\x31")


@pytest.mark.skipif(not PATH.exists(), reason="the test vectors are not present")
def test_every_vector_encoding_reads_back() -> None:
    vectors = json.loads(PATH.read_text())
    encodings = [bytes.fromhex(c["encoding"]) for c in vectors["values"]]
    for case in vectors["identities"]:
        encodings += [bytes.fromhex(c["encoding"]) for c in case["cases"] if "encoding" in c]
    for e in encodings:
        v, start = _explain.parse(e)
        assert start == 0, e.hex()
        assert reencode(v) == e, e.hex()
        _explain.show(e)


def test_the_digest_is_the_one_digest_gives() -> None:
    for v in [None, {"a": [1.0, "x"]}, {"k", "j"}, [b"\xff"], 2**70]:
        assert q.explain(v).splitlines()[0] == f"digest: {q.digest(v)}"


def test_equal_values_have_equal_explanations() -> None:
    assert q.explain({"a": [1.0], "b": {2, 1}}) == q.explain({"b": {1, 2}, "a": [1]})


@q.digestible(domain="example.book")
@dataclasses.dataclass
class Book:
    title: Annotated[str, q.Rename("name")]
    catalogued: Annotated[dt.datetime, q.Quantize(1_000_000_000)]
    subtitle: Annotated[str | None, q.OmitNone()] = None
    last_opened: Annotated[dt.datetime | None, q.Skip()] = None


def test_a_declared_class_shows_what_counted() -> None:
    book = Book("Dune", dt.datetime(2026, 1, 1, 0, 0, 0, 750000, tzinfo=dt.UTC))
    assert q.explain(book) == "\n".join(
        [
            f"digest: {q.digest(book)}",
            "domain: example.book",
            "map, 2 entries",
            '  "catalogued": integer 1767225600000000000',
            '  "name": string "Dune"',
        ]
    )


def test_under_a_dynamic_identity() -> None:
    identity = q.Identity.from_json(
        '{"domain": "example.id", "root": {"object": {"fields": {"id": {"kind": "integer"}},'
        ' "order": ["id"]}}}'
    )
    source = {"id": "42", "ignored": 1}
    assert q.explain(source, identity) == "\n".join(
        [
            f"digest: {identity.digest(source)}",
            "domain: example.id",
            "list, 1 item",
            "  integer 42",
        ]
    )


def test_every_kind_of_value_is_shown() -> None:
    value = [
        math.nan,
        -math.inf,
        1.5,
        b"\xff\x00",
        "\ud800",
        "é\n",
        [],
        {},
        set(),
        None,
        True,
        {1: "a", b"\xff": "b", (1, 2): "c"},
    ]
    assert q.explain(value).splitlines()[1:] == [
        "list, 12 items",
        "  float nan",
        "  float -inf",
        "  float 1.5",
        "  string, 2 bytes ff00",
        '  string "\\ud800"',
        '  string "é\\n"',
        "  list, empty",
        "  map, empty",
        "  set, empty",
        "  null",
        "  true",
        "  map, 3 entries (digest sha256:"
        "a77aa576bd3f4a5a353d663f93609f9084ca9e89135b746d2c8833e43b9047e5)",
        '    integer 1: string "a"',
        "    key: list, 2 items",
        "        integer 1",
        "        integer 2",
        '    value: string "c"',
        '    string, 1 byte ff: string "b"',
    ]
    # The map is longer than 32 bytes, so the list holds its digest (spec
    # 3.6), shown after it: the map's own digest.
    assert q.explain(value[-1]).splitlines() == [
        "digest: sha256:a77aa576bd3f4a5a353d663f93609f9084ca9e89135b746d2c8833e43b9047e5",
        "map, 3 entries",
        '  integer 1: string "a"',
        "  key: list, 2 items",
        "      integer 1",
        "      integer 2",
        '  value: string "c"',
        '  string, 1 byte ff: string "b"',
    ]
