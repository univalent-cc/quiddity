"""Applying an identity to a source value (spec 5.4 to 5.8), writing the
encoding of the data-model value as it goes.

Sources are Python values as ``_value.view`` sees them; nothing is read into
the data model first. Only the entries of a map or object and the members of
a set are held, as their encodings, until they are sorted."""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Any

from . import _text
from ._errors import QuiddityError
from ._load import UNITS, Claims, Defs, Kind, claims, kind_name, resolve
from ._model import Duration, Instant
from ._quantize import decimals, quantize
from ._value import (
    EntrySink,
    Members,
    Sink,
    contribution,
    key_path,
    omitted,
    scalar,
    view,
    write,
    write_list_end,
    write_map,
    write_scalar,
    write_set,
)

# Kinds whose values are not lists, sets or maps.
_SCALAR_KINDS = frozenset(
    ("null", "bool", "integer", "number", "string", "uuid", "path", "bytes", "instant", "duration")
)


def _only(ms: dict[str, list[Any]], name: str, path: str) -> Any:
    """The one value of the member ``name``, which must be given once."""
    (v, *more) = ms[name]
    if more:
        raise QuiddityError(f"the member {name!r} is given more than once", path)
    return v


class Applier:
    """Writes source values read with the kinds of one identity."""

    def __init__(self, defs: Defs) -> None:
        self.defs = defs
        self._claims: dict[int, Claims] = {}
        self._required: dict[int, set[str]] = {}

    def claims(self, k: Kind) -> Claims:
        key = id(k)
        found = self._claims.get(key)
        if found is None:
            found = claims(k, self.defs, "$")
            self._claims[key] = found
        return found

    def resolve(self, k: Kind) -> Kind:
        return resolve(k, self.defs, "$")

    def required(self, o: dict[str, Any]) -> set[str]:
        key = id(o)
        found = self._required.get(key)
        if found is None:
            found = {n for n, f in o["fields"].items() if "null" not in self.claims(f["kind"])[0]}
            self._required[key] = found
        return found

    def _kind(self, k: Kind, s: Any, path: str) -> tuple[Kind, str, str, Any]:
        """The kind that reads ``s`` (through references and unions), its
        name, and ``s``'s source type and contents."""
        t, v = view(s, path)
        while True:
            while type(k) is dict and "ref" in k:
                k = self.defs[k["ref"]]
            if type(k) is dict and "union" in k:
                k = self._choose(k["union"], v, t, path)
                continue
            break
        name = kind_name(k, path)
        native, conv = self.claims(k)
        if t not in native and t not in conv:
            raise QuiddityError(f"{name} does not accept {_a(t)}", path)
        return k, name, t, v

    def write(self, k: Kind, s: Any, out: Sink, path: str) -> None:
        """Appends the encoding of source value ``s`` read with kind ``k``."""
        k, name, t, v = self._kind(k, s, path)
        try:
            if name in _SCALAR_KINDS:
                write_scalar(self._scalar(name, k, t, v), out)
            else:
                self._write(name, k, s, t, v, out, path)
        except QuiddityError as e:
            if e.path == "$" and path != "$":
                raise QuiddityError(e.message, path) from None
            raise

    def value(self, k: Kind, s: Any, path: str) -> Any:
        """The data-model value of ``s`` read with ``k``, a kind whose values
        are not lists, sets or maps, as one that is quantized is."""
        k, name, t, v = self._kind(k, s, path)
        try:
            return self._scalar(name, k, t, v)
        except QuiddityError as e:
            if e.path == "$" and path != "$":
                raise QuiddityError(e.message, path) from None
            raise

    def contribution(self, k: Kind, s: Any, path: str) -> bytes:
        """C(x) of ``s`` read with ``k``: how a container writes it (spec 3.6)."""
        out = EntrySink()
        self.write(k, s, out, path)
        return out.contribution()

    def _choose(self, alts: list[Kind], v: Any, t: str, path: str) -> Kind:
        """The union alternative that reads a value of source type ``t`` with
        contents ``v`` (spec 5.7)."""
        objects = [a for a in alts if _is_object(self.resolve(a))]
        if t == "object" and len(objects) > 1:
            names = set(v.by_name)
            for a in objects:
                o = self.resolve(a)["object"]
                if names <= set(o["fields"]) and self.required(o) <= names:
                    return a
            for a in alts:
                if "object" in self.claims(a)[1]:
                    return a
            raise QuiddityError("the object fits none of the union's object alternatives", path)
        for a in alts:
            if t in self.claims(a)[0]:
                return a
        for a in alts:
            if t in self.claims(a)[1]:
                return a
        raise QuiddityError(f"no alternative of the union accepts {_a(t)}", path)

    def _scalar(self, name: str, k: Kind, t: str, v: Any) -> Any:
        if name == "null":
            return None
        if name == "bool":
            return v if t == "boolean" else _text.boolean(v)
        if name == "integer":
            if t == "number":
                if type(v) is not int:
                    raise QuiddityError(f"not an integer: {v!r}")
                return v
            return _text.integer(v)
        if name == "number":
            return v if t == "number" else _text.number(v)
        if name == "string":
            return v
        if name == "uuid":
            return _text.uuid(v)
        if name == "path":
            return v if t == "string" else _path(v)
        if name == "bytes":
            if t == "bytes":
                return v
            if t == "array":
                items = [scalar(b) for b in v]
                if not all(type(b) is int and 0 <= b <= 255 for b in items):
                    raise QuiddityError("bytes are integers from 0 to 255")
                return bytes(items)
            if k["bytes"].get("text") == "hex":
                return _text.hex_bytes(v)
            return _text.base64_bytes(v)
        # instant, duration
        ns = _time(v, t, k[name].get("unit"), name)
        return Instant(ns) if name == "instant" else Duration(ns)

    def _write(self, name: str, k: Kind, s: Any, t: str, v: Any, out: Sink, path: str) -> None:
        if name == "any":
            write(s, out, path)
        elif name == "list":
            for i, x in enumerate(v):
                out += self.contribution(k["list"], x, f"{path}[{i}]")
            write_list_end(len(v), out)
        elif name == "set":
            write_set(
                [self.contribution(k["set"], x, f"{path}[{i}]") for i, x in enumerate(v)], out
            )
        elif name == "tuple":
            kinds = k["tuple"]
            if len(v) != len(kinds):
                raise QuiddityError(f"expected {len(kinds)} items, found {len(v)}")
            for i, (kk, x) in enumerate(zip(kinds, v, strict=True)):
                out += self.contribution(kk, x, f"{path}[{i}]")
            write_list_end(len(kinds), out)
        elif name == "map":
            m = k["map"]
            entries = []
            for e in v.entries:
                p = key_path(path, e.key)
                ck = self.contribution(m["key"], e.key, p)
                entries.append((ck, self.contribution(m["value"], e.value, p)))
            write_map(entries, out)
        elif name == "object":
            o = k["object"]
            fields = self._object(o, v.by_name, path)
            if "order" in o:
                # A field of a list is never omitted (5.9); a missing one is null.
                by_name = {n: c for n, _, c in fields}
                for n in o["order"]:
                    out += by_name[n]
                write_list_end(len(o["order"]), out)
            else:
                write_map([(contribution(key), c) for _, key, c in fields], out)
        else:
            self._tagged(k["tagged"], t, v, out, path)

    def _object(
        self, o: dict[str, Any], ms: dict[str, list[Any]], path: str
    ) -> list[tuple[str, str, bytes]]:
        """Each field's name, key and value's contribution, for the values not
        omitted (a field with ``omit`` is when its value is null or empty)."""
        fields: list[tuple[str, str, bytes]] = []
        for fname, f in o["fields"].items():
            fp = f"{path}.{fname}"
            # A missing member is read as null. A member given more than once
            # has an entry for each value in a map, but a list has one
            # position for it.
            given = ms.get(fname) or [None]
            if "order" in o and len(given) > 1:
                raise QuiddityError(
                    f"the member {fname!r} is given more than once, and a list has one "
                    "position for it",
                    fp,
                )
            omit = f.get("omit", ())
            for x in given:
                c = self._field(f, x, fp)
                if not omitted(c, "none" in omit, "empty" in omit):
                    fields.append((fname, f.get("rename", fname), c))
        return fields

    def _field(self, f: dict[str, Any], x: Any, fp: str) -> bytes:
        """The contribution of a field's value, quantized if it is to be."""
        if "quantize" not in f and "decimals" not in f:
            return self.contribution(f["kind"], x, fp)
        v = self.value(f["kind"], x, fp)
        try:
            v = quantize(v, f["quantize"]) if "quantize" in f else decimals(v, f["decimals"])
        except QuiddityError as e:
            raise QuiddityError(e.message, fp) from None
        out = EntrySink()
        write_scalar(v, out)
        return out.contribution()

    def _tagged(self, t: dict[str, Any], st: str, v: Any, out: Sink, path: str) -> None:
        style = t.get("style", "external")
        int_mode = t.get("encode_as") == "int"
        variants = t["variants"]

        def label(vname: str) -> Any:
            var = variants[vname]
            return var["discriminant"] if int_mode else var.get("rename", vname)

        def variant(vname: Any) -> dict[str, Any]:
            if type(vname) is not str or vname not in variants:
                raise QuiddityError(f"unknown variant {vname!r}", path)
            return dict(variants[vname])

        if style == "external":
            if st == "string":
                if "kind" in variant(v):
                    raise QuiddityError(f"the variant {v!r} has a value", path)
                write(label(v), out)
                return
            if st != "object" or len(v.entries) != 1:
                raise QuiddityError(
                    "an externally tagged value is a string or an object with one member", path
                )
            (e,) = v.entries
            vname = scalar(e.key)
            var = variant(vname)
            if "kind" not in var:
                raise QuiddityError(f"the unit variant {vname!r} has a value", path)
            cv = self.contribution(var["kind"], e.value, f"{path}.{vname}")
            if int_mode:
                out += contribution(label(vname))
                out += cv
                write_list_end(2, out)
            else:
                write_map([(contribution(label(vname)), cv)], out)
            return
        tag = t["tag"]
        ms = v.by_name if st == "object" else {}
        if tag not in ms:
            raise QuiddityError(f"expected an object with the member {tag!r}", path)
        vname = scalar(_only(ms, tag, path))
        var = variant(vname)
        tag_entry = (contribution(tag), contribution(label(vname)))
        if "kind" not in var:
            write_map([tag_entry], out)
            return
        if style == "internal":
            o = self.resolve(var["kind"])["object"]
            rest = {n: vs for n, vs in ms.items() if n != tag}
            fields = self._object(o, rest, path)
            write_map([*((contribution(key), c) for _, key, c in fields), tag_entry], out)
            return
        content = t["content"]
        if content not in ms:
            raise QuiddityError(f"expected the member {content!r}", path)
        x = _only(ms, content, path)
        cv = self.contribution(var["kind"], x, f"{path}.{content}")
        write_map([tag_entry, (contribution(content), cv)], out)


def _is_object(k: Kind) -> bool:
    return type(k) is dict and "object" in k


def _a(t: str) -> str:
    return ("an " if t[0] in "aeiou" else "a ") + t


def _path(ms: Members) -> bytes:
    by_name = ms.by_name
    if len(ms.entries) != 1 or len(by_name) != 1 or next(iter(by_name)) not in ("Unix", "Windows"):
        raise QuiddityError("a path object has exactly one member, Unix or Windows")
    ((platform, (units,)),) = by_name.items()
    limit = 255 if platform == "Unix" else 65535
    t, items = view(units)
    codes = [scalar(u) for u in items] if t == "array" else None
    if codes is None or not all(type(u) is int and 0 <= u <= limit for u in codes):
        raise QuiddityError(f"{platform} is an array of integers from 0 to {limit}")
    return bytes(codes) if platform == "Unix" else _text.windows_path(codes)


def _exact_nanos(value: Fraction, unit: str, shown: Any) -> int:
    ns = value * UNITS[unit]
    if ns.denominator != 1:
        raise QuiddityError(f"{shown} {unit} is not a whole number of nanoseconds")
    return int(ns)


def _time(v: Any, t: str, unit: str | None, kind: str) -> int:
    """An instant or a duration (spec 5.5), as integer nanoseconds."""
    if t == kind:
        return int(v.ns)
    if t == "number":
        if unit is None:
            raise QuiddityError(f"a number read as {_a(kind)} needs a declared unit")
        if type(v) is float and not math.isfinite(v):
            raise QuiddityError(f"{v!r} is not a finite number")
        return _exact_nanos(Fraction(v), unit, v)
    if t == "string":
        text = _text.trim(v)
        if unit is not None:
            f = _text.decimal(text)
            if f is not None:
                return _exact_nanos(f, unit, v)
        return _text.instant(text) if kind == "instant" else _text.duration(text)
    # object
    names = ("secs_since_epoch", "nanos_since_epoch") if kind == "instant" else ("secs", "nanos")
    ms = v.by_name
    if set(ms) != set(names) or len(v.entries) != 2:
        raise QuiddityError(f"expected exactly the members {names[0]!r} and {names[1]!r}")
    ((secs,), (nanos,)) = ms[names[0]], ms[names[1]]
    secs, nanos = scalar(secs), scalar(nanos)
    if type(secs) is not int or type(nanos) is not int:
        raise QuiddityError(f"{names[0]} and {names[1]} are integers")
    if secs < 0 or not 0 <= nanos < 10**9:
        raise QuiddityError(f"{names[0]} and {names[1]} out of range")
    return secs * 10**9 + nanos
