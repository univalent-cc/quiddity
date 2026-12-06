"""Digesting holds nothing of the value: a container keeps only its
children's contributions (spec 3.6), at most 33 bytes each. Copying the input
is not a conformance failure, but it is a performance bug, so this measures
the memory allocated while digesting a few megabytes and requires it to be a
small fraction of them.

Each string is encoded as UTF-8 while it is hashed, so the bound allows one
string's worth (100 kB here) besides."""

import tracemalloc
from collections.abc import Callable
from typing import Any, TypedDict

import quiddity as q

# Far above what digesting needs, and far below the size of the data, so that
# it fails only if the value, or a large part of it, is copied.
BOUND = 1_000_000


class Record(TypedDict):
    id: int
    body: str
    tags: set[str]
    nested: dict[str, list[str]]


class Catalogue(TypedDict):
    records: list[Record]


def peak(f: Callable[[], Any]) -> int:
    """The most bytes allocated at once while ``f`` runs, beyond those
    already allocated when it starts."""
    tracemalloc.start()
    try:
        base = tracemalloc.get_traced_memory()[0]
        f()
        return tracemalloc.get_traced_memory()[1] - base
    finally:
        tracemalloc.stop()


def test_digesting_holds_nothing_of_the_value() -> None:
    # Under a map, whose entries are sorted: the records must not be held
    # to sort them.
    records = [
        {
            "id": i,
            "body": "x" * 100_000,
            "tags": ["a", "b" * 40],
            "nested": {"k": ["y" * 1000, "z" * 1000]},
            "ignored": "w" * 10_000,
        }
        for i in range(40)
    ]
    data = {"records": records}
    catalogue = q.Identity(Catalogue)
    for what, f in [
        ("q.digest", lambda: q.digest(data)),
        ("an identity", lambda: catalogue.digest(data)),
    ]:
        assert peak(f) < BOUND, what
