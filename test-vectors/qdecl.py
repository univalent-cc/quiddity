"""Declared types, for the `declared` test vectors: the options that the
static APIs (Rust's derive, Python's declared classes, Elixir's derive)
share and that an identity's JSON form has no member for, applied to
values to give the data-model value each digests.

A declaration is a dict of types by name. A type is

    {"fields": [field, ...], "domain": str, "rename_all": rule,
     "identities": [name, ...], "encode_as": "list", "transparent": true}

with `identities` the names of its identities besides "primary". A
transparent type has one participating field under each identity, and its
value is that field's value. A field is

    {"name": snake_case_name, "type": T, option: value, ...}

where T is "string", "integer", "number", "bool", {"list": T},
{"optional": T}, {"map": T} (string keys) or {"declared": type name}.
Field options, under the identity being digested:

    skip      true, or the identities under which the field is left out
    rename    a key, or {identity: key}
    identity  {identity: name}: a declared value digested under its type's
              identity `name` (by default, its primary identity)
    flatten   true: the entries of the field's value, a declared value or a
              map (or an optional one, null adding none), are written into
              the containing map; a key written twice is an error
    omit      ["none"], ["empty"] or both; "empty" leaves out null too
    quantize, decimals, set   as in an identity's fields (spec 5.6)

A field's key is its `rename`, or else its name under the type's
`rename_all`, a case convention as serde names them. Fields are written in
the order declared; a map is sorted anyway, and a list is not declared.
The domain applies at the top level only (spec 4.2). Spec 5.11 gives the
rules; `export` gives a type's exported identity under one of its
identities.
"""

import copy
import re

import qident
import qref


class DeclaredError(Exception):
    """A value its declaration cannot digest: a key written twice."""


class ExportError(Exception):
    """A type whose identity cannot be exported (spec 5.11): a flattened map
    or optional value, two fields with the same key, or a transparent type
    whose field is quantized."""


def rename(name, rule):
    """A snake_case name under a case convention, as serde renames fields."""
    parts = name.split("_")
    if rule is None or rule == "snake_case":
        return name
    return {
        "lowercase": name.lower(),
        "UPPERCASE": name.upper(),
        "PascalCase": "".join(p[:1].upper() + p[1:] for p in parts),
        "camelCase": parts[0] + "".join(p[:1].upper() + p[1:] for p in parts[1:]),
        "SCREAMING_SNAKE_CASE": name.upper(),
        "kebab-case": "-".join(parts),
        "SCREAMING-KEBAB-CASE": "-".join(parts).upper(),
    }[rule]


def rename_variant(name, rule):
    """A PascalCase variant name under a case convention, as serde renames
    variants: each upper-case letter begins a word."""
    if rule is None or rule == "PascalCase":
        return name
    words = re.findall(r"[A-Z][^A-Z]*|[^A-Z]+", name)
    snake = "_".join(w.lower() for w in words)
    return {
        "lowercase": name.lower(),
        "UPPERCASE": name.upper(),
        "camelCase": name[:1].lower() + name[1:],
        "snake_case": snake,
        "SCREAMING_SNAKE_CASE": snake.upper(),
        "kebab-case": snake.replace("_", "-"),
        "SCREAMING-KEBAB-CASE": snake.replace("_", "-").upper(),
    }[rule]


def scoped(option, identity):
    """A field option's value under `identity`, or None."""
    if isinstance(option, dict):
        return option.get(identity)
    return option


def skipped(field, identity):
    skip = field.get("skip")
    return skip is True or (isinstance(skip, list) and identity in skip)


def key(field, decl, identity):
    return scoped(field.get("rename"), identity) or rename(field["name"], decl.get("rename_all"))


def field_value(types, field, identity, v):
    """A field's value: read under the field's identity, then as a set and
    quantized if the field says so."""
    nested = scoped(field.get("identity"), identity) or "primary"
    lowered = lower(types, field["type"], nested, v)
    if lowered is None:
        return None
    if field.get("set"):
        lowered = qref.Set(lowered)
    return qident.quantize(lowered, {k: field[k] for k in ("quantize", "decimals") if k in field})


def record_entries(types, decl, identity, value):
    """The map entries of a record (or struct variant) `decl` with the
    values `value`: each participating field's that is not omitted, or the
    entries of a flattened one."""
    out = []
    for field in decl["fields"]:
        if skipped(field, identity):
            continue
        v = value.get(field["name"])
        if field.get("flatten"):
            out += flattened(types, field, identity, v)
            continue
        lowered = field_value(types, field, identity, v)
        omit = field.get("omit", [])
        # A static API's "omit when empty" leaves out null too (spec 5.11).
        if ("none" in omit and lowered is None) or (
                "empty" in omit and (lowered is None or qident.is_empty(lowered))):
            continue
        out.append((key(field, decl, identity), lowered))
    return out


def flattened(types, field, identity, v):
    """The entries a flattened field adds to the containing map (spec 5.11):
    none if its value is null, a map's entries, and an error for anything
    else."""
    lowered = field_value(types, field, identity, v)
    if lowered is None:
        return []
    if isinstance(lowered, qref.Map):
        return list(lowered.entries)
    raise DeclaredError("a flattened value is neither null nor a map")


def lower(types, t, identity, v):
    """The data-model value of `v`, of type `t`."""
    if v is None:
        return None
    if isinstance(t, str):
        return qref.norm(float(v)) if t == "number" else v
    (kind, inner), = t.items()
    # A field's identity applies to the declared values it holds, through
    # lists, options and maps.
    if kind == "list":
        return [lower(types, inner, identity, x) for x in v]
    if kind == "optional":
        return lower(types, inner, identity, v)
    if kind == "map":
        return qref.Map((k, lower(types, inner, identity, x)) for k, x in v.items())
    return value(types, inner, identity, v)


def unique(found, name):
    keys = [k for k, _ in found]
    if len(set(keys)) != len(keys):
        raise DeclaredError(f"a key is written twice in {name}")
    return qref.Map(found)


def participating(decl, identity):
    return [f for f in decl["fields"] if not skipped(f, identity)]


def value(types, name, identity, v):
    """A declared value of type `name` under `identity`."""
    decl = types[name]
    if "variants" in decl:
        return tagged_value(types, decl, identity, v)
    if decl.get("transparent"):
        field, = participating(decl, identity)
        return field_value(types, field, identity, v.get(field["name"]))
    if decl.get("encode_as") == "list":
        return [field_value(types, f, identity, v.get(f["name"]))
                for f in participating(decl, identity)]
    return unique(record_entries(types, decl, identity, v), name)


def variant_label(decl, variant):
    """A variant's label (spec 5.11): its discriminant with "int", else its
    rename or its name in the type's convention."""
    if decl.get("encode_as") == "int":
        return discriminants(decl)[variant["name"]]
    return variant.get("rename") or rename_variant(variant["name"], decl.get("rename_all"))


def discriminants(decl):
    out, n = {}, 0
    for variant in decl["variants"]:
        n = variant.get("discriminant", n)
        out[variant["name"]] = n
        n += 1
    return out


def variant_form(variant):
    for form in ("type", "types", "fields"):
        if form in variant:
            return form
    return "unit"


def tagged_value(types, decl, identity, v):
    """A tagged union's value: its variant's, in the type's style (spec
    5.11, 5.8)."""
    variant = next(x for x in decl["variants"] if x["name"] == v["variant"])
    label = variant_label(decl, variant)
    form = variant_form(variant)
    content = v.get("value")
    if form == "type":
        content = lower(types, variant["type"], "primary", content)
    elif form == "types":
        content = [lower(types, t, "primary", x) for t, x in zip(variant["types"], content, strict=True)]
    elif form == "fields":
        content = unique(record_entries(types, variant, identity, content), variant["name"])
    style = decl.get("style", "external")
    if style == "untagged":
        return None if form == "unit" else content
    if style == "external":
        if form == "unit":
            return label
        return [label, content] if decl.get("encode_as") == "int" else qref.Map([(label, content)])
    tag = [(decl["tag"], label)]
    if form == "unit":
        return qref.Map(tag)
    if style == "internal":
        return unique(tag + content.entries, variant["name"])
    return qref.Map(tag + [(decl["content"], content)])


# A static API's "omit when empty" leaves out null too (spec 5.11), so an
# identity's field omitted when empty but not when null has no static form
# where its value is null.
EMPTY_KEEPS_NULL = ("a null in a field omitted when empty but not when null, which a static "
                    "API's omit_empty leaves out (spec 5.11)")


def keeps_null(identity, source, digest):
    """Whether the vector's `digest` of `source` differs from what a static
    API's omission gives: a null kept in a field omitted when empty."""
    static = copy.deepcopy(identity)

    def walk(k):
        if isinstance(k, list):
            for x in k:
                walk(x)
        elif isinstance(k, dict):
            if "fields" in k and isinstance(k["fields"], dict):
                for f in k["fields"].values():
                    if "empty" in f.get("omit", []) and "none" not in f["omit"]:
                        f["omit"] = ["empty", "none"]
            for x in k.values():
                walk(x)

    walk(static)
    return qref.text(qident.digest(static, source)) != digest


def digest(types, root, identity, v):
    """The digest of a declared value of type `root` under `identity`, in
    its type's domain."""
    d = qref.digest(value(types, root, identity, v))
    domain = types[root].get("domain")
    return qref.in_domain(d, domain) if domain else d


def export(types, root, identity):
    """The exported identity of type `root` under `identity` (spec 5.11), in
    its JSON form, or ExportError. Definitions are named `type/identity`."""
    definitions = {}

    def define(name, ident):
        decl = types[name]
        if decl.get("transparent"):
            # Its field's kind, with no definition of its own. A kind has no
            # quantization, so a quantized field cannot be exported.
            f, = participating(decl, ident)
            if "quantize" in f or "decimals" in f:
                raise ExportError(f"{name}: a transparent type's field is quantized")
            return field(f, scoped(f.get("identity"), ident) or "primary")["kind"]
        ref = name if ident == "primary" else f"{name}/{ident}"
        if ref not in definitions:
            definitions[ref] = None
            decl = types[name]
            definitions[ref] = tagged(decl, ident) if "variants" in decl else record(decl, ident)
        return {"ref": ref}

    def record(decl, ident):
        out = {"fields": fields(decl, ident)}
        if decl.get("encode_as") == "list":
            out["order"] = list(out["fields"])
        return {"object": out}

    def fields(decl, ident):
        out = {}
        for f in decl["fields"]:
            if skipped(f, ident):
                continue
            nested = scoped(f.get("identity"), ident) or "primary"
            if f.get("flatten"):
                (kind, inner), = f["type"].items()
                inner_decl = types.get(inner) if kind == "declared" else None
                if (inner_decl is None or "variants" in inner_decl
                        or inner_decl.get("encode_as") == "list" or inner_decl.get("transparent")):
                    raise ExportError(f"{f['name']}: a flattened {kind} cannot be exported")
                members = fields(inner_decl, nested).items()
            else:
                members = [(key(f, decl, ident), field(f, nested))]
            for k, x in members:
                if k in out:
                    raise ExportError(f"two fields have the key {k!r}")
                out[k] = x
        return out

    def field(f, nested):
        k = kind(f["type"], nested)
        if f.get("set"):
            k = {"set": k["list"]}
        out = {"kind": k}
        omit = f.get("omit", [])
        if "empty" in omit:
            out["omit"] = ["empty", "none"]
            if not accepts_null(k):
                out["kind"] = {"union": ["null", k]}
        elif "none" in omit:
            out["omit"] = ["none"]
        for o in ("quantize", "decimals"):
            if o in f:
                out[o] = f[o]
        return out

    def tagged(decl, ident):
        variants = {}
        for v in decl["variants"]:
            form = variant_form(v)
            k = {"type": lambda: kind(v["type"], "primary"),
                 "types": lambda: {"tuple": [kind(t, "primary") for t in v["types"]]},
                 "fields": lambda: {"object": {"fields": fields(v, ident)}},
                 "unit": lambda: None}[form]()
            variants[v["name"]] = (k, v)
        if decl.get("style") == "untagged":
            return {"union": [("null" if k is None else k) for k, _ in variants.values()]}
        out = {"variants": {}}
        for name, (k, v) in variants.items():
            x = {} if k is None else {"kind": k}
            if decl.get("encode_as") == "int":
                x["discriminant"] = variant_label(decl, v)
            elif variant_label(decl, v) != name:
                x["rename"] = variant_label(decl, v)
            out["variants"][name] = x
        for member in ("style", "tag", "content", "encode_as"):
            if member in decl and decl[member] != {"style": "external", "encode_as": "string"}.get(member):
                out[member] = decl[member]
        return {"tagged": out}

    def kind(t, ident):
        if isinstance(t, str):
            return t
        (k, inner), = t.items()
        if k == "list":
            return {"list": kind(inner, ident)}
        if k == "optional":
            return {"union": ["null", kind(inner, ident)]}
        if k == "map":
            return {"map": {"key": "string", "value": kind(inner, ident)}}
        return define(inner, ident)

    def accepts_null(k):
        return k == "null" or (isinstance(k, dict) and "null" in k.get("union", []))

    root_ref = define(root, identity)
    out = {"root": root_ref, "definitions": definitions}
    if "domain" in types[root]:
        out["domain"] = types[root]["domain"]
    return out
