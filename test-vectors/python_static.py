"""Generate the Python static-API harness: the identity vectors translated
into Python's two static routes (history/proposal-static-vectors-2026-12-07.md).

    python3 test-vectors/python_static.py          # rewrite the generated file
    python3 test-vectors/python_static.py --check  # fail if it is stale
    python3 test-vectors/python_static.py --list   # list the exceptions

`generate.py` runs this after writing the vectors.

Each identity's kinds are written as Python types: `int` for an integer,
`datetime` for an instant, `set[T]`, `dict[K, V]`, `T | None`, a union of
types, `Annotated[A | B, q.Tagged("type")]` for an internally tagged union,
and so on. Where Python has no type for a kind (an externally tagged union,
say), the kind is written as an identity read from its JSON form, which an
annotation may hold as it holds a type (as Elixir's `kind:`). Two routes:

- declared classes: every object a dataclass, its fields' options markers
  (`q.Rename`, `q.OmitNone`, `q.Quantize`, `q.AsSet`, ...), the root's domain
  `@q.digestible(domain=...)`. Two tests per vector:
  - export: the class's exported identity (`q.identity_of`) means what the
    vector's identity means.
  - digest: for each source the identity reads, a native value is built by
    walking the source with the identity, and its digest (`q.digest`) MUST
    equal the vector's. The reference (qident) reads each leaf (an integer
    from "635", an instant from RFC 3339 text), as a `datetime` for an
    instant and a `timedelta` for a duration; quantization and omission are
    left to the markers, so values off the grid are checked too. Where a
    kind is written as an identity, the value is the data-model value.
  A vector whose root is not an object has no class: its native value is
  digested as it is, in the vector's domain if it has one.
- types: every object a TypedDict; `q.Identity(T)` for the root's type T
  means what the vector's identity means, and its digest of each source
  (read as json.loads reads it) MUST equal the vector's. A vector whose
  root has no Python type has no such test.

A vector that cannot be translated, a value that cannot be built natively,
or an export that cannot be compared MUST be one of the exceptions in
APPROVED, each decided to be a limit of Python's static API rather than a
bug: the generator fails on any other, and on an approval that no longer
applies.
"""

import datetime as dt
import hashlib
import json
import keyword
import math
import pathlib
import re
import shutil
import subprocess
import sys
import textwrap

import qdecl
import qident
import qref

ROOT = pathlib.Path(__file__).resolve().parents[1]
VECTORS = ROOT / "test-vectors" / "quiddity-v1.json"
OUT = ROOT / "python" / "tests" / "test_static_vectors.py"

# The exceptions, each decided to be a limit of Python's static API
# (2026-12-07): by route and vector, and for values by vector and reason.
NS_INSTANT = "an instant with nanoseconds, which a datetime does not hold"
NS_DURATION = "a duration with nanoseconds, which a timedelta does not hold"
FAR_INSTANT = "an instant outside the years 1 to 9999, which a datetime does not hold"
FAR_DURATION = "a duration of more than 999999999 days, which a timedelta does not hold"
SET_REPEATS = "repeated set members, which a Python set holds once"
EQUAL_KEYS = ("map keys that become equal (2.1), or are equal in Python (1 and True), which a "
              "dict holds once")
UNHASHABLE = "a set member or map key that is a map, which Python cannot hash"
PATH_FORM = "a path that PurePosixPath writes differently, as it normalizes paths"
EMPTY_NAME = ("a field named with the empty string, which no attribute is, and which Rename "
              "cannot give, as an identity's rename cannot")
APPROVED = {
    # datetime and timedelta hold microseconds, and datetime the years 1 to 9999.
    ("values", "instant: RFC 3339 edges", NS_INSTANT),
    ("values", "instant: RFC 3339 edges", FAR_INSTANT),
    ("values", "instant in seconds: exact arithmetic", NS_INSTANT),
    ("values", "instant in microseconds", NS_INSTANT),
    ("values", "instant in nanoseconds", NS_INSTANT),
    ("values", "quantize an instant", NS_INSTANT),
    ("values", "duration: ISO 8601 edges", NS_DURATION),
    ("values", "duration in milliseconds", NS_DURATION),
    ("values", "duration in nanoseconds", NS_DURATION),
    ("values", "quantize a negative duration", NS_DURATION),
    # A set holds a member once, and a dict a key (2.1).
    ("values", "list, set and tuple", SET_REPEATS),
    ("values", "set of integers sorts by encoding", SET_REPEATS),
    ("values", "set of strings: canonical order, duplicates kept", SET_REPEATS),
    ("values", "map with integer keys", EQUAL_KEYS),
    ("values", "map with bool keys", EQUAL_KEYS),
    ("values", "map with uuid keys", EQUAL_KEYS),
    # PurePosixPath("a//b") is "a/b".
    ("values", "path forms", PATH_FORM),
    # No attribute is named "", and Rename("") is refused.
    ("declared", "object: a field named with the empty string"),
    # A static omit_empty leaves out null too (spec 5.11).
    ("values", "object: omit empty on each kind of empty value", qdecl.EMPTY_KEEPS_NULL),
    ("types values", "object: omit empty on each kind of empty value", qdecl.EMPTY_KEEPS_NULL),
}

EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.UTC)


class Untranslatable(Exception):
    """A vector, or one of its values, that Python's static API cannot express."""


# --- Python literals ------------------------------------------------------------


def py_float(x):
    if math.isnan(x):
        return "math.nan"
    if math.isinf(x):
        return "math.inf" if x > 0 else "-math.inf"
    return repr(x)


def py_str(s):
    """A string literal; a long one split into parts, implicitly concatenated,
    so that the formatter can break it across lines."""
    if len(s) <= 60:
        return repr(s)
    return "(" + " ".join(repr(s[i:i + 60]) for i in range(0, len(s), 60)) + ")"


def same_key(v):
    """What Python's equality makes of a data-model value: numbers (and
    bools) equal when their values are; else its encoding."""
    if isinstance(v, (bool, int, float)) and not (isinstance(v, float) and math.isnan(v)):
        return ("number", v)
    if isinstance(v, list):
        return ("list", tuple(same_key(x) for x in v))
    return ("encoding", qref.enc(v))


def hashable(v):
    """A data-model value as a hashable Python term: a list as a tuple, a
    set as a frozenset. A map cannot be one."""
    if isinstance(v, list):
        return "(" + "".join(hashable(x) + ", " for x in v) + ")"
    if isinstance(v, qref.Set):
        return "frozenset(" + term(v) + ")"
    if isinstance(v, (qref.Map, dict)):
        raise Untranslatable(UNHASHABLE)
    return term(v)


def distinct(values, reason):
    keys = [same_key(v) for v in values]
    if len(set(keys)) != len(keys):
        raise Untranslatable(reason)


def term(v):
    """A data-model value (qref's) as a Python term that digests as it."""
    if v is None:
        return "None"
    if isinstance(v, bool):
        return "True" if v else "False"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return py_float(v)
    if isinstance(v, str):
        return py_str(v)
    if isinstance(v, bytes):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(term(x) for x in v) + "]"
    if isinstance(v, qref.Set):
        distinct(v.items, SET_REPEATS)
        if not v.items:
            return "set()"
        return "{" + ", ".join(hashable(x) for x in v.items) + "}"
    if isinstance(v, (qref.Map, dict)):
        entries = qref.entries(v)
        distinct([k for k, _ in entries], EQUAL_KEYS)
        return "{" + ", ".join(f"{hashable(k)}: {term(x)}" for k, x in entries) + "}"
    raise Untranslatable(f"a {type(v).__name__}")


def attr_name(name, taken):
    """A Python attribute name for a field named `name`."""
    attr = re.sub(r"\W", "_", name, flags=re.ASCII)
    if not attr or attr[0].isdigit() or keyword.iskeyword(attr) or attr.startswith("__"):
        attr = "f_" + attr
    if attr in ("l", "O", "I"):  # ambiguous, as ruff's E741 says
        attr += "_"
    while attr in taken:
        attr += "_"
    taken.add(attr)
    return attr


def instant(ns):
    if ns % 1000:
        raise Untranslatable(NS_INSTANT)
    try:
        EPOCH + dt.timedelta(microseconds=ns // 1000)
    except OverflowError:
        raise Untranslatable(FAR_INSTANT) from None
    return f"instant({ns // 1000})"


def duration(ns):
    if ns % 1000:
        raise Untranslatable(NS_DURATION)
    try:
        dt.timedelta(microseconds=ns // 1000)
    except OverflowError:
        raise Untranslatable(FAR_DURATION) from None
    return f"timedelta(microseconds={ns // 1000})"


# --- Types ------------------------------------------------------------------------


class Types:
    """The Python types of one identity, as dataclasses (`classes=True`) or
    TypedDicts."""

    def __init__(self, identity, prefix, classes):
        self.identity = identity
        self.defs = identity.get("definitions", {})
        self.prefix = prefix
        self.classes = classes
        self.items = []  # class and TypedDict definitions
        self.consts = []  # (name, JSON text) of the kinds written as identities
        self.count = 0
        self.names = {}  # kind key -> class name
        self.fields = {}  # class name -> [(attr, field name, kind, how)]
        self.tags = {}  # class name -> (tag attribute, label), for a variant
        self.forms = {}  # id(kind) or ref name -> its form

    def resolve(self, k):
        return qident.resolve(k, self.defs)

    def is_object(self, k):
        r = self.resolve(k)
        return isinstance(r, dict) and "object" in r

    # The form of a kind: ("type", text), or ("identity", constant name),
    # where Python has no type for it.

    def form(self, k):
        key = k["ref"] if isinstance(k, dict) and "ref" in k else id(k)
        if key in self.forms:
            return self.forms[key]
        text = self.typeform(k)
        found = ("type", text) if text is not None else ("identity", self.as_identity(k))
        self.forms[key] = found
        return found

    def annotation(self, k):
        return self.form(k)[1]

    def as_identity(self, k):
        reached = set()
        qident.reach(k, self.defs, reached)
        doc = {"root": k}
        if reached:
            doc["definitions"] = {n: self.defs[n] for n in sorted(reached)}
        name = f"{self.prefix}{'C' if self.classes else 'T'}K{len(self.consts) + 1}"
        self.consts.append((name, json.dumps(doc, sort_keys=True, separators=(",", ":"))))
        return name

    def typeform(self, k):
        """A Python type that says what kind `k` says, or None. A declared
        class may refer to itself; another kind that does is written as an
        identity."""
        if isinstance(k, str):
            return {"integer": "int", "number": "float", "string": "str", "bool": "bool",
                    "any": "Any", "null": "None", "uuid": "UUID", "path": "PurePath"}[k]
        (name, opts), = k.items()
        if name == "ref":
            if self.is_object(k):
                return self.struct(k)
            reached = set()
            qident.reach(self.defs[k["ref"]], self.defs, reached)
            if k["ref"] in reached:
                return None
            return self.typeform(self.defs[k["ref"]])
        if name == "object":
            return self.struct(k)
        if name == "bytes":
            return "Annotated[bytes, q.Hex()]" if opts.get("text") == "hex" else "bytes"
        if name in ("instant", "duration"):
            t = "datetime" if name == "instant" else "timedelta"
            return f"Annotated[{t}, q.Unit({opts['unit']!r})]" if "unit" in opts else t
        if name in ("list", "set"):
            return f"{name}[{self.annotation(opts)}]"
        if name == "map":
            return f"dict[{self.annotation(opts['key'])}, {self.annotation(opts['value'])}]"
        if name == "tuple":
            if not opts:
                return None
            return "tuple[" + ", ".join(self.annotation(a) for a in opts) + "]"
        if name == "union":
            alts = [self.form(a) for a in opts]
            if any(how == "identity" for how, _ in alts):
                return None  # an identity has no `|`
            # None last: `None | int` is not a type.
            texts = sorted((t for _, t in alts), key=lambda t: t == "None")
            return " | ".join(texts)
        if name == "tagged":
            return self.tagged(k)
        return None

    def tagged(self, k):
        """An internally tagged union of declared classes, each naming its
        variant in a `Literal` field named like the tag, if `k` is one."""
        t = k["tagged"]
        tag = t.get("tag")
        if t.get("style") != "internal" or t.get("encode_as") == "int":
            return None
        if self.classes and not tag.isidentifier():
            return None
        variants = []
        for vname, var in t["variants"].items():
            # A variant's Literal is both its name in sources and its label:
            # a renamed variant has no type.
            if "rename" in var:
                return None
            if "kind" in var and "order" in self.resolve(var["kind"])["object"]:
                return None
            variants.append(self.variant(k, vname, var, tag))
        return f"Annotated[{' | '.join(variants)}, q.Tagged({tag!r})]"

    def class_name(self):
        self.count += 1
        return f"{self.prefix}{'C' if self.classes else 'T'}{self.count}"

    def struct(self, k, domain=None):
        """The class for the object kind `k` (or a ref to one)."""
        key = k["ref"] if isinstance(k, dict) and "ref" in k else id(k)
        if key in self.names:
            return self.names[key]
        o = self.resolve(k)["object"]
        name = self.class_name()
        self.names[key] = name
        self.define(name, o, domain)
        return name

    def variant(self, k, vname, var, tag):
        """The class of a variant of an internally tagged union: its object's
        fields, and the tag."""
        key = (id(k), vname)
        if key in self.names:
            return self.names[key]
        name = self.class_name()
        self.names[key] = name
        o = self.resolve(var["kind"])["object"] if "kind" in var else {"fields": {}}
        self.define(name, o, None, (tag, vname))
        return name

    def define(self, name, o, domain, tag=None):
        taken, fields, lines = set(), [], []
        if tag:
            taken.add(tag[0])
            lines.append((tag[0], tag[0], f"Literal[{tag[1]!r}]"))
            self.tags[name] = tag
        # With `order`, the class is a list of its fields' values, declared
        # in that order.
        for fname in o.get("order", list(o["fields"])):
            f = o["fields"][fname]
            fk = f["kind"]
            markers = []
            if self.classes and f.get("rename", fname) == "":
                raise Untranslatable(EMPTY_NAME)
            attr = attr_name(fname, taken) if self.classes else fname
            key = f.get("rename", fname)
            if (self.classes and attr != key) or (not self.classes and key != fname):
                markers.append(f"q.Rename({key!r})")
            omit = f.get("omit", [])
            if "none" in omit:
                markers.append("q.OmitNone()")
            if "empty" in omit:
                markers.append("q.OmitEmpty()")
            if "quantize" in f:
                markers.append(f"q.Quantize({f['quantize']})")
            if "decimals" in f:
                markers.append(f"q.Decimals({f['decimals']})")
            r = self.resolve(fk)
            if isinstance(r, dict) and "set" in r:
                # A set field: a list, digested as a set.
                markers.append("q.AsSet()")
                ann = f"list[{self.annotation(r['set'])}]"
                how = "set"
            else:
                ann = self.annotation(fk)
                how = "value"
            if markers:
                ann = f"Annotated[{ann}, {', '.join(markers)}]"
            fields.append((attr, fname, fk, how))
            lines.append((attr, fname, ann))
        self.fields[name] = fields
        opts = [f"domain={domain!r}"] if domain and self.classes else []
        if "order" in o:
            opts.append('encode_as="list"')
        deco = f"@q.digestible({', '.join(opts)})\n" if opts else ""
        if self.classes:
            body = "".join(f"    {attr}: {ann!r}\n" for attr, _, ann in lines) or "    pass\n"
            self.items.append(f"{deco}@dataclass(eq=False)\nclass {name}:\n{body}")
        elif all(fname.isidentifier() and not keyword.iskeyword(fname) for _, fname, _ in lines):
            # A member's name is the field's, which reads the sources: one
            # that ruff finds ambiguous (E741) is kept.
            body = "".join(
                f"    {fname}: {ann!r}" + ("  # noqa: E741" if fname in ("l", "O", "I") else "") + "\n"
                for _, fname, ann in lines) or "    pass\n"
            self.items.append(f"{deco}class {name}(TypedDict):\n{body}")
        else:
            members = ", ".join(f"{fname!r}: {ann!r}" for _, fname, ann in lines)
            typed = f"TypedDict({name!r}, {{{members}}})"
            if opts:
                typed = f"q.digestible({', '.join(opts)})({typed})"
            self.items.append(f"{name} = {typed}\n")

    # --- values -----------------------------------------------------------

    def instance(self, name, s):
        parts = []
        if name in self.tags:
            attr, label = self.tags[name]
            parts.append(f"{attr}={label!r}")
        for attr, fname, fk, how in self.fields[name]:
            member = s.get(fname) if isinstance(s, dict) else None
            if how == "set" and member is not None:
                item = self.resolve(fk)["set"]
                v = "[" + ", ".join(self.value(item, x) for x in member) + "]"
            else:
                v = self.value(fk, member)
            parts.append(f"{attr}={v}")
        return f"{name}({', '.join(parts)})"

    def value(self, k, s):
        """The native value of source `s` at a position of kind `k`."""
        how, _ = self.form(k)
        if how == "identity":
            return term(qident.apply_kind(k, s, self.defs))
        if s is None and qident.apply_kind(k, s, self.defs) is None:
            return "None"
        if isinstance(k, dict) and "ref" in k:
            if self.is_object(k):
                return self.instance(self.struct(k), s)
            return self.value(self.defs[k["ref"]], s)
        r = k
        name = r if isinstance(r, str) else next(iter(r))
        if name == "object":
            return self.instance(self.struct(k), s)
        if name == "union":
            return self.value(pick(r["union"], s, self.defs), s)
        if name == "tagged":
            t = r["tagged"]
            vname = s[t["tag"]]
            cls = self.names[(id(k), vname)]
            return self.instance(cls, {m: x for m, x in s.items() if m != t["tag"]})
        if name == "list":
            return "[" + ", ".join(self.value(r["list"], x) for x in s) + "]"
        if name == "tuple":
            return "(" + "".join(self.value(a, x) + ", " for a, x in zip(r["tuple"], s)) + ")"
        if name == "set":
            members = qident.apply_kind(k, s, self.defs).items
            distinct(members, SET_REPEATS)
            for m in members:
                hashable(m)
            if not s:
                return "set()"
            return "{" + ", ".join(self.value(r["set"], x) for x in s) + "}"
        if name == "map":
            keys = [qident.apply_kind(r["map"]["key"], key, self.defs) for key in s]
            distinct(keys, EQUAL_KEYS)
            for key in keys:
                hashable(key)
            return "{" + ", ".join(f"{self.value(r['map']['key'], key)}: "
                                   f"{self.value(r['map']['value'], x)}" for key, x in s.items()) + "}"
        return self.leaf(k, qident.apply_kind(k, s, self.defs))

    def leaf(self, k, v):
        """The data-model value `v` of a scalar kind `k` as a native value."""
        if v is None:
            return "None"
        name = k if isinstance(k, str) else next(iter(k))
        if name == "instant":
            return instant(v)
        if name == "duration":
            return duration(v)
        if name == "uuid":
            return f"UUID({v!r})"
        if name == "path":
            if isinstance(v, bytes):
                v = v.decode("utf-8", "surrogateescape")
            if str(pathlib.PurePosixPath(v)) != v:
                raise Untranslatable(PATH_FORM)
            return f"PurePosixPath({py_str(v)})"
        return term(v)


def pick(alts, s, defs):
    """The union alternative the reference reads `s` with (spec 5.7)."""
    t = qident.source_type(s)
    objs = [a for a in alts if isinstance(qident.resolve(a, defs), dict)
            and "object" in qident.resolve(a, defs)]
    if t == "object" and len(objs) > 1:
        for a in objs:
            if qident.fits(qident.resolve(a, defs)["object"], s, defs):
                return a
        for a in alts:
            if "object" in qident.claims(a, defs)[1]:
                return a
    for i in (0, 1):
        for a in alts:
            if t in qident.claims(a, defs)[i]:
                return a
    raise Untranslatable("no alternative")


# --- The tests --------------------------------------------------------------------


def declared_route(identity, case, prefix):
    """The declared classes of one vector, and its values: (source, value,
    digest) for each source with a digest."""
    types = Types(identity, prefix, classes=True)
    root = identity["root"]
    cls = types.struct(root, identity.get("domain")) if types.is_object(root) else None
    values, skipped = [], []
    for c in case["cases"]:
        if c.get("error"):
            continue
        source = qident.parse_json(json.dumps(c["source"]))
        text = json.dumps(c["source"], separators=(",", ":"))
        try:
            if qdecl.keeps_null(identity, source, c["digest"]):
                raise Untranslatable(qdecl.EMPTY_KEEPS_NULL)
            expr = types.instance(cls, source) if cls else types.value(root, source)
            values.append((text, expr, c["digest"]))
        except Untranslatable as e:
            skipped.append((text, str(e)))
    return types, cls, values, skipped


def types_route(identity, case, prefix):
    """The TypedDicts of one vector, and the type of its root, if it has one."""
    types = Types(identity, prefix, classes=False)
    how, text = types.form(identity["root"])
    if how != "type":
        return types, None, [], []
    sources, skipped = [], []
    for c in case["cases"]:
        if c.get("error"):
            continue
        source = json.dumps(c["source"], separators=(",", ":"))
        if qdecl.keeps_null(identity, qident.parse_json(source), c["digest"]):
            skipped.append((source, qdecl.EMPTY_KEEPS_NULL))
        else:
            sources.append((source, c["digest"]))
    return types, text, sources, skipped


def ident(name):
    return re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_").lower()[:50].rstrip("_")


HEADER = '''\
"""Generated by test-vectors/python_static.py from quiddity-v1.json. Do not edit.

The identity vectors translated into Python's static routes, declared classes
and kinds written as types (history/proposal-static-vectors-2026-12-07.md).
"""

import hashlib
import math
import pathlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import PurePath, PurePosixPath
from typing import TYPE_CHECKING, Annotated, Any, Literal, TypedDict
from uuid import UUID

import pytest

import quiddity as q
from static_vectors import check_digest, check_export, check_types, instant

VECTORS_SHA256 = {sha!r}


def test_generated_from_the_current_vector_file() -> None:
    path = pathlib.Path(__file__).resolve().parents[2] / "test-vectors" / "quiddity-v1.json"
    if path.exists():
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        assert sha == VECTORS_SHA256, (
            "tests/test_static_vectors.py is stale: run python3 test-vectors/generate.py"
        )

'''


def generate():
    vectors = json.loads(VECTORS.read_text())
    sha = hashlib.sha256(VECTORS.read_bytes()).hexdigest()
    consts, defs, tests, report, exceptions = [], [], [], [], {}
    for i, case in enumerate(vectors["identities"]):
        name = case["name"]
        identity = qident.load(case["identity"])
        prefix = f"V{i:03}"
        title = f"v{i:03}_{ident(name)}"
        vector = py_str(json.dumps(case["identity"], sort_keys=True, separators=(",", ":")))
        # Each route on its own: a vector one cannot translate is still
        # checked through the other.
        try:
            dtypes, cls, values, skipped = declared_route(identity, case, prefix)
        except Untranslatable as e:
            report.append(f"# {name}: no declared classes: {e}")
            exceptions[("declared", name)] = str(e)
            dtypes, cls, values, skipped = None, None, None, []
        try:
            ttypes, root_type, sources, unread = types_route(identity, case, prefix)
        except Untranslatable as e:
            report.append(f"# {name}: no types: {e}")
            exceptions[("types", name)] = str(e)
            ttypes, root_type, sources, unread = None, None, [], []
        for source, reason in skipped:
            report += [f"# {name}: value not built: {source[:60]}: {reason}"]
            exceptions.setdefault(("values", name, reason), 0)
            exceptions[("values", name, reason)] += 1
        for source, reason in unread:
            report += [f"# {name}: not read by its types: {source[:60]}: {reason}"]
            exceptions.setdefault(("types values", name, reason), 0)
            exceptions[("types values", name, reason)] += 1
        if ttypes is not None and root_type is None:
            report.append(f"# {name}: no Python type for its root")
        for types in (dtypes, ttypes):
            if types is not None:
                consts += types.consts
                defs += types.items
        tests.append(f"# {name}\n")
        if cls:
            tests.append(f"def test_{title}_export() -> None:\n"
                         f"    check_export(q.identity_of({cls}), {vector})\n")
        domain = identity.get("domain")
        if values is not None:
            rows = "".join(f"        ({py_str(s)}, {e}, {d!r}),\n" for s, e, d in values)
            in_domain = f", domain={domain!r}" if domain and not cls else ""
            tests.append(f"def test_{title}_digest() -> None:\n"
                         f"    check_digest(\n        [\n{rows}        ]{in_domain}\n    )\n")
        if root_type is not None:
            with_domain = f".with_domain({domain!r})" if domain else ""
            rows = "".join(f"            ({py_str(s)}, {d!r}),\n" for s, d in sources)
            tests.append(f"def test_{title}_types() -> None:\n"
                         f"    identity = q.Identity({root_type}){with_domain}\n"
                         f"    check_export(identity, {vector})\n"
                         f"    check_types(\n        identity,\n        [\n{rows}        ],\n    )\n")
    decl_defs, decl_tests, decl_exceptions = declared(vectors)
    exceptions.update(decl_exceptions)
    report += [f"# declared: {k[1]}: {k[2]}" for k in decl_exceptions]
    out = [HEADER.format(sha=sha)]
    if consts:
        out.append("# Kinds that Python has no type for, written as identities, which an\n"
                   "# annotation may hold as it holds a type. Type checkers take them as Any.\n"
                   "if TYPE_CHECKING:\n"
                   + "".join(f"    {n} = Any\n" for n, _ in consts)
                   + "else:\n"
                   + "".join(f"    {n} = q.Identity.from_json({py_str(j)})\n" for n, j in consts)
                   + "\n")
    out += defs + decl_defs + tests + decl_tests
    lines = [textwrap.fill(r[2:], 97, initial_indent="# ", subsequent_indent="#   ") for r in report]
    out.append("# Not translated, or not built natively:\n" + "\n".join(lines) + "\n")
    return "\n\n".join(out), exceptions


def field_markers(f):
    markers = []
    skip = f.get("skip")
    if skip is True:
        markers.append("q.Skip()")
    elif isinstance(skip, list):
        markers.append(f"q.Skip({', '.join(map(repr, skip))})")
    rename = f.get("rename")
    if isinstance(rename, str):
        markers.append(f"q.Rename({rename!r})")
    elif isinstance(rename, dict):
        markers += [f"q.Rename({k!r}, {n!r})" for n, k in rename.items()]
    markers += [f"q.Nested({x!r}, {n!r})" for n, x in f.get("identity", {}).items()]
    if f.get("flatten"):
        markers.append("q.Flatten()")
    if "none" in f.get("omit", []):
        markers.append("q.OmitNone()")
    if "empty" in f.get("omit", []):
        markers.append("q.OmitEmpty()")
    if f.get("set"):
        markers.append("q.AsSet()")
    if "quantize" in f:
        markers.append(f"q.Quantize({f['quantize']})")
    if "decimals" in f:
        markers.append(f"q.Decimals({f['decimals']})")
    return markers


def decl_class(name, t, fields, prefix, types, base="", opts=()):
    lines = []
    for f in fields:
        ann = decl_type(f["type"], prefix, types)
        markers = field_markers(f)
        if markers:
            ann = f"Annotated[{ann}, {', '.join(markers)}]"
        lines.append(f"    {f['name']}: {ann!r}\n")
    opts = list(opts)
    if "domain" in t:
        opts.append(f"domain={t['domain']!r}")
    if "rename_all" in t and "variants" not in t:
        opts.append(f"rename_all={t['rename_all']!r}")
    if t.get("identities") and not base:
        opts.append(f"identities={t['identities']!r}")
    if t.get("encode_as") == "list":
        opts.append('encode_as="list"')
    if t.get("transparent"):
        opts.append("transparent=True")
    deco = f"@q.digestible({', '.join(opts)})\n" if opts else ""
    head = f"class {name}({base}):\n" if base else f"class {name}:\n"
    return f"{deco}@dataclass(eq=False)\n" + head + ("".join(lines) or "    pass\n")


def union_classes(name, t, prefix, types):
    """A tagged union as a base class with @digestible's style options, and
    a subclass for each variant, named as the variant is."""
    opts = [f"style={t.get('style', 'external')!r}"]
    for o in ("tag", "content", "rename_all", "domain"):
        if o in t:
            opts.append(f"{o}={t[o]!r}")
    if t.get("encode_as") == "int":
        opts.append('encode_as="int"')
    if t.get("identities"):
        opts.append(f"identities={t['identities']!r}")
    out = [f"@q.digestible({', '.join(opts)})\nclass {name}:\n    pass\n"]
    for v in t["variants"]:
        vopts = []
        if "rename" in v:
            vopts.append(f"label={v['rename']!r}")
        if "discriminant" in v:
            vopts.append(f"label={v['discriminant']!r}")
        if "type" in v:
            vopts.append("transparent=True")
            fields = [{"name": "value", "type": v["type"]}]
        elif "types" in v:
            vopts.append('encode_as="list"')
            fields = [{"name": f"f{n}", "type": x} for n, x in enumerate(v["types"])]
        else:
            fields = v.get("fields", [])
        out.append(decl_class(v["name"], {}, fields, prefix, types, base=name, opts=vopts))
    return out


def declared(vectors):
    """The `declared` vectors (qdecl.py) as declared classes, and their tests:
    each value's digest under each identity of the root type, or, where it
    cannot be digested, that digesting it is an error; and the root type's
    exported identity under each identity, or that exporting it is an
    error. A tagged union is a class with @digestible's style, and its
    variants its subclasses; the types of an entry with one are defined in a
    class of their own, so that each variant's class has its name."""
    defs, tests, exceptions = [], [], {}
    for i, entry in enumerate(vectors["declared"]):
        types, root, name = entry["types"], entry["root"], entry["name"]
        unions = any("variants" in t for t in types.values())
        prefix = f"D{i:03}." if unions else f"D{i:03}_"
        classes = []
        for tname, t in types.items():
            if "variants" in t:
                classes += union_classes(tname if unions else f"{prefix}{tname}", t, prefix, types)
            else:
                classes.append(decl_class(tname if unions else f"{prefix}{tname}", t, t["fields"],
                                          prefix, types))
        if unions:
            body = "\n".join(c for c in classes)
            defs.append(f"class D{i:03}:\n" + "".join(f"    {line}\n" if line else "\n"
                                                         for line in body.splitlines()))
        else:
            defs += classes
        body = []
        for c in entry["cases"]:
            v = decl_value(types, {"declared": root}, c["value"], prefix)
            for ident_name, d in c["digests"].items():
                body.append(f"    assert str(q.digest({v}, {ident_name!r})) == {d!r}\n")
            for ident_name in c["errors"]:
                body.append(f"    with pytest.raises(q.QuiddityError):\n        q.digest({v}, {ident_name!r})\n")
        tests.append(f"def test_declared_{i:03}_{ident(name)}() -> None:\n" + "".join(body))
        body = []
        for ident_name, identity in entry["exports"].items():
            body.append(f"    check_export(q.identity_of({prefix}{root}, {ident_name!r}), "
                        f"{py_str(json.dumps(identity))})\n")
        for ident_name in entry["export_errors"]:
            body.append(f"    with pytest.raises(q.QuiddityError):\n"
                        f"        q.identity_of({prefix}{root}, {ident_name!r})\n")
        tests.append(f"def test_declared_{i:03}_{ident(name)}_export() -> None:\n" + "".join(body))
    return defs, tests, exceptions


def decl_type(t, prefix, types=None):
    if isinstance(t, str):
        return {"string": "str", "integer": "int", "number": "float", "bool": "bool"}[t]
    (kind, inner), = t.items()
    if kind == "list":
        return f"list[{decl_type(inner, prefix, types)}]"
    if kind == "optional":
        return f"{decl_type(inner, prefix, types)} | None"
    if kind == "map":
        return f"dict[str, {decl_type(inner, prefix, types)}]"
    return f"{prefix}{inner}"


def decl_value(types, t, v, prefix):
    """A Python value of declared type `t` for the JSON value `v`."""
    if v is None:
        return "None"
    if isinstance(t, str):
        if t == "number":
            return py_float(float(v))
        return repr(v)
    (kind, inner), = t.items()
    if kind == "list":
        return "[" + ", ".join(decl_value(types, inner, x, prefix) for x in v) + "]"
    if kind == "optional":
        return decl_value(types, inner, v, prefix)
    if kind == "map":
        return "{" + ", ".join(f"{k!r}: {decl_value(types, inner, x, prefix)}" for k, x in v.items()) + "}"
    decl = types[inner]
    if "variants" in decl:
        variant = next(x for x in decl["variants"] if x["name"] == v["variant"])
        cls = f"{prefix}{variant['name']}"
        if "type" in variant:
            return f"{cls}(value={decl_value(types, variant['type'], v['value'], prefix)})"
        if "types" in variant:
            return f"{cls}(" + ", ".join(f"f{n}={decl_value(types, x, y, prefix)}"
                                         for n, (x, y) in enumerate(zip(variant["types"], v["value"], strict=True))) + ")"
        fields = ", ".join(f"{f['name']}={decl_value(types, f['type'], v['value'].get(f['name']), prefix)}"
                           for f in variant.get("fields", []))
        return f"{cls}({fields})"
    fields = ", ".join(f"{f['name']}={decl_value(types, f['type'], v.get(f['name']), prefix)}"
                       for f in decl["fields"])
    return f"{prefix}{inner}({fields})"


def unapproved(exceptions):
    problems = [f"not approved: {k}: {exceptions[k]}" for k in exceptions if k not in APPROVED]
    problems += [f"approved, but no longer an exception: {k}" for k in APPROVED if k not in exceptions]
    return problems


def ruff(args, source):
    exe = shutil.which("ruff") or str(ROOT / "python" / ".venv" / "bin" / "ruff")
    return subprocess.run([exe, *args, "--stdin-filename", str(OUT), "-"], input=source,
                          cwd=OUT.parent.parent, capture_output=True, text=True, check=True).stdout


def run(check):
    """Writes the generated tests, or with `check` fails if they are stale;
    either way fails if an exception is not approved."""
    text, exceptions = generate()
    problems = unapproved(exceptions)
    if problems:
        sys.exit("Python's static API cannot express these vectors, and APPROVED in "
                 "test-vectors/python_static.py does not list them (or lists what no longer "
                 "applies). Decide whether each is a bug or a limit of the API:\n  "
                 + "\n  ".join(problems))
    # Imports sorted, unused ones left out, and formatted as the package's
    # other sources are, so that `ruff check` and `ruff format --check` pass.
    text = ruff(["format"], ruff(["check", "--select", "I,F401,UP034", "--fix-only", "--quiet"], text))
    if check:
        if not OUT.exists() or OUT.read_text() != text:
            sys.exit(f"{OUT} is stale: run python3 test-vectors/generate.py")
        return
    OUT.write_text(text)
    print(f"wrote {OUT.relative_to(ROOT)}: {text.count('_export() -> None')} classes exported, "
          f"{text.count('_digest() -> None')} digest tests, {text.count('_types() -> None')} "
          f"types tests, {len(exceptions)} approved exceptions")


if __name__ == "__main__":
    if "--list" in sys.argv[1:]:
        _, exc = generate()
        for k, v in exc.items():
            print(k, "=>", v)
    else:
        run("--check" in sys.argv[1:])
