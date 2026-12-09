"""Generate quiddity-v1.json, the test vectors, using qref.py, and from it the
identity vectors translated into Rust's derive, which rust_static.py writes
to rust/tests/static_vectors/generated.rs (formatted with rustfmt), into
Elixir's, which elixir_static.py writes to
elixir/quiddity/test/static_vectors_test.exs, and into Python's declared
classes and types, which python_static.py writes to
python/tests/test_static_vectors.py.

    python3 test-vectors/generate.py          # rewrite the files
    python3 test-vectors/generate.py --check  # fail if a file is stale

Values are written in a typed JSON notation, since JSON alone cannot express
binary strings, text with surrogates, sets, non-string map keys, or a float
distinct from an integer:

    {"null": null}
    {"bool": true}
    {"int": "-129"}                       decimal, any size
    {"float": "3ff8000000000000"}         binary64 bits, before normalization
    {"string": "a"}                       text
    {"code_points": [97, 55296]}          text, which may contain surrogates
    {"bytes": "0102"}                     a string given as hex
    {"list": [v, ...]}
    {"set": [v, ...]}                     in no particular order
    {"map": [[k, v], ...]}                in no particular order

A case may carry "tags": a list naming the behaviours it tests, so that a
harness can tell which cases an interface it tests cannot represent. Tags:

    multiset            a map with equal keys (spec 2.1): JSON text with a
                        repeated member name, or keys that become equal; a
                        container that holds one value per key, such as
                        serde_json::Value, cannot hold it
    beyond-64-bit-int   a JSON integer outside -2^63 to 2^64 - 1, which spec
                        2.7 reads as the nearest binary64 value; a parser that
                        keeps it exact, as Python's json.loads does, gives a
                        different value
    inexact-in-float64  a JSON integer within -2^63 to 2^64 - 1 that binary64
                        cannot hold exactly, which spec 2.7 reads as that exact
                        integer; a parser that reads every number as binary64,
                        as JavaScript's JSON.parse does, rounds it
    beyond-binary64     a JSON number beyond the largest finite binary64 value,
                        which spec 2.7 reads as +∞ or −∞; a parser with no value
                        for it, as Elixir's JSON (the BEAM has no infinities),
                        or one that refuses it, as serde_json without its
                        arbitrary_precision feature, cannot read it
    year-outside-1-to-9999
                        a date whose year is before 1 or after 9999, which
                        Python's dates cannot hold
    unnormalized-path   a path that a path type which normalizes as it is
                        made, as Python's pathlib does (`a//b` is `a/b`),
                        cannot hold
    ip-zone             an IPv6 address with a zone, which Rust's Ipv6Addr
                        cannot hold
    decimal-positive-exponent
                        a decimal whose exponent is above 0, such as 1.5E+3,
                        which rust_decimal, whose scale is never negative,
                        cannot hold: it makes it 1500
    decimal-infinity-or-nan
                        a decimal infinity or NaN, which rust_decimal cannot
                        hold

The "types" section gives values of the types of spec 2.8, such as dates
and IP addresses, by their parts, as qtypes.py describes them, each with
its data-model value (a string) and its digest. A harness makes each value
in every type its language has for such values, and each must digest as the
case says. A harness whose types cannot hold a tagged case's value checks
that they cannot, so that a type that comes to hold it is tested.

The "custom_types" section is laid out as "identities" is, but its sources
may contain values of a custom type: a type with its own identity, as a
Python class with __quiddity__, a TypeScript class with a static identity
or an Elixir struct with a Quiddity.Digester implementation has. Such a
value is written

    {"custom": {"identity": <identity>, "fields": {<name>: <value>, ...}}}

and a harness makes it a value of a type of its own whose identity is
<identity> and whose fields are <fields>. An identity that gives it the
kind "any", at any depth, digests it by its own identity; any other kind
reads its fields, as it reads any object. Rust's dynamic identities read
values through serde, which does not carry a value's type, so this section
does not apply to Rust.
"""

import json
import pathlib
import re
import struct
import sys

import elixir_static
import python_static
import qdecl
import qident
import qtypes
import rust_static
from qref import Map, Set, digest, enc, from_json, in_domain, text

OUT = pathlib.Path(__file__).resolve().parent / "quiddity-v1.json"


class Tagged:
    """An entry of VALUES, a group of JSON, or a group of an identity's
    sources, whose cases carry `tags` in the vectors file."""

    def __init__(self, entry, *tags):
        self.entry, self.tags = entry, list(tags)


def untag(entry):
    """The entry and its tags."""
    return (entry.entry, entry.tags) if isinstance(entry, Tagged) else (entry, [])


def tags_field(tags):
    return {"tags": tags} if tags else {}
SPEC = pathlib.Path(__file__).resolve().parent.parent / "QUIDDITY_SPEC.md"


def spec_json(marker):
    """The JSON example in the spec that contains `marker`."""
    blocks = re.findall(r"```json\n(.*?)```", SPEC.read_text(), re.S)
    (block,) = [b for b in blocks if marker in b]
    return json.loads(block)


# The identity of identities (spec Appendix C), and the example of
# spec 5.3, taken from the spec itself.
META = spec_json('"quiddity.identity"')
EXAMPLE = spec_json('"example.question"')


# Constructors for the typed notation. Each returns (python value, json form).

def null():
    return None, {"null": None}


def boolean(b):
    return b, {"bool": b}


def int_(n):
    return n, {"int": str(n)}


def float_bits(hexbits):
    return struct.unpack(">d", bytes.fromhex(hexbits))[0], {"float": hexbits}


def float_(x):
    return float_bits(struct.pack(">d", x).hex())


def string(s):
    return s, {"string": s}


def code_points(*cps):
    return "".join(map(chr, cps)), {"code_points": list(cps)}


def bytes_(hexs):
    return bytes.fromhex(hexs), {"bytes": hexs}


def list_(*items):
    return [p for p, _ in items], {"list": [j for _, j in items]}


def set_(*items):
    return Set(p for p, _ in items), {"set": [j for _, j in items]}


def map_(*pairs):
    return (
        Map((k[0], v[0]) for k, v in pairs),
        {"map": [[k[1], v[1]] for k, v in pairs]},
    )


def obj(**fields):
    return map_(*((string(k), v) for k, v in fields.items()))


VALUES = [
    # Null and booleans.
    ("null", null()),
    ("false", boolean(False)),
    ("true", boolean(True)),
    # Integers: DER minimal two's complement, any size.
    ("int 0", int_(0)),
    ("int 1", int_(1)),
    ("int -1", int_(-1)),
    ("int 127", int_(127)),
    ("int 128", int_(128)),
    ("int -128", int_(-128)),
    ("int -129", int_(-129)),
    ("int 255", int_(255)),
    ("int 256", int_(256)),
    ("int i64::MIN", int_(-(2**63))),
    ("int i64::MAX", int_(2**63 - 1)),
    ("int u64::MAX", int_(2**64 - 1)),
    ("int 2^64", int_(2**64)),
    ("int u128::MAX", int_(2**128 - 1)),
    ("int i128::MIN", int_(-(2**127))),
    ("int 2^200", int_(2**200)),
    # Floats: integral values are integers; NaN is canonical.
    ("float 1.0 (is int 1)", float_(1.0)),
    ("float -0.0 (is int 0)", float_(-0.0)),
    ("float -2.0 (is int -2)", float_(-2.0)),
    ("float 2^64 (is int 2^64)", float_(2.0**64)),
    ("float 1e300 (is an int)", float_(1e300)),
    ("float 1.5", float_(1.5)),
    ("float -1.5", float_(-1.5)),
    ("float 0.1", float_(0.1)),
    ("float f32 0.1 widened", float_(struct.unpack(">f", struct.pack(">f", 0.1))[0])),
    ("float smallest subnormal", float_bits("0000000000000001")),
    ("float +inf", float_(float("inf"))),
    ("float -inf", float_(float("-inf"))),
    ("float NaN canonical", float_bits("7ff8000000000000")),
    ("float NaN with payload", float_bits("7ff0000000000001")),
    ("float NaN negative", float_bits("fff8000000000000")),
    # Strings: UTF-8, no normalization.
    ("string empty", string("")),
    ("string a", string("a")),
    ("string e-acute precomposed", string("é")),
    ("string e-acute decomposed", string("é")),
    ("string astral", string("\U0001F600")),
    ("string nul", string("\u0000")),
    # Text with surrogates, as WTF-8; JSON cannot hold it as a string.
    ("text lone high surrogate", code_points(0xD800)),
    ("text lone low surrogate", code_points(0xDC00)),
    ("text surrogate after a scalar value", code_points(0x61, 0xDFFF)),
    ("text surrogate pair (is U+1F600)", code_points(0xD83D, 0xDE00)),
    ("text low then high surrogate", code_points(0xDC00, 0xD800)),
    # Binary strings: the same kind as text.
    ("bytes empty (is string empty)", bytes_("")),
    ("bytes 0102", bytes_("0102")),
    ("bytes 61 (is string a)", bytes_("61")),
    ("bytes ff (not UTF-8)", bytes_("ff")),
    # Lists.
    ("list empty", list_()),
    ("list [1, a]", list_(int_(1), string("a"))),
    ("list [a, 1]", list_(string("a"), int_(1))),
    ("list nested", list_(list_(), list_(null()))),
    ("list of byte-valued ints", list_(int_(1), int_(2))),
    # Sets: canonical order, duplicates kept.
    ("set empty", set_()),
    ("set {2, 1}", set_(int_(2), int_(1))),
    ("set {1, 2}", set_(int_(1), int_(2))),
    ("set {1, 1}", set_(int_(1), int_(1))),
    ("set {1, 1.0}", set_(int_(1), float_(1.0))),
    ("set of every kind", set_(
        obj(), set_(), list_(), string(""), float_bits("7ff8000000000000"),
        float_(float("inf")), float_(1.5), int_(1), float_(float("-inf")),
        boolean(True), boolean(False), null(),
    )),
    ("set {b, aa}", set_(string("b"), string("aa"))),
    ("set {ab, a}", set_(string("ab"), string("a"))),
    ("set {a, bytes 61}", set_(string("a"), bytes_("61"))),
    ("set {-1, 1} (1 first)", set_(int_(-1), int_(1))),
    ("set {1.5, 1} (1 first)", set_(float_(1.5), int_(1))),
    ("set {[1,2], [1]}", set_(list_(int_(1), int_(2)), list_(int_(1)))),
    # Maps: entries sorted by key, then value; duplicates kept.
    ("map empty", map_()),
    ("map {start, end}", obj(start=int_(10), end=int_(15))),
    ("map {end, start}", obj(end=int_(15), start=int_(10))),
    ("map {b, aa}", obj(b=int_(1), aa=int_(2))),
    ("map non-string keys", map_(
        (string("k"), null()), (int_(2), null()), (null(), null()),
        (list_(), null()), (boolean(True), null()),
    )),
    ("map keys a and a-NUL (a-NUL first)", map_((string("a"), int_(1)), (string("a\u0000"), int_(2)))),
    Tagged(("map duplicate key", map_((string("k"), int_(2)), (string("k"), int_(1)))), "multiset"),
    ("map nested", obj(
        to=string("bob"), amount=int_(100),
        tags=set_(string("x"), string("y")),
        memo=null(),
    )),
    # A container writes a child whose encoding is at most 32 bytes as it
    # is, and a longer one as its digest (spec 3.6): a string of 23 bytes
    # encodes to 32, one of 24 to 33.
    ("list with a child of 32 bytes", list_(string("a" * 23))),
    ("list with a child of 33 bytes", list_(string("a" * 24))),
    ("list of long children", list_(string("x" * 40), string("y" * 100), int_(1))),
    ("set of long members", set_(string("x" * 40), string("y" * 100), string("b"))),
    ("set of equal long members", set_(string("x" * 40), string("x" * 40))),
    ("map with a long key", map_((string("k" * 30), int_(1)), (string("a"), int_(2)))),
    ("map with a long value", obj(title=string("t" * 50), id=int_(7))),
    Tagged(("map duplicate key with long values",
            map_((string("k"), string("v" * 50)), (string("k"), string("w" * 50)))), "multiset"),
    ("map nested deeply", obj(
        a=obj(b=obj(c=list_(string("deep" * 10), obj(d=string("e" * 33))))),
        z=string("short"),
    )),
    ("map whose own encoding is long, in a list", list_(obj(name=string("n" * 10), note=string("m" * 10)))),
]

# Long strings whose structural digests begin with a low byte (0x01) and a
# high byte (0xff), for the canonical order of contributions (spec 2.5, 3.6).
LONG_LOW = "long member 0028 padded to exceed 23 bytes"
LONG_HIGH = "long member 0081 padded to exceed 23 bytes"
assert digest(LONG_LOW)[0] == 0x01 and digest(LONG_HIGH)[0] == 0xFF

VALUES += [
    # Integers (spec 3.4): the shortest two's complement at each width.
    ("int -256 (ff00)", int_(-256)),
    ("int 32767", int_(2**15 - 1)),
    ("int 32768 (3 bytes)", int_(2**15)),
    ("int -32768 (2 bytes)", int_(-(2**15))),
    ("int -32769 (3 bytes)", int_(-(2**15) - 1)),
    ("int 2^31 (5 bytes)", int_(2**31)),
    ("int -2^31 (4 bytes)", int_(-(2**31))),
    ("int -2^31 - 1 (5 bytes)", int_(-(2**31) - 1)),
    ("int 2^32", int_(2**32)),
    ("int 2^53", int_(2**53)),
    ("int 2^53 + 1", int_(2**53 + 1)),
    ("int -2^53 - 1", int_(-(2**53) - 1)),
    ("int 2^63 (9 bytes)", int_(2**63)),
    ("int -2^63 - 1 (9 bytes)", int_(-(2**63) - 1)),
    ("int -2^64", int_(-(2**64))),
    ("int 2^127 - 1", int_(2**127 - 1)),
    ("int 2^127 (17 bytes)", int_(2**127)),
    ("int -2^127 - 1 (17 bytes)", int_(-(2**127) - 1)),
    ("int -2^200", int_(-(2**200))),
    ("int 10^300", int_(10**300)),
    # Floats (spec 2.2, 3.4): integral values of any magnitude are integers.
    ("float 0.5", float_(0.5)),
    ("float -0.5", float_(-0.5)),
    ("float 2^52 - 0.5 (largest below 2^52 with a fraction)", float_(2.0**52 - 0.5)),
    ("float -(2^52 - 0.5)", float_(-(2.0**52 - 0.5))),
    ("float 2^52 (is an int)", float_(2.0**52)),
    ("float 2^53 (is int 2^53)", float_(2.0**53)),
    ("float 2^53 + 2 (is an int)", float_(2.0**53 + 2)),
    ("float 2^63 (is int 2^63, 9 bytes)", float_(2.0**63)),
    ("float -2^63 (is int -2^63, 8 bytes)", float_(-(2.0**63))),
    ("float 1e23 (is the int 99999999999999991611392)", float_(1e23)),
    ("float 2^1023 (is an int)", float_(2.0**1023)),
    ("float largest finite (is an int)", float_bits("7fefffffffffffff")),
    ("float most negative finite (is an int)", float_bits("ffefffffffffffff")),
    ("float smallest normal", float_bits("0010000000000000")),
    ("float largest subnormal", float_bits("000fffffffffffff")),
    ("float negative smallest subnormal", float_bits("8000000000000001")),
    ("float f32 largest finite widened (is an int)", float_(struct.unpack(">f", bytes.fromhex("7f7fffff"))[0])),
    ("float f32 smallest subnormal widened", float_(struct.unpack(">f", bytes.fromhex("00000001"))[0])),
    ("float NaN signalling", float_bits("7ff4000000000000")),
    ("float NaN quiet with payload", float_bits("7ff8000000000001")),
    ("float NaN negative signalling", float_bits("fff0000000000001")),
    ("float NaN all ones", float_bits("ffffffffffffffff")),
    # Strings (spec 2.3): UTF-8 at each width boundary, not normalized.
    ("string U+007F (1 byte)", string("\u007f")),
    ("string U+0080 (2 bytes)", string("\u0080")),
    ("string U+07FF (2 bytes)", string("߿")),
    ("string U+0800 (3 bytes)", string("ࠀ")),
    ("string U+D7FF (last before the surrogates)", string("퟿")),
    ("string U+E000 (first after the surrogates)", string("")),
    ("string U+FFFF", string("￿")),
    ("string U+10000 (4 bytes)", string("\U00010000")),
    ("string U+10FFFF (largest scalar value)", string("\U0010ffff")),
    ("string with a leading byte order mark (kept)", string("﻿a")),
    ("string of 1000 bytes", string("q" * 1000)),
    ("bytes of 256 bytes", bytes_("00" * 128 + "ff" * 128)),
    # Text with surrogates (spec 2.3, WTF-8).
    ("text two high surrogates then a low (lone, then a pair)", code_points(0xD800, 0xD800, 0xDC00)),
    ("text high and low surrogate split by a scalar value (both lone)", code_points(0xD800, 0x61, 0xDC00)),
    ("text surrogate pair DBFF DFFF (is U+10FFFF)", code_points(0xDBFF, 0xDFFF)),
    ("text lone high surrogate at the end", code_points(0x61, 0xDBFF)),
    ("text two lone low surrogates", code_points(0xDC00, 0xDC00)),
    ("text lone low surrogate DFFF", code_points(0xDFFF)),
    ("text lone high surrogate before U+E000", code_points(0xD800, 0xE000)),
    # Contributions (spec 3.6): a child of at most 32 bytes is written as
    # itself, a longer one as its digest and 0x22.
    ("list with a child of 23 bytes of text ending in 2 bytes (32-byte encoding)", list_(string("a" * 21 + "é"))),
    ("list with a child of 24 bytes of text ending in 2 bytes (33-byte encoding)", list_(string("a" * 22 + "é"))),
    ("list with a child of 23 bytes holding lone surrogates", list_(code_points(*([0xD800] * 7), 0x61, 0x62))),
    ("list with a child of 23 bytes of 0x22", list_(bytes_("22" * 23))),
    ("list with a child of 24 bytes of 0x22", list_(bytes_("22" * 24))),
    ("list with a child of 33 bytes that ends like a digest contribution", list_(bytes_("00" * 32 + "22"))),
    ("list with an int of 23 content bytes (32-byte encoding)", list_(int_(2**183 - 1))),
    ("list with an int of 24 content bytes (33-byte encoding)", list_(int_(2**183))),
    ("list with a negative int of 23 content bytes", list_(int_(-(2**183)))),
    ("list with a negative int of 24 content bytes", list_(int_(-(2**183) - 1))),
    ("list of 23 nulls (32-byte encoding)", list_(*[null()] * 23)),
    ("list holding a list of 23 nulls (inline child)", list_(list_(*[null()] * 23))),
    ("list holding a list of 24 nulls (digest child)", list_(list_(*[null()] * 24))),
    ("list holding a set of 23 nulls (inline child)", list_(set_(*[null()] * 23))),
    ("list holding a set of 24 nulls (digest child)", list_(set_(*[null()] * 24))),
    ("list holding a map of 32 bytes (inline child)", list_(obj(a=string("abcd")))),
    ("list holding a map of 33 bytes (digest child)", list_(obj(a=string("abcde")))),
    ("list of digests nested four deep", list_(list_(list_(list_(string("x" * 24)))))),
    ("list of an inline child, a digest child, an inline child", list_(string("a" * 23), string("a" * 24), string("a" * 23))),
    ("list with an int of 2^200 (digest child)", list_(int_(2**200))),
    ("list with float -0.0 (is [0])", list_(float_(-0.0))),
    ("list with a NaN with payload (is canonical NaN)", list_(float_bits("7ff0000000000001"))),
    # Canonical order (spec 2.5): by contribution, not by number or text.
    ("set {1, 256} (256 first: its length is longer)", set_(int_(1), int_(256))),
    ("set {empty string, null} (empty string first)", set_(null(), string(""))),
    ("set {0, -0.0} (two equal members)", set_(int_(0), float_(-0.0))),
    ("set {NaN, NaN with payload} (two equal members)", set_(float_bits("7ff8000000000000"), float_bits("7ff0000000000001"))),
    ("set {2^64, -1}", set_(int_(2**64), int_(-1))),
    ("set {23 a's, 24 a's} (inline and digest)", set_(string("a" * 24), string("a" * 23))),
    ("set: digest member starting 0x01 sorts before inline a", set_(string("a"), string(LONG_LOW))),
    ("set: inline a sorts before digest member starting 0xff", set_(string(LONG_HIGH), string("a"))),
    ("set: inline -1 (starts 0xff 0x00) sorts before digest member starting 0xff 0x6f", set_(string(LONG_HIGH), int_(-1))),
    ("set: two digest members by digest, not by text", set_(string(LONG_HIGH), string(LONG_LOW))),
    ("set: inline member sharing a 23-byte prefix with a digest member", set_(
        string(LONG_HIGH), bytes_(digest(LONG_HIGH)[:23].hex()))),
    ("set of a list of 23 nulls and a list of 24 nulls", set_(list_(*[null()] * 24), list_(*[null()] * 23))),
    ("set of two equal sets given in different orders", set_(set_(int_(1), int_(2)), set_(int_(2), int_(1)))),
    ("map ordered by key before value", obj(b=int_(1), a=int_(2))),
    ("map with int keys 1 and 256 (256 first)", map_((int_(1), string("one")), (int_(256), string("two hundred fifty-six")))),
    ("map: long key with digest starting 0x01 before short key a", map_((string("a"), int_(1)), (string(LONG_LOW), int_(2)))),
    ("map: short key a before long key with digest starting 0xff", map_((string(LONG_HIGH), int_(1)), (string("a"), int_(2)))),
    ("map with a set key and a map key", map_((set_(int_(2), int_(1)), string("s")), (obj(k=null()), string("m")))),
    Tagged(("map keys 0 and -0.0 (equal keys)", map_((int_(0), string("a")), (float_(-0.0), string("b")))), "multiset"),
    Tagged(("map duplicate entry, identical", map_((string("k"), int_(1)), (string("k"), int_(1)))), "multiset"),
    Tagged(("map duplicate key, inline value and digest value",
            map_((string("k"), string("v" * 50)), (string("k"), string("w")))), "multiset"),
    Tagged(("map three equal keys", map_((string("k"), int_(3)), (string("k"), int_(1)), (string("k"), int_(2)))),
           "multiset"),
]

DOMAINS = [
    ("payment", obj(to=string("bob"), amount=int_(100)), "example.payment"),
    ("refund", obj(to=string("bob"), amount=int_(100)), "example.refund"),
    ("null in domain", null(), "a"),
    ("non-ascii label", null(), "café"),
]

DOMAINS += [
    ("label of 300 bytes (length beyond one byte)", null(), "x" * 300),
    ("label containing NUL", null(), "a\u0000b"),
    ("label of an astral character", null(), "\U0001F600"),
    ("label in uppercase differs from lowercase", null(), "A"),
    ("label with spaces, not trimmed", null(), " a "),
    ("label equal to the value prefix", null(), "quiddity/1/value"),
    ("long value in a domain", string("s" * 100), "example.long"),
    ("set in a domain", set_(int_(2), int_(1)), "example.set"),
]

# JSON texts (spec 2.7). Texts in one group have the same digest; texts in
# different groups do not. The pairs marked JCS test Appendix B.
JSON = [
    # Numbers by binary64 value (JCS agrees).
    ("1", "1.0", "1e0", "10e-1", "0.1e1"),
    # Too small for the smallest subnormal: ±0, the integer 0 (spec 2.7).
    ("0", "-0", "-0.0", "0e5", "1e-400", "-1e-400", "2.4703282292062327e-324"),
    # The smallest subnormal.
    ("2.4703282292062328e-324", "5e-324"),
    ("1.5", "15e-1"),
    # Integers are exact within 64 bits (JCS rounds above 2^53).
    ("9007199254740992", "9007199254740993.0", "9007199254740992.0"),
    Tagged(("9007199254740993",), "inexact-in-float64"),
    Tagged(("18446744073709551615",), "inexact-in-float64"),
    # Just below −2^63, the nearest binary64 is −2^63 itself (spec 2.7).
    ("-9223372036854775808", Tagged("-9223372036854775809", "beyond-64-bit-int")),
    # Beyond 64 bits, the nearest binary64.
    Tagged(("18446744073709551616", "18446744073709551617", "1.8446744073709552e19"), "beyond-64-bit-int"),
    # Beyond binary64: +∞ or −∞; just below the bound, the largest finite
    # value, an integer (spec 2.7).
    Tagged(("1e400", "1.7976931348623159e308", Tagged("1" + "0" * 400, "beyond-64-bit-int")),
           "beyond-binary64"),
    Tagged(("-1e400", Tagged("-1" + "0" * 400, "beyond-64-bit-int")), "beyond-binary64"),
    ("1.7976931348623158e308",),
    # Member order does not matter; item order does (JCS agrees).
    ('{"a":1,"b":[true,null]}', '{ "b" : [ true , null ] , "a" : 1 }'),
    ('[1,2]',),
    ('[2,1]',),
    # Strings by code points, without normalization (JCS agrees).
    ('"\u00e9"', '"é"'),
    ('"e\u0301"',),
    ('"\ud83d\ude00"', '"😀"'),
    # Nested objects.
    ('{"to":"bob","amount":100}', '{"amount":1e2,"to":"bob"}'),
    # A repeated member name keeps every member, in any order (spec 2.1),
    # names compared after escapes are decoded.
    Tagged(('{"k":2,"k":1}', '{"k":1,"k":2}', '{"\\u006b":1,"k":2}'), "multiset"),
    Tagged(('[{"k":1,"k":1}]',), "multiset"),
    Tagged(('{"a":{"b":1},"a":[2,{"c":3}]}', '{"a":[2,{"c":3}],"a":{"b":1}}'), "multiset"),
]


def _exact_decimal(numerator, denominator_power_of_two):
    """numerator / 2^k written exactly as decimal text in E notation."""
    from decimal import Context, Decimal
    ctx = Context(prec=2000)
    d = ctx.divide(Decimal(numerator), ctx.power(Decimal(2), denominator_power_of_two))
    return format(d, "E").replace("E", "e")


# 2^1024 − 2^970, from which a number is +∞ (spec 2.7), and 2^−1075, at or
# below which it is 0; both exactly.
INF_BOUND = 2**1024 - 2**970
HALF_SUBNORMAL = _exact_decimal(1, 1075)
assert HALF_SUBNORMAL.startswith("2.4703282292062327208828439643411068618252990130716238221279284125033775363510437")
ABOVE_HALF_SUBNORMAL = HALF_SUBNORMAL.split("e")[0] + "1e" + HALF_SUBNORMAL.split("e")[1]
# 1 + 2^−53, halfway between 1 and the next binary64 value: ties to even.
ONE_TIE = _exact_decimal(2**53 + 1, 53)

JSON += [
    # Number spellings of one integer (spec 2.7).
    ("100", "1E2", "1e+2", "1.00e2", "10000e-2", "100.0", "0.001e5", "1E+2"),
    # Zero in every spelling, and numbers at or below 2^−1075 (spec 2.7).
    ("[0]", "[-0]", "[-0.0e+5]", "[0E-10]", "[-0e-0]", "[0.0]",
     "[" + HALF_SUBNORMAL + "]", "[-" + HALF_SUBNORMAL + "]"),
    # Just above 2^−1075: the smallest subnormal.
    ("[5e-324]", "[" + ABOVE_HALF_SUBNORMAL + "]"),
    # Ties round to even (roundTiesToEven), above 2^53.
    ("9007199254740996", "9007199254740995.0", "9007199254740997.0", "9.007199254740995e15"),
    # 2^63 is within 64 bits and exact in binary64.
    ("9223372036854775808", "9223372036854775808.0", "9.223372036854775808e18", "9223372036854775807.0"),
    Tagged(("9223372036854775807",), "inexact-in-float64"),
    ("[-9223372036854775808.0]", "[-9223372036854775808]", "[-9.223372036854775808e18]",
     Tagged("[-9223372036854775809]", "beyond-64-bit-int")),
    # A fraction or exponent makes u64::MAX a binary64 value: 2^64.
    ("[18446744073709551615.0]", "[1.8446744073709551615e19]", Tagged("[18446744073709551616]", "beyond-64-bit-int")),
    # 10^19 is within u64 and exact in binary64.
    ("10000000000000000000", "1e19", "1.0e19", "10000000000000000000.0"),
    (Tagged("-18446744073709551615", "beyond-64-bit-int"), Tagged("-18446744073709551616", "beyond-64-bit-int"),
     "-1.8446744073709552e19"),
    (Tagged("123456789012345678901234567890", "beyond-64-bit-int"), "1.2345678901234568e29"),
    # Correct rounding of long decimals.
    ("[0.1]", "[0.1000000000000000055511151231257827021181583404541015625]", "[1e-1]",
     "[0.10000000000000000000000000001]"),
    ("[1]", "[" + ONE_TIE + "]", "[1.0000000000000001]"),
    ("[1.0000000000000002]", "[" + _exact_decimal(2**53 + 1, 53).split("e")[0] + "1e0]"),
    ("2.2250738585072014e-308", "2.2250738585072012e-308", "2.2250738585072013e-308"),
    ("2.225073858507201e-308",),
    ("[0.30000000000000004]",),
    ("[0.3]", "[0.299999999999999988897769753748434595763683319091796875]"),
    # The bound of +∞, exactly: at it, +∞; one below, the largest finite value.
    Tagged(("[1e400]", "[1E400]", "[1e+400]", Tagged("[" + str(INF_BOUND) + "]", "beyond-64-bit-int")),
           "beyond-binary64"),
    Tagged(("[-1e400]", Tagged("[-" + str(INF_BOUND) + "]", "beyond-64-bit-int")), "beyond-binary64"),
    ("[1.7976931348623157e308]", Tagged("[" + str(INF_BOUND - 1) + "]", "beyond-64-bit-int")),
    ("[1.5]", "[15E-1]", "[0.15e+1]"),
    # Whitespace between tokens.
    ('[1,{"a":null}]', ' [ 1 ,\t{\n"a"\r:null } ] \n'),
    # Literals and empty containers.
    ("null", " null "),
    ("true",),
    ("false",),
    ("{}",),
    ("[]",),
    ('""',),
    ("[[]]",),
    ("[{}]",),
    ('{"":""}',),
    # Escapes are decoded before a string is digested.
    ('"A/\\"\\\\"', '"\\u0041\\/\\"\\\\"'),
    ('"\\b\\f\\n\\r\\t"', '"\\u0008\\u000c\\u000A\\u000D\\u0009"'),
    ('"\\u0000"',),
    ('["\\uD83D\\uDE00x"]', '["\\ud83d\\ude00x"]', '["\U0001F600x"]'),
    ('["\\u00E9"]', '["é"]'),
    ('" "', '"\\u2028"'),
    # Object keys in canonical order: a long key is placed by its digest.
    ('{"' + "k" * 30 + '":1,"a":2}', '{"a":2,"' + "k" * 30 + '":1}'),
    ('{"' + LONG_LOW + '":1,"a":2}', '{"a":2,"' + LONG_LOW + '":1}'),
    ('{"b":1,"a":2,"":3}', '{"":3,"a":2,"b":1}'),
    # Strings of 23 and 24 bytes in an array: inline and digest (spec 3.6).
    ('["' + "a" * 23 + '"]',),
    ('["' + "a" * 24 + '"]',),
    ('[-0.0,1.0,0.5]', '[0,1,5e-1]'),
]

def doc(root, **extra):
    return {"root": root, **extra}


ERR = object()

# Identities (spec 5). Each entry: a name, an identity, and source values.
# A source is a JSON value; `ERR` marks one that MUST fail. Sources in a
# group (a tuple) MUST have the same digest; different groups MUST NOT.
IDENTITIES = [
    ("integer", doc("integer"), [
        (5, 5.0, "5", " +5 ", "5.0", "5e0", "50e-1"),
        ("18446744073709551617",),
        (-1, "-1"),
        (5.5, ERR), ("5.5", ERR), (True, ERR), ("five", ERR), (None, ERR),
    ]),
    ("number", doc("number"), [
        (1.5, "1.5", "15e-1"),
        (1, 1.0, "1"),
        ("nan", "NaN", "-NAN"),
        # Decimal text beyond binary64 is +∞ or −∞ (spec 2.7, 5.5): checked here
        # as text, which no JSON reader has to hold as a number.
        ("inf", "+Infinity", "\u221e", "1e400", "1.7976931348623159e308", "1" + "0" * 400,
         # 10^490 with a negative exponent: its digits outweigh the exponent.
         "1" + "0" * 500 + "e-10"),
        ("-inf", "-\u221e", "\u2212\u221e", "\u2212INF", "-1e400", "-1" + "0" * 400,
         "-1" + "0" * 500 + "e-10"),
        ("1.7976931348623158e308",),
        (0, "1e-400", "-1e-400", "2.4703282292062327e-324"),
        ("abc", ERR), (True, ERR),
    ]),
    ("bool", doc("bool"), [
        (True, "true", "T", "Yes", "y", " on ", "1"),
        (False, "False", "f", "NO", "n", "off", "0"),
        ("maybe", ERR), (1, ERR), (None, ERR),
    ]),
    ("string", doc("string"), [("x",), ("X",), (5, ERR), (True, ERR)]),
    ("uuid", doc("uuid"), [
        ("67e55044-10b1-426f-9247-bb680e5fe0c8", "67E55044-10B1-426F-9247-BB680E5FE0C8",
         "67e5504410b1426f9247bb680e5fe0c8", "{67e55044-10b1-426f-9247-bb680e5fe0c8}",
         "urn:uuid:67e55044-10b1-426f-9247-bb680e5fe0c8"),
        ("67e55044-10b1-426f-9247-bb680e5fe0c", ERR),
    ]),
    ("path", doc("path"), [
        ("a/b", {"Unix": [97, 47, 98]}, {"Windows": [97, 47, 98]}),
        ({"Unix": [97, 255]},),
        ({"Windows": [97, 0xD800]},),
        ({"Windows": [0xD83D, 0xDE00]}, "\U0001F600"),
        ({"Mac": [97]}, ERR), ({"Unix": [256]}, ERR),
    ]),
    ("bytes", doc({"bytes": {}}), [
        ([1, 2], "AQI=", "AQI"),
        ([251, 255], "+/8=", "-_8"),
        ([],  ""),
        ("+_8=", ERR), ("AQI==", ERR), ([256], ERR), ("A", ERR),
    ]),
    ("bytes as hex", doc({"bytes": {"text": "hex"}}), [
        ("0102", "0102", [1, 2]),
        ("ABcd", [0xAB, 0xCD]),
        ("012", ERR),
    ]),
    ("instant", doc({"instant": {}}), [
        ("2024-01-01T00:00:00Z", "2024-01-01t00:00:00z", "2024-01-01 01:00:00+01:00",
         "2023-12-31T19:00:00-0500", "2024-01-01T02:00:00+02", "2024-01-01T00:00:00",
         {"secs_since_epoch": 1704067200, "nanos_since_epoch": 0}),
        ("1969-12-31T23:59:59Z",),
        ("2024-01-01T00:00:00.5Z", "2024-01-01T00:00:00.500000000Z"),
        ("2016-12-31T23:59:60.5Z", "2017-01-01T00:00:00.5Z", "2017-01-01T00:59:60.5+01:00"),
        ("2016-12-31T23:59:61Z", ERR),
        ("2024-02-30T00:00:00Z", ERR), ("2024-01-01T00:00:00.1234567891Z", ERR),
        (1704067200, ERR),
    ]),
    ("instant in milliseconds", doc({"instant": {"unit": "ms"}}), [
        (1704067200000, "1704067200000", "2024-01-01T00:00:00Z"),
        (1704067200000.5, "1704067200000.5"),
        ("1704067200000.0000005", ERR),
    ]),
    ("duration", doc({"duration": {}}), [
        ("PT1.5S", "pt1.5s", {"secs": 1, "nanos": 500000000}),
        ("P1W", "P7D", "PT168H", {"secs": 604800, "nanos": 0}),
        ("-PT1M",),
        ("P1Y", ERR), ("P1M", ERR), ("PT", ERR), ("P", ERR), (60, ERR),
    ]),
    ("duration in seconds", doc({"duration": {"unit": "s"}}), [
        (90, "90", "PT1M30S", "PT90S"),
        (0.25, "0.25", "PT0.25S"),
    ]),
    ("any", doc("any"), [
        ({"b": [1, 2.0, None], "a": "x"}, {"a": "x", "b": [1, 2, None]}),
        ("5",), (5,),
    ]),
    ("list, set and tuple", doc({"tuple": [{"list": "integer"}, {"set": "integer"}]}), [
        ([[1, "2"], ["2", 1]], [[1, 2], [1, 2]]),
        ([[2, 1], [1, 2]],),
        ([[1, 2], [1, 2], []], ERR), ([[1], [1, 1]],),
    ]),
    ("map with integer keys", doc({"map": {"key": "integer", "value": "string"}}), [
        ({"1": "a", "02": "b"}, ERR),
        ({"1": "a", "2": "b"}, {"2": "b", "1": "a"}, {"+1": "a", " 2": "b"}),
        # Keys that become equal keep both entries (spec 2.1).
        Tagged(({"1": "a", "1.0": "b"}, {"1.0": "a", "1": "b"}), "multiset"),
    ]),
    ("object", doc({"object": {"fields": {
        "id": {"kind": "integer"},
        "user_id": {"kind": "integer", "rename": "userId"},
        "note": {"kind": {"union": ["null", "string"]}, "omit": ["none"]},
        "tags": {"kind": {"union": ["null", {"set": "string"}]}, "omit": ["none", "empty"]},
        "maybe": {"kind": {"union": ["null", "integer"]}},
    }}}), [
        ({"id": 1, "user_id": 2, "note": None, "tags": [], "maybe": None},
         {"id": 1, "user_id": 2, "tags": [], "extra": True},
         {"id": "1", "user_id": 2.0}),
        ({"id": 1, "user_id": 2, "note": "n", "tags": ["b", "a"]},
         {"id": 1, "user_id": 2, "note": "n", "tags": ["a", "b"], "maybe": None}),
        ({"id": 1},  ERR), ({"id": 1, "user_id": 2, "note": 5}, ERR), ([1, 2], ERR),
    ]),
    ("object as a list", doc({"object": {"fields": {
        "a": {"kind": "integer"}, "b": {"kind": {"union": ["null", "string"]}},
    }, "order": ["b", "a"]}}), [
        ({"a": 1, "b": "x"},), ({"a": 1},  {"a": 1, "b": None}),
    ]),
    ("union of kinds", doc({"union": ["integer", "string", "null"]}), [
        (5, 5.0), ("5",), (None,), (True, ERR), ([5], ERR),
    ]),
    ("objects told apart by keys", doc({"union": [
        {"ref": "Point"}, {"ref": "Point3"}, {"ref": "Rect"}, "string",
    ]}, definitions={
        "Point": {"object": {"fields": {"x": {"kind": "integer"}, "y": {"kind": "integer"}}}},
        "Point3": {"object": {"fields": {
            "x": {"kind": "integer"}, "y": {"kind": "integer"}, "z": {"kind": "integer"}}}},
        "Rect": {"object": {"fields": {
            "w": {"kind": "integer"}, "h": {"kind": "integer"},
            "label": {"kind": {"union": ["null", "string"]}, "omit": ["none"]}}}},
    }), [
        ({"x": 1, "y": 2}, {"y": "2", "x": 1}),
        ({"x": 1, "y": 2, "z": 3},),
        ({"w": 1, "h": 2}, {"w": 1, "h": 2, "label": None}),
        ({"w": 1, "h": 2, "label": "r"},),
        ("x",),
        ({"x": 1}, ERR), ({"x": 1, "y": 2, "q": 0}, ERR), ({"w": 1, "label": "r"}, ERR), ({}, ERR),
    ]),
    ("quantize an integer", doc({"object": {"fields": {"n": {"kind": "integer", "quantize": 100}}}}), [
        ({"n": 100}, {"n": 149}, {"n": "120"}, {"n": 100.0}),
        ({"n": 0}, {"n": 51}, {"n": 99}),
        ({"n": -1}, {"n": -100}),
        ({"n": -101},),
        ({"n": None}, ERR), ({"n": 1.5}, ERR),
    ]),
    ("quantize to decimals", doc({"object": {"fields": {"x": {"kind": "number", "decimals": 2}}}}), [
        ({"x": 12.98}, {"x": 12.989}, {"x": "12.9899"}),
        ({"x": 2.67}, {"x": 2.675}),
        ({"x": -0.01}, {"x": -0.001}),
        ({"x": 0.3}, {"x": 0.30000000000000004}),
        ({"x": 1234}, {"x": 1234.001}),
        ({"x": 0}, {"x": 0.001}, {"x": -0.0}),
        ({"x": "nan"},), ({"x": "-inf"},),
    ]),
    ("quantize to tens of decimals", doc({"object": {"fields": {"x": {"kind": "number", "decimals": -2}}}}), [
        ({"x": 1200}, {"x": 1234}, {"x": 1299.99}, {"x": "1250"}),
        ({"x": -100}, {"x": -1}, {"x": -0.5}),
    ]),
    ("quantize an instant", doc({"object": {"fields": {"at": {"kind": {"instant": {}}, "quantize": 1000000000}}}}), [
        ({"at": "2024-01-01T00:00:00Z"}, {"at": "2024-01-01T00:00:00.999999999Z"},
         {"at": "2024-01-01T01:00:00.5+01:00"}),
        ({"at": "1969-12-31T23:59:59Z"}, {"at": "1969-12-31T23:59:59.5Z"}),
    ]),
    ("quantize a duration", doc({"object": {"fields": {"d": {"kind": {"duration": {}}, "quantize": 60000000000}}}}), [
        ({"d": "PT1M"}, {"d": "PT1M59.9S"}, {"d": {"secs": 100, "nanos": 0}}),
        ({"d": "PT0S"}, {"d": "PT59S"}),
    ]),
    ("quantize an optional integer", doc({"object": {"fields": {
        "n": {"kind": {"union": ["null", "integer"]}, "quantize": 10, "omit": ["none"]}}}}), [
        ({"n": 12}, {"n": 19}),
        ({}, {"n": None}),
    ]),
    # `any` accepts null itself, so a field of it is left out when null with
    # no union (a union of null and any is invalid, 5.7).
    ("any left out when null", doc({"object": {"fields": {
        "a": {"kind": "any", "omit": ["none"]}, "b": {"kind": "integer"}}}}), [
        ({"b": 1}, {"a": None, "b": 1}),
        ({"a": 1, "b": 1}, {"a": 1.0, "b": 1}),
        ({"a": [1, "x"], "b": 1},),
    ]),
    ("bool or string", doc({"union": ["bool", "string"]}), [
        (True,), ("yes",), ("true",), ("TRUE",),
    ]),
    ("externally tagged", doc({"tagged": {"variants": {
        "Empty": {}, "Circle": {"kind": "number"},
        "Rect": {"kind": {"object": {"fields": {"w": {"kind": "number"}, "h": {"kind": "number"}}}},
                 "rename": "rect"},
    }}}), [
        ("Empty",), ({"Circle": 1.5}, {"Circle": "1.5"}),
        ({"Rect": {"w": 1, "h": 2}},),
        ("Circle", ERR), ({"Empty": None}, ERR), ({"Circle": 1, "Rect": {}}, ERR),
        ("Square", ERR), ("rect", ERR),
    ]),
    ("externally tagged, by discriminant", doc({"tagged": {"encode_as": "int", "variants": {
        "Empty": {"discriminant": 0}, "Circle": {"kind": "number", "discriminant": 7},
    }}}), [
        ("Empty",), ({"Circle": 1.5},),
    ]),
    ("internally tagged", doc({"tagged": {"style": "internal", "tag": "type", "variants": {
        "Empty": {}, "Rect": {"kind": {"ref": "Rect"}},
    }}}, definitions={"Rect": {"object": {"fields": {
        "w": {"kind": "number"}, "h": {"kind": "number"}}}}}), [
        ({"type": "Empty"}, {"type": "Empty", "other": 1}),
        ({"type": "Rect", "w": 1, "h": 2}, {"h": 2, "w": "1", "type": "Rect"}),
        ({"w": 1, "h": 2}, ERR), ({"type": "Square"}, ERR),
    ]),
    ("adjacently tagged", doc({"tagged": {"style": "adjacent", "tag": "t", "content": "c", "variants": {
        "Empty": {}, "Circle": {"kind": "number"},
    }}}), [
        ({"t": "Empty"},), ({"t": "Circle", "c": 1.5}, {"t": "Circle", "c": "1.5", "x": 0}),
        ({"t": "Circle"}, ERR),
    ]),
    ("domain", doc("string", domain="example.label"), [("x",)]),
    ("spec example", EXAMPLE, [
        ({"brief": "b", "rows": [{"label": "x", "value": 1}], "tags": [], "note": None,
          "asked_at": "2024-01-01T00:00:00Z", "kind": "q"},
         {"brief": "b", "rows": [{"label": "x", "value": "1.0", "extra": True}], "tags": [],
          "asked_at": {"secs_since_epoch": 1704067200, "nanos_since_epoch": 0},
          "kind": "q", "unlisted": 5}),
        ({"brief": "b", "rows": [], "asked_at": "2024-01-01T00:00:00Z", "kind": "q"}, ERR),
    ]),
]


def field(kind, **options):
    return {"kind": kind, **options}


def object_(order=None, **fields):
    return {"object": {"fields": fields, **({"order": order} if order is not None else {})}}


OPT_INT = {"union": ["null", "integer"]}
OPT_STR = {"union": ["null", "string"]}
U64_MAX = 2**64 - 1

IDENTITIES += [
    # Conversions (spec 5.5). Whitespace removed is ASCII only.
    ("integer from decimal text", doc("integer"), [
        (15, 15.0, "1.5e1", "1500e-2", "15.000", "+15", " 15\t", "\n15\r", "150E-1", "0.15e2", "1.5E+1"),
        (0, -0.0, "-0", "0.0", "-0.0", "0e10", "+0"),
        # Exact, of any size: never through binary64.
        ("123456789012345678905", "12345678901234567890.5e1"),
        ("1000000000000000000000000000000", "1e30", "1E30"),
        ("-9223372036854775809",),
        ("100000000000000000000000", "1e23"),
        # A number is its binary64 value, an integer here, not 10^30 or 10^23.
        (1e30,),
        (1e23,),
        ("1e-1", "0.5e0", "1.5e0", "05", "1.", ".5", "0x10", "1_000", "", "   ", "+-1", "--1", "1e",
         " 15", "15\u000b", "15\u000c", "１５", "−15", "inf", "nan", "1 5", ERR),
        (0.5, [1], {}, False, ERR),
    ]),
    ("number from decimal text", doc("number"), [
        ("+inf", "INFINITY", "+infinity", "+∞", " inf ", "Inf"),
        ("-infinity", "−infinity", "−inf", "-INFINITY", "−∞", "-Inf"),
        ("+nan", "nAn", "\tNAN\n"),
        (100, "1E2", "1e+2", "+100", "100.0", "0.001e5"),
        (0.1, "0.1", "0.1000000000000000055511151231257827021181583404541015625", "1e-1", "+0.1"),
        (1, "1.00000000000000011102230246251565404236316680908203125", "1.0"),
        (9007199254740996, "9007199254740995.0", "9007199254740996"),
        ("9007199254740993",),
        ("18446744073709551615",),
        ("18446744073709551616", "18446744073709551617", "18446744073709551615.0", "1.8446744073709552e19"),
        ("-9223372036854775809", "-9223372036854775808"),
        (1e23, "1e23"),
        (2.2250738585072014e-308, "2.2250738585072012e-308"),
        (0, -0.0, "-0", "-0.0", "-0e5"),
        ("−5", "infinite", "+-inf", "in f", "1.5.5", "0x1p3", "1,5", "", "Infinity ", "∞∞",
         "NaN(1)", "snan", "--1", "+−inf", ERR),
        (None, [1.5], True, ERR),
    ]),
    ("bool from words", doc("bool"), [
        (True, "TRUE", "tRuE", "YES", "Y", "ON", "\t1\n", "t"),
        (False, "FALSE", "OFF", "No", "N", " 0 ", "F"),
        ("", "  ", "tru", "yess", "01", "1.0", "2", "o", " yes", "yes\u000c", "ｙｅｓ",
         "true\u0000", "null", ERR),
        (0, 1.0, [True], {}, ERR),
    ]),
    ("string is not trimmed or converted", doc("string"), [
        ("",), (" x ",), ("x",), ("é",), ("é",), ("\U0001F600",), ("a\u0000b",),
        (None, 1.5, [], {}, False, ERR),
    ]),
    ("uuid forms", doc("uuid"), [
        ("00000000-0000-0000-0000-000000000000", "{00000000000000000000000000000000}",
         "URN:UUID:00000000-0000-0000-0000-000000000000", " 00000000-0000-0000-0000-000000000000\n"),
        ("67e55044-10b1-426f-9247-bb680e5fe0c8", "{67E5504410B1426F9247BB680E5FE0C8}",
         "Urn:Uuid:67E55044-10B1-426F-9247-BB680E5FE0C8", "{67e55044-10B1-426f-9247-bb680e5fe0c8}",
         " urn:uuid:67e55044-10b1-426f-9247-bb680e5fe0c8"),
        ("urn:uuid:67e5504410b1426f9247bb680e5fe0c8", "{urn:uuid:67e55044-10b1-426f-9247-bb680e5fe0c8}",
         "urn:uuid:{67e55044-10b1-426f-9247-bb680e5fe0c8}", "{67e55044-10b1-426f-9247-bb680e5fe0c8",
         "67e55044-10b1-426f-9247-bb680e5fe0c8}", "67e5504410b1-426f-9247-bb680e5fe0c8",
         "67e55044-10b1426f-9247-bb680e5fe0c8", "67e55044-10b1-426f-9247-bb680e5fe0c80",
         "g7e55044-10b1-426f-9247-bb680e5fe0c8", "67e55044_10b1_426f_9247_bb680e5fe0c8",
         "{ 67e55044-10b1-426f-9247-bb680e5fe0c8 }", "urn:uuid: 67e55044-10b1-426f-9247-bb680e5fe0c8",
         "uuid:67e55044-10b1-426f-9247-bb680e5fe0c8", "{{67e55044-10b1-426f-9247-bb680e5fe0c8}}",
         "(67e55044-10b1-426f-9247-bb680e5fe0c8)", "", "67e55044-10b1-426f-9247-bb680e5fe0c8 ", ERR),
        (5, None, ERR),
    ]),
    ("path forms", doc("path"), [
        ("", {"Unix": []}, {"Windows": []}),
        ("a", {"Unix": [97]}, {"Windows": [97]}, {"Unix": [97.0]}),
        # Paths are strings natively: not trimmed.
        (" a ",),
        ({"Unix": [0xED, 0xA0, 0x80]}, {"Windows": [0xD800]}),
        ({"Unix": [0xF0, 0x9F, 0x98, 0x80]}, {"Windows": [0xD83D, 0xDE00]}, "\U0001F600"),
        ({"Windows": [0xDE00, 0xD83D]},),
        ({"Windows": [0xD83D, 0xD83D, 0xDE00]},),
        ({"Windows": [0xFFFF]}, "￿"),
        ({"Windows": [0]}, {"Unix": [0]}, "\u0000"),
        ({"Windows": [65536]}, {"Unix": [-1]}, {"Unix": [1.5]}, {"Unix": ["a"]}, {"Unix": "a"},
         {"Unix": [97], "Windows": [97]}, {}, {"unix": [97]}, {"Unix": None}, {"Unix": [True]}, ERR),
        (5, None, [97], ERR),
    ]),
    ("bytes from base64 forms", doc({"bytes": {}}), [
        ([0], "AA==", "AA", " AA== "),
        ([0, 0], "AAA=", "AAA"),
        ([0, 0, 0], "AAAA"),
        ([251, 255, 191], "+/+/", "-_-_"),
        ([251, 255], "+/8", "-_8="),
        ([1, 2], [1.0, 2.0], "AQI="),
        ([], "", "  "),
        ("AA=", "A===", "====", "=", "AA===", "AQI=AQI=", "AQ I=", "AQ\nI=", "AQI= ", "A+_B", "AQ==AQ==",
         "AQ.=", "AQIDB", "AAAA====", ERR),
        ([-1], [1.5], ["1"], [True], [None], 5, None, {}, ERR),
    ]),
    ("bytes from hex forms", doc({"bytes": {"text": "hex"}}), [
        ([], ""),
        ([255, 0], "ff00", "FF00", " fF00 "),
        ("0x01", "01 02", "zz", "0", "AQI=", "０１", ERR),
    ]),
    ("instant: RFC 3339 edges", doc({"instant": {}}), [
        ("1970-01-01T00:00:00Z", {"secs_since_epoch": 0, "nanos_since_epoch": 0}, "1970-01-01T01:00:00+01:00",
         "1969-12-31T23:00:00-01:00", "1970-01-01T00:00:00-00:00", "1970-01-01T00:00:00+0000",
         "1970-01-01T00:00:00.000000000Z", "  1970-01-01T00:00:00Z\n", "1970-01-01 00:00:00"),
        ("1970-01-01T00:00:00.000000001Z", {"secs_since_epoch": 0, "nanos_since_epoch": 1}),
        ("1969-12-31T23:59:59.999999999Z",),
        ("2024-02-29T00:00:00Z",),
        ("2000-02-29T00:00:00Z",),
        # A leap second at any minute's end is the next minute's first second.
        ("2024-06-15T12:30:60Z", "2024-06-15T12:31:00Z"),
        ("2024-12-31T23:59:60Z", "2025-01-01T00:00:00Z", "2024-12-31T18:59:60-05:00"),
        ("0000-01-01T00:00:00Z",),
        ("9999-12-31T23:59:59.999999999Z",),
        ("2024-01-01T00:00:00+23:59", "2023-12-31T00:01:00Z"),
        ("2024-01-01T00:00:00-23:59", "2024-01-01T23:59:00Z"),
        ("2024-01-01T12:00:00.1Z", "2024-01-01T12:00:00.100Z", "2024-01-01T12:00:00.100000000Z",
         "2024-01-01T12:00:00.1"),
        ({"secs_since_epoch": 1704067200, "nanos_since_epoch": 999999999}, "2024-01-01T00:00:00.999999999Z"),
        ({"secs_since_epoch": 1704067200.0, "nanos_since_epoch": 0}, "2024-01-01T00:00:00Z"),
        ("2023-02-29T00:00:00Z", "1900-02-29T00:00:00Z", "2024-04-31T00:00:00Z", "2024-13-01T00:00:00Z",
         "2024-00-01T00:00:00Z", "2024-01-00T00:00:00Z", "2024-01-01T24:00:00Z", "2024-01-01T00:60:00Z",
         "2024-01-01T00:00:61Z", "2024-01-01T00:00:00+24:00", "2024-01-01T00:00:00+01:60",
         "2024-01-01T00:00:00.Z", "2024-01-01T00:00Z", "2024-01-01", "2024-1-01T00:00:00Z",
         "24-01-01T00:00:00Z", "+2024-01-01T00:00:00Z", "2024-01-01X00:00:00Z", "2024-01-01T00:00:00 Z",
         "2024-01-01T00:00:00+1", "2024-01-01T00:00:00+01:0", "2024-01-01T00:00:00+01:00Z",
         "2024-01-01T00:00:00UTC", "2024-01-01T00:00:00,5Z", "2024-01-01T00:00:00+01:00:00",
         "2024-01-01T00:00:00Z ", "1704067200", "2024-01-01T00:00:00+0100Z", "2024-01-01TT00:00:00Z",
         "2024-01-01T0:00:00Z", ERR),
        ({"secs_since_epoch": -1, "nanos_since_epoch": 0}, {"secs_since_epoch": 0, "nanos_since_epoch": 1000000000},
         {"secs_since_epoch": 0, "nanos_since_epoch": -1}, {"secs_since_epoch": 0},
         {"secs_since_epoch": 0, "nanos_since_epoch": 0, "x": 1}, {"secs_since_epoch": 1.5, "nanos_since_epoch": 0},
         {"secs_since_epoch": "0", "nanos_since_epoch": 0}, {"secs": 0, "nanos": 0}, {}, ERR),
        (True, None, [2024], 0, ERR),
    ]),
    ("instant in seconds: exact arithmetic", doc({"instant": {"unit": "s"}}), [
        (0, -0.0, "0", "-0", "0e5", "1970-01-01T00:00:00Z", {"secs_since_epoch": 0, "nanos_since_epoch": 0}),
        (1.5, "1.5", "+1.5", "15e-1", " 1.5 ", "1970-01-01T00:00:01.5Z"),
        # Decimal text is exact; a number is its binary64 value.
        ("0.1", "1e-1", "0.100000000"),
        ("1e-9", "0.000000001"),
        (-1, "-1", "1969-12-31T23:59:59Z"),
        (-1.5, "-1.5"),
        (1704067200, "1704067200", "1.7040672e9", "2024-01-01T00:00:00Z"),
        ("1704067200.123456789",),
        (0.1, 1e-9, "0.0000000001", "1e-10", "nan", "inf", "05", "1,5", "", True, ERR),
    ]),
    ("instant in microseconds", doc({"instant": {"unit": "us"}}), [
        ("0.001", "1e-3", "1970-01-01T00:00:00.000000001Z"),
        (1.5, "1.5"),
        (-0.5, "-0.5"),
        (1, "1", "1970-01-01T00:00:00.000001Z"),
        (0.001, "0.0005", ERR),
    ]),
    ("instant in nanoseconds", doc({"instant": {"unit": "ns"}}), [
        (1, "1", "1.0", "1e0"),
        (1704067200000000000, "1704067200000000000", "2024-01-01T00:00:00Z"),
        (0.5, "0.5", ERR),
    ]),
    ("duration: ISO 8601 edges", doc({"duration": {}}), [
        ("PT0S", "-PT0S", "+PT0S", "P0D", "P0W", "PT0H", "pt0m", {"secs": 0, "nanos": 0}, "PT0.000000000S"),
        ("P1D", "PT24H", "PT1440M", "PT86400S", "p1d", "+P1D", {"secs": 86400, "nanos": 0}),
        ("P1W1D", "P8D", "PT192H"),
        ("P1DT1H1M1.5S", "PT90061.5S", "p1dt1h1m1.5s"),
        ("PT0.000000001S", {"secs": 0, "nanos": 1}),
        ("-PT0.000000001S",),
        ("-P1DT1S", "-PT86401S"),
        ("PT1.1S", "PT1.100S", "PT1.100000000S"),
        ("PT36H", "P1DT12H"),
        ("PT1S", " PT1S ", "\tpT1s\n", {"secs": 1, "nanos": 0}, {"secs": 1.0, "nanos": 0}),
        ("PT1.5M", "PT1.5H", "P1.5D", "P1DT", "PT1S1M", "PT1M1H", "P1D1W", "PT1,5S", "PT.5S", "PT1.S",
         "PT1.1234567891S", "P-1D", "--PT1S", "+-PT1S", "- PT1S", "1D", "P1Y2D", "P1M1D", "PT-1S", "P T1S",
         "PT1H1H", "1", "", "P1WT", "PT1S ", ERR),
        ({"secs": 1, "nanos": 1000000000}, {"secs": -1, "nanos": 0}, {"secs": 1}, {"secs": 1, "nanos": 0, "x": 0},
         {"secs": 1.5, "nanos": 0}, {"secs_since_epoch": 0, "nanos_since_epoch": 0}, 1.5, None, ERR),
    ]),
    ("duration in milliseconds", doc({"duration": {"unit": "ms"}}), [
        (1.5, "1.5", "PT0.0015S", "1500e-3"),
        ("0.1", "PT0.0001S"),
        (-1, "-1", "-PT0.001S"),
        ("1e-6", "PT0.000000001S"),
        (0.1, 1e-6, "0.0000005", ERR),
    ]),
    ("duration in nanoseconds", doc({"duration": {"unit": "ns"}}), [
        (7, "7", "PT0.000000007S"),
        (1.5, "1.5", ERR),
    ]),
    # Maps (spec 5.4): keys read with a kind that accepts strings.
    ("map with bool keys", doc({"map": {"key": "bool", "value": "integer"}}), [
        ({"true": 1, "no": 2}, {"Yes": 1, "f": 2}, {"1": 1, "0": 2}),
        Tagged(({"true": 1, "yes": 1},), "multiset"),
        ({"maybe": 1}, ERR),
    ]),
    ("map with uuid keys", doc({"map": {"key": "uuid", "value": "integer"}}), [
        ({"67e55044-10b1-426f-9247-bb680e5fe0c8": 1}, {"67E5504410B1426F9247BB680E5FE0C8": 1},
         {"{67e55044-10b1-426f-9247-bb680e5fe0c8}": 1}),
        Tagged(({"67e55044-10b1-426f-9247-bb680e5fe0c8": 1, "67E55044-10B1-426F-9247-BB680E5FE0C8": 1},), "multiset"),
        ({"x": 1}, ERR),
    ]),
    ("map with instant keys", doc({"map": {"key": {"instant": {}}, "value": "string"}}), [
        ({"2024-01-01T00:00:00Z": "a"}, {"2024-01-01T01:00:00+01:00": "a"}),
        ({"1704067200": "a"}, ERR),
    ]),
    ("map with instant keys in seconds", doc({"map": {"key": {"instant": {"unit": "s"}}, "value": "string"}}), [
        ({"1704067200": "a"}, {"2024-01-01T00:00:00Z": "a"}),
    ]),
    ("map with tagged keys", doc({"map": {"key": {"tagged": {"variants": {
        "Red": {}, "Green": {"rename": "green"}}}}, "value": "integer"}}), [
        ({"Red": 1, "Green": 2},),
        ({},),
        ({"green": 2}, ERR),
    ]),
    ("map with tagged keys by discriminant", doc({"map": {"key": {"tagged": {"encode_as": "int", "variants": {
        "Red": {"discriminant": -1}, "Green": {"discriminant": 1}}}}, "value": "integer"}}), [
        ({"Red": 1, "Green": 2},),
    ]),
    ("map with optional integer keys", doc({"map": {"key": OPT_INT, "value": "string"}}), [
        ({"5": "a"}, {"5.0": "a"}),
        ({"x": "a"}, ERR),
    ]),
    ("map with long keys and values", doc({"map": {"key": "string", "value": "string"}}), [
        ({"k" * 24: "v", "a": "w" * 24},),
        ({"a" * 23: "b"},),
        ({"a" * 24: "b"},),
        ({LONG_LOW: "x", "a": "y"},),
        ({}, ),
        ([], ERR),
    ]),
    # Unions (spec 5.7): native acceptance first, then conversion.
    ("union: list natively, bytes by conversion", doc({"union": [{"list": "integer"}, {"bytes": {}}]}), [
        ([1, 2],), ("AQI=",), ([],), ("",), ([256],),
        ({}, None, ERR),
    ]),
    ("union: string natively, bytes by conversion", doc({"union": ["string", {"bytes": {}}]}), [
        ("AQI=",),
        ([1, 2], "\u0001\u0002"),
        ([256], 5, ERR),
    ]),
    ("union: bytes and path", doc({"union": [{"bytes": {}}, "path"]}), [
        ("AQI=", [65, 81, 73, 61]),
        ({"Unix": [1, 2]}, [1, 2]),
    ]),
    ("union: map natively, path by conversion", doc({"union": [{"map": {"key": "string", "value": "any"}}, "path"]}), [
        ({"Unix": [97]},),
        ("a",),
    ]),
    ("union: string natively, instant by conversion", doc({"union": ["string", {"instant": {}}]}), [
        ("2024-01-01T00:00:00Z",),
        ({"secs_since_epoch": 1704067200, "nanos_since_epoch": 0},),
        (1704067200, ERR),
    ]),
    ("union: null and instant in milliseconds", doc({"union": ["null", {"instant": {"unit": "ms"}}]}), [
        (None,), (1000, "1000", "1970-01-01T00:00:01Z"),
    ]),
    ("union: null and bool converts strings", doc({"union": ["null", "bool"]}), [
        (True, "yes", " ON "), (None,), ("maybe", 1, ERR),
    ]),
    ("union: integer and null converts strings", doc({"union": ["integer", "null"]}), [
        (5, "5", "5.0"), (None,), ("", ERR),
    ]),
    ("union: number and string", doc({"union": ["number", "string"]}), [
        (1.5,), ("1.5",), ("nan",), (1, 1.0), ("1",),
    ]),
    ("union: tagged with a unit variant and tagged with a value variant", doc({"union": [
        {"tagged": {"variants": {"A": {}}}}, {"tagged": {"variants": {"B": {"kind": "integer"}}}}]}), [
        ("A",), ({"B": 1},), ("B", {"A": 1}, ERR),
    ]),
    ("union: string and tagged with only value variants", doc({"union": [
        "string", {"tagged": {"variants": {"B": {"kind": "integer"}}}}]}), [
        ("B",), ({"B": 1},),
    ]),
    ("union: objects that fit no alternative fall back to a conversion", doc({"union": [
        object_(x=field("integer"), y=field("integer")), object_(w=field("integer"), h=field("integer")), "path"]}), [
        ({"x": 1, "y": 2},), ({"w": 1, "h": 2},), ({"Unix": [97]}, "a"),
        ({"x": 1}, {}, ERR),
    ]),
    # With one object alternative, the exception for several does not
    # apply: it is the alternative that accepts objects natively (spec 5.7).
    ("union: one object alternative takes every object", doc({"union": [
        object_(x=field("integer")), {"instant": {}}]}), [
        ({"x": 1},), ("1970-01-01T00:00:00Z",),
        ({"secs_since_epoch": 0, "nanos_since_epoch": 0}, ERR),
    ]),
    ("union: objects told apart with an optional field", doc({"union": [
        object_(x=field("integer"), y=field(OPT_INT)), object_(w=field("integer"))]}), [
        ({"x": 1}, {"x": 1, "y": None}), ({"x": 1, "y": 2},), ({"w": 1},),
        ({"x": 1, "w": 1}, {"y": 1}, ERR),
    ]),
    ("union: an object with no fields and one with fields", doc({"union": [
        object_(), object_(x=field("integer"), y=field("integer"))]}), [
        ({},), ({"x": 1, "y": 2},), ({"x": 1}, {"z": 1}, ERR),
    ]),
    ("union: objects told apart by member name, not by key", doc({"union": [
        object_(x=field("integer", rename="y")), object_(y=field("integer"))]}), [
        ({"x": 1}, {"y": 1}), ({"x": 1, "y": 1}, ERR),
    ]),
    ("union: nested unions are flattened", doc({"union": ["null", {"union": ["integer", {"union": ["string"]}]}]}), [
        (None,), (5,), ("5",), (True, ERR),
    ]),
    ("union: a ref to a union", doc({"union": ["null", {"ref": "U"}]}, definitions={
        "U": {"union": ["integer", "string"]}}), [
        (None,), (5,), ("5",),
    ]),
    # Objects (spec 5.6).
    ("object: renames that swap keys", doc(object_(a=field("integer", rename="b"), b=field("string", rename="a"))), [
        ({"a": 1, "b": "x"},), ({"a": "x", "b": 1}, ERR),
    ]),
    ("object: omit empty on each kind of empty value", doc(object_(
        s=field("string", omit=["empty"]), l=field({"list": "integer"}, omit=["empty"]),
        t=field({"set": "integer"}, omit=["empty"]),
        m=field({"map": {"key": "string", "value": "integer"}}, omit=["empty"]),
        b=field({"bytes": {}}, omit=["empty"]),
        o=field(object_(p=field(OPT_INT, omit=["none"])), omit=["empty"]),
        n=field("integer", omit=["empty"]), z=field(OPT_STR, omit=["empty"]))), [
        ({"s": "", "l": [], "t": [], "m": {}, "b": "", "o": {}, "n": 0, "z": None},
         {"s": "", "l": [], "t": [], "m": {}, "b": [], "o": {"p": None}, "n": 0}),
        ({"s": " ", "l": [0], "t": [0], "m": {"": 0}, "b": "AA==", "o": {"p": 0}, "n": 0, "z": ""},),
        ({"s": "", "l": [], "t": [], "m": {}, "b": "", "o": {}, "z": None}, ERR),
    ]),
    ("object: omit none and empty together", doc(object_(
        f=field({"union": ["null", {"list": "integer"}]}, omit=["empty", "none"]))), [
        ({}, {"f": None}, {"f": []}), ({"f": [1]},),
    ]),
    ("object: omit none keeps an empty value", doc(object_(f=field(OPT_STR, omit=["none"]))), [
        ({"f": ""},), ({}, {"f": None}),
    ]),
    ("object: order gives a list, and renames do not matter", doc(object_(
        order=["c", "a", "b"], a=field("integer"), b=field(OPT_STR, rename="x"), c=field({"list": "integer"}))), [
        ({"a": 1, "c": []}, {"a": 1, "b": None, "c": [], "x": "ignored"}),
        ({"a": 1, "b": "s", "c": [2]},),
        ({"c": [], "b": "s"}, ERR),
    ]),
    ("object: fields of kind null and any read a missing member as null", doc(object_(
        n=field("null"), a=field("any"))), [
        ({}, {"n": None, "a": None}), ({"a": 0},), ({"n": 0}, ERR),
    ]),
    ("object: no fields", doc(object_()), [
        ({}, {"a": 1, "b": [2]}),
        ([], None, "", ERR),
    ]),
    ("object: no fields, in order", doc(object_(order=[])), [
        ({}, {"x": 1}),
    ]),
    ("object: long field names and values", doc(object_(
        title=field("string"), **{"k" * 30: field("integer", rename="r" * 24)})), [
        ({"title": "n" * 23, "k" * 30: 1},),
        ({"title": "n" * 24, "k" * 30: 1},),
    ]),
    # Quantization (spec 5.6).
    ("quantize by the largest step", doc(object_(n=field("integer", quantize=U64_MAX))), [
        ({"n": "18446744073709551615"}, {"n": "36893488147419103229"}),
        ({"n": 0}, {"n": "18446744073709551614"}),
        ({"n": -1}, {"n": "-18446744073709551615"}),
        ({"n": "-18446744073709551616"},),
    ]),
    ("quantize by 2", doc(object_(n=field("integer", quantize=2))), [
        ({"n": -1}, {"n": -2}), ({"n": 1}, {"n": 0}, {"n": "-0"}), ({"n": 3}, {"n": 2}),
    ]),
    ("quantize through a ref and an optional ref", doc(object_(
        n=field({"ref": "N"}, quantize=10), m=field({"union": ["null", {"ref": "N"}]}, quantize=10, omit=["none"])),
        definitions={"N": "integer"}), [
        ({"n": 15, "m": 19}, {"n": 10, "m": 10}),
        ({"n": -1},),
    ]),
    ("quantize a negative duration", doc(object_(d=field({"duration": {}}, quantize=1000000000))), [
        ({"d": "-PT0.5S"}, {"d": "-PT1S"}),
        ({"d": "PT0.999999999S"}, {"d": "PT0S"}, {"d": "-PT0S"}),
    ]),
    ("quantize an instant given in milliseconds", doc(object_(
        at=field({"instant": {"unit": "ms"}}, quantize=1000000000))), [
        ({"at": 1500}, {"at": "1000"}, {"at": 1999.5}),
        ({"at": -1}, {"at": -1000}),
    ]),
    ("decimals 2: the shortest decimal, exactly", doc(object_(x=field("number", decimals=2))), [
        ({"x": 4.35}, {"x": 4.359}, {"x": "4.35"}),
        ({"x": 0.29}, {"x": 0.299}),
        ({"x": 1.15}, {"x": "1.155"}),
        ({"x": -2.675}, {"x": -2.68}, {"x": -2.671}),
        ({"x": -12.99}, {"x": -12.989}),
        ({"x": 1.005}, {"x": 1}, {"x": 1.0}, {"x": "1.00999"}),
        ({"x": "18446744073709551615"},),
    ]),
    ("decimals on an optional number", doc(object_(x=field({"union": ["null", "number"]}, decimals=1))), [
        ({}, {"x": None}),
        ({"x": 0.15}, {"x": 0.1}, {"x": "0.19"}),
        ({"x": -0.05}, {"x": -0.1}),
    ]),
    ("decimals 0", doc(object_(x=field("number", decimals=0))), [
        ({"x": 2.5}, {"x": 2}, {"x": 2.999}),
        ({"x": -0.5}, {"x": -1}),
        ({"x": 0.5}, {"x": 0}, {"x": -0.0}, {"x": 1.5e-300}),
        ({"x": 1e300},),
    ]),
    ("decimals 300", doc(object_(x=field("number", decimals=300))), [
        ({"x": 1.5e-300}, {"x": 1e-300}),
        ({"x": 5e-324}, {"x": 0}),
        ({"x": 1},),
        ({"x": 0.1},),
    ]),
    ("decimals -300", doc(object_(x=field("number", decimals=-300))), [
        ({"x": 1e300},),
        ({"x": 1.7976931348623157e308},),
        ({"x": 9.99e299}, {"x": 0}),
        ({"x": -1},),
    ]),
    ("decimals beyond binary64 precision", doc(object_(x=field("number", decimals=17))), [
        ({"x": 0.30000000000000004},), ({"x": 0.3},),
    ]),
    # 1e23 is an integer (spec 2.2), 99999999999999991611392: its decimal
    # value is that integer, not the shortest decimal 1e23 (spec 5.6).
    ("decimals -2 on a binary64 value that is an integer", doc(object_(x=field("number", decimals=-2))), [
        ({"x": 1e23}, {"x": "1e23"}, {"x": "99999999999999991611399"}),
        ({"x": 1e22},),
    ]),
    # Tagged unions (spec 5.8).
    ("externally tagged: a variant of kind null is not a unit variant", doc({"tagged": {"variants": {
        "U": {}, "N": {"kind": "null"}, "O": {"kind": OPT_INT}}}}), [
        ("U",), ({"N": None},), ({"O": None},), ({"O": 5},),
        ("N", {"U": None}, {}, {"N": None, "O": None}, 5, None, ["U"], ERR),
    ]),
    ("externally tagged with only unit variants", doc({"tagged": {"variants": {"A": {}, "B": {"rename": "b"}}}}), [
        ("A",), ("B",), ({"A": None}, "b", "a", " A", ERR),
    ]),
    ("externally tagged with only value variants", doc({"tagged": {"variants": {"V": {"kind": "string"}}}}), [
        ({"V": "x"},), ("V", ERR),
    ]),
    ("externally tagged by extreme discriminants", doc({"tagged": {"encode_as": "int", "variants": {
        "Min": {"discriminant": -(2**63)}, "Max": {"discriminant": U64_MAX, "kind": "string"},
        "Zero": {"discriminant": 0}}}}), [
        ("Min",), ({"Max": "x"},), ("Zero",),
    ]),
    ("internally tagged: more", doc({"tagged": {"style": "internal", "tag": "kind", "variants": {
        "Unit": {},
        "Pt": {"kind": object_(x=field("integer"), y=field(OPT_INT, omit=["none"])), "rename": "point"},
        "Empty": {"kind": object_()}}}}), [
        ({"kind": "Unit"}, {"kind": "Unit", "x": 1}),
        ({"kind": "Pt", "x": 1}, {"kind": "Pt", "x": 1, "y": None, "z": 9}),
        ({"kind": "Pt", "x": 1, "y": 2},),
        ({"kind": "Empty"}, {"kind": "Empty", "a": 1}),
        ({"kind": "point", "x": 1}, {"kind": 1}, {"kind": None}, {"kind": "Pt"}, {"x": 1}, "Unit", {}, ERR),
    ]),
    ("internally tagged by discriminant", doc({"tagged": {"style": "internal", "tag": "t", "encode_as": "int",
                                                          "variants": {
        "A": {"discriminant": 5}, "B": {"kind": object_(v=field("integer")), "discriminant": -5}}}}), [
        ({"t": "A"},), ({"t": "B", "v": 1},), ({"t": 5}, ERR),
    ]),
    ("adjacently tagged: more", doc({"tagged": {"style": "adjacent", "tag": "t", "content": "c", "variants": {
        "Unit": {}, "Null": {"kind": "null"}, "Opt": {"kind": OPT_INT},
        "Obj": {"kind": object_(a=field("integer")), "rename": "obj"}}}}), [
        ({"t": "Unit"}, {"t": "Unit", "c": 5}, {"t": "Unit", "c": None}),
        ({"t": "Null", "c": None},), ({"t": "Opt", "c": None},), ({"t": "Opt", "c": 3},),
        ({"t": "Obj", "c": {"a": 1}}, {"c": {"a": 1, "b": 2}, "t": "Obj", "x": None}),
        ({"t": "Null"}, {"t": "Opt"}, {"t": "obj", "c": {"a": 1}}, {"c": 1}, {"t": ["Unit"]}, "Unit", ERR),
    ]),
    ("adjacently tagged by discriminant", doc({"tagged": {"style": "adjacent", "tag": "t", "content": "c",
                                                          "encode_as": "int", "variants": {
        "A": {"discriminant": 0}, "B": {"kind": "string", "discriminant": 1}}}}), [
        ({"t": "A"},), ({"t": "B", "c": "x"},),
    ]),
    ("recursive tagged union", doc({"ref": "Expr"}, definitions={"Expr": {"tagged": {"variants": {
        "Num": {"kind": "integer"}, "Neg": {"kind": {"ref": "Expr"}},
        "Add": {"kind": {"tuple": [{"ref": "Expr"}, {"ref": "Expr"}]}}}}}}), [
        ({"Num": 1},), ({"Neg": {"Num": 1}},), ({"Add": [{"Num": 1}, {"Neg": {"Num": 2}}]},),
        ({"Add": [{"Num": 1}]}, ERR),
    ]),
    # References (spec 5.3).
    ("recursive object through a list", doc({"ref": "Tree"}, definitions={"Tree": object_(
        value=field("integer"), children=field({"list": {"ref": "Tree"}}))}), [
        ({"value": 1, "children": []},),
        ({"value": 1, "children": [{"value": 2, "children": []}]},),
        ({"value": 1}, ERR),
    ]),
    ("recursive union through a list", doc({"ref": "A"}, definitions={"A": {"union": ["null", {"list": {"ref": "A"}}]}}), [
        (None,), ([],), ([None, [[]]],), ([1], ERR),
    ]),
    ("recursive union through a map", doc({"ref": "J"}, definitions={
        "J": {"union": ["null", {"map": {"key": "string", "value": {"ref": "J"}}}]}}), [
        ({},), ({"a": None, "b": {"c": {}}},), (None,),
    ]),
    ("a chain of refs", doc({"ref": "A"}, definitions={"A": {"ref": "B"}, "B": "integer"}), [
        (5, "5"), ("x", ERR),
    ]),
    # any (spec 5.4), and lists, sets and tuples.
    ("any normalizes numbers", doc("any"), [
        (0, -0.0, 0.0), (1, 1.0), (1.5,), (1e300,), ("1",),
        ([-0.0, 1.0, 0.5], [0, 1, 0.5]),
        ({"a": {"b": [None, True, False]}},),
        ({"k" * 24: "v" * 24},),
    ]),
    ("a list of any keeps contributions", doc({"list": "any"}), [
        (["a" * 23],), (["a" * 24],), ([["a" * 24]],),
    ]),
    ("set of strings: canonical order, duplicates kept", doc({"set": "string"}), [
        (["b", "a"], ["a", "b"]), (["a", "a"],), (["a"],), ([],),
        (["a" * 24, "b"], ["b", "a" * 24]),
        ([LONG_LOW, "a"], ["a", LONG_LOW]),
        ({"a": 1}, "ab", None, ERR),
    ]),
    ("set of integers sorts by encoding", doc({"set": "integer"}), [
        ([1, 256], [256, 1], ["256", "1"]), ([-1, 1], [1, -1]), ([1, 1.0, "1"],),
    ]),
    ("tuple: arity and nesting", doc({"tuple": ["integer", "string", {"tuple": ["null"]}]}), [
        ([1, "a", [None]], ["1", "a", [None]]),
        ([1, "a", []], [1, "a", [None], 4], [1, "a"], {"0": 1}, "1a", ERR),
    ]),
    ("list of lists", doc({"list": {"list": "integer"}}), [
        ([[], [1]],), ([[1], []],), ([[]],), ([],), ([1], [[None]], ERR),
    ]),
    ("domain on a list", doc({"list": "integer"}, domain="example.list"), [([1, 2], ["1", 2.0]), ([],)]),
    ("non-ascii domain", doc("string", domain="café"), [("x",)]),
]

# Identities that MUST be rejected (spec 5.9).
# An edition of a book: its own identity counts its ISBN and printing, and
# not the shelf it is on.
EDITION = doc({"object": {"fields": {"isbn": {"kind": "string"}, "printing": {"kind": "integer"}}}})


def edition(shelf):
    return {"custom": {"identity": EDITION,
                       "fields": {"isbn": "978-0141182803", "printing": 3, "shelf": shelf}}}


EDITION_DIGESTED = {"isbn": "978-0141182803", "printing": 3}

IDENTITIES += [
    # Text forms (spec 5.5): U+2212 stands for "-" in the negative infinities
    # only, and RFC 3339 and ISO 8601 text has ASCII digits only.
    ("number: U+2212 only in the negative infinities", doc("number"), [
        ("\u2212nan", "\u2212NaN", "\u22121", "\u22121.5", ERR),
    ]),
    ("instant: ASCII digits only", doc({"instant": {}}), [
        ("\uff12\uff10\uff12\uff14-01-01T00:00:00Z", "2024-01-01T00:00:0\uff10Z", "2024-01-01T00:00:00+0\uff11:00", ERR),
    ]),
    ("duration: ASCII digits only", doc({"duration": {}}), [
        ("PT\uff11S", "P\uff11D", "PT1.\uff15S", ERR),
    ]),
    # Decimal text has at most one sign (spec 5.5).
    ("number: at most one sign", doc("number"), [
        ("+1", "1"),
        ("-1",),
        ("+-1", "+-1.5", "-+1", "--1", "++1", "+-inf", ERR),
    ]),
    # Bits of base64's last character beyond the encoded bytes are ignored
    # (spec 5.5).
    ("bytes: base64 bits beyond the last byte are ignored", doc({"bytes": {}}), [
        ([0], "AA==", "AB==", "AP==", "AB", "AP"),
        ([0, 0], "AAA=", "AAB=", "AAD=", "AAD"),
        ([251, 255], "+/8", "+/9=", "-_-"),
    ]),
    # A field's name may be any string, the empty one included (spec 5.6).
    ("object: a field named with the empty string", doc(object_(**{"": field("string")})), [
        ({"": "x"}, {"": "x", "y": 1}),
        ({"": "y"},),
        ({"y": "x"}, ERR),
    ]),
    # quantize and decimals through refs at any depth (spec 5.6).
    ("quantize through a ref to an optional integer", doc(object_(
        n=field({"ref": "N"}, quantize=10, omit=["none"])), definitions={"N": {"union": ["null", "integer"]}}), [
        ({"n": 17}, {"n": 10}),
        ({"n": None}, {}),
    ]),
    ("quantize through a ref to a ref", doc(object_(n=field({"ref": "A"}, quantize=10)),
                                           definitions={"A": {"ref": "I"}, "I": "integer"}), [
        ({"n": 17}, {"n": 10}),
        ({"n": 20},),
    ]),
    ("decimals through a ref to an optional number", doc(object_(
        n=field({"ref": "N"}, decimals=1)), definitions={"N": {"union": ["null", "number"]}}), [
        ({"n": 1.25}, {"n": 1.2}),
        ({"n": None}, {}),
    ]),
]

CUSTOM_TYPES = [
    ("any digests a custom value by its own identity", doc("any"), [
        (edition("B4"), edition("C1"), EDITION_DIGESTED),
    ]),
    ("any at any depth", doc({"list": "any"}), [
        ([edition("B4")], [edition("C1")], [EDITION_DIGESTED]),
    ]),
    ("a map's values of any", doc({"map": {"key": "string", "value": "any"}}), [
        ({"a": edition("B4")}, {"a": EDITION_DIGESTED}),
    ]),
    ("an object field of any", doc({"object": {"fields": {
        "title": {"kind": "string"}, "edition": {"kind": "any"}}}}), [
        ({"title": "Dune", "edition": edition("B4")}, {"title": "Dune", "edition": EDITION_DIGESTED}),
    ]),
    ("an object kind reads a custom value's fields", doc({"object": {"fields": {
        "isbn": {"kind": "string"}, "shelf": {"kind": "string"}}}}), [
        (edition("B4"), {"isbn": "978-0141182803", "shelf": "B4"}),
        (edition("C1"), {"isbn": "978-0141182803", "shelf": "C1"}),
    ]),
    ("a kind that does not accept an object refuses a custom value", doc({"list": "string"}), [
        ([edition("B4")], ERR),
    ]),
]

BOOK = doc(object_(title=field("string"), edition=field("any")))


def book(shelf):
    return {"custom": {"identity": BOOK, "fields": {"title": "Dune", "edition": edition(shelf), "loaned": True}}}


def edition_in_domain(shelf):
    return {"custom": {"identity": {**EDITION, "domain": "example.edition"},
                       "fields": {"isbn": "978-0141182803", "printing": 3, "shelf": shelf}}}


CUSTOM_TYPES += [
    ("a map kind reads a custom value's fields", doc({"map": {"key": "string", "value": "any"}}), [
        (edition("B4"), {"isbn": "978-0141182803", "printing": 3, "shelf": "B4"}),
    ]),
    ("a ref to any digests a custom value by its own identity", doc({"ref": "A"}, definitions={"A": "any"}), [
        (edition("B4"), edition("C1"), EDITION_DIGESTED),
    ]),
    ("a union's object alternative reads a custom value's fields", doc({"union": [
        "string", object_(shelf=field("string"))]}), [
        (edition("B4"), {"shelf": "B4"}),
        ("B4",),
    ]),
    ("a custom value in a custom value's field of any", doc("any"), [
        (book("B4"), book("C1"), {"title": "Dune", "edition": EDITION_DIGESTED}),
    ]),
    # A domain applies only at the top level (spec 4.2).
    ("a nested custom value is encoded without its identity's domain", doc({"list": "any"}), [
        ([edition_in_domain("B4")], [EDITION_DIGESTED]),
    ]),
    # At the top level too, the digest is in the applied identity's domain,
    # not the custom value's own (spec 4.2, 5.2).
    ("a custom value at the top level is digested without its identity's domain", doc("any"), [
        (edition_in_domain("B4"), EDITION_DIGESTED),
    ]),
    ("a custom value at the top level is digested in the applied identity's domain",
     doc("any", domain="example.shelf"), [
        (edition_in_domain("B4"), EDITION_DIGESTED),
    ]),
]

INVALID_IDENTITIES = [
    ("unknown member", {"root": "string", "extra": 1}),
    ("a version member", {"quiddity": 1, "root": "string"}),
    ("unknown kind", doc("text")),
    ("unknown option", doc({"bytes": {"text": "base32"}})),
    ("missing root", {}),
    ("empty domain", doc("string", domain="")),
    ("undefined ref", doc({"ref": "Row"})),
    ("cycle of refs", doc({"ref": "A"}, definitions={"A": {"ref": "B"}, "B": {"union": ["null", {"ref": "A"}]}})),
    ("union of two numbers", doc({"union": ["integer", "number"]})),
    ("union of two objects", doc({"union": [{"object": {"fields": {}}}, {"map": {"key": "string", "value": "any"}}]})),
    ("union of objects with the same fields", doc({"union": [
        {"object": {"fields": {"x": {"kind": "integer"}}}},
        {"object": {"fields": {"x": {"kind": "string"}}}}]})),
    ("union of objects one fits both", doc({"union": [
        {"object": {"fields": {"x": {"kind": "integer"}}}},
        {"object": {"fields": {"x": {"kind": "integer"}, "z": {"kind": {"union": ["null", "integer"]}}}}}]})),
    ("union of an object and a tagged union", doc({"union": [
        {"object": {"fields": {"x": {"kind": "integer"}}}},
        {"tagged": {"style": "internal", "tag": "t", "variants": {"A": {}}}}]})),
    ("union of string and uuid", doc({"union": ["string", "uuid"]})),
    ("union with any", doc({"union": ["any", "null"]})),
    ("union of two conversions", doc({"union": ["integer", "bool"]})),
    ("map key not from strings", doc({"map": {"key": "null", "value": "any"}})),
    ("map key union", doc({"map": {"key": {"union": ["integer", "string"]}, "value": "any"}})),
    ("duplicate key", doc({"object": {"fields": {"a": {"kind": "string"}, "b": {"kind": "string", "rename": "a"}}}})),
    ("order with omit", doc({"object": {"fields": {"a": {"kind": "string", "omit": ["none"]}}, "order": ["a"]}})),
    ("order incomplete", doc({"object": {"fields": {"a": {"kind": "string"}, "b": {"kind": "string"}}, "order": ["a"]}})),
    ("unknown unlisted rule", doc({"object": {"fields": {}, "unlisted": "include"}})),
    ("unknown omit condition", doc({"object": {"fields": {"a": {"kind": "string", "omit": ["zero"]}}}})),
    ("empty tuple", doc({"tuple": []})),
    ("no variants", doc({"tagged": {"variants": {}}})),
    ("internal without tag", doc({"tagged": {"style": "internal", "variants": {"A": {}}}})),
    ("adjacent without content", doc({"tagged": {"style": "adjacent", "tag": "t", "variants": {"A": {}}}})),
    ("tag with external", doc({"tagged": {"tag": "t", "variants": {"A": {}}}})),
    ("internal variant not an object", doc({"tagged": {"style": "internal", "tag": "t", "variants": {"A": {"kind": "string"}}}})),
    ("internal variant with the tag field", doc({"tagged": {"style": "internal", "tag": "t", "variants": {"A": {"kind": {"object": {"fields": {"t": {"kind": "string"}}}}}}}})),
    ("duplicate label", doc({"tagged": {"variants": {"A": {}, "B": {"rename": "A"}}}})),
    ("missing discriminant", doc({"tagged": {"encode_as": "int", "variants": {"A": {}}}})),
    ("quantize a string", doc({"object": {"fields": {"s": {"kind": "string", "quantize": 10}}}})),
    ("quantize a set", doc({"object": {"fields": {"s": {"kind": {"set": "integer"}, "quantize": 10}}}})),
    ("decimals on an integer", doc({"object": {"fields": {"n": {"kind": "integer", "decimals": 2}}}})),
    ("quantize written as a float", doc({"object": {"fields": {"n": {"kind": "integer", "quantize": 5.0}}}})),
    ("decimals written as a float", doc({"object": {"fields": {"x": {"kind": "number", "decimals": 2.0}}}})),
    ("quantize a string of digits", doc({"object": {"fields": {"n": {"kind": "integer", "quantize": "5"}}}})),
    ("discriminant written as a float", doc({"tagged": {"encode_as": "int", "variants": {"A": {"discriminant": 1.0}}}})),
    ("quantize zero", doc({"object": {"fields": {"n": {"kind": "integer", "quantize": 0}}}})),
    ("quantize beyond 64 bits", doc({"object": {"fields": {"n": {"kind": "integer", "quantize": 2**64}}}})),
    ("decimals out of range", doc({"object": {"fields": {"x": {"kind": "number", "decimals": 301}}}})),
    ("quantize and decimals", doc({"object": {"fields": {"x": {"kind": "number", "quantize": 10, "decimals": 2}}}})),
    ("quantize a union of two kinds", doc({"object": {"fields": {
        "n": {"kind": {"union": ["integer", "string"]}, "quantize": 10}}}})),
    ("discriminant beyond 64 bits", doc({"tagged": {"encode_as": "int", "variants": {"A": {"discriminant": 2**64}}}})),
    ("discriminant below 64 bits", doc({"tagged": {"encode_as": "int", "variants": {"A": {"discriminant": -2**63 - 1}}}})),
    ("discriminant without int", doc({"tagged": {"variants": {"A": {"discriminant": 1}}}})),
]

OBJ_X = object_(x=field("integer"))

INVALID_IDENTITIES += [
    # Kinds (spec 5.4): a string, or an object with exactly one member.
    ("kind with two members", doc({"list": "integer", "set": "integer"})),
    ("kind with no members", doc({})),
    ("kind as an array", doc(["integer"])),
    ("kind as a number", doc(5)),
    ("kind as null", doc(None)),
    ("bytes written as a string", doc("bytes")),
    ("instant written as a string", doc("instant")),
    ("duration written as a string", doc("duration")),
    ("list written as a string", doc("list")),
    ("integer written as an object", doc({"integer": {}})),
    ("any written as an object", doc({"any": {}})),
    ("kind name in another case", doc("String")),
    ("instant options null", doc({"instant": None})),
    ("unknown instant unit", doc({"instant": {"unit": "min"}})),
    ("unit in uppercase", doc({"duration": {"unit": "S"}})),
    ("unit not a string", doc({"instant": {"unit": 1}})),
    ("unit null", doc({"instant": {"unit": None}})),
    ("unknown instant option", doc({"instant": {"zone": "UTC"}})),
    ("bytes text null", doc({"bytes": {"text": None}})),
    ("bytes text in uppercase", doc({"bytes": {"text": "HEX"}})),
    ("tuple not an array", doc({"tuple": "integer"})),
    ("tuple with an invalid kind", doc({"tuple": ["integer", "text"]})),
    ("list of an invalid kind", doc({"list": "text"})),
    ("map without value", doc({"map": {"key": "string"}})),
    ("map with an unknown member", doc({"map": {"key": "string", "value": "any", "default": None}})),
    # Identity members (spec 5.3).
    ("domain null", {"root": "string", "domain": None}),
    ("domain not a string", {"root": "string", "domain": 5}),
    ("definitions not an object", {"root": "string", "definitions": []}),
    ("definitions null", {"root": "string", "definitions": None}),
    ("definition name empty", doc({"ref": ""}, definitions={"": "string"})),
    ("root null", {"root": None}),
    # A definition that is not reached is still validated (spec 5.3).
    ("unreachable definition of an unknown kind", doc("string", definitions={"Unused": "text"})),
    ("unreachable definition with an invalid union", doc("string", definitions={
        "Unused": {"union": ["integer", "number"]}})),
    ("unreachable definition with an undefined ref", doc("string", definitions={"Unused": {"ref": "Missing"}})),
    ("unreachable cycle of refs", doc("string", definitions={"A": {"ref": "A"}})),
    # References.
    ("ref to itself", doc({"ref": "A"}, definitions={"A": {"ref": "A"}})),
    ("ref chain back to its start", doc({"ref": "A"}, definitions={"A": {"ref": "B"}, "B": {"ref": "A"}})),
    ("cycle through unions only", doc({"ref": "A"}, definitions={
        "A": {"union": ["string", {"ref": "B"}]}, "B": {"union": ["null", {"ref": "A"}]}})),
    ("ref not a string", doc({"ref": 5})),
    ("ref names a definition in another case", doc({"ref": "row"}, definitions={"Row": "string"})),
    # Unions (spec 5.7).
    ("union empty", doc({"union": []})),
    ("union not an array", doc({"union": "string"})),
    ("union with an invalid alternative", doc({"union": ["null", "text"]})),
    ("union of two lists", doc({"union": [{"list": "integer"}, {"list": "string"}]})),
    ("union of a list and a tuple", doc({"union": [{"list": "integer"}, {"tuple": ["string"]}]})),
    ("union of a list and a set", doc({"union": [{"list": "integer"}, {"set": "string"}]})),
    ("union of string and path", doc({"union": ["string", "path"]})),
    ("union of path and instant (objects by conversion twice)", doc({"union": ["path", {"instant": {}}]})),
    ("union of integer and bytes (strings by conversion twice)", doc({"union": ["integer", {"bytes": {}}]})),
    ("union of instant and duration", doc({"union": [{"instant": {}}, {"duration": {}}]})),
    ("union of number and instant in seconds", doc({"union": ["number", {"instant": {"unit": "s"}}]})),
    ("union of null and a ref to null", doc({"union": ["null", {"ref": "N"}]}, definitions={"N": "null"})),
    ("union of two internally tagged unions", doc({"union": [
        {"tagged": {"style": "internal", "tag": "t", "variants": {"A": {}}}},
        {"tagged": {"style": "internal", "tag": "u", "variants": {"B": {}}}}]})),
    ("union of an object and a tagged union with a value variant", doc({"union": [
        OBJ_X, {"tagged": {"variants": {"A": {"kind": "integer"}}}}]})),
    ("union of string and a tagged union with a unit variant", doc({"union": [
        "string", {"tagged": {"variants": {"A": {}}}}]})),
    ("union of objects with optional fields that both fit", doc({"union": [
        object_(x=field("integer"), y=field(OPT_INT)), object_(x=field("integer"), z=field(OPT_INT))]})),
    ("union of an object with no fields and the same object in order", doc({"union": [object_(), {"object": {"fields": {}, "unlisted": "skip",
                                                                                 "order": []}}]})),
    ("union of an object with no fields and one with only optional fields", doc({"union": [
        object_(), object_(y=field(OPT_INT))]})),
    ("union of an object and a ref to one with the same fields", doc({"union": [
        {"ref": "P"}, object_(x=field("integer"), y=field("integer"))]}, definitions={
        "P": object_(x=field("integer"), y=field("integer"))})),
    ("union of objects where a field of any is not required", doc({"union": [
        object_(x=field("any")), object_()]})),
    # Map keys (spec 5.4).
    ("map key a list", doc({"map": {"key": {"list": "string"}, "value": "any"}})),
    ("map key an object", doc({"map": {"key": OBJ_X, "value": "any"}})),
    ("map key a ref to null", doc({"map": {"key": {"ref": "N"}, "value": "any"}}, definitions={"N": "null"})),
    ("map key a valid union with two alternatives that accept strings", doc({"map": {
        "key": {"union": ["uuid", {"bytes": {}}]}, "value": "any"}})),
    ("map key a ref to a union with two alternatives that accept strings", doc({"map": {
        "key": {"ref": "K"}, "value": "any"}}, definitions={"K": {"union": ["bool", "string"]}})),
    # Objects (spec 5.6).
    ("object without fields", doc({"object": {}})),
    ("object fields not an object", doc({"object": {"fields": []}})),
    ("object with an unknown member", doc({"object": {"fields": {}, "strict": True}})),
    ("object unlisted null", doc({"object": {"fields": {}, "unlisted": None}})),
    ("field without kind", doc({"object": {"fields": {"a": {}}}})),
    ("field not an object", doc({"object": {"fields": {"a": "string"}}})),
    ("field with an unknown member", doc({"object": {"fields": {"a": {"kind": "string", "default": ""}}}})),
    ("field with an invalid kind", doc({"object": {"fields": {"a": {"kind": "text"}}}})),
    ("two renames to one key", doc(object_(a=field("string", rename="k"), b=field("string", rename="k")))),
    ("rename not a string", doc(object_(a=field("string", rename=5)))),
    ("rename null", doc(object_(a=field("string", rename=None)))),
    ("omit not an array", doc(object_(a=field(OPT_STR, omit="none")))),
    ("omit repeated", doc(object_(a=field(OPT_STR, omit=["none", "none"])))),
    ("omit null", doc(object_(a=field(OPT_STR, omit=None)))),
    ("omit condition in another case", doc(object_(a=field(OPT_STR, omit=["None"])))),
    ("order with an unknown name", doc(object_(order=["a", "b"], a=field("string")))),
    ("order naming a field twice", doc(object_(order=["a", "a"], a=field("string")))),
    ("order not an array", doc(object_(order="a", a=field("string")))),
    ("order empty with fields", doc(object_(order=[], a=field("string")))),
    ("order with omit empty", doc(object_(order=["a"], a=field("string", omit=["empty"])))),
    ("order null", doc({"object": {
        "fields": {"a": {"kind": "string"}}, "order": None}})),
    # Quantization (spec 5.6).
    ("quantize negative", doc(object_(n=field("integer", quantize=-1)))),
    ("quantize true", doc(object_(n=field("integer", quantize=True)))),
    ("quantize null", doc(object_(n=field("integer", quantize=None)))),
    ("decimals true", doc(object_(x=field("number", decimals=True)))),
    ("decimals -301", doc(object_(x=field("number", decimals=-301)))),
    ("decimals as a string", doc(object_(x=field("number", decimals="2")))),
    ("quantize a number", doc(object_(x=field("number", quantize=10)))),
    ("decimals on an instant", doc(object_(t=field({"instant": {}}, decimals=2)))),
    ("decimals on a duration", doc(object_(t=field({"duration": {}}, decimals=2)))),
    ("quantize a union of null and number", doc(object_(x=field({"union": ["null", "number"]}, quantize=10)))),
    ("decimals on a union of null and integer", doc(object_(x=field(OPT_INT, decimals=1)))),
    ("quantize any", doc(object_(x=field("any", quantize=10)))),
    ("quantize a ref to a string", doc(object_(x=field({"ref": "S"}, quantize=10)), definitions={"S": "string"})),
    ("quantize a union of null, integer and string", doc(object_(
        x=field({"union": ["null", "integer", "string"]}, quantize=10)))),
    ("quantize a list of integers", doc(object_(x=field({"list": "integer"}, quantize=10)))),
    ("quantize a bool", doc(object_(x=field("bool", quantize=10)))),
    # Tagged unions (spec 5.8).
    ("unknown style", doc({"tagged": {"style": "untagged", "variants": {"A": {}}}})),
    ("style null", doc({"tagged": {"style": None, "variants": {"A": {}}}})),
    ("unknown encode_as", doc({"tagged": {"encode_as": "integer", "variants": {"A": {}}}})),
    ("encode_as null", doc({"tagged": {"encode_as": None, "variants": {"A": {}}}})),
    ("content with internal", doc({"tagged": {"style": "internal", "tag": "t", "content": "c", "variants": {"A": {}}}})),
    ("content with external", doc({"tagged": {"content": "c", "variants": {"A": {}}}})),
    ("content equal to tag", doc({"tagged": {"style": "adjacent", "tag": "t", "content": "t", "variants": {"A": {}}}})),
    ("adjacent without tag", doc({"tagged": {"style": "adjacent", "content": "c", "variants": {"A": {}}}})),
    ("tag not a string", doc({"tagged": {"style": "internal", "tag": 5, "variants": {"A": {}}}})),
    ("tag null", doc({"tagged": {"style": "internal", "tag": None, "variants": {"A": {}}}})),
    ("variants not an object", doc({"tagged": {"variants": []}})),
    ("variants missing", doc({"tagged": {}})),
    ("variant not an object", doc({"tagged": {"variants": {"A": "string"}}})),
    ("variant with an unknown member", doc({"tagged": {"variants": {"A": {"tag": "x"}}}})),
    ("variant with an invalid kind", doc({"tagged": {"variants": {"A": {"kind": "text"}}}})),
    ("variant rename null", doc({"tagged": {"variants": {"A": {"rename": None}}}})),
    ("duplicate discriminants", doc({"tagged": {"encode_as": "int", "variants": {
        "A": {"discriminant": 1}, "B": {"discriminant": 1}}}})),
    ("discriminant as a string", doc({"tagged": {"encode_as": "int", "variants": {"A": {"discriminant": "1"}}}})),
    ("discriminant true", doc({"tagged": {"encode_as": "int", "variants": {"A": {"discriminant": True}}}})),
    ("discriminant null", doc({"tagged": {"encode_as": "int", "variants": {"A": {"discriminant": None}}}})),
    ("discriminant with int on one variant only", doc({"tagged": {"encode_as": "int", "variants": {
        "A": {"discriminant": 0}, "B": {}}}})),
    ("internal variant a ref to an object with order", doc({"tagged": {"style": "internal", "tag": "t", "variants": {
        "A": {"kind": {"ref": "O"}}}}}, definitions={"O": object_(order=["x"], x=field("integer"))})),
    ("internal variant an object with order", doc({"tagged": {"style": "internal", "tag": "t", "variants": {
        "A": {"kind": object_(order=[])}}}})),
    ("internal variant a union of null and an object", doc({"tagged": {"style": "internal", "tag": "t", "variants": {
        "A": {"kind": {"union": ["null", OBJ_X]}}}}})),
    ("internal variant a map", doc({"tagged": {"style": "internal", "tag": "t", "variants": {
        "A": {"kind": {"map": {"key": "string", "value": "any"}}}}}})),
    ("internal variant with a field named as the tag, renamed", doc({"tagged": {"style": "internal", "tag": "t",
                                                                               "variants": {
        "A": {"kind": object_(t=field("string", rename="x"))}}}})),
    ("internal variant through a ref with the tag field", doc({"tagged": {"style": "internal", "tag": "t", "variants": {
        "A": {"kind": {"ref": "O"}}}}}, definitions={"O": object_(t=field("string"))})),
]

INVALID_IDENTITIES += [
    # With encode_as int a variant's label is its discriminant, so a rename
    # would do nothing (spec 5.8, 5.9).
    ("variants renamed alike under encode_as int", doc({"tagged": {"encode_as": "int", "variants": {
        "A": {"rename": "X", "discriminant": 0}, "B": {"rename": "X", "discriminant": 1}}}})),
    ("a variant renamed under encode_as int", doc({"tagged": {"encode_as": "int", "variants": {
        "A": {"rename": "X", "discriminant": 0}, "B": {"discriminant": 1}}}})),
    # Names in the result are non-empty strings (spec 5.6, 5.8, 5.9).
    ("field rename empty", doc(object_(a=field("string", rename="")))),
    ("variant rename empty", doc({"tagged": {"variants": {"A": {"rename": ""}}}})),
    ("internal tag empty", doc({"tagged": {"style": "internal", "tag": "", "variants": {"A": {}}}})),
    ("adjacent tag empty", doc({"tagged": {"style": "adjacent", "tag": "", "content": "c",
                                           "variants": {"A": {"kind": "string"}}}})),
    ("adjacent content empty", doc({"tagged": {"style": "adjacent", "tag": "t", "content": "",
                                               "variants": {"A": {"kind": "string"}}}})),
    # An internal variant's object has no field whose name or key is the tag
    # (spec 5.8).
    ("internal variant with a field renamed to the tag", doc({"tagged": {"style": "internal", "tag": "t",
                                                                         "variants": {"A": {"kind": object_(
                                                                             x=field("string", rename="t"))}}}})),
    # A member whose value is not of the type its description names (spec
    # 5.9), where a string or a list of strings is expected.
    ("order naming a field by a number", doc({"object": {"fields": {"1": field("string")}, "order": [1]}})),
    ("style as a list", doc({"tagged": {"style": ["internal"], "variants": {"A": {}}}})),
    ("unit as an object", doc({"instant": {"unit": {}}})),
    ("omit condition as a list", doc({"object": {"fields": {"a": field("string", omit=[["none"]])}}})),
]

# Declared types (qdecl.py): the options of the static APIs (Rust's derive,
# Python's declared classes, Elixir's derive) that an identity's JSON form
# has no member for. Each entry: a name, the types, the root type, and
# values of it, each digested under every identity of the root type.
RULES = ["camelCase", "PascalCase", "snake_case", "kebab-case", "SCREAMING_SNAKE_CASE",
         "SCREAMING-KEBAB-CASE", "lowercase", "UPPERCASE"]


def book_fields(*extra):
    return [{"name": "title", "type": "string"}, {"name": "page_count", "type": "integer"}, *extra]


EDITION = {"identities": ["short"], "fields": [
    {"name": "isbn", "type": "string"},
    {"name": "printing", "type": "integer", "skip": ["short"]},
    {"name": "binding_kind", "type": "string", "rename": {"short": "binding"}},
]}
EDITION_VALUE = {"isbn": "978-0441172719", "printing": 3, "binding_kind": "cloth"}

# The variants of a shape, one of each form, and a value of each.
SHAPE_VARIANTS = [
    {"name": "Point"},
    {"name": "Circle", "fields": [{"name": "radius", "type": "integer"}]},
    {"name": "Label", "type": "string"},
    {"name": "Pair", "types": ["integer", "integer"]},
]
SHAPE_VALUES = [
    {"variant": "Point"},
    {"variant": "Circle", "value": {"radius": 3}},
    {"variant": "Label", "value": "a"},
    {"variant": "Pair", "value": [1, 2]},
]

DECLARED = [
    *[(f"rename_all {rule}", {"Book": {"rename_all": rule, "fields": book_fields(
        {"name": "first_published_year", "type": "integer"},
        {"name": "isbn13", "type": "string"},
        {"name": "subtitle_text", "type": "string", "rename": "subtitle"})}}, "Book", [
        {"title": "Dune", "page_count": 412, "first_published_year": 1965, "isbn13": "9780441172719",
         "subtitle_text": "a novel"},
    ]) for rule in RULES],
    ("skip, under every identity and under some", {"Book": {"identities": ["meaning", "routing"], "fields": book_fields(
        {"name": "last_opened", "type": "integer", "skip": True},
        {"name": "shelf", "type": "string", "skip": ["primary", "meaning"]},
        {"name": "edition_count", "type": "integer", "skip": ["meaning"]})}}, "Book", [
        {"title": "Dune", "page_count": 412, "last_opened": 1700000000, "shelf": "B4", "edition_count": 5},
    ]),
    ("rename under some identities", {"Book": {"identities": ["meaning"], "rename_all": "camelCase", "fields": book_fields(
        {"name": "author_names", "type": {"list": "string"}, "rename": {"primary": "authors", "meaning": "by"}},
        {"name": "series_name", "type": "string", "rename": {"meaning": "series"}})}}, "Book", [
        {"title": "Dune", "page_count": 412, "author_names": ["Frank Herbert"], "series_name": "Dune"},
    ]),
    ("a nested type under one of its identities", {
        "Edition": EDITION,
        "Book": {"identities": ["meaning"], "fields": book_fields(
            {"name": "edition", "type": {"declared": "Edition"}, "identity": {"meaning": "short"}},
            {"name": "other_editions", "type": {"list": {"declared": "Edition"}},
             "identity": {"meaning": "short"}},
            {"name": "first_edition", "type": {"optional": {"declared": "Edition"}},
             "identity": {"primary": "short"}})}}, "Book", [
        {"title": "Dune", "page_count": 412, "edition": EDITION_VALUE,
         "other_editions": [EDITION_VALUE, {**EDITION_VALUE, "printing": 9}], "first_edition": EDITION_VALUE},
        {"title": "Dune", "page_count": 412, "edition": EDITION_VALUE, "other_editions": [], "first_edition": None},
    ]),
    ("nested types in a map, a list and an option under one of their identities", {
        "Edition": EDITION,
        "Shelf": {"identities": ["meaning"], "fields": [
            {"name": "by_label", "type": {"map": {"declared": "Edition"}}, "identity": {"meaning": "short"}},
            {"name": "stacked", "type": {"list": {"list": {"declared": "Edition"}}},
             "identity": {"meaning": "short"}},
            {"name": "spare", "type": {"optional": {"declared": "Edition"}}, "identity": {"meaning": "short"}},
            {"name": "label", "type": "string", "identity": {"meaning": "short"}},
        ]}}, "Shelf", [
        {"by_label": {"a": EDITION_VALUE, "b": {**EDITION_VALUE, "printing": 9}},
         "stacked": [[EDITION_VALUE], []], "spare": EDITION_VALUE, "label": "B4"},
        {"by_label": {}, "stacked": [], "spare": None, "label": "B4"},
    ]),
    # A set's items are digested under the field's identity, as a list's are.
    ("a set of nested types under one of their identities", {
        "Edition": EDITION,
        "Shelf": {"identities": ["meaning"], "fields": [
            {"name": "label", "type": "string"},
            {"name": "editions", "type": {"list": {"declared": "Edition"}}, "set": True,
             "identity": {"meaning": "short"}},
            {"name": "spares", "type": {"list": {"declared": "Edition"}}, "set": True,
             "identity": {"primary": "short"}, "omit": ["empty"]},
        ]}}, "Shelf", [
        {"label": "B4", "editions": [{**EDITION_VALUE, "printing": 9}, EDITION_VALUE],
         "spares": [EDITION_VALUE, {**EDITION_VALUE, "isbn": "978-0340960196"}]},
        {"label": "B4", "editions": [], "spares": []},
    ]),
    ("flatten a nested type", {
        "Edition": EDITION,
        "Book": {"rename_all": "camelCase", "fields": book_fields(
            {"name": "edition", "type": {"declared": "Edition"}, "flatten": True})}}, "Book", [
        {"title": "Dune", "page_count": 412, "edition": EDITION_VALUE},
    ]),
    ("flatten a map", {"Book": {"fields": book_fields(
        {"name": "extra", "type": {"map": "integer"}, "flatten": True})}}, "Book", [
        {"title": "Dune", "page_count": 412, "extra": {"copies": 3, "a key long enough to be written as a digest": 1}},
        {"title": "Dune", "page_count": 412, "extra": {}},
        # A flattened member with a field's key: an error.
        {"title": "Dune", "page_count": 412, "extra": {"title": 1}},
    ]),
    ("flatten a nested type whose members clash with a field", {
        "Edition": EDITION,
        "Book": {"fields": [{"name": "isbn", "type": "string"},
                            {"name": "edition", "type": {"declared": "Edition"}, "flatten": True}]}}, "Book", [
        {"isbn": "x", "edition": EDITION_VALUE},
    ]),
    # Flatten (spec 5.11).
    ("flatten a nested type under one of its identities", {
        "Edition": EDITION,
        "Book": {"identities": ["meaning"], "fields": book_fields(
            {"name": "edition", "type": {"declared": "Edition"}, "flatten": True,
             "identity": {"meaning": "short"}})}}, "Book", [
        {"title": "Dune", "page_count": 412, "edition": EDITION_VALUE},
    ]),
    ("flatten an optional nested type", {
        "Edition": EDITION,
        "Book": {"fields": book_fields(
            {"name": "edition", "type": {"optional": {"declared": "Edition"}}, "flatten": True})}}, "Book", [
        {"title": "Dune", "page_count": 412, "edition": EDITION_VALUE},
        {"title": "Dune", "page_count": 412, "edition": None},
    ]),
    ("flatten an optional map", {"Book": {"fields": book_fields(
        {"name": "extra", "type": {"optional": {"map": "integer"}}, "flatten": True})}}, "Book", [
        {"title": "Dune", "page_count": 412, "extra": {"copies": 3}},
        {"title": "Dune", "page_count": 412, "extra": {}},
        {"title": "Dune", "page_count": 412, "extra": None},
    ]),
    ("flatten a map of nested types under one of their identities", {
        "Edition": EDITION,
        "Shelf": {"identities": ["meaning"], "fields": [
            {"name": "label", "type": "string"},
            {"name": "by_label", "type": {"map": {"declared": "Edition"}}, "flatten": True,
             "identity": {"meaning": "short"}},
        ]}}, "Shelf", [
        {"label": "B4", "by_label": {"a": EDITION_VALUE, "b": {**EDITION_VALUE, "printing": 9}}},
        # A member with the key of the field beside it.
        {"label": "B4", "by_label": {"label": EDITION_VALUE}},
    ]),
    ("flatten through two levels, each type with its own case convention", {
        "Printing": {"fields": [{"name": "number", "type": "integer"}, {"name": "run_size", "type": "integer"}]},
        "Edition": {"rename_all": "camelCase", "fields": [
            {"name": "isbn", "type": "string"},
            {"name": "binding_kind", "type": "string"},
            {"name": "printing", "type": {"declared": "Printing"}, "flatten": True}]},
        "Book": {"rename_all": "kebab-case", "fields": book_fields(
            {"name": "edition", "type": {"declared": "Edition"}, "flatten": True})}}, "Book", [
        {"title": "Dune", "page_count": 412,
         "edition": {"isbn": "978-0441172719", "binding_kind": "cloth", "printing": {"number": 3, "run_size": 5000}}},
    ]),
    ("flatten through two levels, a key written twice across them", {
        "Printing": {"fields": [{"name": "number", "type": "integer"}]},
        "Edition": {"fields": [
            {"name": "isbn", "type": "string"},
            {"name": "printing", "type": {"declared": "Printing"}, "flatten": True}]},
        "Book": {"fields": [
            {"name": "number", "type": "integer"},
            {"name": "edition", "type": {"declared": "Edition"}, "flatten": True}]}}, "Book", [
        {"number": 1, "edition": {"isbn": "978-0441172719", "printing": {"number": 3}}},
    ]),
    ("flatten two fields", {
        "Edition": EDITION,
        "Book": {"fields": [
            {"name": "title", "type": "string"},
            {"name": "edition", "type": {"declared": "Edition"}, "flatten": True},
            {"name": "extra", "type": {"map": "integer"}, "flatten": True}]}}, "Book", [
        {"title": "Dune", "edition": EDITION_VALUE, "extra": {"copies": 3}},
        {"title": "Dune", "edition": EDITION_VALUE, "extra": {}},
        # Two flattened members with one key.
        {"title": "Dune", "edition": EDITION_VALUE, "extra": {"printing": 3}},
    ]),
    ("a key is written twice only where both entries are written", {"Book": {
        "identities": ["meaning"], "fields": [
            {"name": "title", "type": "string"},
            {"name": "page_count", "type": "integer", "rename": {"meaning": "pages"}},
            {"name": "subtitle", "type": {"optional": "string"}, "omit": ["none"]},
            {"name": "shelf", "type": "string", "skip": ["meaning"]},
            {"name": "extra", "type": {"map": "integer"}, "flatten": True}]}}, "Book", [
        # The field is omitted: its key is not written.
        {"title": "Dune", "page_count": 412, "subtitle": None, "shelf": "B4", "extra": {"subtitle": 1}},
        {"title": "Dune", "page_count": 412, "subtitle": "x", "shelf": "B4", "extra": {"subtitle": 1}},
        # The field is skipped under one identity only.
        {"title": "Dune", "page_count": 412, "subtitle": None, "shelf": "B4", "extra": {"shelf": 2}},
        # The field is renamed under one identity only.
        {"title": "Dune", "page_count": 412, "subtitle": None, "shelf": "B4", "extra": {"page_count": 2}},
        {"title": "Dune", "page_count": 412, "subtitle": None, "shelf": "B4", "extra": {"pages": 2}},
    ]),
    ("a flattened field skipped under one identity", {"Book": {
        "identities": ["meaning"], "fields": [
            {"name": "title", "type": "string"},
            {"name": "extra", "type": {"map": "integer"}, "flatten": True, "skip": ["meaning"]}]}}, "Book", [
        {"title": "Dune", "extra": {"copies": 3}},
        {"title": "Dune", "extra": {"title": 3}},
    ]),
    ("a long key written twice", {"Book": {"fields": [
        {"name": "a_field_name_long_enough_to_be_written_as_a_digest", "type": "integer"},
        {"name": "extra", "type": {"map": "integer"}, "flatten": True}]}}, "Book", [
        {"a_field_name_long_enough_to_be_written_as_a_digest": 1,
         "extra": {"a_field_name_long_enough_to_be_written_as_a_digest_too": 2}},
        {"a_field_name_long_enough_to_be_written_as_a_digest": 1,
         "extra": {"a_field_name_long_enough_to_be_written_as_a_digest": 2}},
    ]),
    ("flattened members keep their nulls", {"Book": {"fields": book_fields(
        {"name": "extra", "type": {"map": {"optional": "integer"}}, "flatten": True})}}, "Book", [
        {"title": "Dune", "page_count": 412, "extra": {"copies": None, "shelves": 2}},
    ]),
    ("flatten a nested type whose fields are all omitted", {
        "Note": {"fields": [{"name": "note", "type": {"optional": "string"}, "omit": ["none"]}]},
        "Book": {"fields": book_fields(
            {"name": "remark", "type": {"declared": "Note"}, "flatten": True})}}, "Book", [
        {"title": "Dune", "page_count": 412, "remark": {"note": None}},
        {"title": "Dune", "page_count": 412, "remark": {"note": "signed"}},
    ]),
    ("omit when empty on a value whose entries are all flattened", {
        "Extras": {"fields": [{"name": "extra", "type": {"map": "integer"}, "flatten": True}]},
        "Book": {"fields": [
            {"name": "title", "type": "string"},
            {"name": "extras", "type": {"declared": "Extras"}, "omit": ["empty"]}]}}, "Book", [
        {"title": "Dune", "extras": {"extra": {}}},
        {"title": "Dune", "extras": {"extra": {"copies": 3}}},
    ]),
    ("a flattened type's domain does not apply", {
        "Edition": {**EDITION, "domain": "example.edition"},
        "Book": {"domain": "example.book", "fields": book_fields(
            {"name": "edition", "type": {"declared": "Edition"}, "flatten": True})}}, "Book", [
        {"title": "Dune", "page_count": 412, "edition": EDITION_VALUE},
    ]),
    # A record type encoded as a list (spec 5.11).
    ("a record encoded as a list", {"Point": {"encode_as": "list", "fields": [
        {"name": "x", "type": "integer"}, {"name": "y", "type": "integer"},
        {"name": "label", "type": {"optional": "string"}}]}}, "Point", [
        {"x": 1, "y": -2, "label": "origin"},
        {"x": 1, "y": -2, "label": None},
    ]),
    ("a record encoded as a list, with identities and field options", {
        "Edition": EDITION,
        "Reading": {"identities": ["coarse"], "encode_as": "list", "rename_all": "camelCase", "fields": [
            {"name": "shelf_label", "type": "string", "rename": {"coarse": "shelf"}},
            {"name": "tags", "type": {"list": "string"}, "set": True, "skip": ["coarse"]},
            {"name": "count", "type": "integer", "quantize": 10},
            {"name": "price", "type": "number", "decimals": 2},
            {"name": "edition", "type": {"declared": "Edition"}, "identity": {"coarse": "short"}}]}}, "Reading", [
        {"shelf_label": "B4", "tags": ["y", "x"], "count": 17, "price": 12.989, "edition": EDITION_VALUE},
    ]),
    ("records encoded as lists, nested", {
        "Point": {"encode_as": "list", "fields": [{"name": "x", "type": "integer"}, {"name": "y", "type": "integer"}]},
        "Path": {"fields": [
            {"name": "start", "type": {"declared": "Point"}},
            {"name": "stops", "type": {"list": {"declared": "Point"}}},
            {"name": "end", "type": {"optional": {"declared": "Point"}}}]}}, "Path", [
        {"start": {"x": 0, "y": 0}, "stops": [{"x": 1, "y": 2}, {"x": 3, "y": 4}], "end": {"x": 5, "y": 6}},
        {"start": {"x": 0, "y": 0}, "stops": [], "end": None},
    ]),
    ("a record encoded as a list with no participating fields is empty", {
        "Mark": {"identities": ["meaning"], "encode_as": "list", "fields": [
            {"name": "note", "type": "string", "skip": ["meaning"]}]},
        "Book": {"identities": ["meaning"], "fields": [
            {"name": "title", "type": "string"},
            {"name": "mark", "type": {"declared": "Mark"}, "omit": ["empty"], "identity": {"meaning": "meaning"}}]}},
     "Book", [
        {"title": "Dune", "mark": {"note": "signed"}},
    ]),
    # Tagged unions (spec 5.11, 5.8). Shapes with each form of variant.
    *[(f"a tagged union, {style}", {"Shape": {**extra, "variants": SHAPE_VARIANTS}}, "Shape", SHAPE_VALUES)
      for style, extra in [
          ("external", {}),
          ("adjacent", {"style": "adjacent", "tag": "type", "content": "data"}),
          ("untagged", {"style": "untagged"})]],
    ("a tagged union, internal", {"Shape": {"style": "internal", "tag": "type", "variants": [
        {"name": "Point"}, *SHAPE_VARIANTS[1:2], {"name": "Square", "fields": [{"name": "side", "type": "integer"}]}]}},
     "Shape", [{"variant": "Point"}, {"variant": "Circle", "value": {"radius": 3}},
               {"variant": "Square", "value": {"side": 2}}]),
    *[(f"a tagged union with integer labels, {style}", {"Shape": {
        **extra, "encode_as": "int",
        "variants": [{"name": "Point"}, {**SHAPE_VARIANTS[1], "discriminant": 10}, SHAPE_VARIANTS[2]]}},
       "Shape", SHAPE_VALUES[:3]) for style, extra in [
          ("external", {}),
          ("adjacent", {"style": "adjacent", "tag": "type", "content": "data"})]],
    ("a tagged union with integer labels, internal", {"Shape": {
        "style": "internal", "tag": "type", "encode_as": "int",
        "variants": [{"name": "Point", "discriminant": -1}, SHAPE_VARIANTS[1]]}},
     "Shape", SHAPE_VALUES[:2]),
    *[(f"variant names in {rule}", {"Printing": {"style": "internal", "tag": "kind", "rename_all": rule, "variants": [
        {"name": "FirstEdition"}, {"name": "Reprint"}, {"name": "BookClubEdition", "rename": "club"}]}},
       "Printing", [{"variant": "FirstEdition"}, {"variant": "Reprint"}, {"variant": "BookClubEdition"}])
      for rule in RULES],
    ("a struct variant's fields under the union's identities", {
        "Edition": EDITION,
        "Holding": {"identities": ["meaning"], "style": "internal", "tag": "type", "variants": [
            {"name": "Owned", "fields": [
                {"name": "shelf", "type": "string", "skip": ["meaning"]},
                {"name": "note", "type": {"optional": "string"}, "omit": ["none"]},
                {"name": "edition", "type": {"declared": "Edition"}, "identity": {"meaning": "short"}}]},
            {"name": "Lent"}]}}, "Holding", [
        {"variant": "Owned", "value": {"shelf": "B4", "note": None, "edition": EDITION_VALUE}},
        {"variant": "Owned", "value": {"shelf": "B4", "note": "signed", "edition": EDITION_VALUE}},
        {"variant": "Lent"},
    ]),
    # Flattened tagged unions: a value that is a map adds its entries; null
    # adds none; any other value is an error (spec 5.11).
    *[(f"flatten a tagged union, {style}", {
        "Frame": {"fields": [{"name": "width", "type": "integer"}, {"name": "height", "type": "integer"}]},
        "Shape": {**extra, "variants": variants},
        "Drawing": {"fields": [{"name": "title", "type": "string"},
                               {"name": "shape", "type": {"declared": "Shape"}, "flatten": True}]}},
       "Drawing", [{"title": "Sketch", "shape": v} for v in values])
      for style, extra, variants, values in [
          ("external", {}, SHAPE_VARIANTS, SHAPE_VALUES),
          ("internal", {"style": "internal", "tag": "type"},
           [{"name": "Point"}, *SHAPE_VARIANTS[1:2], {"name": "Title", "fields": [{"name": "title", "type": "string"}]}],
           [{"variant": "Point"}, {"variant": "Circle", "value": {"radius": 3}},
            {"variant": "Title", "value": {"title": "x"}}]),
          ("adjacent", {"style": "adjacent", "tag": "type", "content": "data"}, SHAPE_VARIANTS, SHAPE_VALUES),
          ("untagged", {"style": "untagged"},
           [*SHAPE_VARIANTS, {"name": "Framed", "type": {"declared": "Frame"}}],
           [*SHAPE_VALUES, {"variant": "Framed", "value": {"width": 2, "height": 3}}]),
          ("external with integer labels", {"encode_as": "int"}, SHAPE_VARIANTS[:2], SHAPE_VALUES[:2]),
          ("internal with integer labels", {"style": "internal", "tag": "type", "encode_as": "int"},
           [{"name": "Point"}, *SHAPE_VARIANTS[1:2]], SHAPE_VALUES[:2]),
          ("adjacent with integer labels", {"style": "adjacent", "tag": "type", "content": "data", "encode_as": "int"},
           SHAPE_VARIANTS[:2], SHAPE_VALUES[:2])]],
    ("flatten an optional tagged union", {
        "Shape": {"style": "internal", "tag": "type", "variants": [{"name": "Point"}, SHAPE_VARIANTS[1]]},
        "Drawing": {"fields": [{"name": "title", "type": "string"},
                               {"name": "shape", "type": {"optional": {"declared": "Shape"}}, "flatten": True}]}},
     "Drawing", [{"title": "Sketch", "shape": None}, {"title": "Sketch", "shape": {"variant": "Point"}}]),
    # Transparent record types (spec 5.11).
    ("a transparent type", {
        "Isbn": {"transparent": True, "fields": [{"name": "text", "type": "string"}]},
        "Book": {"fields": book_fields(
            {"name": "isbn", "type": {"declared": "Isbn"}},
            {"name": "other_isbns", "type": {"list": {"declared": "Isbn"}}})}}, "Book", [
        {"title": "Dune", "page_count": 412, "isbn": {"text": "9780441172719"},
         "other_isbns": [{"text": "9780340960196"}]},
    ]),
    ("a transparent type at the top level, in its domain", {
        "Isbn": {"transparent": True, "domain": "example.isbn",
                 "fields": [{"name": "text", "type": "string"}]}}, "Isbn", [
        {"text": "9780441172719"},
    ]),
    ("a transparent type whose field differs by identity", {
        "Label": {"transparent": True, "identities": ["meaning"], "fields": [
            {"name": "text", "type": "string", "skip": ["meaning"]},
            {"name": "folded", "type": "string", "skip": ["primary"]}]}}, "Label", [
        {"text": "Dune", "folded": "dune"},
    ]),
    ("a transparent type holding a nested type under one of its identities", {
        "Edition": EDITION,
        "Current": {"transparent": True, "identities": ["meaning"], "fields": [
            {"name": "edition", "type": {"declared": "Edition"}, "identity": {"meaning": "short"}}]}},
     "Current", [
        {"edition": EDITION_VALUE},
    ]),
    # A transparent value whose field is null is null, so a field omitted
    # when null leaves it out, whatever the language's type for it.
    ("omit a transparent value holding null", {
        "Printing": {"transparent": True, "fields": [{"name": "number", "type": {"optional": "integer"}}]},
        "Book": {"fields": book_fields(
            {"name": "printing", "type": {"optional": {"declared": "Printing"}}, "omit": ["none"]},
            {"name": "reprint", "type": {"optional": {"declared": "Printing"}}, "omit": ["empty"]})}}, "Book", [
        {"title": "Dune", "page_count": 412, "printing": None, "reprint": None},
        {"title": "Dune", "page_count": 412, "printing": {"number": None}, "reprint": {"number": None}},
        {"title": "Dune", "page_count": 412, "printing": {"number": 3}, "reprint": {"number": 4}},
    ]),
    # A kind has no quantization, so the type cannot be exported.
    ("a transparent type whose field is quantized", {
        "Price": {"transparent": True, "fields": [{"name": "cents", "type": "integer", "quantize": 100}]},
        "Book": {"fields": book_fields({"name": "price", "type": {"declared": "Price"}})}}, "Book", [
        {"title": "Dune", "page_count": 412, "price": {"cents": 1299}},
    ]),
    ("a domain applies at the top level only", {
        "Edition": {**EDITION, "domain": "example.edition"},
        "Book": {"domain": "example.book", "identities": ["meaning"], "fields": book_fields(
            {"name": "edition", "type": {"declared": "Edition"}})}}, "Book", [
        {"title": "Dune", "page_count": 412, "edition": EDITION_VALUE},
    ]),
    ("omission, rounding and sets with identities", {"Reading": {"identities": ["coarse"], "fields": [
        {"name": "label", "type": {"optional": "string"}, "omit": ["none"]},
        {"name": "tags", "type": {"list": "string"}, "omit": ["empty"], "set": True, "skip": ["coarse"]},
        {"name": "count", "type": "integer", "quantize": 10},
        {"name": "price", "type": "number", "decimals": 2},
    ]}}, "Reading", [
        {"label": None, "tags": [], "count": 17, "price": 12.989},
        {"label": "a", "tags": ["y", "x", "y"], "count": -1, "price": 2.675},
    ]),
    # A static API's "omit when empty" leaves out null as well (spec 5.11).
    ("omit when empty leaves out null too", {"Shelf": {"fields": [
        {"name": "title", "type": "string"},
        {"name": "subtitle", "type": {"optional": "string"}, "omit": ["empty"]},
        {"name": "tags", "type": {"optional": {"list": "string"}}, "omit": ["empty"]},
    ]}}, "Shelf", [
        {"title": "Dune", "subtitle": None, "tags": None},
        {"title": "Dune", "subtitle": "", "tags": []},
        {"title": "Dune", "subtitle": "x", "tags": ["a"]},
    ]),
]

# Pairs of identities with the same digest (spec 5.10).
SAME_IDENTITY = [
    ("defaults, order and nesting",
     doc({"object": {"fields": {
         "a": {"kind": {"union": ["null", "string"]}, "omit": ["none", "empty"]},
         "b": {"kind": {"bytes": {}}}}}}),
     {"definitions": {}, "root": {"object": {"unlisted": "skip", "fields": {
         "b": {"kind": {"bytes": {"text": "base64"}}, "rename": "b"},
         "a": {"omit": ["empty", "none"], "kind": {"union": ["string", {"union": ["null", "string"]}]}}}}}}),
    ("a union of one", doc({"union": ["null", "null"]}), doc("null")),
    ("quantize 1 is the default",
     doc({"object": {"fields": {"n": {"kind": "integer", "quantize": 1}}}}),
     doc({"object": {"fields": {"n": {"kind": "integer"}}}})),
    ("unreachable definitions",
     doc({"ref": "A"}, definitions={"A": "string", "Unused": "integer"}),
     doc({"ref": "A"}, definitions={"A": "string"})),
]

SAME_IDENTITY += [
    ("order of identity members and of fields",
     {"domain": "example.book", "root": object_(a=field("string"), b=field("integer"))},
     {"root": object_(b=field("integer"), a=field("string")), "domain": "example.book"}),
    ("order of union alternatives",
     doc({"union": ["null", "integer", "string"]}), doc({"union": ["string", "null", "integer"]})),
    ("nested unions flattened",
     doc({"union": ["null", {"union": ["integer", "string"]}]}), doc({"union": ["string", "integer", "null"]})),
    ("equal alternatives merged", doc({"union": ["string", "string", "null"]}), doc({"union": ["null", "string"]})),
    ("a union of one alternative", doc({"union": ["string"]}), doc("string")),
    ("a union of one inside a list",
     doc({"list": {"union": [{"union": ["integer"]}]}}), doc({"list": "integer"})),
    ("alternatives equal in canonical form merged",
     doc({"union": [{"object": {"fields": {"a": {"kind": "string"}}, "unlisted": "skip"}},
                    {"object": {"fields": {"a": {"kind": "string", "omit": []}}}}, "null"]}),
     doc({"union": ["null", object_(a=field("string"))]})),
    ("refs to one definition merged",
     doc({"union": [{"ref": "A"}, {"ref": "A"}, "null"]}, definitions={"A": "string"}),
     doc({"union": ["null", {"ref": "A"}]}, definitions={"A": "string"})),
    ("omit order and empty omit",
     doc(object_(a=field(OPT_STR, omit=["empty", "none"]), b=field("string", omit=[]))),
     doc(object_(a=field(OPT_STR, omit=["none", "empty"]), b=field("string")))),
    ("tagged defaults",
     doc({"tagged": {"style": "external", "encode_as": "string", "variants": {"A": {"rename": "A"}, "B": {"kind": "integer"}}}}),
     doc({"tagged": {"variants": {"B": {"kind": "integer"}, "A": {}}}})),
    ("internally tagged, members in another order",
     doc({"tagged": {"style": "internal", "tag": "t", "variants": {"A": {}}}}),
     doc({"tagged": {"variants": {"A": {}}, "tag": "t", "style": "internal"}})),
    ("definitions reached through other definitions are kept, others dropped",
     doc({"ref": "A"}, definitions={"A": {"list": {"ref": "B"}}, "B": "string", "C": "integer"}),
     doc({"ref": "A"}, definitions={"B": "string", "A": {"list": {"ref": "B"}}})),
    ("defaults inside definitions",
     doc({"ref": "A"}, definitions={"A": {"bytes": {"text": "base64"}}}),
     doc({"ref": "A"}, definitions={"A": {"bytes": {}}})),
    ("quantize 1 on an optional integer",
     doc(object_(n=field(OPT_INT, quantize=1))), doc(object_(n=field(OPT_INT)))),
]

d0 = digest(None)
TEXT_FORMS = [
    (text(d0), True, "MUST"),
    (text(d0[:16]), True, "MUST"),
    (text(d0[:8]), True, "MUST"),
    ("sha256:" + d0.hex().upper(), True, "SHOULD"),
    ("SHA256:" + d0.hex(), False, "MUST"),
    ("sha256:" + d0[:16].hex(), False, "MUST"),
    ("sha256-128:" + d0.hex(), False, "MUST"),
    ("sha256-64:" + d0[:7].hex(), False, "MUST"),
    ("sha256:" + d0.hex() + "00", False, "MUST"),
    ("sha256: " + d0.hex(), False, "MUST"),
    ("sha256:" + d0.hex()[:-1] + "g", False, "MUST"),
]

d1 = digest(True)
TEXT_FORMS += [
    ("sha256-128:" + d1[:16].hex().upper(), True, "SHOULD"),
    ("sha256-64:" + d1[:8].hex().upper(), True, "SHOULD"),
    ("sha256:" + "".join(c.upper() if i % 2 else c for i, c in enumerate(d1.hex())), True, "SHOULD"),
    ("Sha256:" + d1.hex(), False, "MUST"),
    ("SHA256-128:" + d1[:16].hex(), False, "MUST"),
    ("SHA256-64:" + d1[:8].hex(), False, "MUST"),
    ("", False, "MUST"),
    ("sha256:", False, "MUST"),
    ("sha256-128:", False, "MUST"),
    ("sha256-64:", False, "MUST"),
    ("sha256:" + d1.hex() + "\n", False, "MUST"),
    (" sha256:" + d1.hex(), False, "MUST"),
    ("sha256-256:" + d1.hex(), False, "MUST"),
    ("sha256-32:" + d1[:4].hex(), False, "MUST"),
    ("sha256:" + d1.hex()[:63], False, "MUST"),
    ("sha256-64:" + d1[:16].hex(), False, "MUST"),
    ("sha256-128:" + d1[:8].hex(), False, "MUST"),
    ("sha256:0x" + d1.hex()[:62], False, "MUST"),
    ("sha256:" + d1.hex()[:-1] + "G", False, "MUST"),
    ("sha256" + d1.hex(), False, "MUST"),
    ("sha256::" + d1.hex(), False, "MUST"),
    ("sha256-64:" + d1[:8].hex()[:-1] + "０", False, "MUST"),
    (d1.hex(), False, "MUST"),
    ("sha256-64:" + d1[:8].hex()[:8] + "-" + d1[:8].hex()[8:], False, "MUST"),
]


# Values of the types of spec 2.8, by their parts (qtypes.py).
TYPES = [
    ("a date", "date", {"year": 2024, "month": 1, "day": 15}),
    ("the first date of year 1", "date", {"year": 1, "month": 1, "day": 1}),
    ("the last date of year 9999", "date", {"year": 9999, "month": 12, "day": 31}),
    Tagged(("a date in year 0, a leap year", "date", {"year": 0, "month": 2, "day": 29}), "year-outside-1-to-9999"),
    Tagged(("a date after year 9999", "date", {"year": 10000, "month": 1, "day": 1}), "year-outside-1-to-9999"),
    Tagged(("a date before year 0", "date", {"year": -1, "month": 12, "day": 31}), "year-outside-1-to-9999"),
    ("a year and month", "year_month", {"year": 2024, "month": 1}),
    ("a year and month after year 9999", "year_month", {"year": 10000, "month": 1}),
    ("a month and day", "month_day", {"month": 2, "day": 29}),
    ("a decimal with a trailing zero", "decimal", {"sign": 0, "coefficient": "150", "exponent": -2}),
    ("a decimal", "decimal", {"sign": 0, "coefficient": "15", "exponent": -1}),
    Tagged(("a decimal with a positive exponent", "decimal", {"sign": 0, "coefficient": "15", "exponent": 2}), "decimal-positive-exponent"),
    Tagged(("a decimal power of ten", "decimal", {"sign": 0, "coefficient": "1", "exponent": 3}), "decimal-positive-exponent"),
    ("a decimal integer", "decimal", {"sign": 0, "coefficient": "100", "exponent": 0}),
    ("a negative decimal zero", "decimal", {"sign": 1, "coefficient": "0", "exponent": 0}),
    ("a decimal zero with an exponent", "decimal", {"sign": 0, "coefficient": "0", "exponent": -7}),
    ("a small decimal, in plain notation", "decimal", {"sign": 0, "coefficient": "123", "exponent": -8}),
    ("a smaller decimal, in exponential notation", "decimal",
     {"sign": 0, "coefficient": "123", "exponent": -9}),
    ("a long negative decimal", "decimal",
     {"sign": 1, "coefficient": "12345678901234567890123456789", "exponent": -10}),
    Tagged(("a decimal infinity", "decimal", {"sign": 0, "special": "Infinity"}), "decimal-infinity-or-nan"),
    Tagged(("a negative decimal infinity", "decimal", {"sign": 1, "special": "Infinity"}), "decimal-infinity-or-nan"),
    Tagged(("a decimal NaN", "decimal", {"sign": 0, "special": "NaN"}), "decimal-infinity-or-nan"),
    ("a UUID", "uuid", {"hex": "67e5504410b1426f9247bb680e5fe0c8"}),
    ("the nil UUID", "uuid", {"hex": "00000000000000000000000000000000"}),
    ("a digest", "digest", {"hex": "f6" * 32}),
    ("a 128-bit digest", "digest", {"hex": "0a" * 16}),
    ("a 64-bit digest", "digest", {"hex": "2b9a626f5983b54b"}),
    ("a relative path", "path", {"unix": "a/b".encode().hex()}),
    ("an absolute path", "path", {"unix": "/usr/share/dict/words".encode().hex()}),
    ("a path of non-ASCII text", "path", {"unix": "\u00e9t\u00e9/caf\u00e9".encode().hex()}),
    ("a path whose bytes are not UTF-8", "path", {"unix": "666fff"}),
    Tagged(("a path with a repeated separator", "path", {"unix": "a//b".encode().hex()}), "unnormalized-path"),
    Tagged(("a path that begins with a dot", "path", {"unix": "./a/b".encode().hex()}), "unnormalized-path"),
    ("an IPv4 address", "ipv4", {"octets": [192, 0, 2, 1]}),
    ("the unspecified IPv4 address", "ipv4", {"octets": [0, 0, 0, 0]}),
    ("an IPv6 address", "ipv6", {"segments": [0x2001, 0xdb8, 0, 0, 0, 0, 0, 1]}),
    ("the unspecified IPv6 address", "ipv6", {"segments": [0] * 8}),
    ("the IPv6 loopback address", "ipv6", {"segments": [0] * 7 + [1]}),
    ("an IPv6 address with a single zero group", "ipv6", {"segments": [0x2001, 0xdb8, 0, 1, 1, 1, 1, 1]}),
    ("an IPv6 address with two equally long runs of zeros", "ipv6",
     {"segments": [0x2001, 0xdb8, 0, 0, 1, 0, 0, 1]}),
    ("an IPv6 address with a shorter and a longer run of zeros", "ipv6",
     {"segments": [0x2001, 0, 0, 1, 0, 0, 0, 1]}),
    ("an IPv6 address without zeros", "ipv6",
     {"segments": [0x2001, 0xDB8, 0xAAAA, 0xBBBB, 0xCCCC, 0xDDDD, 0xEEEE, 0x0FFF]}),
    ("an IPv4-mapped IPv6 address", "ipv6", {"segments": [0, 0, 0, 0, 0, 0xffff, 0xc000, 0x201]}),
    ("an IPv4-compatible IPv6 address", "ipv6", {"segments": [0, 0, 0, 0, 0, 0, 0xc000, 0x201]}),
    ("an IPv6 address near the IPv4-mapped ones", "ipv6",
     {"segments": [0, 0, 0, 0, 0xffff, 0, 0xc000, 0x201]}),
    Tagged(("an IPv6 address with a zone", "ipv6", {"segments": [0xfe80, 0, 0, 0, 0, 0, 0, 1], "zone": "eth0"}), "ip-zone"),
    ("an IPv4 socket address", "socket_v4", {"octets": [192, 0, 2, 1], "port": 443}),
    ("an IPv6 socket address", "socket_v6",
     {"segments": [0x2001, 0xdb8, 0, 0, 0, 0, 0, 1], "port": 443, "scope_id": 0, "flowinfo": 0}),
    ("an IPv6 socket address with a scope and a flow label", "socket_v6",
     {"segments": [0xfe80, 0, 0, 0, 0, 0, 0, 1], "port": 8080, "scope_id": 3, "flowinfo": 7}),
]


def check_type(t, of, out):
    """Cross-checks qtypes.py against Python's own decimals and IPv6
    addresses, which write the same text by design."""
    import decimal
    import ipaddress
    if t == "decimal":
        d = (decimal.Decimal(("-" if of["sign"] else "") + of["special"]) if "special" in of
             else decimal.Decimal((of["sign"], tuple(map(int, of["coefficient"])), of["exponent"])))
        assert str(d) == out, (of, str(d), out)
    if t == "ipv6" and not of.get("zone") and of["segments"][:6] != [0, 0, 0, 0, 0, 0xFFFF]:
        n = 0
        for seg in of["segments"]:
            n = n << 16 | seg
        assert str(ipaddress.IPv6Address(n)) == out, (of, out)


def digests(d):
    return {"digest": text(d), "digest128": text(d[:16]), "digest64": text(d[:8])}


def build():
    values = []
    for entry in VALUES:
        (name, (py, js)), tags = untag(entry)
        values.append({
            "name": name, "value": js, "encoding": enc(py).hex(), **digests(digest(py)),
            **tags_field(tags),
        })
    type_values = []
    for entry in TYPES:
        (name, t, of), tags = untag(entry)
        out = qtypes.text(t, of)
        check_type(t, of, out)
        js = {"bytes": out.hex()} if isinstance(out, bytes) else {"string": out}
        type_values.append({"name": name, "type": t, "of": of, "value": js, "encoding": enc(out).hex(),
                            **digests(digest(out)), **tags_field(tags)})
    domains = []
    for name, (py, js), label in DOMAINS:
        s = digest(py)
        domains.append({
            "name": name, "value": js, "label": label,
            "structural": text(s), **digests(in_domain(s, label)),
        })
    texts = [{"text": t, "valid": ok, "requirement": req} for t, ok, req in TEXT_FORMS]
    identities = []
    for name, form, groups in IDENTITIES:
        identity = qident.load(form)
        cases, seen = [], {}

        def read(source):
            # As an implementation reads it: JSON text, mapped by spec 2.7.
            return qident.parse_json(json.dumps(source))

        for g, tagged in enumerate(groups):
            group, tags = untag(tagged)
            for source in group:
                if source is ERR:
                    continue
                if ERR in group:
                    try:
                        qident.apply(identity, read(source))
                    except qident.ApplyError:
                        cases.append({"source": source, "error": True, **tags_field(tags)})
                        continue
                    raise AssertionError(f"{name}: {source!r} must fail")
                value = qident.apply(identity, read(source))
                d = qident.digest(identity, read(source))
                assert seen.setdefault(d, g) == g, f"{name}: {source!r} collides with group {seen[d]}"
                first = qident.digest(identity, read(group[0]))
                assert d == first, f"{name}: {source!r} differs from {group[0]!r}"
                cases.append({
                    "source": source, "encoding": enc(value).hex(), **digests(d), **tags_field(tags),
                })
        identities.append({
            "name": name, "identity": form,
            "identity_digest": text(qident.identity_digest(form, META)),
            "cases": cases,
        })
    custom_types = []
    for name, form, groups in CUSTOM_TYPES:
        identity = qident.load(form)
        cases, seen = [], {}

        def read_custom(source):
            # As read for "identities", with each custom value made one.
            def customs(s):
                if isinstance(s, dict) and set(s) == {"custom"}:
                    c = s["custom"]
                    return qident.Custom(c["identity"], customs(c["fields"]))
                if isinstance(s, dict):
                    return {k: customs(v) for k, v in s.items()}
                if isinstance(s, list):
                    return [customs(v) for v in s]
                return s
            return customs(qident.parse_json(json.dumps(source)))

        for g, group in enumerate(groups):
            for source in group:
                if source is ERR:
                    continue
                if ERR in group:
                    try:
                        qident.apply(identity, read_custom(source))
                    except qident.ApplyError:
                        cases.append({"source": source, "error": True})
                        continue
                    raise AssertionError(f"{name}: {source!r} must fail")
                value = qident.apply(identity, read_custom(source))
                d = qident.digest(identity, read_custom(source))
                assert seen.setdefault(d, g) == g, f"{name}: {source!r} collides with group {seen[d]}"
                first = qident.digest(identity, read_custom(group[0]))
                assert d == first, f"{name}: {source!r} differs from {group[0]!r}"
                cases.append({"source": source, "encoding": enc(value).hex(), **digests(d)})
        custom_types.append({"name": name, "identity": form, "cases": cases})
    invalid_identities = []
    for name, form in INVALID_IDENTITIES:
        try:
            qident.load(form)
        except qident.InvalidIdentity:
            invalid_identities.append({"name": name, "identity": form})
        else:
            raise AssertionError(f"{name} must be rejected")
    same_identity = []
    for name, a, b in SAME_IDENTITY:
        da, db = qident.identity_digest(a, META), qident.identity_digest(b, META)
        assert da == db, name
        same_identity.append({"name": name, "identities": [a, b], "identity_digest": text(da)})
    meta_digest = text(qident.identity_digest(META, META))
    json_cases = []
    seen = {}
    for group, tagged in enumerate(JSON):
        members, tags = untag(tagged)
        first, _ = untag(members[0])
        for member in members:
            # A text may carry tags of its own, besides its group's.
            t, own = untag(member)
            d = digest(from_json(t))
            assert seen.setdefault(d, group) == group, f"{t} collides with group {seen[d]}"
            assert d == digest(from_json(first)), f"{t} differs from {first}"
            json_cases.append({"text": t, "group": group, **digests(d), **tags_field(tags + own)})
    declared = []
    for name, types, root, cases in DECLARED:
        root_identities = ["primary", *types[root].get("identities", [])]
        out = []
        for v in cases:
            case = {"value": v, "digests": {}, "errors": []}
            for i in root_identities:
                try:
                    case["digests"][i] = text(qdecl.digest(types, root, i, v))
                except qdecl.DeclaredError:
                    case["errors"].append(i)
            out.append(case)
        exports, export_errors = {}, []
        for i in root_identities:
            try:
                exports[i] = qdecl.export(types, root, i)
            except qdecl.ExportError:
                export_errors.append(i)
        declared.append({"name": name, "types": types, "root": root, "cases": out,
                         "exports": exports, "export_errors": export_errors})
    return {
        "spec": "QUIDDITY_SPEC.md, version 1 (draft)",
        "generator": "test-vectors/generate.py",
        "values": values,
        "types": type_values,
        "domains": domains,
        "json": json_cases,
        "identity_of_identities": {"identity": META, "identity_digest": meta_digest},
        "identities": identities,
        "custom_types": custom_types,
        "invalid_identities": invalid_identities,
        "same_identity": same_identity,
        "text_forms": texts,
        "declared": declared,
    }


def main():
    out = json.dumps(build(), indent=2, ensure_ascii=True) + "\n"
    check = "--check" in sys.argv[1:]
    if check:
        if not OUT.exists() or OUT.read_text() != out:
            sys.exit(f"{OUT.name} is out of date; run {sys.argv[0]}")
    else:
        OUT.write_text(out)
    # The identity vectors translated into Rust's and Elixir's derives and
    # Python's declared classes and types, from the file just written.
    rust_static.run(check)
    elixir_static.run(check)
    python_static.run(check)


if __name__ == "__main__":
    main()
