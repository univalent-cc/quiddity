"""Generate the Elixir static-API harness: the identity vectors translated
into structs deriving Quiddity.Digester
(history/proposal-static-vectors-2026-12-07.md).

    python3 test-vectors/elixir_static.py          # rewrite the generated file
    python3 test-vectors/elixir_static.py --check  # fail if it is stale

`generate.py` runs this after writing the vectors.

For each identity vector whose root is an object, the object becomes a
struct deriving Quiddity.Digester, with the options that say what the
identity says; so does each object that is directly a field's kind. Every
other field's kind is declared with `kind:`, as the identity of the field's
kind, read from the vector. Two tests per vector:

- export: the struct's exported identity (`Quiddity.identity/2`) means what
  the vector's identity means. `ref`s are inlined in both before they are
  compared, and fields named by their keys, as the export names them.
- digest: for each source the identity reads, a native Elixir value is built
  by walking the source with the identity, and its digest through the
  struct (`Quiddity.digest!/1`) MUST equal the vector's. The reference
  (qident) reads each field's value (an integer from "635", an instant from
  RFC 3339 text), as a `DateTime` for an instant and a `Duration` for a
  duration; quantization and omission are left to the derive, so values off
  the grid are checked too. A field's `kind:` is used only for export: the
  derive digests values as they are.

A vector whose root is not an object has no declaration: the native value is
digested as a term, under the vector's domain if it has one.

A vector that cannot be translated, a value that cannot be built natively,
or an export that cannot be compared MUST be one of the exceptions in
APPROVED, each decided to be a limit of the derive rather than a bug: the
generator fails on any other, and on an approval that no longer applies.
"""

import hashlib
import json
import math
import pathlib
import re
import struct
import subprocess
import sys
import textwrap

import qdecl
import qident
import qref

ROOT = pathlib.Path(__file__).resolve().parents[1]
VECTORS = ROOT / "test-vectors" / "quiddity-v1.json"
OUT = ROOT / "elixir" / "quiddity" / "test" / "static_vectors_test.exs"
# The structs, compiled with the test support files, so that their typespecs
# can be read (Code.Typespec reads them from the compiled modules).
STRUCTS_OUT = ROOT / "elixir" / "quiddity" / "test" / "support" / "static_vectors_structs.ex"
TEST_MODULE = "Quiddity.StaticVectorsTest"
# The structs are defined outside the test module, so that `Quiddity` keeps
# naming the library inside them.
STRUCTS = "StaticVectors"

# The exceptions, each decided to be a limit of Elixir's static API: by
# vector, and for values by vector and reason.
NS_INSTANT = "an instant with nanoseconds, which a DateTime does not hold"
NS_DURATION = "a duration with nanoseconds, which a Duration does not hold"
NO_NAN = "NaN or an infinity, which the BEAM has no float for"
SET_REPEATS = "repeated set members, which a MapSet holds once"
EQUAL_KEYS = "map keys that are equal, which an Elixir map holds once"
APPROVED = {
    # DateTime and Duration hold microseconds.
    ("values", "instant: RFC 3339 edges", NS_INSTANT): "",
    ("values", "instant in seconds: exact arithmetic", NS_INSTANT): "",
    ("values", "instant in microseconds", NS_INSTANT): "",
    ("values", "instant in nanoseconds", NS_INSTANT): "",
    ("values", "quantize an instant", NS_INSTANT): "",
    ("values", "duration: ISO 8601 edges", NS_DURATION): "",
    ("values", "duration in milliseconds", NS_DURATION): "",
    ("values", "duration in nanoseconds", NS_DURATION): "",
    ("values", "quantize a negative duration", NS_DURATION): "",
    # The BEAM has no float for NaN or the infinities.
    ("values", "number", NO_NAN): "",
    ("values", "number from decimal text", NO_NAN): "",
    ("values", "quantize to decimals", NO_NAN): "",
    # A MapSet holds a member once, and a map a key (2.1).
    ("values", "list, set and tuple", SET_REPEATS): "",
    ("values", "set of integers sorts by encoding", SET_REPEATS): "",
    ("values", "set of strings: canonical order, duplicates kept", SET_REPEATS): "",
    ("values", "map with integer keys", EQUAL_KEYS): "",
    ("values", "map with bool keys", EQUAL_KEYS): "",
    ("values", "map with uuid keys", EQUAL_KEYS): "",
    # Decided 2026-12-07: a static omit_empty leaves out null too.
    ("values", "object: omit empty on each kind of empty value", qdecl.EMPTY_KEEPS_NULL): "",
}


class Untranslatable(Exception):
    """A vector, or one of its values, that Elixir's static API cannot express."""


def ex_int(n):
    """An integer literal, its digits grouped by underscores as credo asks;
    one too long for a line is read from its text, which may be."""
    if abs(n) <= 9999:
        return str(n)
    if len(str(n)) > 80:
        return f'String.to_integer("{n}")'
    return f"{n:_}"


def ex_str(s, sigil=True):
    """An Elixir string literal, or a binary for bytes that are not UTF-8.
    Text with many quotes, such as JSON, is written as a ~S sigil (which
    takes its text as written) where one can hold it, as credo asks."""
    b = qref.wtf8(s) if isinstance(s, str) else s
    try:
        text = b.decode("utf-8")
    except UnicodeDecodeError:
        return "<<" + ", ".join(str(x) for x in b) + ">>"
    if sigil and text.count('"') > 3 and all(0x20 <= ord(c) < 0x7F for c in text) \
            and not text.endswith("\\"):
        for open_, close in (("|", "|"), ("/", "/"), ("'", "'"), ("<", ">"), ("(", ")")):
            if close not in text and open_ not in text:
                return f"~S{open_}{text}{close}"
    out = []
    for c in text:
        o = ord(c)
        if c in '"\\#':
            out.append("\\" + c)
        elif 0x20 <= o < 0x7F:
            out.append(c)
        else:
            out.append(f"\\u{{{o:X}}}")
    return '"' + "".join(out) + '"'


def ex_key(name):
    """A struct field's name as a key in a typespec's struct."""
    if re.fullmatch(r"[a-z_][A-Za-z0-9_]*[!?]?", name):
        return f"{name}:"
    return f"{ex_str(name, sigil=False)}:"


def ex_atom(name):
    if re.fullmatch(r"[a-z_][A-Za-z0-9_]*[!?]?", name):
        return ":" + name
    return ":" + ex_str(name, sigil=False)


def ex_float(x):
    if math.isnan(x) or math.isinf(x):
        raise Untranslatable("NaN or an infinity, which the BEAM has no float for")
    return f"f(0x{struct.unpack('>Q', struct.pack('>d', x))[0]:016x})"


def term(v):
    """A data-model value (qref's) as an Elixir term that digests as it."""
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return ex_int(v)
    if isinstance(v, float):
        return ex_float(v)
    if isinstance(v, (str, bytes)):
        return ex_str(v)
    if isinstance(v, list):
        return "[" + ", ".join(term(x) for x in v) + "]"
    if isinstance(v, qref.Set):
        reprs = [repr(qref.enc(x)) for x in v.items]
        if len(set(reprs)) != len(reprs):
            raise Untranslatable("repeated set members, which a MapSet holds once")
        return "MapSet.new([" + ", ".join(term(x) for x in v.items) + "])"
    if isinstance(v, (qref.Map, dict)):
        entries = qref.entries(v)
        keys = [repr(qref.enc(k)) for k, _ in entries]
        if len(set(keys)) != len(keys):
            raise Untranslatable("map keys that are equal, which an Elixir map holds once")
        return "%{" + ", ".join(f"{term(k)} => {term(x)}" for k, x in entries) + "}"
    raise Untranslatable(f"a {type(v).__name__}")


class Types:
    """The structs of one identity."""

    def __init__(self, identity, prefix):
        self.identity = identity
        self.defs = identity.get("definitions", {})
        self.prefix = prefix
        self.items = []
        self.count = 0
        self.modules = {}
        self.fields = {}

    def resolve(self, k):
        return qident.resolve(k, self.defs)

    def is_object(self, k):
        r = self.resolve(k)
        return isinstance(r, dict) and "object" in r

    def kind_identity(self, k):
        """The kind as an Elixir kind term, as a user writes one for `kind:`:
        a `ref` as a nested identity read from its JSON form, since a kind
        term names no definitions."""
        if isinstance(k, str):
            return ":" + k
        (name, opts), = k.items()
        if name == "ref":
            doc = {"root": k, "definitions": self.defs}
            return f"Quiddity.Identity.from_json!({ex_str(json.dumps(doc, sort_keys=True))})"
        if name in ("bytes", "instant", "duration"):
            if not opts:
                return ":" + name
            (o, v), = opts.items()
            return f"{{:{name}, {o}: :{v}}}"
        if name in ("list", "set"):
            return f"{{:{name}, {self.kind_identity(opts)}}}"
        if name == "map":
            return f"{{:map, {self.kind_identity(opts['key'])}, {self.kind_identity(opts['value'])}}}"
        if name == "tuple":
            return "{:tuple, [" + ", ".join(self.kind_identity(x) for x in opts) + "]}"
        if name == "union":
            if len(opts) == 2 and "null" in opts:
                return f"{{:optional, {self.kind_identity(next(a for a in opts if a != 'null'))}}}"
            return "{:union, [" + ", ".join(self.kind_identity(x) for x in opts) + "]}"
        if name == "object":
            names = opts.get("order", list(opts["fields"]))
            fields = []
            for fname in names:
                f = opts["fields"][fname]
                fo = []
                if "rename" in f:
                    fo.append(f"rename: {ex_str(f['rename'])}")
                if f.get("omit"):
                    fo.append("omit: [" + ", ".join(":" + c for c in f["omit"]) + "]")
                for o in ("quantize", "decimals"):
                    if o in f:
                        fo.append(f"{o}: {ex_int(f[o])}")
                fk = self.kind_identity(f["kind"])
                fields.append(f"{{{ex_str(fname)}, " + (f"Quiddity.Identity.field({fk}, {', '.join(fo)})" if fo else fk) + "}")
            as_list = ", as_list: true" if "order" in opts else ""
            return "{:object, [" + ", ".join(fields) + "]" + as_list + "}"
        if name == "tagged":
            variants = []
            for vname, var in opts["variants"].items():
                vo = [f"{o}: {ex_str(var[o]) if o == 'rename' else var[o]}"
                      for o in ("rename", "discriminant") if o in var]
                vk = self.kind_identity(var["kind"]) if "kind" in var else "nil"
                variants.append(f"{ex_str(vname)} => Quiddity.Identity.variant({vk}{''.join(', ' + x for x in vo)})")
            topts = [f"style: :{opts['style']}"] if "style" in opts else []
            topts += [f"{o}: {ex_str(opts[o])}" for o in ("tag", "content") if o in opts]
            if opts.get("encode_as") == "int":
                topts.append("encode_as: :int")
            return "{:tagged, %{" + ", ".join(variants) + "}, [" + ", ".join(topts) + "]}"
        raise Untranslatable(f"kind {name}")

    def struct(self, k, domain=None):
        """The module for the object kind `k` (or a ref to one)."""
        key = k["ref"] if isinstance(k, dict) and "ref" in k else id(k)
        if key in self.modules:
            return self.modules[key]
        o = self.resolve(k)["object"]
        self.count += 1
        name = f"{self.prefix}.S{self.count}"
        self.modules[key] = name
        fields, opts, types = [], [], []
        # With `order`, the struct is a list of its fields' values, declared
        # in that order.
        for fname in o.get("order", list(o["fields"])):
            f = o["fields"][fname]
            fk = f["kind"]
            fopts = []
            if f.get("rename", fname) != fname:
                fopts.append(f"rename: {ex_str(f['rename'])}")
            omit = f.get("omit", [])
            if "none" in omit:
                fopts.append("omit_nil: true")
            if "empty" in omit:
                fopts.append("omit_empty: true")
            if "quantize" in f:
                fopts.append(f"quantize: {ex_int(f['quantize'])}")
            if "decimals" in f:
                fopts.append(f"decimals: {ex_int(f['decimals'])}")
            r = self.resolve(fk)
            if isinstance(r, dict) and "set" in r:
                # A set field: a list, digested as a set.
                fopts.append("encode_as: :set")
                ts = self.typespec(r["set"])
                if ts:
                    spec = f"[{ts}]"
                else:
                    fopts.append(f"kind: {{:list, {self.kind_identity(r['set'])}}}")
                    spec = "list()"
                how = ("setfield", r["set"])
            else:
                # Declared by the struct's typespec where one says what the
                # identity says, as a user declares a struct's fields;
                # otherwise with `kind:`, which takes precedence.
                spec = self.typespec(fk)
                if spec:
                    how = ("typed", fk)
                else:
                    fopts.append(f"kind: {self.kind_identity(fk)}")
                    spec = "term()"
                    how = ("term", fk)
            fields.append((fname, how))
            types.append(f"{ex_key(fname)} {spec}")
            if fopts:
                opts.append(f"{{{ex_atom(fname)}, [{', '.join(fopts)}]}}")
        derive = [f"fields: [{', '.join(opts)}]"] if opts else []
        if "order" in o:
            derive.insert(0, "encode_as: :list")
        if domain:
            derive.insert(0, f"domain: {ex_str(domain)}")
        names = ", ".join(ex_atom(n) for n, _ in fields)
        self.items.append(f"defmodule {name} do\n  @moduledoc false\n"
                          + (f"  @derive {{Quiddity.Digester, {', '.join(derive)}}}\n" if derive
                             else "  @derive Quiddity.Digester\n")
                          + f"  defstruct [{names}]\n"
                          + f"  @type t :: %__MODULE__{{{', '.join(types)}}}\n"
                          + "end")
        self.fields[name] = fields
        return name

    def typespec(self, k, seen=()):
        """The typespec that says what kind `k` says, if there is one; the
        module of each object in it is made."""
        if isinstance(k, str):
            return {"integer": "integer()", "number": "float()", "string": "String.t()",
                    "bool": "boolean()", "any": "term()", "null": "nil"}.get(k)
        (name, opts), = k.items()
        if name == "ref":
            r = self.resolve(k)
            if isinstance(r, dict) and "object" in r:
                return f"{self.struct(k)}.t()"
            if k["ref"] in seen:
                return None
            return self.typespec(self.defs[k["ref"]], (*seen, k["ref"]))
        if name == "object":
            return f"{self.struct(k)}.t()"
        if name in ("instant", "duration"):
            return None if opts else ("DateTime.t()" if name == "instant" else "Duration.t()")
        if name in ("list", "set"):
            inner = self.typespec(opts, seen)
            if inner is None:
                return None
            return f"[{inner}]" if name == "list" else f"MapSet.t({inner})"
        if name == "map":
            key = {"string": "String.t()", "integer": "integer()"}.get(opts["key"])
            value = self.typespec(opts["value"], seen)
            return f"%{{optional({key}) => {value}}}" if key and value else None
        if name == "union":
            alts = [self.typespec(a, seen) for a in opts]
            return None if None in alts else " | ".join(alts)
        return None

    # --- values -----------------------------------------------------------

    def instance(self, name, k, s):
        o = self.resolve(k)["object"]
        parts = []
        for fname, (how, fk) in self.fields[name]:
            member = s.get(fname) if isinstance(s, dict) else None
            if how == "typed":
                v = self.value(fk, member)
            elif how == "setfield":
                v = "nil" if member is None else "[" + ", ".join(self.value(fk, x) for x in member) + "]"
            else:
                v = self.native(fk, qident.apply_kind(fk, member, self.defs))
            parts.append(f"{{{ex_atom(fname)}, {v}}}")
        return f"struct!({name}, [{', '.join(parts)}])"

    def value(self, k, s):
        """The native value of source `s` at a position its typespec
        declares: an object as an instance of its struct."""
        r = self.resolve(k)
        if isinstance(r, dict) and "object" in r:
            return self.instance(self.struct(k), k, s)
        if isinstance(k, dict) and "ref" in k:
            return self.value(self.defs[k["ref"]], s)
        name = r if isinstance(r, str) else next(iter(r))
        if name == "union":
            if s is None and "null" in r["union"]:
                return "nil"
            return self.value(pick(r["union"], s, self.defs), s)
        if name == "list":
            return "[" + ", ".join(self.value(r["list"], x) for x in s) + "]"
        if name == "set":
            term(qident.apply_kind(k, s, self.defs))  # repeated members are refused
            return "MapSet.new([" + ", ".join(self.value(r["set"], x) for x in s) + "])"
        if name == "map":
            term(qident.apply_kind(k, s, self.defs))  # keys that are equal are refused
            entries = [f"{term(qident.apply_kind(r['map']['key'], key, self.defs))} => "
                       f"{self.value(r['map']['value'], x)}" for key, x in s.items()]
            return "%{" + ", ".join(entries) + "}"
        return self.native(k, qident.apply_kind(k, s, self.defs))

    def native(self, k, v):
        """The data-model value `v` of kind `k` as a native Elixir value:
        instants and durations as DateTime and Duration."""
        r = self.resolve(k)
        if v is None:
            return "nil"
        name = r if isinstance(r, str) else next(iter(r))
        if name == "instant":
            if v % 1000:
                raise Untranslatable("an instant with nanoseconds, which a DateTime does not hold")
            return f"DateTime.from_unix!({ex_int(v // 1000)}, :microsecond)"
        if name == "duration":
            if v % 1000:
                raise Untranslatable("a duration with nanoseconds, which a Duration does not hold")
            sec, us = divmod(abs(v) // 1000, 10**6)
            sign = "-" if v < 0 else ""
            return f"Duration.new!(second: {sign}{ex_int(sec)}, microsecond: {{{sign}{ex_int(us)}, 6}})"
        if name == "union" and len(r["union"]) == 2 and "null" in r["union"]:
            return self.native(next(a for a in r["union"] if a != "null"), v)
        if name == "list":
            return "[" + ", ".join(self.native(r["list"], x) for x in v) + "]"
        return term(v)


def pick(alts, s, defs):
    """The union alternative the reference reads `s` with (spec 5.7)."""
    t = qident.source_type(s)
    objs = [a for a in alts if isinstance(qident.resolve(a, defs), dict) and "object" in qident.resolve(a, defs)]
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


def translate(identity, case, prefix):
    types = Types(identity, prefix)
    root = identity["root"]
    struct_root = types.is_object(root)
    module = types.struct(root, identity.get("domain")) if struct_root else None
    values, skipped = [], []
    for c in case["cases"]:
        if c.get("error"):
            continue
        source = qident.parse_json(json.dumps(c["source"]))
        try:
            if qdecl.keeps_null(identity, source, c["digest"]):
                raise Untranslatable(qdecl.EMPTY_KEEPS_NULL)
            if struct_root:
                expr = types.instance(module, root, source)
                how = "&Quiddity.digest!/1"
            else:
                expr = types.value(root, source)
                d = identity.get("domain")
                how = (f"&Quiddity.Digest.in_domain(Quiddity.digest!(&1), {ex_str(d)})" if d
                       else "&Quiddity.digest!/1")
            values.append((json.dumps(c["source"]), expr, c["digest"], how))
        except Untranslatable as e:
            skipped.append((json.dumps(c["source"]), str(e)))
    return types, module, values, skipped


def ident(name):
    return re.sub(r"[^A-Za-z0-9]+", " ", name).strip()


def generate():
    vectors = json.loads(VECTORS.read_text())
    sha = hashlib.sha256(VECTORS.read_bytes()).hexdigest()
    structs = []
    out = [f"defmodule {TEST_MODULE} do",
           "  # The identity vectors translated into structs deriving Quiddity.Digester",
           "  # (history/proposal-static-vectors-2026-12-07.md).",
           "  use ExUnit.Case, async: true",
           "  import Quiddity.StaticVectors",
           "",
           f"  @vectors_sha256 {ex_str(sha)}",
           "",
           '  test "generated from the current vector file" do',
           '    path = Path.expand("../../../test-vectors/quiddity-v1.json", __DIR__)',
           "    if File.exists?(path) do",
           "      sha = :crypto.hash(:sha256, File.read!(path)) |> Base.encode16(case: :lower)",
           '      assert sha == @vectors_sha256, "test/static_vectors_test.exs is stale: run python3 test-vectors/generate.py"',
           "    end",
           "  end",
           ""]
    report, exceptions = [], {}
    for i, case in enumerate(vectors["identities"]):
        name = case["name"]
        identity = qident.load(case["identity"])
        prefix = f"V{i:03}"
        try:
            types, module, values, skipped = translate(identity, case, f"{STRUCTS}.{prefix}")
        except Untranslatable as e:
            report.append(f"# {name}: not translated: {e}")
            exceptions[("vector", name)] = str(e)
            continue
        for source, reason in skipped:
            report.append(f"# {name}: value not built: {source[:60]}: {reason}")
            exceptions.setdefault(("values", name, reason), 0)
            exceptions[("values", name, reason)] += 1
        if types.items:
            structs.append(f"# {name}")
            structs.extend(types.items)
        out.append(f"  # {name}")
        title = ex_str(f"{i:03} {ident(name)}", sigil=False)[1:-1]
        if module:
            out.append(f'  test "{title}: export" do')
            out.append(f"    check_export({module}, {ex_str(json.dumps(case['identity']))})")
            out.append("  end")
        out.append(f'  test "{title}: digest" do')
        out.append("    check_digest([")
        for source, expr, digest, how in values:
            out.append(f"      {{{ex_str(source)}, {expr}, {ex_str(digest)}, {how}}},")
        out.append("    ])")
        out.append("  end")
        out.append("")
    decl_structs, decl_tests, decl_exceptions = declared(vectors)
    exceptions.update(decl_exceptions)
    report += [f"# declared: {k[1]}: {k[2]}" for k in decl_exceptions]
    structs += ["# Declared types (qdecl.py)"] + decl_structs
    out += decl_tests
    out.append("end")
    out.append("")
    out.append("# Not translated, or not built natively:")
    out.extend(textwrap.fill(r[2:], 98, initial_indent="# ", subsequent_indent="#   ")
               for r in report)
    head = ["# Generated by test-vectors/elixir_static.py from quiddity-v1.json. Do not edit.", ""]
    return ("\n".join(head + out) + "\n", "\n".join(head + structs) + "\n"), exceptions


RULES = {"camelCase": "camel_case", "PascalCase": "pascal_case", "snake_case": "snake_case",
         "kebab-case": "kebab_case", "SCREAMING_SNAKE_CASE": "screaming_snake_case",
         "SCREAMING-KEBAB-CASE": "screaming_kebab_case", "lowercase": "lowercase", "UPPERCASE": "uppercase"}


def decl_struct(module, t, fields, prefix, extra=(), derive_extra=()):
    """A struct deriving Quiddity.Digester for a record type (or a struct
    variant, whose tagged union `t` gives its identities), with a typespec
    for export; `extra` are fields with defaults, such as a tag."""
    others = t.get("identities", [])

    def effective(f, ident_name):
        skip = f.get("skip")
        rename = qdecl.scoped(f.get("rename"), ident_name)
        return {
            "skip": skip is True or (isinstance(skip, list) and ident_name in skip),
            "rename": rename or qdecl.rename(f["name"], t.get("rename_all") if "fields" in t else None),
            "identity": qdecl.scoped(f.get("identity"), ident_name) or "primary",
        }

    base_fields, overrides = [], {n: [] for n in others}
    for f in fields:
        primary = effective(f, "primary")
        opts = []
        if primary["skip"]:
            opts.append("skip: true")
        if qdecl.scoped(f.get("rename"), "primary"):
            opts.append(f"rename: {ex_str(primary['rename'])}")
        if primary["identity"] != "primary":
            opts.append(f"identity: :{primary['identity']}")
        if f.get("flatten"):
            opts.append("flatten: true")
        if "none" in f.get("omit", []):
            opts.append("omit_nil: true")
        if "empty" in f.get("omit", []):
            opts.append("omit_empty: true")
        if f.get("set"):
            opts.append("encode_as: :set")
        for o in ("quantize", "decimals"):
            if o in f:
                opts.append(f"{o}: {ex_int(f[o])}")
        if opts:
            base_fields.append(f"{f['name']}: [{', '.join(opts)}]")
        for n in others:
            mine = effective(f, n)
            diff = []
            if mine["skip"] != primary["skip"]:
                diff.append(f"skip: {'true' if mine['skip'] else 'false'}")
            if mine["rename"] != primary["rename"]:
                diff.append(f"rename: {ex_str(mine['rename'])}")
            if mine["identity"] != primary["identity"]:
                diff.append(f"identity: :{mine['identity']}")
            if diff:
                overrides[n].append(f"{f['name']}: [{', '.join(diff)}]")
    derive = list(derive_extra)
    if t.get("encode_as") == "list":
        derive.append("encode_as: :list")
    if t.get("transparent"):
        derive.append("transparent: true")
    if "domain" in t:
        derive.append(f"domain: {ex_str(t['domain'])}")
    if "rename_all" in t and "fields" in t:
        derive.append(f"rename_all: :{RULES[t['rename_all']]}")
    if base_fields:
        derive.append(f"fields: [{', '.join(base_fields)}]")
    if others:
        derive.append("identities: [" + ", ".join(
            f"{n}: [fields: [{', '.join(overrides[n])}]]" for n in others) + "]")
    names = ", ".join([":" + f["name"] for f in fields] + [f"{n}: {d}" for n, d, _ in extra])
    specs = ", ".join([f"{f['name']}: {decl_typespec(f['type'], prefix)}" for f in fields]
                      + [f"{n}: {spec}" for n, _, spec in extra])
    return (f"defmodule {module} do\n  @moduledoc false\n"
            + (f"  @derive {{Quiddity.Digester, {', '.join(derive)}}}\n" if derive
               else "  @derive Quiddity.Digester\n")
            + f"  defstruct [{names}]\n"
            + f"  @type t :: %__MODULE__{{{specs}}}\nend")


def declared(vectors):
    """The `declared` vectors (qdecl.py) as derived structs, with typespecs
    for export, and their tests: each value's digest under each identity of
    the root type, or, where it cannot be digested, that digesting it is an
    error; and the root type's exported identity under each identity, or
    that exporting it is an error. A field's options under `fields:` apply
    to every identity, and an identity's `fields:` override them option by
    option, so each identity whose value of an option differs from the
    primary identity's sets it. A tagged union is a module using
    Quiddity.Union, and each variant a struct deriving Quiddity.Digester
    with `variant_of:`, named as the variant is."""
    structs, tests, exceptions = [], [], {}
    for i, entry in enumerate(vectors["declared"]):
        types, root, name = entry["types"], entry["root"], entry["name"]
        prefix = f"Declared.D{i:03}"
        for tname, t in types.items():
            if "variants" not in t:
                structs.append(decl_struct(f"{prefix}.{tname}", t, t["fields"], prefix))
                continue
            union = f"{prefix}.{tname}"
            opts = [f"style: :{t.get('style', 'external')}"]
            for o in ("tag", "content", "domain"):
                if o in t:
                    opts.append(f"{o}: {ex_str(t[o])}")
            if t.get("encode_as") == "int":
                opts.append("encode_as: :int")
            if "rename_all" in t:
                opts.append(f"rename_all: :{RULES[t['rename_all']]}")
            modules = [f"{union}.{v['name']}" for v in t["variants"]]
            opts.append(f"variants: [{', '.join(modules)}]")
            structs.append(f"defmodule {union} do\n  @moduledoc false\n  use Quiddity.Union, {', '.join(opts)}\n"
                           f"  @type t :: {' | '.join(m + '.t()' for m in modules)}\nend")
            for v, module in zip(t["variants"], modules, strict=True):
                derive = [f"variant_of: {union}"]
                if "rename" in v:
                    derive.append(f"label: {ex_str(v['rename'])}")
                if "discriminant" in v:
                    derive.append(f"label: {ex_int(v['discriminant'])}")
                vt = {"identities": t["identities"]} if t.get("identities") else {}
                if "type" in v:
                    derive.append("transparent: true")
                    fields = [{"name": "value", "type": v["type"]}]
                elif "types" in v:
                    vt["encode_as"] = "list"
                    fields = [{"name": f"f{n}", "type": x} for n, x in enumerate(v["types"])]
                else:
                    fields = v.get("fields", [])
                structs.append(decl_struct(module, vt, fields, prefix, derive_extra=derive))
        title = ex_str(f"declared {i:03} {ident(name)}", sigil=False)[1:-1]
        tests.append(f'  test "{title}" do')
        for c in entry["cases"]:
            v = decl_value(types, {"declared": root}, c["value"], prefix)
            for ident_name, d in c["digests"].items():
                tests.append(f"    assert to_string(Quiddity.digest!({v}, :{ident_name})) == {ex_str(d)}")
            for ident_name in c["errors"]:
                tests.append(f"    assert_raise Quiddity.Error, fn -> Quiddity.digest!({v}, :{ident_name}) end")
        tests.append("  end")
        tests.append("")
        tests.append(f'  test "{title}: export" do')
        for ident_name, identity in entry["exports"].items():
            tests.append(f"    check_export({prefix}.{root}, {ex_str(json.dumps(identity))}, :{ident_name})")
        for ident_name in entry["export_errors"]:
            tests.append(f"    assert {{:error, _}} = Quiddity.identity({prefix}.{root}, :{ident_name})")
        tests.append("  end")
        tests.append("")
    return structs, tests, exceptions


def decl_typespec(t, prefix, types=None):
    """The typespec of declared type `t`."""
    if isinstance(t, str):
        return {"string": "String.t()", "integer": "integer()", "number": "float()", "bool": "boolean()"}[t]
    (kind, inner), = t.items()
    if kind == "list":
        return f"[{decl_typespec(inner, prefix)}]"
    if kind == "optional":
        return f"{decl_typespec(inner, prefix)} | nil"
    if kind == "map":
        return f"%{{optional(String.t()) => {decl_typespec(inner, prefix)}}}"
    return f"{prefix}.{inner}.t()"


def decl_value(types, t, v, prefix):
    """An Elixir term of declared type `t` for the JSON value `v`."""
    if v is None:
        return "nil"
    if isinstance(t, str):
        if t == "string":
            return ex_str(v)
        if t == "number":
            return ex_float(float(v))
        if t == "integer":
            return ex_int(v)
        return json.dumps(v)
    (kind, inner), = t.items()
    if kind == "list":
        return "[" + ", ".join(decl_value(types, inner, x, prefix) for x in v) + "]"
    if kind == "optional":
        return decl_value(types, inner, v, prefix)
    if kind == "map":
        return "%{" + ", ".join(f"{ex_str(k)} => {decl_value(types, inner, x, prefix)}" for k, x in v.items()) + "}"
    decl = types[inner]
    if "variants" in decl:
        variant = next(x for x in decl["variants"] if x["name"] == v["variant"])
        module = f"{prefix}.{inner}.{variant['name']}"
        if "type" in variant:
            return f"struct!({module}, value: {decl_value(types, variant['type'], v['value'], prefix)})"
        if "types" in variant:
            return f"struct!({module}, [" + ", ".join(
                f"f{n}: {decl_value(types, x, y, prefix)}"
                for n, (x, y) in enumerate(zip(variant["types"], v["value"], strict=True))) + "])"
        fields = ", ".join(f"{f['name']}: {decl_value(types, f['type'], v['value'].get(f['name']), prefix)}"
                           for f in variant.get("fields", []))
        return f"struct!({module}, [{fields}])"
    fields = ", ".join(f"{f['name']}: {decl_value(types, f['type'], v.get(f['name']), prefix)}"
                       for f in decl["fields"])
    return f"struct!({prefix}.{inner}, [{fields}])"


def unapproved(exceptions):
    problems = [f"not approved: {k}: {exceptions[k]}" for k in exceptions if k not in APPROVED]
    problems += [f"approved, but no longer an exception: {k}" for k in APPROVED if k not in exceptions]
    return problems


def mix_format(source):
    return subprocess.run(["mix", "format", "-"], input=source, cwd=OUT.parent.parent,
                          capture_output=True, text=True, check=True).stdout


def run(check):
    """Writes the generated tests, or with `check` fails if they are stale;
    either way fails if an exception is not approved."""
    (text, structs), exceptions = generate()
    problems = unapproved(exceptions)
    if problems:
        sys.exit("Elixir's static API cannot express these vectors, and APPROVED in "
                 "test-vectors/elixir_static.py does not list them (or lists what no longer "
                 "applies). Decide whether each is a bug or a limit of the API:\n  "
                 + "\n  ".join(problems))
    # Formatted as the project's other sources are, so `mix format
    # --check-formatted` passes.
    text, structs = (mix_format(x) for x in (text, structs))
    if check:
        for path, want in ((OUT, text), (STRUCTS_OUT, structs)):
            if not path.exists() or path.read_text() != want:
                sys.exit(f"{path} is stale: run python3 test-vectors/generate.py")
        return
    OUT.write_text(text)
    STRUCTS_OUT.write_text(structs)
    print(f"wrote {OUT.relative_to(ROOT)}: {text.count(': export\" do')} structs exported, "
          f"{text.count(': digest\" do')} digest tests, {structs.count('defmodule ')} structs, "
          f"{len(exceptions)} approved exceptions")


if __name__ == "__main__":
    if "--list" in sys.argv[1:]:
        _, exc = generate()
        for k, v in exc.items():
            print(k, "=>", v)
    else:
        run("--check" in sys.argv[1:])
