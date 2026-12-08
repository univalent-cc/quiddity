"""The types of spec 2.8, which the data model has no kind for, for the
`types` test vectors: each value given by its parts, and the data-model
value it maps to: a string.

A case is {"type": name, "of": parts}, where name and parts are

    date         {"year", "month", "day"}
    year_month   {"year", "month"}
    month_day    {"month", "day"}
    decimal      {"sign": 0 or 1, "coefficient": digits, "exponent": int}
                 or {"sign": 0 or 1, "special": "Infinity" or "NaN"}
    uuid         {"hex": 32 hex digits}
    digest       {"hex": its 32, 16 or 8 bytes in hex}
    path         {"unix": its bytes in hex}
    ipv4         {"octets": [4 integers]}
    ipv6         {"segments": [8 integers], "zone": text?}
    socket_v4    {"octets": [4 integers], "port": int}
    socket_v6    {"segments": [8 integers], "port": int, "scope_id": int,
                  "flowinfo": int}

Dates, years and months and months and days are in the ISO 8601 calendar.
The vectors give values, not how a language stores them: a language makes
each value in every type of its own that holds such values, and each must
digest as the vector says.
"""


def text(t, of):
    """The string a value of type `t` with parts `of` maps to: text, or
    bytes for a path."""
    return globals()["_" + t](of)


def year(y):
    if 0 <= y <= 9999:
        return f"{y:04d}"
    return ("+" if y > 0 else "-") + f"{abs(y):06d}"


def _date(of):
    return f"{year(of['year'])}-{of['month']:02d}-{of['day']:02d}"


def _year_month(of):
    return f"{year(of['year'])}-{of['month']:02d}"


def _month_day(of):
    return f"{of['month']:02d}-{of['day']:02d}"


def _decimal(of):
    """General Decimal Arithmetic's to-scientific-string."""
    sign = "-" if of["sign"] else ""
    if "special" in of:
        return sign + of["special"]
    c, e = of["coefficient"].lstrip("0") or "0", of["exponent"]
    adjusted = e + len(c) - 1
    if e <= 0 and adjusted >= -6:
        if e == 0:
            return sign + c
        point = len(c) + e
        if point > 0:
            return sign + c[:point] + "." + c[point:]
        return sign + "0." + "0" * -point + c
    mantissa = c[0] + ("." + c[1:] if len(c) > 1 else "")
    return f"{sign}{mantissa}E{'+' if adjusted >= 0 else '-'}{abs(adjusted)}"


def _uuid(of):
    h = of["hex"].lower()
    assert len(h) == 32
    return "-".join([h[:8], h[8:12], h[12:16], h[16:20], h[20:]])


def _digest(of):
    b = bytes.fromhex(of["hex"])
    return {32: "sha256:", 16: "sha256-128:", 8: "sha256-64:"}[len(b)] + b.hex()


def _path(of):
    return bytes.fromhex(of["unix"])


def _ipv4(of):
    return ".".join(str(o) for o in of["octets"])


def ipv6(segments):
    """RFC 5952, section 4, with an IPv4-mapped address's last 32 bits in
    dotted decimal (spec 2.8)."""
    assert len(segments) == 8
    if segments[:6] == [0, 0, 0, 0, 0, 0xFFFF]:
        a, b = segments[6], segments[7]
        return "::ffff:" + _ipv4({"octets": [a >> 8, a & 255, b >> 8, b & 255]})
    best, best_len, i = None, 1, 0
    while i < 8:
        if segments[i] == 0:
            j = i
            while j < 8 and segments[j] == 0:
                j += 1
            if j - i > best_len:
                best, best_len = i, j - i
            i = j
        else:
            i += 1
    hexes = [f"{s:x}" for s in segments]
    if best is None:
        return ":".join(hexes)
    return ":".join(hexes[:best]) + "::" + ":".join(hexes[best + best_len:])


def _ipv6(of):
    return ipv6(of["segments"]) + (f"%{of['zone']}" if of.get("zone") else "")


def _socket_v4(of):
    return f"{_ipv4(of)}:{of['port']}"


def _socket_v6(of):
    scope = f"%{of['scope_id']}" if of.get("scope_id") else ""
    return f"[{ipv6(of['segments'])}{scope}]:{of['port']}"
