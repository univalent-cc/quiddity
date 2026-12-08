"""Declared classes: dataclasses, attrs classes and pydantic models, digested
field by field, with options in ``Annotated`` markers and the
:func:`digestible` decorator (``history/PYTHON.md``, PY5)."""

from __future__ import annotations

import contextlib
import dataclasses
import sys
import typing
import weakref
from collections.abc import Callable, Sequence
from typing import Annotated, Any, Final, Literal, TypeVar, get_args, get_origin

from . import _value
from ._errors import QuiddityError
from ._markers import (
    AsSet,
    Decimals,
    FieldMarker,
    Flatten,
    KindMarker,
    Nested,
    OmitEmpty,
    OmitNone,
    Quantize,
    Rename,
    Skip,
    markers,
)
from ._model import Map, Set
from ._quantize import decimals, quantize

PRIMARY: Final = "primary"

RenameRule = Literal[
    "camelCase",
    "PascalCase",
    "snake_case",
    "kebab-case",
    "SCREAMING_SNAKE_CASE",
    "SCREAMING-KEBAB-CASE",
    "lowercase",
    "UPPERCASE",
]
_RULES: Final = typing.get_args(RenameRule)


class _NotDeclared:
    def __repr__(self) -> str:
        return "NOT_DECLARED"


NOT_DECLARED: Final = _NotDeclared()


@dataclasses.dataclass(frozen=True)
class Config:
    """What :func:`digestible` declares for a class as a whole."""

    domain: str | None = None
    identities: tuple[str, ...] = ()
    rename_all: str | None = None
    as_list: bool = False
    transparent: bool = False
    # A variant's label: a string, or with integer labels its discriminant.
    label: str | int | None = None
    # A tagged union (spec 5.11): its style, tag and content, and whether its
    # labels are discriminants.
    style: str | None = None
    tag: str | None = None
    content: str | None = None
    int_labels: bool = False


@dataclasses.dataclass(frozen=True)
class Source:
    """A field as its class declares it, before markers are applied."""

    attr: str
    key: str  # the field's key before renaming: its name, or pydantic's alias
    hint: Any  # its type, without Annotated markers
    metadata: tuple[Any, ...]  # its Annotated metadata
    serializer: Callable[[Any, Any], Any] | None = None  # pydantic's field_serializer
    renamed: bool = False  # whether `key` is an alias, which rename_all leaves alone
    optional: bool = False  # whether the member may be missing (a TypedDict's NotRequired)


@dataclasses.dataclass(frozen=True)
class FieldPlan:
    """How a field is digested under one identity."""

    attr: str
    member: str  # the field's member in the class's JSON form
    key: str  # the field's key in the digest
    hint: Any
    omit_none: bool
    omit_empty: bool
    quantize: int | None
    decimals: int | None
    as_set: bool
    flatten: bool
    nested: str | None
    serializer: Callable[[Any, Any], Any] | None
    kind_markers: tuple[KindMarker, ...]
    optional: bool = False


@dataclasses.dataclass(frozen=True)
class Plan:
    """How a class is digested under one identity."""

    cls: type
    identity: str
    domain: str | None
    fields: tuple[FieldPlan, ...]
    as_list: bool = False
    transparent: bool = False


_configs: weakref.WeakKeyDictionary[type, Config] = weakref.WeakKeyDictionary()
_plans: weakref.WeakKeyDictionary[type, dict[str, Plan]] = weakref.WeakKeyDictionary()
_sources: weakref.WeakKeyDictionary[type, tuple[Source, ...] | None] = weakref.WeakKeyDictionary()
# The names visible where a decorated class was defined, for its type hints
# (as pydantic keeps a model's parent namespace).
_namespaces: weakref.WeakKeyDictionary[type, dict[str, Any]] = weakref.WeakKeyDictionary()

C = TypeVar("C", bound=type)


Style = Literal["external", "internal", "adjacent", "untagged"]


@typing.overload
def digestible(cls: C, /) -> C: ...


@typing.overload
def digestible(
    *,
    domain: str | None = None,
    identities: Sequence[str] = (),
    rename_all: RenameRule | None = None,
    encode_as: Literal["map", "list", "string", "int"] | None = None,
    transparent: bool = False,
    style: Style | None = None,
    tag: str | None = None,
    content: str | None = None,
    label: str | int | None = None,
) -> Callable[[C], C]: ...


def digestible(
    cls: C | None = None,
    /,
    *,
    domain: str | None = None,
    identities: Sequence[str] = (),
    rename_all: RenameRule | None = None,
    encode_as: Literal["map", "list", "string", "int"] | None = None,
    transparent: bool = False,
    style: Style | None = None,
    tag: str | None = None,
    content: str | None = None,
    label: str | int | None = None,
) -> C | Callable[[C], C]:
    """Declares how a class is digested as a whole.

    The class is a dataclass, an attrs class, a pydantic model or a
    ``TypedDict``; put this decorator above ``@dataclass``. Its fields are digested under their
    names, with the options of their ``Annotated`` markers. A dataclass
    without this decorator is digested the same way, with the defaults.

    - ``domain``: a label hashed into every digest of the class, so that
      its digests differ from those of other types with the same fields
      (spec 4.2).
    - ``identities``: the names of the class's identities besides
      ``"primary"``, which markers can be scoped to and which
      :func:`quiddity.digest` takes.
    - ``rename_all``: a case convention for every field's key, as serde
      names them: ``"camelCase"``, ``"PascalCase"``, ``"snake_case"``,
      ``"kebab-case"``, ``"SCREAMING_SNAKE_CASE"``,
      ``"SCREAMING-KEBAB-CASE"``, ``"lowercase"`` or ``"UPPERCASE"``. A
      field's ``Rename`` takes precedence.
    - ``encode_as``: ``"list"`` digests the class as the list of its
      fields' values, in the order they are declared, rather than as a map
      of keys and values; it exports as an object with ``order`` (spec
      5.6). Its fields cannot be left out (``OmitNone``, ``OmitEmpty``,
      ``Flatten``), since the list has a place for each. ``"map"`` is the
      default.
    - ``transparent``: the class's value is that of its one field.

    A class with ``style`` is a tagged union (spec 5.11), whose variants are
    its subclasses, each a declared class: one without fields is a unit
    variant, one with ``transparent`` a newtype variant, one with
    ``encode_as="list"`` a tuple variant, and any other a struct variant.
    A variant's value is tagged wherever it is digested.

    - ``style``: ``"external"`` (``{label: value}``), ``"internal"`` (its
      fields with ``tag: label``), ``"adjacent"`` (``{tag: label, content:
      value}``) or ``"untagged"`` (its value alone), as spec 5.8 writes them.
    - ``tag`` and ``content``: the members holding the label and the value.
    - ``encode_as``: ``"int"`` labels variants by discriminant rather than
      by name (``"string"``, the default).
    - ``rename_all``: the case convention of the variants' names.

    On a variant, ``label`` is its label: its name otherwise, in its
    union's convention; or with ``"int"``, its discriminant, which is
    otherwise one more than the previous variant's, the first being 0.
    """
    if domain is not None and (not isinstance(domain, str) or not domain):
        raise TypeError(f"a domain is a non-empty string, not {domain!r}")
    if isinstance(identities, str):
        raise TypeError("identities is a list of names, not a string")
    names = tuple(identities)
    for name in names:
        if not isinstance(name, str) or not name:
            raise TypeError(f"an identity name is a non-empty string, not {name!r}")
    if PRIMARY in names:
        raise TypeError('"primary" is always an identity; list only the others')
    if len(set(names)) != len(names):
        raise TypeError(f"an identity is listed twice in {names!r}")
    if rename_all is not None and rename_all not in _RULES:
        raise TypeError(f"rename_all is one of {', '.join(_RULES)}, not {rename_all!r}")
    union = style is not None
    if style not in (None, "external", "internal", "adjacent", "untagged"):
        raise TypeError(f"style is external, internal, adjacent or untagged, not {style!r}")
    allowed: tuple[str | None, ...] = (None, "string", "int") if union else (None, "map", "list")
    if encode_as not in allowed:
        what = '"string" or "int" on a tagged union' if union else '"map" or "list"'
        raise TypeError(f"encode_as is {what}, not {encode_as!r}")
    for name, value in (("tag", tag), ("content", content)):
        if value is not None and (not isinstance(value, str) or not value):
            raise TypeError(f"{name} is a non-empty string, not {value!r}")
    if (tag is not None) != (style in ("internal", "adjacent")):
        raise TypeError("tag is given for internal and adjacent tagging, and only for them")
    if (content is not None) != (style == "adjacent"):
        raise TypeError("content is given for adjacent tagging, and only for it")
    if content is not None and content == tag:
        raise TypeError("content and tag must differ")
    if style == "untagged" and encode_as == "int":
        raise TypeError("an untagged union has no labels, so no integer labels")
    if union and transparent:
        raise TypeError("a tagged union is not transparent; its variants may be")
    if transparent and encode_as == "list":
        raise TypeError("a transparent class is the value of its field, not a list")
    if label is not None and not (
        (isinstance(label, str) and label) or (isinstance(label, int) and type(label) is not bool)
    ):
        raise TypeError(f"a label is a non-empty string or an integer, not {label!r}")
    config = Config(
        domain,
        names,
        rename_all,
        encode_as == "list",
        transparent,
        label,
        style,
        tag,
        content,
        encode_as == "int",
    )
    frame = sys._getframe(1)
    namespace = dict(frame.f_locals) if frame.f_locals is not frame.f_globals else {}
    del frame

    def decorate(c: C) -> C:
        if not union and not declarable(c):
            raise TypeError(
                f"@digestible applies to a dataclass, an attrs class, a pydantic model or a "
                f"TypedDict, not {c!r}; put it above @dataclass"
            )
        _configs[c] = config
        _namespaces[c] = {**namespace, c.__name__: c}
        _plans.pop(c, None)
        _sources.pop(c, None)
        return c

    return decorate if cls is None else decorate(cls)


def config(cls: type) -> Config:
    """What @digestible declares for ``cls``, or for the nearest class it
    derives from that is not a tagged union: a variant does not take its
    union's options as its own."""
    for c in cls.__mro__:
        found = _configs.get(c)
        if found is not None and (found.style is None or c is cls):
            return found
    return Config()


def union_of(cls: type) -> type | None:
    """The tagged union ``cls`` is a variant of: the nearest class it
    derives from with a ``style``."""
    for c in cls.__mro__[1:]:
        found = _configs.get(c)
        if found is not None and found.style is not None:
            return c
    return None


def is_union(cls: Any) -> bool:
    return isinstance(cls, type) and (c := _configs.get(cls)) is not None and c.style is not None


def identities(cls: type) -> tuple[str, ...]:
    """The names of a declared class's identities, ``"primary"`` first: a
    variant's are its union's, unless it declares its own."""
    own = config(cls).identities
    union = union_of(cls)
    if not own and union is not None:
        own = _configs[union].identities
    return (PRIMARY, *own)


def variants(union: type) -> list[type]:
    """A tagged union's variants, in the order they are defined."""
    found: list[type] = union.__subclasses__()
    return [c for c in found if union_of(c) is union]


def label(cls: type, union: type) -> str | int:
    """A variant's label (spec 5.11)."""
    u = _configs[union]
    if u.int_labels:
        n = 0
        for v in variants(union):
            own = config(v).label
            if own is not None:
                if not isinstance(own, int):
                    raise TypeError(
                        f"{v.__qualname__}: a label is an integer under encode_as='int'"
                    )
                n = own
            if v is cls:
                return n
            n += 1
        raise TypeError(f"{cls.__qualname__} is not a variant of {union.__qualname__}")
    own = config(cls).label
    if own is not None:
        if not isinstance(own, str):
            raise TypeError(f"{cls.__qualname__}: a label is a string unless encode_as='int'")
        return own
    return variant_rule(cls.__name__, u.rename_all)


def variant_rule(name: str, rule: str | None) -> str:
    """A PascalCase variant name in another case convention, as serde's
    ``rename_all`` renames variants: each upper-case letter begins a word."""
    if rule is None or rule == "PascalCase":
        return name
    if rule == "lowercase":
        return name.lower()
    if rule == "UPPERCASE":
        return name.upper()
    if rule == "camelCase":
        return name[:1].lower() + name[1:]
    snake = "".join(
        ("_" + ch.lower()) if ch.isupper() and i else ch.lower() for i, ch in enumerate(name)
    )
    if rule == "snake_case":
        return snake
    if rule == "SCREAMING_SNAKE_CASE":
        return snake.upper()
    if rule == "kebab-case":
        return snake.replace("_", "-")
    return snake.replace("_", "-").upper()


# --- Reading a class's fields -------------------------------------------------


def declarable(cls: Any) -> bool:
    """Whether ``cls`` is a class whose fields can be declared, without
    reading its type hints, which may name classes not yet defined."""
    if not isinstance(cls, type):
        return False
    pydantic = sys.modules.get("pydantic")
    if pydantic is not None and issubclass(cls, pydantic.BaseModel):
        from . import _pydantic

        return not _pydantic.has_model_serializer(cls)
    return (
        dataclasses.is_dataclass(cls)
        or hasattr(cls, "__attrs_attrs__")
        or typing.is_typeddict(cls)
    )


def sources(cls: type) -> tuple[Source, ...] | None:
    """The fields of a declared class, or None if ``cls`` is not one."""
    try:
        return _sources[cls]
    except KeyError:
        pass
    except TypeError:
        return None
    found = _read_sources(cls)
    with contextlib.suppress(TypeError):
        _sources[cls] = found
    return found


def _read_sources(cls: type) -> tuple[Source, ...] | None:
    pydantic = sys.modules.get("pydantic")
    if pydantic is not None and isinstance(cls, type) and issubclass(cls, pydantic.BaseModel):
        from . import _pydantic

        return None if _pydantic.has_model_serializer(cls) else _pydantic.sources(cls)
    if dataclasses.is_dataclass(cls) and isinstance(cls, type):
        names = [f.name for f in dataclasses.fields(cls)]
        declared = {f.name: f.type for f in dataclasses.fields(cls)}
        return _from_hints(cls, names, declared)
    attrs_fields = getattr(cls, "__attrs_attrs__", None)
    if attrs_fields is not None and isinstance(cls, type):
        names = [a.name for a in attrs_fields]
        declared = {a.name: a.type for a in attrs_fields}
        return _from_hints(cls, names, declared)
    if typing.is_typeddict(cls):
        # A TypedDict's values are dicts; its fields serve as a kind (PY6).
        td: Any = cls
        keys = td.__required_keys__ | td.__optional_keys__
        try:
            declared = dict(td.__annotations__)
        except NameError:
            declared = {}
        # In the order they are declared, which a list form keeps.
        names = [n for n in declared if n in keys] + sorted(keys - declared.keys())
        return _from_hints(cls, names, declared, optional=td.__optional_keys__)
    return None


_REQUIRED_WRAPPERS: Final = {typing.Required, typing.NotRequired} | (
    {typing.ReadOnly} if hasattr(typing, "ReadOnly") else set()
)


def _from_hints(
    cls: type, names: list[str], declared: dict[str, Any], optional: frozenset[str] = frozenset()
) -> tuple[Source, ...]:
    try:
        hints = typing.get_type_hints(cls, localns=_namespaces.get(cls), include_extras=True)
    except NameError:
        # A forward reference to a local class: types given as objects
        # still serve.
        hints = {}
    out = []
    for name in names:
        hint = hints.get(name, declared.get(name, Any))
        if hint is None:
            hint = Any
        if isinstance(hint, (str, typing.ForwardRef)):
            raise TypeError(
                f"the type of {cls.__qualname__}.{name}, {hint!r}, cannot be resolved: a "
                "class defined in a function is visible to quiddity only if decorated with "
                "@digestible, or if its module does not use `from __future__ import annotations`"
            )
        wrapper = _wrapper(hint)
        is_optional = wrapper is typing.NotRequired or (
            name in optional and wrapper is not typing.Required
        )
        base, metadata = split_annotated(hint)
        out.append(Source(name, name, base, metadata, optional=is_optional))
    return tuple(out)


def _wrapper(hint: Any) -> Any:
    """``Required`` or ``NotRequired``, if a TypedDict field's type is
    wrapped in one, inside ``Annotated`` or not."""
    while True:
        origin = get_origin(hint)
        if origin is typing.Required or origin is typing.NotRequired:
            return origin
        if origin is Annotated or (origin is not None and origin in _REQUIRED_WRAPPERS):
            hint = get_args(hint)[0]
        else:
            return None


def split_annotated(hint: Any) -> tuple[Any, tuple[Any, ...]]:
    """A type without its outer ``Annotated``, and that metadata."""
    metadata: tuple[Any, ...] = ()
    while True:
        origin = get_origin(hint)
        if origin is Annotated:
            args = get_args(hint)
            hint, metadata = args[0], (*args[1:], *metadata)
        elif origin is not None and origin in _REQUIRED_WRAPPERS:
            hint = get_args(hint)[0]
        else:
            return hint, metadata


# --- Plans ----------------------------------------------------------------------


def plan(cls: type, identity: str) -> Plan:
    """How ``cls`` is digested under ``identity``, raising ``QuiddityError``
    if it has no such identity."""
    by_identity = _plans.get(cls)
    if by_identity is None:
        by_identity = {}
        _plans[cls] = by_identity
    found = by_identity.get(identity)
    if found is None:
        found = _build(cls, identity)
        by_identity[identity] = found
    return found


def _build(cls: type, identity: str) -> Plan:
    srcs = sources(cls)
    assert srcs is not None
    conf = config(cls)
    names = identities(cls)
    if identity not in names:
        raise QuiddityError(f"{cls.__qualname__} has no identity {identity!r}")
    fields = []
    for src in srcs:
        fmarkers, kmarkers = markers(src.metadata)
        for m in fmarkers:
            for scope in m.identities:
                if scope not in names:
                    raise TypeError(
                        f"{cls.__qualname__}.{src.attr}: {m!r} names the identity {scope!r}, "
                        f"which the class does not declare (with @digestible(identities=...))"
                    )
        chosen = {kind: _choose(fmarkers, kind, identity, cls, src) for kind in _OPTIONS}
        if chosen[Skip] is not None:
            continue
        rename = chosen[Rename]
        if isinstance(rename, Rename):
            key = rename.key
        elif src.renamed:
            key = src.key
        else:
            key = apply_rule(src.key, conf.rename_all)
        q, d = chosen[Quantize], chosen[Decimals]
        n = chosen[Nested]
        f = FieldPlan(
            attr=src.attr,
            member=src.key,
            key=key,
            hint=src.hint,
            omit_none=chosen[OmitNone] is not None,
            omit_empty=chosen[OmitEmpty] is not None,
            quantize=q.step if isinstance(q, Quantize) else None,
            decimals=d.places if isinstance(d, Decimals) else None,
            as_set=chosen[AsSet] is not None,
            flatten=chosen[Flatten] is not None,
            nested=n.identity if isinstance(n, Nested) else None,
            serializer=src.serializer,
            kind_markers=tuple(kmarkers),
            optional=src.optional,
        )
        where = f"{cls.__qualname__}.{src.attr}"
        if f.quantize is not None and f.decimals is not None:
            raise TypeError(f"{where} has Quantize or Decimals, not both")
        if conf.as_list and (f.omit_none or f.omit_empty or f.flatten):
            raise TypeError(
                f"{where}: OmitNone, OmitEmpty and Flatten apply only to a class encoded as a "
                'map, not with encode_as="list", whose list has a place for every field'
            )
        if f.flatten and (
            isinstance(rename, Rename)
            or f.omit_none
            or f.omit_empty
            or f.quantize is not None
            or f.decimals is not None
            or f.as_set
        ):
            raise TypeError(
                f"{where}: Flatten cannot be combined with options for its key or value"
            )
        fields.append(f)
    keys = [f.key for f in fields if not f.flatten]
    for k in keys:
        if keys.count(k) > 1:
            raise TypeError(f"{cls.__qualname__}: two fields have the key {k!r}")
    if conf.transparent and len(fields) != 1:
        raise TypeError(
            f"{cls.__qualname__} is transparent, so it has one field under {identity!r}, not "
            f"{len(fields)}"
        )
    return Plan(cls, identity, conf.domain, tuple(fields), conf.as_list, conf.transparent)


_OPTIONS: Final = (Skip, Rename, OmitNone, OmitEmpty, Quantize, Decimals, AsSet, Flatten, Nested)


def _choose(
    ms: list[FieldMarker], kind: type[FieldMarker], identity: str, cls: type, src: Source
) -> FieldMarker | None:
    """The marker of type ``kind`` that applies under ``identity``: one
    scoped to it, else an unscoped one."""
    scoped = [m for m in ms if type(m) is kind and m.applies_to(identity)]
    unscoped = [m for m in ms if type(m) is kind and m.applies_to(identity) is None]
    for group in (scoped, unscoped):
        if len(group) > 1:
            raise TypeError(
                f"{cls.__qualname__}.{src.attr}: {group[0]!r} and {group[1]!r} both apply to "
                f"the identity {identity!r}"
            )
        if group:
            return group[0]
    return None


def apply_rule(name: str, rule: str | None) -> str:
    """A snake_case field name in another case convention, as serde's
    ``rename_all`` does."""
    if rule is None or rule in ("snake_case", "lowercase"):
        return name
    if rule == "UPPERCASE" or rule == "SCREAMING_SNAKE_CASE":
        return name.upper()
    if rule == "kebab-case":
        return name.replace("_", "-")
    if rule == "SCREAMING-KEBAB-CASE":
        return name.upper().replace("_", "-")
    pascal = "".join(part[:1].upper() + part[1:] for part in name.split("_"))
    if rule == "PascalCase":
        return pascal
    return pascal[:1].lower() + pascal[1:]


# --- Digesting ------------------------------------------------------------------


class Replaced:
    """The value digested in place of a declared value: what its
    ``__quiddity__`` returns, or what its pydantic ``model_serializer``
    writes."""

    __slots__ = ("value",)

    def __init__(self, value: Any) -> None:
        self.value = value


def declared(x: Any, identity: str, path: str) -> Any:
    """How ``x`` is digested under ``identity``: ``NOT_DECLARED`` if it is
    not a declared class and does not implement ``__quiddity__``; a
    ``Replaced`` value; or the list of its entries (``_value.Entry``)."""
    cls = type(x)
    hand = getattr(cls, "__quiddity__", None)
    if hand is not None:
        return Replaced(x.__quiddity__(identity))
    pydantic = sys.modules.get("pydantic")
    if pydantic is not None and isinstance(x, pydantic.BaseModel):
        from . import _pydantic

        if _pydantic.has_model_serializer(cls):
            if identity != PRIMARY:
                raise QuiddityError(f"{cls.__qualname__} has no identity {identity!r}", path)
            return Replaced(_pydantic.serialized(x))
    if sources(cls) is None or typing.is_typeddict(cls):
        return NOT_DECLARED
    p = plan(cls, identity)
    found = entries(x, p, path)
    own: Any = found
    if p.as_list:
        # With encode_as="list", the list of its fields' values.
        own = Replaced([e.value for e in found])
    elif p.transparent:
        own = Replaced(found[0].value)
    union = union_of(cls)
    return own if union is None else _variant(cls, union, own, not sources(cls), path)


def _variant(cls: type, union: type, own: Any, unit: bool, path: str) -> Any:
    """A variant's value in its union's style (spec 5.11, 5.8): ``own`` is
    its own value, as ``declared`` gives it; ``unit`` whether it has no
    fields."""
    u = _configs[union]
    lab = label(cls, union)
    if u.style == "untagged":
        return Replaced(None) if unit else own
    if u.style == "external":
        if unit:
            return Replaced(lab)
        content = _value.Declared(own)
        return Replaced([lab, content] if u.int_labels else Map([(lab, content)]))
    assert u.tag is not None
    tag = _value.Entry(u.tag, lab, path)
    if unit:
        return [tag]
    if u.style == "adjacent":
        assert u.content is not None
        return [tag, _value.Entry(u.content, _value.Declared(own), path)]
    if type(own) is Replaced:
        raise QuiddityError(
            f"{cls.__qualname__} is a variant of the internally tagged union "
            f"{union.__qualname__}, so it has fields: a struct variant, or a unit variant",
            path,
        )
    out = [tag, *own]
    try:
        _value.check_keys(_value.written(out), path)
    except QuiddityError:
        raise QuiddityError(
            f"{cls.__qualname__} has a field with the key {u.tag!r}, its union's tag", path
        ) from None
    return out


def _is_declared(x: Any) -> bool:
    """Whether ``declared`` reads ``x`` as more than ``NOT_DECLARED``."""
    cls = type(x)
    if getattr(cls, "__quiddity__", None) is not None:
        return True
    pydantic = sys.modules.get("pydantic")
    if pydantic is not None and isinstance(x, pydantic.BaseModel):
        from . import _pydantic

        if _pydantic.has_model_serializer(cls):
            return True
    return sources(cls) is not None and not typing.is_typeddict(cls)


def domain_of(cls: type) -> str | None:
    """The domain of a declared class's digests: its own, or a variant's
    union's."""
    own = config(cls).domain
    union = union_of(cls)
    return own if own is not None or union is None else _configs[union].domain


def domain(x: Any) -> str | None:
    """The domain of a declared value's digests, or of a class implementing
    ``__quiddity__`` that sets ``__quiddity_domain__``."""
    cls = type(x)
    if getattr(cls, "__quiddity__", None) is not None:
        d = getattr(cls, "__quiddity_domain__", None)
        return d if isinstance(d, str) else None
    if sources(cls) is None:
        return None
    # A variant is a value of its union's type, in its union's domain.
    return domain_of(cls)


def entries(x: Any, p: Plan, path: str) -> list[_value.Entry]:
    """The entries of a declared value, field by field. A value is held as it
    is, not read into the data model; whether a field with ``omit`` is null
    or empty is seen when it is written."""
    out: list[_value.Entry] = []
    flattened = False
    for f in p.fields:
        fpath = f"{path}.{f.key}"
        raw = getattr(x, f.attr)
        if f.serializer is not None:
            raw = f.serializer(x, raw)
        v: Any = raw
        if f.nested is not None:
            v = _under(raw, f.nested)
        if f.as_set:
            t, items = _value.view(v, fpath)
            if t == "array":
                v = Set(list(items))
            elif t != "null":
                raise QuiddityError(
                    f"AsSet applies to a list or tuple, not {type(raw).__name__}", fpath
                )
            else:
                v = None
        try:
            if f.quantize is not None:
                v = quantize(_value.scalar(v, fpath), f.quantize)
            elif f.decimals is not None:
                v = decimals(_value.scalar(v, fpath), f.decimals)
        except QuiddityError as e:
            raise QuiddityError(e.message, fpath) from None
        if f.flatten:
            inner = _flattened(v, fpath)
            if inner is not None:
                out.extend(inner)
                flattened = True
            continue
        out.append(
            _value.Entry(
                f.key,
                v,
                fpath,
                omit_none=f.omit_none or f.omit_empty,
                omit_empty=f.omit_empty,
            )
        )
    if flattened:
        # Only the keys written count: a field omitted under this identity
        # writes none (spec 5.11).
        out = _value.written(out)
        try:
            _value.check_keys(out, path)
        except QuiddityError as e:
            raise QuiddityError(
                f"{e.message}: a flattened field has a member with the same name as another field",
                path,
            ) from None
    return out


def _under(x: Any, identity: str) -> Any:
    """`x` with each declared value in it, directly or in a list, tuple, set
    or map, digested under its identity `identity` (``Nested``): a field's
    identity applies to the declared values it holds."""
    if _is_declared(x):
        return _value.Under(x, identity)
    if isinstance(x, (list, tuple)):
        return [_under(i, identity) for i in x]
    if isinstance(x, (set, frozenset)):
        return Set([_under(i, identity) for i in x])
    if isinstance(x, dict):
        return Map([(_under(k, identity), _under(i, identity)) for k, i in x.items()])
    return x


def _flattened(v: Any, path: str) -> list[_value.Entry] | None:
    """The entries a flattened field writes into its class's map: none if
    its value is null. A declared value gives its declared entries, as it is
    digested, not its attributes, which an identity reads (_value.view)."""
    if type(v) is _value.Under:
        d = declared(v.value, v.identity, path)
    elif _is_declared(v):
        d = declared(v, PRIMARY, path)
    else:
        d = NOT_DECLARED
    if d is not NOT_DECLARED:
        if type(d) is not Replaced:
            return list(d)
        v = d.value
    t, members = _value.view(v, path)
    if t == "null":
        return None
    if t != "object":
        raise QuiddityError("a flattened field is a mapping or a declared class", path)
    return list(members.entries)
