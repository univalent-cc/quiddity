"""Python values written in the encoding of the data model (spec 2 and 3), as
``history/PYTHON.md`` PY3 maps them.

A value is written as it is walked, with no data-model value built first,
into a sink: a hash, a container's child, or a buffer. A container writes
each child as its contribution (spec 3.6): its encoding if that is at most
32 bytes, otherwise its digest. Only a set's or a map's contributions are
held, until they are sorted (spec 2.5), so nothing of the value is copied.
``view`` gives an identity the source type and contents of a Python value
(spec 5.2), also without building one."""

from __future__ import annotations

import contextlib
import contextvars
import datetime as dt
import hashlib
import ipaddress
import math
import os
import struct
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from decimal import Decimal
from enum import Enum
from pathlib import PurePath
from typing import TYPE_CHECKING, Any, Protocol, Self

from . import _declared
from ._digest import _VALUE, Digest
from ._errors import QuiddityError
from ._model import (
    T_DIGEST,
    T_FALSE,
    T_FLOAT,
    T_INT,
    T_LIST,
    T_MAP,
    T_NULL,
    T_SET,
    T_STR,
    T_TRUE,
    Duration,
    Instant,
    Map,
    Set,
    int_bytes,
    normalize,
    wtf8,
)

if TYPE_CHECKING:
    from ._identity import Identity

_EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.UTC)
_NAN = bytes.fromhex("7ff8000000000000")

#: The encoding of null.
NULL: bytes = bytes([T_NULL])

_EMPTY_TAGS = frozenset((T_STR, T_LIST, T_SET, T_MAP))


def is_empty_encoding(e: bytes | bytearray) -> bool:
    """Whether ``e`` encodes an empty string, list, set or map: a zero length
    or count, then its tag."""
    return len(e) == 9 and e[8] in _EMPTY_TAGS and not any(e[:8])


def instant_ns(d: dt.datetime) -> int:
    """A datetime as integer nanoseconds since the Unix epoch, in UTC if it
    is naive (spec 2.6)."""
    if d.utcoffset() is None:
        d = d.replace(tzinfo=dt.UTC)
    delta = d - _EPOCH
    return (delta.days * 86400 + delta.seconds) * 10**9 + delta.microseconds * 1000


def duration_ns(d: dt.timedelta) -> int:
    return (d.days * 86400 + d.seconds) * 10**9 + d.microseconds * 1000


def time_ns(t: dt.time) -> int:
    """A time of day as integer nanoseconds since midnight (spec 2.6). Its
    tzinfo does not count."""
    return ((t.hour * 60 + t.minute) * 60 + t.second) * 10**9 + t.microsecond * 1000


# --- Values that are not plain Python values --------------------------------------


class Encoded:
    """A value already written: its encoding."""

    __slots__ = ("encoding",)

    def __init__(self, encoding: bytes) -> None:
        self.encoding = encoding


class Under:
    """A declared value, digested under its identity ``identity`` (``Nested``)."""

    __slots__ = ("identity", "value")

    def __init__(self, value: Any, identity: str) -> None:
        self.value = value
        self.identity = identity


class Declared:
    """A declared value's own value, as ``_declared.declared`` gives it (a
    ``Replaced`` value or entries): a tagged union's variant's content."""

    __slots__ = ("d",)

    def __init__(self, d: Any) -> None:
        self.d = d


class Applied:
    """A value digested under a dynamic identity, as an ``Identity`` digests
    itself (spec 5.10)."""

    __slots__ = ("identity", "value")

    def __init__(self, identity: Identity, value: Any) -> None:
        self.identity = identity
        self.value = value


class Entry:
    """A member of an object or an entry of a map: its key and value, the
    value's encoding or contribution if it is known already, the value's
    path, and whether it is left out when it is null (``omit_none``) or empty
    (``omit_empty``)."""

    __slots__ = ("contribution", "encoding", "key", "omit_empty", "omit_none", "path", "value")

    def __init__(
        self,
        key: Any,
        value: Any,
        path: str,
        encoding: bytes | None = None,
        omit_none: bool = False,
        omit_empty: bool = False,
    ) -> None:
        self.key = key
        self.value = value
        self.path = path
        self.encoding = encoding
        self.omit_none = omit_none
        self.omit_empty = omit_empty
        self.contribution: bytes | None = None


# --- Sinks --------------------------------------------------------------------------

#: A container writes a child whose encoding is at most this many bytes as
#: it is, and a longer one as its digest (spec 3.6).
INLINE_MAX = 32


class Sink(Protocol):
    """Where an encoding is written: what a ``bytearray`` offers for it."""

    def __iadd__(self, b: bytes | bytearray, /) -> Self: ...

    def append(self, byte: int, /) -> None: ...


class HashSink:
    """The encoding of a value being digested, written into its hash."""

    __slots__ = ("hash",)

    def __init__(self) -> None:
        self.hash = hashlib.sha256(_VALUE)

    def __iadd__(self, b: bytes | bytearray, /) -> Self:
        self.hash.update(b)
        return self

    def append(self, byte: int, /) -> None:
        self.hash.update(bytes((byte,)))

    def digest(self) -> Digest:
        return Digest(self.hash.digest())


# While ``explain`` encodes a value: the full encoding of each child written
# as its digest, by that digest, so that it can show what the digest stands
# for. None when digesting, which holds nothing of the kind.
_RECORDING: contextvars.ContextVar[dict[bytes, bytes] | None] = contextvars.ContextVar(
    "quiddity_recording", default=None
)


@contextlib.contextmanager
def recording() -> Iterator[dict[bytes, bytes]]:
    """Records, while it is open, the full encoding of each child written as
    its digest (spec 3.6), by that digest: for ``explain``."""
    children: dict[bytes, bytes] = {}
    token = _RECORDING.set(children)
    try:
        yield children
    finally:
        _RECORDING.reset(token)


class EntrySink:
    """The encoding of a container's child: at most 32 bytes are held, and
    past that the bytes go into the child's own hash, and nothing more is
    held (unless ``explain`` is recording)."""

    __slots__ = ("buf", "full", "hash")

    def __init__(self) -> None:
        self.buf = bytearray()
        self.hash: hashlib._Hash | None = None
        self.full = bytearray() if _RECORDING.get() is not None else None

    def __iadd__(self, b: bytes | bytearray, /) -> Self:
        if self.full is not None:
            self.full += b
        if self.hash is not None:
            self.hash.update(b)
        elif len(self.buf) + len(b) <= INLINE_MAX:
            self.buf += b
        else:
            self.hash = hashlib.sha256(_VALUE)
            self.hash.update(self.buf)
            self.hash.update(b)
        return self

    def append(self, byte: int, /) -> None:
        self += bytes((byte,))

    def contribution(self) -> bytes:
        """C(x) (spec 3.6): the encoding, or the digest and the tag 0x22."""
        if self.hash is None:
            return bytes(self.buf)
        d = self.hash.digest()
        children = _RECORDING.get()
        if self.full is not None and children is not None:
            children[d] = bytes(self.full)
        return d + bytes((T_DIGEST,))


class Contributed:
    """A value already written as its contribution, as a JSON object is when
    the parser hands it over."""

    __slots__ = ("contribution",)

    def __init__(self, contribution: bytes) -> None:
        self.contribution = contribution


# --- Writing ------------------------------------------------------------------------


def encode(x: Any, path: str = "$") -> bytes:
    """The encoding E(x) of a Python value (spec 3)."""
    out = bytearray()
    write(x, out, path)
    return bytes(out)


def contribution(x: Any, path: str = "$") -> bytes:
    """C(x): how a container writes its child ``x`` (spec 3.6)."""
    if type(x) is Contributed:
        return x.contribution
    out = EntrySink()
    write(x, out, path)
    return out.contribution()


def contribution_of_encoding(e: bytes | bytearray) -> bytes:
    """C(x) of a value whose encoding is ``e``."""
    out = EntrySink()
    out += e
    return out.contribution()


def write(x: Any, out: Sink, path: str = "$") -> None:
    """Appends the encoding of ``x`` to ``out``, raising ``QuiddityError`` if
    it has no data-model value. Declared classes are read under their primary
    identity."""
    t = type(x)
    if x is None:
        out.append(T_NULL)
    elif t is bool:
        out.append(T_TRUE if x else T_FALSE)
    elif t is int:
        write_int(x, out)
    elif t is str:
        write_string(wtf8(x), out)
    elif t is float:
        write_number(x, out)
    elif t is list or t is tuple:
        _list(x, out, path)
    elif t is dict:
        _map(_pairs(x, path), out)
    elif t is bytes:
        write_string(x, out)
    else:
        _other(x, out, path)


def write_int(n: int, out: Sink) -> None:
    b = int_bytes(n)
    out += b
    out += len(b).to_bytes(8, "big")
    out.append(T_INT)


def write_number(x: float, out: Sink) -> None:
    """A float, normalized (spec 2.2): one with an integer value is that integer."""
    y = normalize(x)
    if type(y) is int:
        write_int(y, out)
        return
    out += _NAN if math.isnan(y) else struct.pack(">d", y)
    out.append(T_FLOAT)


def write_string(b: bytes, out: Sink) -> None:
    out += b
    out += len(b).to_bytes(8, "big")
    out.append(T_STR)


def write_scalar(v: Any, out: Sink) -> None:
    """Appends the encoding of a data-model value that is not a list, set or
    map: None, a bool, int, float, str, bytes, ``Instant`` or ``Duration``."""
    t = type(v)
    if t is Instant or t is Duration:
        write_int(v.ns, out)
    else:
        write(v, out)


def omitted(c: bytes, none: bool, empty: bool) -> bool:
    """Whether a field whose value's contribution is ``c`` is left out: null
    when ``none``, or empty when ``empty``. Both encodings are short, so
    their contributions are the encodings themselves."""
    return (none and c == NULL) or (empty and is_empty_encoding(c))


def write_map(entries: list[tuple[bytes, bytes]], out: Sink) -> None:
    """Appends a map of entries given as contributions, in canonical order
    (spec 2.5): by the key's contribution, then the value's."""
    entries.sort()
    for ck, cv in entries:
        out += ck
        out += cv
    out += len(entries).to_bytes(8, "big")
    out.append(T_MAP)


def write_set(members: list[bytes], out: Sink) -> None:
    """Appends a set of members given as contributions, in canonical order
    (spec 2.5)."""
    members.sort()
    for c in members:
        out += c
    out += len(members).to_bytes(8, "big")
    out.append(T_SET)


def write_list_end(count: int, out: Sink) -> None:
    out += count.to_bytes(8, "big")
    out.append(T_LIST)


def write_entries(entries: Iterable[Entry], out: Sink) -> None:
    """Appends a map of entries. Keys that are the same data-model value are
    kept as entries with equal keys (spec 2.1)."""
    table = []
    for e in entries:
        cv = _value_contribution(e)
        if not omitted(cv, e.omit_none, e.omit_empty):
            table.append((contribution(e.key), cv))
    write_map(table, out)


def _value_contribution(e: Entry) -> bytes:
    if e.contribution is not None:
        return e.contribution
    if e.encoding is not None:
        return contribution_of_encoding(e.encoding)
    return contribution(e.value, e.path)


def written(entries: list[Entry]) -> list[Entry]:
    """The entries that are written: those whose omission applies are left
    out, deciding it now, and the others keep their values' contributions,
    so that each is computed once."""
    out = []
    for e in entries:
        if not (e.omit_none or e.omit_empty):
            out.append(e)
            continue
        cv = _value_contribution(e)
        if not omitted(cv, e.omit_none, e.omit_empty):
            e.contribution = cv
            out.append(e)
    return out


def _list(items: Sequence[Any], out: Sink, path: str) -> None:
    for i, item in enumerate(items):
        out += contribution(item, f"{path}[{i}]")
    write_list_end(len(items), out)


def _set(items: Iterable[Any], out: Sink, path: str) -> None:
    write_set([contribution(item, f"{path}[]") for item in items], out)


def _map(entries: Iterable[Entry], out: Sink) -> None:
    write_entries(entries, out)


def _pairs(m: Mapping[Any, Any] | Iterable[tuple[Any, Any]], path: str) -> list[Entry]:
    """The entries of a mapping, or of (key, value) pairs."""
    items = m.items() if isinstance(m, Mapping) else m
    return [Entry(k, v, key_path(path, k)) for k, v in items]


def key_path(path: str, key: Any) -> str:
    """The path of a map's value, for error messages: its key's text, or its
    key as the data model holds it."""
    text = key_text(key)
    return f"{path}.{text}" if text is not None else f"{path}[{_model_repr(key)}]"


def _model_repr(x: Any) -> str:
    """How the data model shows ``x``: a tuple as a list, an Enum as its value."""
    t, v = view(x)
    if t == "array":
        return "[" + ", ".join(_model_repr(i) for i in v) + "]"
    if t == "set":
        return "Set([" + ", ".join(_model_repr(i) for i in v) + "])"
    if t == "object":
        return (
            "Map(["
            + ", ".join(f"({_model_repr(e.key)}, {_model_repr(e.value)})" for e in v.entries)
            + "])"
        )
    return repr(v)


def key_text(key: Any) -> str | None:
    """The text of a map key, if its data-model value is text."""
    if type(key) is str:
        return key
    t, v = view(key)
    return v if t == "string" and type(v) is str else None


def _other(x: Any, out: Sink, path: str) -> None:
    t = type(x)
    if t is Encoded:
        out += x.encoding
        return
    if t is Map:
        _map(_pairs(x.entries, path), out)
        return
    if t is Set:
        _set(x.items, out, path)
        return
    if t is Instant or t is Duration:
        write_int(x.ns, out)
        return
    if t is Under:
        write_declared(_declared.declared(x.value, x.identity, path), out, path)
        return
    if t is Declared:
        write_declared(x.d, out, path)
        return
    if t is Applied:
        x.identity._write(x.value, out, path)
        return
    d = _declared.declared(x, _declared.PRIMARY, path)
    if d is not _declared.NOT_DECLARED:
        write_declared(d, out, path)
        return
    if isinstance(x, Enum):
        write(x.value, out, path)
    elif isinstance(x, int):
        write_int(int(x), out)
    elif isinstance(x, float):
        write_number(float(x), out)
    elif isinstance(x, str):
        write_string(wtf8(str(x)), out)
    elif isinstance(x, (bytes, bytearray, memoryview)):
        write_string(bytes(x), out)
    elif isinstance(x, (list, tuple)):
        _list(x, out, path)
    elif isinstance(x, (set, frozenset)):
        _set(x, out, path)
    elif isinstance(x, Mapping):
        _map(_pairs(x, path), out)
    elif isinstance(x, dt.datetime):
        write_int(instant_ns(x), out)
    elif isinstance(x, dt.time):
        write_int(time_ns(x), out)
    elif isinstance(x, dt.date):
        write_string(x.isoformat().encode(), out)
    elif isinstance(x, dt.timedelta):
        write_int(duration_ns(x), out)
    elif isinstance(x, (Decimal, uuid.UUID, Digest)):
        # A Decimal as the General Decimal Arithmetic "to-scientific-string",
        # as pydantic writes it, and as Elixir's Decimal.to_string/1 does.
        write_string(str(x).encode(), out)
    elif isinstance(x, PurePath):
        # Its bytes; text when they are UTF-8, which is the same encoding.
        write_string(os.fsencode(x), out)
    elif isinstance(x, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
        write_string(ip_text(x).encode(), out)
    else:
        raise QuiddityError(f"a {t.__qualname__} has no data-model value", path)


def ip_text(x: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
    """An IP address as spec 2.8 writes it: IPv4 in dotted decimal; IPv6 as
    RFC 5952 compresses it, an IPv4-mapped address with its last 32 bits in
    dotted decimal (which Python before 3.13 does not write), and a zone
    after ``%``."""
    if isinstance(x, ipaddress.IPv4Address):
        return str(x)
    zone = f"%{x.scope_id}" if x.scope_id else ""
    if x.ipv4_mapped is not None:
        return f"::ffff:{x.ipv4_mapped}{zone}"
    return f"{ipaddress.IPv6Address(int(x))}{zone}"


def write_declared(d: Any, out: Sink, path: str) -> None:
    """Appends a declared value as ``_declared.declared`` gives it: a value
    digested in its place, or its entries."""
    if type(d) is _declared.Replaced:
        write(d.value, out, path)
    else:
        write_entries(d, out)


# --- Source values (spec 5.2) -------------------------------------------------------


class Members:
    """A source object's members: its entries, and those with text keys by
    name. A name given more than once keeps each of its values."""

    __slots__ = ("by_name", "entries")

    def __init__(self, entries: list[Entry]) -> None:
        self.entries = entries
        self.by_name: dict[str, list[Any]] = {}
        for e in entries:
            name = key_text(e.key)
            if name is not None:
                self.by_name.setdefault(name, []).append(e.value)


def view(x: Any, path: str = "$") -> tuple[str, Any]:
    """The source type of a Python value (spec 5.2), and its contents: a
    scalar's data-model value, an array's items, a set's members, or an
    object's ``Members``."""
    t = type(x)
    if x is None:
        return "null", None
    if t is bool:
        return "boolean", x
    if t is int:
        return "number", x
    if t is float:
        return "number", normalize(x)
    if t is str:
        return "string", x
    if t is bytes:
        return "bytes", x
    if t is list or t is tuple:
        return "array", x
    if t is dict or t is Map:
        return "object", Members(_pairs(x.entries if t is Map else x, path))
    if t is Set:
        return "set", x.items
    if t is Instant:
        return "instant", x
    if t is Duration:
        return "duration", x
    if t is Under:
        return _view_declared(_declared.declared(x.value, x.identity, path), path)
    if t is Declared:
        return _view_declared(x.d, path)
    if t is Applied:
        # An Identity, read as its JSON form.
        return view(x.value, path)
    if t is Encoded:
        raise TypeError("an encoded value is not a source value")
    if _declared._is_declared(x):
        # A value of a type with its own digest rules (a declared class, or
        # one with __quiddity__) is digested by them only under `any`; any
        # other kind reads its fields, as it reads any object.
        return "object", Members(_pairs(_attributes(x), path))
    if isinstance(x, Enum):
        return view(x.value, path)
    if isinstance(x, int):
        return "number", int(x)
    if isinstance(x, float):
        return "number", normalize(float(x))
    if isinstance(x, str):
        return "string", str(x)
    if isinstance(x, (bytes, bytearray, memoryview)):
        return "bytes", bytes(x)
    if isinstance(x, (list, tuple)):
        return "array", x
    if isinstance(x, (set, frozenset)):
        return "set", list(x)
    if isinstance(x, Mapping):
        return "object", Members(_pairs(x, path))
    if isinstance(x, dt.datetime):
        return "instant", Instant(instant_ns(x))
    if isinstance(x, dt.time):
        return "duration", Duration(time_ns(x))
    if isinstance(x, dt.date):
        return "string", x.isoformat()
    if isinstance(x, dt.timedelta):
        return "duration", Duration(duration_ns(x))
    if isinstance(x, (Decimal, uuid.UUID, Digest)):
        return "string", str(x)
    if isinstance(x, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
        return "string", ip_text(x)
    if isinstance(x, PurePath):
        b = os.fsencode(x)
        try:
            return "string", b.decode("utf-8")
        except UnicodeDecodeError:
            return "bytes", b
    raise QuiddityError(f"a {t.__qualname__} has no data-model value", path)


def _attributes(x: Any) -> dict[str, Any]:
    """An object's attributes, by name: its instance dictionary, or its slots."""
    d = getattr(x, "__dict__", None)
    if d is not None:
        return dict(d)
    names: list[str] = []
    for c in type(x).__mro__:
        slots = getattr(c, "__slots__", ())
        names.extend([slots] if isinstance(slots, str) else slots)
    return {n: getattr(x, n) for n in names if not n.startswith("__") and hasattr(x, n)}


def _view_declared(d: Any, path: str) -> tuple[str, Any]:
    if type(d) is _declared.Replaced:
        return view(d.value, path)
    return "object", Members(d)


def scalar(x: Any, path: str = "$") -> Any:
    """The data-model value of ``x`` if it is not a list, set or map: None, a
    bool, int, float, str, bytes, ``Instant`` or ``Duration``. A list, set or
    map is given as an empty one of its kind, which names it in messages."""
    t, v = view(x, path)
    if t == "array":
        return []
    if t == "set":
        return Set([])
    if t == "object":
        return Map([])
    return v


def check_keys(entries: list[Entry], path: str) -> None:
    """Raises if two keys are the same data-model value, as a flattened
    field's member and another field with the same name are."""
    seen: dict[bytes, Any] = {}
    for e in entries:
        k = encode(e.key)
        if k in seen:
            raise QuiddityError(
                f"the key {scalar(e.key)!r} is given twice (also as {scalar(seen[k])!r})", path
            )
        seen[k] = e.key
