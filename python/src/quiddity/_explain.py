"""An encoding (spec 3) read back and shown as text, to explain a digest.

The encoding is what a digest hashes, so showing it shows exactly what
counted: fields left out are absent, renamed keys have their new names,
quantized values are rounded, and the entries of maps and members of sets
are in canonical order. An encoding is read from its last byte backwards,
as spec 3.1 makes possible."""

from __future__ import annotations

import json
import struct
from typing import Any

from ._model import T_FALSE, T_FLOAT, T_INT, T_LIST, T_MAP, T_NULL, T_SET, T_STR, T_TRUE

_INDENT = "  "


def _u64(e: bytes, end: int) -> int:
    return int.from_bytes(e[end - 8 : end], "big")


def parse(e: bytes, end: int | None = None) -> tuple[tuple[Any, ...], int]:
    """The value whose encoding ends at ``end``, and where that encoding
    starts. A value is a tuple: its kind, then its contents."""
    if end is None:
        end = len(e)
    tag = e[end - 1]
    if tag == T_NULL:
        return ("null",), end - 1
    if tag in (T_FALSE, T_TRUE):
        return ("bool", tag == T_TRUE), end - 1
    if tag == T_INT:
        n = _u64(e, end - 1)
        start = end - 9 - n
        return ("int", int.from_bytes(e[start : end - 9], "big", signed=True)), start
    if tag == T_FLOAT:
        start = end - 9
        return ("float", struct.unpack(">d", e[start : end - 1])[0]), start
    if tag == T_STR:
        n = _u64(e, end - 1)
        start = end - 9 - n
        return ("string", e[start : end - 9]), start
    if tag in (T_LIST, T_SET, T_MAP):
        count = _u64(e, end - 1)
        items = []
        pos = end - 9
        for _ in range(count * 2 if tag == T_MAP else count):
            item, pos = parse(e, pos)
            items.append(item)
        items.reverse()
        if tag == T_MAP:
            entries = list(zip(items[0::2], items[1::2], strict=True))
            return ("map", entries), pos
        return ("list" if tag == T_LIST else "set", items), pos
    raise ValueError(f"not an encoding: tag 0x{tag:02x} at byte {end - 1}")


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _text(b: bytes) -> str:
    """A string's bytes: its text, quoted, if they are text (spec 2.3, lone
    surrogates shown escaped); otherwise their number and hex."""
    try:
        quoted = json.dumps(b.decode("utf-8", "surrogatepass"), ensure_ascii=False)
    except UnicodeDecodeError:
        return f"{_count(len(b), 'byte', 'bytes')} {b.hex()}"
    return "".join(f"\\u{ord(c):04x}" if 0xD800 <= ord(c) <= 0xDFFF else c for c in quoted)


def _scalar(v: tuple[Any, ...]) -> str | None:
    """A value that is not a list, set or map, on one line."""
    kind = v[0]
    if kind == "null":
        return "null"
    if kind == "bool":
        return "true" if v[1] else "false"
    if kind == "int":
        return f"integer {v[1]}"
    if kind == "float":
        return f"float {v[1]!r}"
    if kind == "string":
        shown = _text(v[1])
        return f"string {shown}" if shown.startswith('"') else f"string, {shown}"
    return None


def _header(v: tuple[Any, ...]) -> str:
    one_line = _scalar(v)
    if one_line is not None:
        return one_line
    kind, items = v
    if kind == "list":
        return "list, " + (_count(len(items), "item", "items") if items else "empty")
    if kind == "set":
        return "set, " + (_count(len(items), "member", "members") if items else "empty")
    return "map, " + (_count(len(items), "entry", "entries") if items else "empty")


def _lines(v: tuple[Any, ...], indent: str, out: list[str]) -> None:
    """The lines under a value's header: its items, members or entries."""
    if v[0] in ("list", "set"):
        for item in v[1]:
            out.append(indent + _header(item))
            _lines(item, indent + _INDENT, out)
    elif v[0] == "map":
        for key, value in v[1]:
            shown = _scalar(key)
            if shown is not None and key[0] == "string" and shown.startswith('string "'):
                shown = shown[len("string ") :]  # text keys, quoted, as JSON writes them
            if shown is not None:
                out.append(f"{indent}{shown}: {_header(value)}")
                _lines(value, indent + _INDENT, out)
            else:
                # A key that is a list, set or map.
                out.append(f"{indent}key: {_header(key)}")
                _lines(key, indent + _INDENT * 2, out)
                out.append(f"{indent}value: {_header(value)}")
                _lines(value, indent + _INDENT * 2, out)


def show(e: bytes) -> str:
    """An encoding as indented text, one value, item, member or entry a line."""
    v, start = parse(e)
    if start != 0:
        raise ValueError(f"not one encoding: {start} bytes before it")
    out = [_header(v)]
    _lines(v, _INDENT, out)
    return "\n".join(out)
