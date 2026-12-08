"""Checks for the generated tests/test_static_vectors.py: the identity vectors
translated into Python's static routes (test-vectors/python_static.py)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import quiddity as q

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def instant(us: int) -> datetime:
    """An instant from microseconds since the Unix epoch."""
    return EPOCH + timedelta(microseconds=us)


def check_export(identity: q.Identity, vector: str) -> None:
    """The exported identity means what the vector's identity means."""
    exported = identity.to_json()
    expected = q.Identity.from_json(vector).to_json()
    assert exported.get("domain") == expected.get("domain")
    assert _same(
        exported["root"],
        expected["root"],
        exported.get("definitions", {}),
        expected.get("definitions", {}),
        set(),
    ), f"exported:\n{json.dumps(exported, indent=1)}\nvector:\n{json.dumps(expected, indent=1)}"


def check_digest(cases: Sequence[tuple[str, Any, str]], domain: str | None = None) -> None:
    """Each value's digest through the static API is the vector's."""
    failures = []
    for source, value, digest in cases:
        d = q.digest(value)
        got = str(d.in_domain(domain) if domain else d)
        if got != digest:
            failures.append(f"{source}\n    static   {got}\n    expected {digest}")
    assert not failures, f"{len(failures)} of {len(cases)} differ:\n" + "\n".join(failures)


def check_types(identity: q.Identity, cases: Sequence[tuple[str, str]]) -> None:
    """The identity of the types gives each source, as json.loads reads it,
    the vector's digest."""
    failures = []
    for source, digest in cases:
        got = str(identity.digest(json.loads(source)))
        if got != digest:
            failures.append(f"{source}\n    types    {got}\n    expected {digest}")
    assert not failures, f"{len(failures)} of {len(cases)} differ:\n" + "\n".join(failures)


# Whether kinds `a` and `b`, whose refs name definitions in `da` and `db`,
# mean the same: refs are followed on both sides, a pair of definitions
# already being compared is taken to be the same (so that a recursive type
# compares equal however it is named or unrolled), a union's alternatives
# are matched in any order, and fields and variants are named by their keys
# and labels. Forms that mean the same are taken to be the same:
#
# - a union with an alternative that is a union, and the union of all their
#   alternatives: spec 5.7 lets no two of them accept the same source type,
#   so either picks the same one. Python's types write only the second
#   (`int | (str | None)` is `int | str | None`).
# - under internal tagging, a variant whose kind is an object without
#   fields, and a unit variant: both encode as the tag alone, and read any
#   object with it (5.8). Python's types write only the second.
# - a field omitted when null or when empty, and one whose kind accepts null
#   omitted when null and when empty: a missing member reads as null (5.6).
#   Python's export writes only the second (OmitEmpty also omits None).
#
# Python's export also names a field by its attribute, and renames it to its
# key.


def _same(a: Any, b: Any, da: dict[str, Any], db: dict[str, Any], seen: set[Any]) -> bool:
    ref_a = isinstance(a, dict) and set(a) == {"ref"}
    ref_b = isinstance(b, dict) and set(b) == {"ref"}
    if ref_a and ref_b:
        pair = (a["ref"], b["ref"])
        return pair in seen or _same(da[a["ref"]], db[b["ref"]], da, db, seen | {pair})
    if ref_a:
        return _same(da[a["ref"]], b, da, db, seen)
    if ref_b:
        return _same(a, db[b["ref"]], da, db, seen)
    if isinstance(a, dict) and isinstance(b, dict):
        a, b = _normal(a, da), _normal(b, db)
        if set(a) != set(b):
            return False
        return all(
            _matched(v, b[k], da, db, seen) if k == "union" else _same(v, b[k], da, db, seen)
            for k, v in a.items()
        )
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(
            _same(x, y, da, db, seen) for x, y in zip(a, b, strict=True)
        )
    return bool(a == b)


def _matched(xs: list[Any], ys: list[Any], da: Any, db: Any, seen: set[Any]) -> bool:
    """Every alternative of `xs` has one in `ys` that means the same, and
    the other way round, a union among them taken as its alternatives."""
    xs, ys = _alternatives(xs, da), _alternatives(ys, db)
    return (
        len(xs) == len(ys)
        and all(any(_same(x, y, da, db, seen) for y in ys) for x in xs)
        and all(any(_same(x, y, da, db, seen) for x in xs) for y in ys)
    )


def _resolve(k: Any, defs: dict[str, Any]) -> Any:
    while isinstance(k, dict) and set(k) == {"ref"}:
        k = defs[k["ref"]]
    return k


def _alternatives(alts: list[Any], defs: dict[str, Any]) -> list[Any]:
    """A union's alternatives, with those of each alternative that is a union
    in its place."""
    out: list[Any] = []
    for a in alts:
        r = _resolve(a, defs)
        for x in _alternatives(r["union"], defs) if isinstance(r, dict) and "union" in r else [a]:
            if x not in out:
                out.append(x)
    return out


def _accepts_null(k: Any, defs: dict[str, Any]) -> bool:
    r = _resolve(k, defs)
    if r in ("any", "null"):
        return True
    return isinstance(r, dict) and "union" in r and any(_accepts_null(a, defs) for a in r["union"])


def _normal(k: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    """An object's fields named by their keys, as exported; a tagged
    union's variants named by their labels."""
    if "fields" in k:
        fields = k["fields"]
        out = dict(k)
        out["fields"] = {
            f.get("rename", name): _as_exported(f, defs) for name, f in fields.items()
        }
        if "order" in k:
            out["order"] = [fields[n].get("rename", n) for n in k["order"]]
        return out
    if "variants" in k:
        out = dict(k)
        out["variants"] = {
            v.get("rename", n): _variant(v, k.get("style"), defs) for n, v in k["variants"].items()
        }
        return out
    return k


def _variant(v: dict[str, Any], style: Any, defs: dict[str, Any]) -> dict[str, Any]:
    v = {m: x for m, x in v.items() if m != "rename"}
    if (
        style == "internal"
        and "kind" in v
        and _resolve(v["kind"], defs) == {"object": {"fields": {}}}
    ):
        del v["kind"]
    return v


def _as_exported(field: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    field = {m: x for m, x in field.items() if m != "rename"}
    omit = field.get("omit", [])
    if not omit:
        field.pop("omit", None)
        return field
    field["omit"] = sorted({*omit, "none"})
    if not _accepts_null(field["kind"], defs):
        field["kind"] = {"union": ["null", field["kind"]]}
    return field
