"""Stable, configurable digests that capture the essence of values.

A digest is the same in every language that implements quiddity, on every
platform, and in every release. Which parts of a value count is an
*identity*: a declared class's fields, with options in ``Annotated``
markers, or an :class:`Identity` as data, which applies to any value.

>>> import quiddity
>>> str(quiddity.digest({"title": "Moby Dick"}))
'sha256:2b9a626f5983b54b439c22562ed18f65a0331e34e4788d0471706330ed9cc541'

The encoding is specified in ``QUIDDITY_SPEC.md``, in the repository at
https://github.com/univalent-cc/quiddity.
"""

from typing import Any

from . import _declared, _explain, _json, _value
from ._declared import digestible
from ._digest import Digest
from ._errors import InvalidIdentity, QuiddityError
from ._identity import Identity, identity_of
from ._markers import (
    AsSet,
    Decimals,
    Flatten,
    Hex,
    Nested,
    OmitEmpty,
    OmitNone,
    Quantize,
    Rename,
    Skip,
    Tagged,
    Unit,
)

__all__ = [
    "AsSet",
    "Decimals",
    "Digest",
    "Flatten",
    "Hex",
    "Identity",
    "InvalidIdentity",
    "Nested",
    "OmitEmpty",
    "OmitNone",
    "Quantize",
    "QuiddityError",
    "Rename",
    "Skip",
    "Tagged",
    "Unit",
    "digest",
    "digest_json",
    "digestible",
    "encoding",
    "explain",
    "identity_of",
]

__version__ = "0.1.0a1"

# The public classes are documented, and shown in tracebacks, as quiddity's.
for _cls in (Digest, Identity, InvalidIdentity, QuiddityError):
    _cls.__module__ = "quiddity"
del _cls


def digest(value: Any, identity: str | Identity = "primary") -> Digest:
    """The digest of ``value``, under an identity.

    ``identity`` is the name of one of a declared class's identities
    (``"primary"`` by default), or an :class:`Identity`, which applies to
    any value. Raises :class:`QuiddityError` if the value has no digest.

    Values are read as their JSON forms would be, except where the data
    model says more than JSON: a ``datetime`` is an instant, the same in
    any time zone; a ``set`` is a set, whose order does not count; bytes
    are bytes; and dict keys keep their types.

    >>> a = digest({"b": 1, "a": [1.0, "x"]})
    >>> a == digest({"a": [1, "x"], "b": 1})
    True
    >>> digest(object())
    Traceback (most recent call last):
    ...
    quiddity.QuiddityError: a object has no data-model value (at $)
    """
    if isinstance(identity, Identity):
        return identity.digest(value)
    out = _value.HashSink()
    domain = _write(value, identity, out)
    d = out.digest()
    return d.in_domain(domain) if domain is not None else d


def digest_json(text: str | bytes | bytearray, identity: str | Identity = "primary") -> Digest:
    """The digest of JSON text, under an identity as :func:`digest` takes it.

    The text is read as spec 2.7 maps JSON onto the data model: an integer
    from -2^63 to 2^64 - 1 is exact, any other number is the nearest binary64
    value, and an object with a repeated member name keeps every member
    (spec 2.1). Text that is not JSON raises :class:`QuiddityError`.

    >>> digest_json('{"b": 1, "a": [1.0, "x"]}') == digest({"a": [1, "x"], "b": 1})
    True
    """
    if isinstance(identity, Identity):
        return identity.digest(_json.parse(text))
    if identity != _declared.PRIMARY:
        return digest(_json.parse(text), identity)  # an error: JSON is not a declared class
    return _json.digest(text)


def encoding(value: Any, identity: str | Identity = "primary") -> bytes:
    """The encoding of ``value`` (spec section 3), the bytes its digest
    hashes, under an identity as :func:`digest` takes it.

    >>> encoding([True]).hex()
    '03000000000000000130'
    """
    if isinstance(identity, Identity):
        return bytes(identity._encode(value))
    return bytes(_encode(value, identity)[0])


def explain(value: Any, identity: str | Identity = "primary") -> str:
    """Why ``value`` has the digest it has, under an identity as
    :func:`digest` takes it: the digest, its domain if it has one, and the
    value that was hashed, as text.

    The value shown is read back from the bytes the digest hashes, so it is
    exactly what counted: fields left out are absent, renamed keys have their
    new names, numbers are normalized and quantized values rounded, and the
    entries of maps and members of sets are in their canonical order (spec
    2.5). A value inside a list, set or map whose encoding is longer than 32
    bytes is hashed as its digest (spec 3.6), which is shown after it. Two
    values have the same digest when their explanations are the same.

    >>> print(explain({"title": "Dune", "pages": 412.0, "tags": {"war", "sf"}}))
    digest: sha256:8f86c5140700dbe9bf2849942fd5840d64e0fcc45b7040994e908c564be9b32e
    map, 3 entries
      "pages": integer 412
      "tags": set, 2 members
        string "sf"
        string "war"
      "title": string "Dune"
    """
    with _value.recording() as children:
        if isinstance(identity, Identity):
            encoded, domain = identity._encode(value), identity.domain
        else:
            encoded, domain = _encode(value, identity)
    d = Digest.of_encoding(encoded)
    lines = [f"digest: {d.in_domain(domain) if domain is not None else d}"]
    if domain is not None:
        lines.append(f"domain: {domain}")
    lines.append(_explain.show(bytes(encoded), children))
    return "\n".join(lines)


def _encode(value: Any, identity: str) -> tuple[bytearray, str | None]:
    """The encoding of ``value`` under a declared class's identity, and the
    identity's domain: for :func:`encoding` and :func:`explain`, which give
    the bytes."""
    out = bytearray()
    return out, _write(value, identity, out)


def _write(value: Any, identity: str, out: _value.Sink) -> str | None:
    """Writes the encoding of ``value`` under a declared class's identity,
    as it is read, and gives the identity's domain."""
    if not isinstance(identity, str):
        raise TypeError(f"an identity is a name or an Identity, not {identity!r}")
    d = _declared.declared(value, identity, "$")
    if d is not _declared.NOT_DECLARED:
        _value.write_declared(d, out, "$")
        return _declared.domain(value)
    if identity != _declared.PRIMARY:
        raise QuiddityError(
            f"a {type(value).__qualname__} is not a declared class, so it has no identity "
            f"{identity!r}"
        )
    _value.write(value, out, "$")
    return None
