"""Generate the Rust static-API harness: the identity vectors translated
into derived Rust types (history/proposal-static-vectors-2026-12-07.md).

    python3 test-vectors/rust_static.py          # rewrite the generated file
    python3 test-vectors/rust_static.py --check  # fail if it is stale

For each identity vector, each object, tagged union and union becomes a
type deriving `Quiddity`, with the attributes that say what the identity
says. Two tests per vector:

- export: the types' exported identity (spec 6.8) means what the vector's
  identity means. `ref`s are inlined in both before they are compared,
  since a derived type always exports as a named definition.
- digest: for each source the identity reads, a native Rust value is built
  by walking the source with the identity, and its derived digest MUST
  equal the vector's. The reference (qident) reads the leaves (an integer
  from "635", an instant from RFC 3339 text) and chooses union
  alternatives and variants; quantization and omission are left to the
  derive, so values off the grid are checked too.

A vector that cannot be translated, a value that cannot be built
natively, or an export that cannot be compared is listed in the generated
file with the reason, and MUST be one of the exceptions in APPROVED, each
decided to be a limit of Rust's static API rather than a bug: the generator
fails on any other, and on an approval that no longer applies, so that a
new vector Rust's derive cannot express is looked at.

`generate.py` runs this after writing the vectors.
"""

import hashlib
import json
import pathlib
import re
import struct
import subprocess
import sys

import qdecl
import qident
import qref

ROOT = pathlib.Path(__file__).resolve().parents[1]
VECTORS = ROOT / "test-vectors" / "quiddity-v1.json"
OUT = ROOT / "rust" / "tests" / "static_vectors" / "generated.rs"

I128 = (-(2**127), 2**127 - 1)

# The exceptions, each decided to be a limit of Rust's static API: by
# vector, and by source for a value.
READING_OPTION = ("export not compared: a unit or hex text is a reading option (5.5), which a "
                  "static type does not have; the digests are checked")
SERDE_NAMES = ("export not compared: Rust's export takes a field's serde name to be its key (6.8), "
               "so it cannot tell apart objects whose renames give them the same keys; the digests "
               "are checked")
EQUAL_KEYS = "value not built: map keys that become equal (2.1), which a Rust map holds once"
NUMBER = ("value not built: no Rust number type holds every number: f64 cannot hold this integer "
          "exactly, and serde_json::Number, which can, holds no NaN or infinity, which the same "
          "vector needs")
NEGATIVE_QUANTIZED = ("value not built: Duration cannot be negative, and chrono's TimeDelta, which "
                      "can, cannot be quantized")
BIG_ANY = "value not built: serde_json::Value holds no integer beyond 64 bits"
APPROVED = {
    ("export", "bytes as hex"): READING_OPTION,
    ("export", "bytes from hex forms"): READING_OPTION,
    ("export", "instant in milliseconds"): READING_OPTION,
    ("export", "instant in seconds: exact arithmetic"): READING_OPTION,
    ("export", "instant in microseconds"): READING_OPTION,
    ("export", "instant in nanoseconds"): READING_OPTION,
    ("export", "duration in seconds"): READING_OPTION,
    ("export", "duration in milliseconds"): READING_OPTION,
    ("export", "duration in nanoseconds"): READING_OPTION,
    ("export", "map with instant keys in seconds"): READING_OPTION,
    ("export", "union: null and instant in milliseconds"): READING_OPTION,
    ("export", "quantize an instant given in milliseconds"): READING_OPTION,
    ("export", "union: objects told apart by member name, not by key"): SERDE_NAMES,
    ("value", "map with integer keys", '{"1": "a", "1.0": "b"}'): EQUAL_KEYS,
    ("value", "map with integer keys", '{"1.0": "a", "1": "b"}'): EQUAL_KEYS,
    ("value", "map with bool keys", '{"true": 1, "yes": 1}'): EQUAL_KEYS,
    ("value", "map with uuid keys",
     '{"67e55044-10b1-426f-9247-bb680e5fe0c8": 1, "67E55044-10B1-426F-9247-BB680E5FE0C8": 1}'): EQUAL_KEYS,
    ("value", "number from decimal text", '"9007199254740993"'): NUMBER,
    ("value", "number from decimal text", '"18446744073709551615"'): NUMBER,
    ("value", "decimals 2: the shortest decimal, exactly", '{"x": "18446744073709551615"}'): NUMBER,
    ("value", "quantize a negative duration", '{"d": "-PT0.5S"}'): NEGATIVE_QUANTIZED,
    ("value", "quantize a negative duration", '{"d": "-PT1S"}'): NEGATIVE_QUANTIZED,
    ("value", "any normalizes numbers", "1e+300"): BIG_ANY,
    # Decided 2026-12-07: a static omit_empty leaves out null too.
    ("value", "object: omit empty on each kind of empty value",
     '{"s": "", "l": [], "t": [], "m": {}, "b": "", "o": {}, "n": 0, "z": null}'): qdecl.EMPTY_KEEPS_NULL,
    ("value", "object: omit empty on each kind of empty value",
     '{"s": "", "l": [], "t": [], "m": {}, "b": [], "o": {"p": null}, "n": 0}'): qdecl.EMPTY_KEEPS_NULL,
}

# Kinds whose values are never an empty string, list, set or map.
NEVER_EMPTY = ("null", "bool", "integer", "number", "uuid", "instant", "duration")


class Untranslatable(Exception):
    """A vector, or one of its values, that Rust's static API cannot express."""


def rust_str(s):
    """A Rust string literal."""
    out = []
    for c in s:
        o = ord(c)
        if 0xD800 <= o <= 0xDFFF:
            raise Untranslatable("a lone surrogate in a String")
        if c == '"':
            out.append('\\"')
        elif c == "\\":
            out.append("\\\\")
        elif 0x20 <= o < 0x7F:
            out.append(c)
        else:
            out.append(f"\\u{{{o:x}}}")
    return '"' + "".join(out) + '"'


def f64_lit(x):
    return f"f64::from_bits(0x{struct.unpack('>Q', struct.pack('>d', x))[0]:016x})"


class Types:
    """The Rust types of one identity, as a tree for building values."""

    def __init__(self, identity, prefix, flags=frozenset()):
        self.identity = identity
        self.flags = flags
        self.export_note = None
        self.resolving = []
        self.defs = identity.get("definitions", {})
        self.items = []
        self.named = {}  # definition name -> type node
        self.ord = set()
        self.count = 0
        self.prefix = prefix

    def fresh(self, stem):
        self.count += 1
        return f"{stem}{self.count}"

    # --- types ------------------------------------------------------------

    def ty(self, k, domain=None):
        """The type node for kind k. A node is a dict with `rust`, the type
        expression, and what building values needs."""
        if isinstance(k, str):
            prim = {
                "null": "()", "bool": "bool", "integer": "i128",
                "number": "::serde_json::Number" if "number" in self.flags else "f64",
                "string": "::std::string::String", "uuid": "::uuid::Uuid",
                "path": "::std::path::PathBuf", "any": "::serde_json::Value",
            }
            if k not in prim:
                raise Untranslatable(f"kind {k}")
            return {"t": "prim", "k": k, "rust": prim[k]}
        (name, opts), = k.items()
        if name == "bytes":
            if opts.get("text") == "hex":
                self.export_note = "OPTION: hex text is a reading option, which a static type does not have"
            return {"t": "prim", "k": "bytes", "rust": "::bytes::Bytes"}
        if name in ("instant", "duration"):
            if opts.get("unit"):
                self.export_note = f"OPTION: a unit is a reading option, which a static type does not have"
            rust = ("::std::time::SystemTime" if name == "instant"
                    else "::chrono::TimeDelta" if "duration" in self.flags else "::std::time::Duration")
            return {"t": "prim", "k": name, "rust": rust}
        if name == "list":
            inner = self.ty(opts)
            return {"t": "list", "inner": inner, "rust": f"::std::vec::Vec<{inner['rust']}>"}
        if name == "set":
            # A newtype over a Vec with encode_as = set, which keeps repeated
            # members, as a set does (2.1); a BTreeSet would drop them.
            inner = self.ty(opts)
            wrapper = self.fresh("Set")
            self.items.append(f"#[derive(Quiddity)]\n#[quiddity(transparent)]\npub struct {wrapper}("
                              f"#[quiddity(encode_as = set)] pub ::std::vec::Vec<{inner['rust']}>);")
            return {"t": "set", "inner": inner, "rust": wrapper}
        if name == "map":
            key, val = self.ty(opts["key"]), self.ty(opts["value"])
            self.ordered(key)
            return {"t": "map", "key": key, "val": val,
                    "rust": f"::std::collections::BTreeMap<{key['rust']}, {val['rust']}>"}
        if name == "tuple":
            items = [self.ty(x) for x in opts]
            return {"t": "tuple", "items": items, "rust": "(" + "".join(i["rust"] + ", " for i in items) + ")"}
        if name == "union":
            if len(opts) == 2 and "null" in opts:
                inner = self.ty(next(a for a in opts if a != "null"))
                return {"t": "option", "inner": inner, "rust": f"::std::option::Option<{inner['rust']}>"}
            return self.union(opts, domain)
        if name == "object":
            return self.struct(opts, domain)
        if name == "tagged":
            return self.tagged(opts, domain)
        if name == "ref":
            return self.ref(opts)
        raise Untranslatable(f"kind {name}")

    def ordered(self, node):
        """A generated type used as a set member or map key derives `Ord`."""
        node = node.get("inner", node) if node["t"] == "boxed" else node
        if node["t"] in ("struct", "union", "tagged"):
            self.ord.add(node["rust"])

    def recursive(self, name):
        """Whether the definition `name` refers back to itself."""
        seen, stack = set(), [self.defs[name]]
        while stack:
            k = stack.pop()
            for r in walk_kinds({"root": k}):
                if isinstance(r, dict) and "ref" in r:
                    if r["ref"] == name:
                        return True
                    if r["ref"] not in seen:
                        seen.add(r["ref"])
                        stack.append(self.defs[r["ref"]])
        return False

    def ref(self, name):
        k = self.defs[name]
        kname = k if isinstance(k, str) else next(iter(k))
        named = kname in ("object", "tagged") or (kname == "union" and not (len(k["union"]) == 2 and "null" in k["union"]))
        if not named:
            # A kind Rust names only through a newtype: inlined, unless the
            # ref leads back into itself.
            if name not in self.resolving and not self.recursive(name):
                self.resolving.append(name)
                try:
                    return self.ty(k)
                finally:
                    self.resolving.pop()
            if name not in self.named:
                node = {"t": "newtype", "rust": self.fresh("R")}
                self.named[name] = node
                inner = self.ty(k)
                node["inner"] = inner
                self.items.append(f"#[derive(Quiddity)]\n#[quiddity(transparent)]\n"
                                  f"pub struct {node['rust']}(pub {inner['rust']});")
            node = self.named[name]
            return {"t": "boxed", "inner": node, "rust": f"::std::boxed::Box<{node['rust']}>"}
        if name not in self.named:
            stem = {"object": "S", "tagged": "E", "union": "U"}[kname]
            node = {"t": "pending", "rust": self.fresh(stem)}
            self.named[name] = node
            build = {"object": self.struct, "tagged": self.tagged, "union": self.union}[kname]
            node.update(build(k[kname], None, node["rust"]))
        node = self.named[name]
        return {"t": "boxed", "inner": node, "rust": f"::std::boxed::Box<{node['rust']}>"}

    def struct(self, o, domain, name=None):
        name = name or self.fresh("S")
        node = {"t": "struct", "rust": name, "fields": [], "order": o.get("order")}
        attrs = []
        if domain:
            attrs.append(f"domain = {rust_str(domain)}")
        if "order" in o:
            attrs.append("encode_as = list")
        node["fields"], lines = self.fields(o)
        head = "#[derive(Quiddity)]\n" + (f"#[quiddity({', '.join(attrs)})]\n" if attrs else "")
        self.items.append(f"{head}pub struct {name} {{\n" + "\n".join(lines) + "\n}")
        return node

    def fields(self, o, indent="    "):
        """An object's fields as Rust fields: their nodes, and their lines."""
        names = o["order"] if "order" in o else list(o["fields"])
        nodes, lines = [], []
        for j, fname in enumerate(names):
            f = o["fields"][fname]
            fk = f["kind"]
            omit = f.get("omit", [])
            if "empty" in omit:
                inner = fk
                if isinstance(fk, dict) and "union" in fk and len(fk["union"]) == 2 and "null" in fk["union"]:
                    inner = next(a for a in fk["union"] if a != "null")
                r = qident.resolve(inner, self.defs)
                rname = r if isinstance(r, str) else next(iter(r))
                if rname in NEVER_EMPTY:
                    # Omitting a value that is never empty does nothing; Rust's
                    # derive refuses it, deliberately.
                    omit = [c for c in omit if c != "empty"]
            is_set = isinstance(fk, dict) and "set" in fk
            if is_set:
                inner = self.ty(fk["set"])
                ft = {"t": "setfield", "inner": inner, "rust": f"::std::vec::Vec<{inner['rust']}>"}
            elif (isinstance(fk, dict) and "union" in fk and len(fk["union"]) == 2 and "null" in fk["union"]
                  and isinstance(next(a for a in fk["union"] if a != "null"), dict)
                  and "set" in next(a for a in fk["union"] if a != "null")):
                # Rust's idiom for an optional set is a Vec with omit_empty,
                # which exports as null or a set, omitted when either (6.8).
                if set(omit) != {"none", "empty"}:
                    raise Untranslatable("MODEL: an optional set not omitted when null and when empty; Rust "
                                         "writes an optional set as a Vec with omit_empty")
                inner = self.ty(next(a for a in fk["union"] if a != "null")["set"])
                ft = {"t": "setfield", "inner": inner, "rust": f"::std::vec::Vec<{inner['rust']}>"}
                omit = ["empty"]
                is_set = True
            else:
                ft = self.ty(fk)
            fattrs = [f"rename = {rust_str(f.get('rename', fname))}"]
            if "none" in omit:
                fattrs.append("omit_none")
            if "empty" in omit:
                fattrs.append("omit_empty")
            if "quantize" in f:
                if "duration" in self.flags and "duration" in json.dumps(fk):
                    raise Untranslatable("GAP: quantize does not apply to chrono's TimeDelta")
                fattrs.append(f"quantize = {f['quantize']}")
            if "decimals" in f:
                if "number" in self.flags:
                    raise Untranslatable("GAP: decimals does not apply to serde_json::Number")
                fattrs.append(f"decimals = {f['decimals']}")
            if is_set:
                fattrs.append("encode_as = set")
            ident = f"f{j}"
            nodes.append({"ident": ident, "name": fname, "ty": ft})
            vis = "pub " if indent == "    " else ""
            lines.append(f"{indent}#[quiddity({', '.join(fattrs)})]\n{indent}{vis}{ident}: {ft['rust']},")
        return nodes, lines

    def union(self, alts, domain, name=None):
        name = name or self.fresh("U")
        node = {"t": "union", "rust": name, "alts": alts, "variants": []}
        attrs = ["untagged"] + ([f"domain = {rust_str(domain)}"] if domain else [])
        lines = []
        for j, a in enumerate(alts):
            if a == "null":
                lines.append(f"    V{j},")
                node["variants"].append({"ident": f"V{j}", "ty": None})
            else:
                t = self.ty(a)
                lines.append(f"    V{j}({t['rust']}),")
                node["variants"].append({"ident": f"V{j}", "ty": t})
        self.items.append(f"#[derive(Quiddity)]\n#[quiddity({', '.join(attrs)})]\npub enum {name} {{\n"
                          + "\n".join(lines) + "\n}")
        return node

    def tagged(self, t, domain, name=None):
        name = name or self.fresh("E")
        style = t.get("style", "external")
        as_int = t.get("encode_as") == "int"
        node = {"t": "tagged", "rust": name, "variants": {}}
        attrs = []
        if style in ("internal", "adjacent"):
            attrs.append(f"tag = {rust_str(t['tag'])}")
        if style == "adjacent":
            attrs.append(f"content = {rust_str(t['content'])}")
        if as_int:
            attrs.append("encode_as = int")
        if domain:
            attrs.append(f"domain = {rust_str(domain)}")
        lines = []
        repr_needed = as_int
        labels = [var.get("rename", vname) for vname, var in t["variants"].items()]
        if as_int and len(set(labels)) != len(labels):
            raise Untranslatable("GAP: Rust's derive rejects variants with the same name under encode_as = int, "
                                 "whose labels are their discriminants (spec 5.8)")
        for j, (vname, var) in enumerate(t["variants"].items()):
            vattrs = [f"rename = {rust_str(var.get('rename', vname))}"]
            disc = f" = {var['discriminant']}" if as_int else ""
            if "kind" in var and style == "internal":
                # Rust's derive takes struct variants, not a newtype of a struct.
                o = qident.resolve(var["kind"], self.defs)["object"]
                fnodes, flines = self.fields(o, indent="        ")
                vt = {"t": "variantstruct", "fields": fnodes, "object": o}
                lines.append(f"    #[quiddity({', '.join(vattrs)})]\n    V{j} {{\n" + "\n".join(flines) + f"\n    }}{disc},")
            elif "kind" in var:
                vt = self.ty(var["kind"])
                lines.append(f"    #[quiddity({', '.join(vattrs)})]\n    V{j}({vt['rust']}){disc},")
            else:
                vt = None
                lines.append(f"    #[quiddity({', '.join(vattrs)})]\n    V{j}{disc},")
            node["variants"][vname] = {"ident": f"V{j}", "ty": vt}
        head = "#[derive(Quiddity)]\n"
        if repr_needed:
            head += "#[repr(i128)]\n"
        head += f"#[quiddity({', '.join(attrs)})]\n" if attrs else ""
        self.items.append(f"{head}pub enum {name} {{\n" + "\n".join(lines) + "\n}")
        return node

    # --- values -----------------------------------------------------------

    def value(self, node, k, s):
        """A Rust expression of type `node`, for source `s` read with kind `k`."""
        t = node["t"]
        if t == "boxed":
            inner_k = self.defs[k["ref"]] if isinstance(k, dict) and "ref" in k else k
            return f"::std::boxed::Box::new({self.value(node['inner'], inner_k, s)})"
        if isinstance(k, dict) and "ref" in k:
            return self.value(node, self.defs[k["ref"]], s)
        if t == "prim":
            return self.leaf(node["k"], qident.apply_kind(k, s, self.defs))
        if t == "newtype":
            return f"{node['rust']}({self.value(node['inner'], k, s)})"
        if t == "rootwrap":
            return f"{node['rust']}({self.value(node['inner'], k, s)})"
        if t == "option":
            if s is None:
                return "None"
            inner = next(a for a in k["union"] if a != "null") if isinstance(k, dict) and "union" in k else k
            return f"Some({self.value(node['inner'], inner, s)})"
        if t in ("list", "setfield"):
            if s is None:
                return "::std::vec![]"
            if "union" in k:
                k = next(a for a in k["union"] if a != "null")
            ik = k["list"] if "list" in k else k["set"]
            return "::std::vec![" + ", ".join(self.value(node["inner"], ik, x) for x in s) + "]"
        if t == "set":
            items = [self.value(node["inner"], k["set"], x) for x in s]
            return f"{node['rust']}(::std::vec![" + ", ".join(items) + "])"
        if t == "map":
            keys = [qident.apply_kind(k["map"]["key"], key, self.defs) for key in s]
            if len(set(map(repr, keys))) != len(keys):
                raise Untranslatable("map keys that become equal, which a BTreeMap holds once")
            pairs = [f"({self.value(node['key'], k['map']['key'], key)}, {self.value(node['val'], k['map']['value'], x)})"
                     for key, x in s.items()]
            return "::std::collections::BTreeMap::from([" + ", ".join(pairs) + "])"
        if t == "tuple":
            return "(" + "".join(self.value(n, kk, x) + ", " for n, kk, x in zip(node["items"], k["tuple"], s)) + ")"
        if t == "struct":
            o = k["object"]
            parts = []
            for f in node["fields"]:
                fk = o["fields"][f["name"]]["kind"]
                parts.append(f"{f['ident']}: {self.value(f['ty'], fk, s.get(f['name']))}")
            return f"{node['rust']} {{ " + ", ".join(parts) + " }"
        if t == "union":
            a = self.pick(k, s)
            j = node["alts"].index(a)
            v = node["variants"][j]
            if v["ty"] is None:
                return f"{node['rust']}::{v['ident']}"
            return f"{node['rust']}::{v['ident']}({self.value(v['ty'], a, s)})"
        if t == "tagged":
            tk = k["tagged"]
            style = tk.get("style", "external")
            if style == "external":
                if isinstance(s, str):
                    vname, x = s, None
                else:
                    (vname, x), = s.items()
            else:
                vname = s[tk["tag"]]
                x = {m: y for m, y in s.items() if m != tk["tag"]} if style == "internal" else s.get(tk.get("content"))
            v = node["variants"][vname]
            if v["ty"] is None:
                return f"{node['rust']}::{v['ident']}"
            if v["ty"]["t"] == "variantstruct":
                o = v["ty"]["object"]
                parts = [f"{f['ident']}: {self.value(f['ty'], o['fields'][f['name']]['kind'], x.get(f['name']))}"
                         for f in v["ty"]["fields"]]
                return f"{node['rust']}::{v['ident']} {{ " + ", ".join(parts) + " }"
            return f"{node['rust']}::{v['ident']}({self.value(v['ty'], tk['variants'][vname]['kind'], x)})"
        raise Untranslatable(f"a value of {t}")

    def pick(self, k, s):
        """The union alternative the reference reads `s` with."""
        alts = k["union"]
        t = qident.source_type(s)
        objs = [a for a in alts if isinstance(qident.resolve(a, self.defs), dict)
                and "object" in qident.resolve(a, self.defs)]
        if t == "object" and len(objs) > 1:
            for a in objs:
                if qident.fits(qident.resolve(a, self.defs)["object"], s, self.defs):
                    return a
            for a in alts:
                if "object" in qident.claims(a, self.defs)[1]:
                    return a
        for pick in (0, 1):
            for a in alts:
                if t in qident.claims(a, self.defs)[pick]:
                    return a
        raise Untranslatable("no alternative")

    def leaf(self, kind, v):
        if kind == "null":
            return "()"
        if kind == "bool":
            return "true" if v else "false"
        if kind == "integer":
            if not I128[0] <= v <= I128[1]:
                raise Untranslatable("an integer beyond i128")
            return f"{v}i128"
        if kind == "number":
            if "number" in self.flags:
                if isinstance(v, int):
                    return f"::serde_json::Number::from({v}{'i64' if v < 0 else 'u64'})"
                if v != v or v in (float("inf"), float("-inf")):
                    raise Untranslatable("NaN or an infinity in a serde_json::Number, which holds neither")
                return f"::serde_json::Number::from_f64({f64_lit(v)}).unwrap()"
            if isinstance(v, int):
                if float(v) != v or int(float(v)) != v:
                    raise Untranslatable("a number kind's integer that f64 cannot hold")
                return f64_lit(float(v))
            return f64_lit(v)
        if kind == "string":
            return f"::std::string::String::from({rust_str(v)})"
        if kind == "uuid":
            return f"::uuid::Uuid::parse_str({rust_str(v)}).unwrap()"
        if kind == "path":
            b = qref.wtf8(v) if isinstance(v, str) else v
            return ("::std::path::PathBuf::from(<::std::ffi::OsString as ::std::os::unix::ffi::OsStringExt>"
                    f"::from_vec(::std::vec![{''.join(f'{x}u8, ' for x in b)}]))")
        if kind == "bytes":
            return f"::bytes::Bytes::from_static(&[{''.join(f'{x}u8, ' for x in v)}])"
        if kind == "instant":
            sec, ns = divmod(abs(v), 10**9)
            op = "+" if v >= 0 else "-"
            return f"(::std::time::UNIX_EPOCH {op} ::std::time::Duration::new({sec}, {ns}))"
        if kind == "duration":
            sec, ns = divmod(v, 10**9)
            if "duration" in self.flags:
                return f"::chrono::TimeDelta::new({sec}, {ns}).unwrap()"
            if v < 0:
                raise Untranslatable("a negative duration, which Duration cannot hold")
            return f"::std::time::Duration::new({sec}, {ns})"
        if kind == "any":
            return f"::serde_json::from_str::<::serde_json::Value>({rust_str(any_json(v))}).unwrap()"
        raise Untranslatable(f"a {kind} value")


def translate(identity, case, flags):
    """The types for an identity, and the values for its cases."""
    types = Types(identity, "", flags)
    root = types.ty(identity["root"], identity.get("domain"))
    if identity.get("domain") and root["t"] not in ("struct", "union", "tagged"):
        # A newtype carries the domain of a root Rust does not name.
        wrap = {"t": "rootwrap", "inner": root, "rust": types.fresh("Root")}
        types.items.append(f"#[derive(Quiddity)]\n#[quiddity(transparent, domain = {rust_str(identity['domain'])})]\n"
                           f"pub struct {wrap['rust']}(pub {root['rust']});")
        root = wrap
    values, skipped = [], []
    for c in case["cases"]:
        if c.get("error"):
            continue
        try:
            source = qident.parse_json(json.dumps(c["source"]))
            if qdecl.keeps_null(identity, source, c["digest"]):
                raise Untranslatable(qdecl.EMPTY_KEEPS_NULL)
            expr = types.value(root, identity["root"], source)
            values.append((json.dumps(c["source"]), expr, c["digest"]))
        except Untranslatable as e:
            skipped.append((json.dumps(c["source"]), str(e)))
    return types, root, values, skipped


def walk_kinds(identity):
    """Every kind in an identity, its definitions' included."""
    stack = [identity["root"], *identity.get("definitions", {}).values()]
    while stack:
        k = stack.pop()
        yield k
        if isinstance(k, dict):
            (name, opts), = k.items()
            if name in ("list", "set"):
                stack.append(opts)
            elif name == "map":
                stack += [opts["key"], opts["value"]]
            elif name in ("tuple", "union"):
                stack += opts
            elif name == "object":
                stack += [f["kind"] for f in opts["fields"].values()]
            elif name == "tagged":
                stack += [v["kind"] for v in opts["variants"].values() if "kind" in v]


def any_json(v):
    """A data-model value under `any` as JSON text for a serde_json::Value."""
    if v is None or isinstance(v, bool) or isinstance(v, str):
        if isinstance(v, str) and any(0xD800 <= ord(c) <= 0xDFFF for c in v):
            raise Untranslatable("a lone surrogate in a serde_json::Value")
        return json.dumps(v)
    if isinstance(v, int):
        if not -(2**63) <= v <= 2**64 - 1:
            raise Untranslatable("an integer beyond 64 bits in a serde_json::Value")
        return str(v)
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            raise Untranslatable("NaN or an infinity in a serde_json::Value")
        return repr(v)
    if isinstance(v, list):
        return "[" + ",".join(any_json(x) for x in v) + "]"
    if isinstance(v, qref.Map):
        keys = [k for k, _ in v.entries]
        if not all(isinstance(k, str) for k in keys) or len(set(keys)) != len(keys):
            raise Untranslatable("a map a serde_json::Value cannot hold")
        return "{" + ",".join(json.dumps(k) + ":" + any_json(x) for k, x in v.entries) + "}"
    raise Untranslatable(f"a {type(v).__name__} in a serde_json::Value")


def ident(name):
    return re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_").lower()


def generate():
    vectors = json.loads(VECTORS.read_text())
    out = ["// Generated by test-vectors/rust_static.py from quiddity-v1.json. Do not edit.",
           "#![allow(dead_code, clippy::all, unused_parens)]",
           "",
           "use quiddity::Quiddity;",
           "use crate::{check_digest, check_export};",
           "",
           "/// The SHA-256 of the vector file these tests were generated from.",
           f"pub(crate) const VECTORS_SHA256: &str = \"{hashlib.sha256(VECTORS.read_bytes()).hexdigest()}\";",
           ""]
    report = []
    exceptions = {}
    seen = set()
    for i, case in enumerate(vectors["identities"]):
        name = case["name"]
        fn = f"v{i:03}_{ident(name)}"[:80]
        while fn in seen:
            fn += "_"
        seen.add(fn)
        identity = qident.load(case["identity"])
        # The Rust types for numbers and durations that build the most values:
        # f64 or serde_json::Number, Duration or chrono's TimeDelta.
        best, first_error = None, None
        for flags in (frozenset(), frozenset({"number"}), frozenset({"duration"}),
                      frozenset({"number", "duration"})):
            try:
                r = translate(identity, case, flags)
            except Untranslatable as e:
                first_error = first_error or e
                continue
            if best is None or len(r[2]) > len(best[2]):
                best = r
        if best is None:
            report.append(f"// {name}: not translated: {first_error}")
            exceptions[("vector", name)] = str(first_error)
            continue
        types, root, values, skipped = best
        export_note = None
        for k in walk_kinds(identity):
            if isinstance(k, dict) and "union" in k:
                objs = [qident.resolve(a, identity.get("definitions", {})) for a in k["union"]]
                objs = [o["object"] for o in objs if isinstance(o, dict) and "object" in o]
                renamed = [o for o in objs if any(f.get("rename", n) != n for n, f in o["fields"].items())]
                if len(objs) > 1 and renamed:
                    export_note = ("MODEL: Rust's export takes a field's serde name to be its key (6.8), so it "
                                   "cannot tell apart objects whose renames give them the same keys")
        for source, reason in skipped:
            report.append(f"// {name}: value not built: {source[:60]}: {reason}")
            exceptions[("value", name, source)] = reason
        out.append(f"/// {name}")
        out.append(f"mod {fn} {{\n    use super::*;\n")
        for item in types.items:
            m = re.search(r"pub (?:struct|enum) (\w+)", item)
            if m and m.group(1) in types.ord:
                item = item.replace("#[derive(Quiddity)]", "#[derive(Quiddity, PartialEq, Eq, PartialOrd, Ord)]", 1)
            out.append("    " + item.replace("\n", "\n    ") + "\n")
        out.append(f"    pub type Root = {root['rust']};\n")
        export_note = export_note or types.export_note
        if export_note:
            report.append(f"// {name}: export not compared: {export_note}")
            exceptions[("export", name)] = export_note
        else:
            out.append("    #[test]")
            out.append("    fn export() {")
            out.append(f"        check_export::<Root>({rust_str(json.dumps(case['identity']))});")
            out.append("    }\n")
        out.append("    #[test]")
        out.append("    fn digest() {")
        out.append("        let cases: ::std::vec::Vec<(&str, Root, &str)> = ::std::vec![")
        for src, expr, d in values:
            out.append(f"            ({rust_str(src)}, {expr}, {rust_str(d)}),")
        out.append("        ];")
        out.append("        check_digest(cases);")
        out.append("    }\n}\n")
    out += declared_tests(vectors)
    out.append("// Not translated, or not built natively:")
    out.extend(report)
    return "\n".join(out) + "\n", exceptions


def camel(name):
    return "".join(p[:1].upper() + p[1:] for p in name.split("_"))


def declared_tests(vectors):
    """The `declared` vectors (qdecl.py) as derived types: a marker type for
    each named identity, a struct for each declared type, with attributes
    scoped to identities, and tests of each value's digest under each
    identity of the root type, or, where it cannot be digested, that
    digesting it panics; and of the root type's exported identity under
    each identity, or that exporting it fails."""
    out = []
    for i, entry in enumerate(vectors["declared"]):
        types, root = entry["types"], entry["root"]
        names = sorted({n for t in types.values() for n in t.get("identities", [])})
        items = [f"#[derive(IdentityMarker)]\npub struct {camel(n)};" for n in names]
        for tname, t in types.items():
            attrs = []
            if t.get("identities"):
                attrs.append(f"identities({', '.join(camel(n) for n in t['identities'])})")
            if "rename_all" in t:
                attrs.append(f"rename_all = {rust_str(t['rename_all'])}")
            if "domain" in t:
                attrs.append(f"domain = {rust_str(t['domain'])}")
            if t.get("encode_as"):
                attrs.append(f"encode_as = {t['encode_as']}")
            if t.get("transparent"):
                attrs.append("transparent")
            style = t.get("style")
            if style == "untagged":
                attrs.append("untagged")
            elif style:
                attrs.append(f"tag = {rust_str(t['tag'])}")
                if "content" in t:
                    attrs.append(f"content = {rust_str(t['content'])}")
            head = "#[derive(Quiddity)]\n" + (f"#[quiddity({', '.join(attrs)})]\n" if attrs else "")
            if "variants" in t:
                repr_ = "#[repr(i64)]\n" if any("discriminant" in v for v in t["variants"]) else ""
                variants = []
                for v in t["variants"]:
                    va = f"    #[quiddity(rename = {rust_str(v['rename'])})]\n" if "rename" in v else ""
                    d = f" = {v['discriminant']}" if "discriminant" in v else ""
                    if "fields" in v:
                        body = " { " + " ".join(decl_field(f) for f in v["fields"]) + " }"
                    elif "type" in v:
                        body = f"({decl_type(v['type'])})"
                    elif "types" in v:
                        body = "(" + ", ".join(decl_type(x) for x in v["types"]) + ")"
                    else:
                        body = ""
                    variants.append(f"{va}    {v['name']}{body}{d},")
                items.append(head + repr_ + f"pub enum {tname} {{\n" + "\n".join(variants) + "\n}")
            else:
                lines = ["    " + decl_field(f, pub=True) for f in t["fields"]]
                items.append(head + f"pub struct {tname} {{\n" + "\n".join(lines) + "\n}")
        tests = []
        def marker(ident_name):
            return "Primary" if ident_name == "primary" else camel(ident_name)

        for c in entry["cases"]:
            v = decl_value(types, {"declared": root}, c["value"])
            for ident_name, d in c["digests"].items():
                tests.append(f"    assert_eq!(({v}).quiddity_as::<{marker(ident_name)}>().to_string(), "
                             f"{rust_str(d)}, \"{{}} under {ident_name}\", {rust_str(json.dumps(c['value']))});")
            for ident_name in c["errors"]:
                tests.append(f"    let value = {v};\n"
                             "    assert!(::std::panic::catch_unwind(|| "
                             f"value.quiddity_as::<{marker(ident_name)}>()).is_err(), "
                             f"\"{{}} under {ident_name} must fail\", {rust_str(json.dumps(c['value']))});")
        exports = []
        for ident_name, identity in entry["exports"].items():
            exports.append(f"    crate::check_export_under::<{root}, {marker(ident_name)}>("
                           f"{rust_str(json.dumps(identity))});")
        for ident_name in entry["export_errors"]:
            exports.append(f"    crate::check_no_export_under::<{root}, {marker(ident_name)}>();")
        fn = f"d{i:03}_{ident(entry['name'])}"[:80]
        out.append(f"/// Declared: {entry['name']}")
        out.append(f"mod {fn} {{\n    use super::*;\n    #[allow(unused_imports)]\n"
                   "    use quiddity::{IdentityMarker, Primary, QuiddityExt};\n")
        for item in items:
            out.append("    " + item.replace("\n", "\n    ") + "\n")
        out.append("    #[test]\n    fn digests() {")
        out += ["    " + t for t in tests]
        out.append("    }\n")
        out.append("    #[test]\n    fn export() {")
        out += ["    " + t for t in exports]
        out.append("    }\n}\n")
    return out


def decl_field(f, pub=False):
    """A field of a declared type, with its attributes."""
    fa = []
    skip = f.get("skip")
    if skip is True:
        fa.append("skip")
    elif skip:
        fa.append(f"skip({', '.join(camel(n) for n in skip)})")
    rename = f.get("rename")
    if isinstance(rename, str):
        fa.append(f"rename = {rust_str(rename)}")
    elif rename:
        fa += [f"rename({camel(n)}) = {rust_str(r)}" for n, r in rename.items()]
    for n, nested in f.get("identity", {}).items():
        fa.append(f"identity({camel(n)}) = {camel(nested)}")
    if f.get("flatten"):
        fa.append("flatten")
    if "none" in f.get("omit", []):
        fa.append("omit_none")
    if "empty" in f.get("omit", []):
        fa.append("omit_empty")
    if f.get("set"):
        fa.append("encode_as = set")
    for o in ("quantize", "decimals"):
        if o in f:
            fa.append(f"{o} = {f[o]}")
    return ((f"#[quiddity({', '.join(fa)})] " if fa else "")
            + ("pub " if pub else "") + f"{f['name']}: {decl_type(f['type'])},")


def decl_type(t):
    if isinstance(t, str):
        return {"string": "::std::string::String", "integer": "i64", "number": "f64", "bool": "bool"}[t]
    (kind, inner), = t.items()
    if kind == "declared":
        return inner
    return {"list": "::std::vec::Vec<{}>", "optional": "::std::option::Option<{}>",
            "map": "::std::collections::BTreeMap<::std::string::String, {}>"}[kind].format(decl_type(inner))


def decl_value(types, t, v):
    """A Rust expression of declared type `t` for the JSON value `v`."""
    if isinstance(t, str):
        if t == "string":
            return f"::std::string::String::from({rust_str(v)})"
        if t == "number":
            return f64_lit(float(v))
        return json.dumps(v)
    (kind, inner), = t.items()
    if kind == "list":
        return "::std::vec![" + ", ".join(decl_value(types, inner, x) for x in v) + "]"
    if kind == "optional":
        return "None" if v is None else f"Some({decl_value(types, inner, v)})"
    if kind == "map":
        return ("::std::collections::BTreeMap::from([" + ", ".join(
            f"(::std::string::String::from({rust_str(k)}), {decl_value(types, inner, x)})" for k, x in v.items()) + "])")
    t = types[inner]
    if "variants" in t:
        variant = next(x for x in t["variants"] if x["name"] == v["variant"])
        path = f"{inner}::{variant['name']}"
        if "fields" in variant:
            fields = ", ".join(f"{f['name']}: {decl_value(types, f['type'], v['value'].get(f['name']))}"
                               for f in variant["fields"])
            return f"{path} {{ {fields} }}"
        if "type" in variant:
            return f"{path}({decl_value(types, variant['type'], v['value'])})"
        if "types" in variant:
            return f"{path}(" + ", ".join(decl_value(types, x, y)
                                          for x, y in zip(variant["types"], v["value"], strict=True)) + ")"
        return path
    fields = ", ".join(f"{f['name']}: {decl_value(types, f['type'], v.get(f['name']))}" for f in t["fields"])
    return f"{inner} {{ {fields} }}"


def unapproved(exceptions):
    """What is wrong with the exceptions: those not approved, and approvals
    that no longer apply."""
    problems = [f"not approved: {k}: {exceptions[k]}" for k in exceptions if k not in APPROVED]
    problems += [f"approved, but no longer an exception: {k}" for k in APPROVED if k not in exceptions]
    return problems


def run(check):
    """Writes the generated tests, or with `check` fails if they are stale;
    either way fails if an exception is not approved."""
    source, exceptions = generate()
    problems = unapproved(exceptions)
    if problems:
        sys.exit("Rust's static API cannot express these vectors, and APPROVED in "
                 "test-vectors/rust_static.py does not list them (or lists what no longer "
                 "applies). Decide whether each is a bug or a limit of the API:\n  "
                 + "\n  ".join(problems))
    # Formatted as the workspace's other sources are, so `cargo fmt --check`
    # passes.
    text = subprocess.run(["rustfmt", "--edition", "2024", "--emit", "stdout"], input=source,
                          capture_output=True, text=True, check=True).stdout
    if check:
        if not OUT.exists() or OUT.read_text() != text:
            sys.exit(f"{OUT} is stale: run python3 test-vectors/generate.py")
        return
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text)
    n = text.count("fn export() {")
    print(f"wrote {OUT.relative_to(ROOT)}: {text.count('mod v')} identities translated, {n} with "
          f"exports compared, {len(exceptions)} approved exceptions")


if __name__ == "__main__":
    run("--check" in sys.argv[1:])
