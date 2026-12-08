"""Declared types, for the `declared` test vectors: the options that the
static APIs (Rust's derive, Python's declared classes, Elixir's derive)
share and that an identity's JSON form has no member for, applied to
values to give the data-model value each digests.

A declaration is a dict of types by name. A type is

    {"fields": [field, ...], "domain": str, "rename_all": rule,
     "identities": [name, ...]}

with `identities` the names of its identities besides "primary". A field is

    {"name": snake_case_name, "type": T, option: value, ...}

where T is "string", "integer", "number", "bool", {"list": T},
{"optional": T}, {"map": T} (string keys) or {"declared": type name}.
Field options, under the identity being digested:

    skip      true, or the identities under which the field is left out
    rename    a key, or {identity: key}
    identity  {identity: name}: a declared value digested under its type's
              identity `name` (by default, its primary identity)
    flatten   true: a declared value's entries, or a map's, are written into
              the containing map; a key written twice is an error
    omit      ["none"], ["empty"] or both; "empty" leaves out null too
    quantize, decimals, set   as in an identity's fields (spec 5.6)

A field's key is its `rename`, or else its name under the type's
`rename_all`, a case convention as serde names them. Fields are written in
the order declared; a map is sorted anyway, and a list is not declared.
The domain applies at the top level only (spec 4.2).
"""

import copy

import qident
import qref


class DeclaredError(Exception):
    """A value its declaration cannot digest: a key written twice."""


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


def entries(types, name, identity, value):
    """The map entries of the declared value `value` of type `name`."""
    decl = types[name]
    out = []
    for field in decl["fields"]:
        if skipped(field, identity):
            continue
        v = value.get(field["name"])
        nested = scoped(field.get("identity"), identity) or "primary"
        if field.get("flatten"):
            t = field["type"]
            out += entries(types, t["declared"], nested, v) if "declared" in t else [(k, x) for k, x in v.items()]
            continue
        lowered = lower(types, field["type"], nested, v)
        omit = field.get("omit", [])
        # A static API's "omit when empty" leaves out null too (spec 6.5).
        if ("none" in omit and lowered is None) or (
                "empty" in omit and (lowered is None or qident.is_empty(lowered))):
            continue
        if field.get("set"):
            lowered = qref.Set(lowered)
        lowered = qident.quantize(lowered, {k: field[k] for k in ("quantize", "decimals") if k in field})
        out.append((key(field, decl, identity), lowered))
    return out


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


def value(types, name, identity, v):
    """A declared value of type `name` under `identity`: its map."""
    found = entries(types, name, identity, v)
    keys = [k for k, _ in found]
    if len(set(keys)) != len(keys):
        raise DeclaredError(f"a key is written twice in {name}")
    return qref.Map(found)


# A static API's "omit when empty" leaves out null too (spec 6.5), so an
# identity's field omitted when empty but not when null has no static form
# where its value is null.
EMPTY_KEEPS_NULL = ("a null in a field omitted when empty but not when null, which a static "
                    "API's omit_empty leaves out (spec 6.5)")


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
