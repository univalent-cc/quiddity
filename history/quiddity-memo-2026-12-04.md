# Memo to Quiddity's maintainers: reading JSON text

*2026-12-04. From building Sykes's Identities layer in Elixir. That layer
digests byte strings and JSON texts with Quiddity and keeps the first 16
bytes. Checked against `QUIDDITY_SPEC.md` (Version 1 Draft) and every
implementation in `quiddity/`:*

- *`test-vectors/qref.py`, the generator of the vectors;*
- *`python/`;*
- *`typescript/` (`dist/`);*
- *`rust/` 0.1.0-alpha.1, through `serde_json`, with and without
  `arbitrary_precision`;*
- *`elixir/quiddity` 0.1.0-alpha.1, on Elixir 1.20.0 / OTP 29.*

## Summary

Every implementation **encodes and digests** correctly: the vectors pass,
and the Elixir library's number rounding matched an exact rounding on
20,012 hard cases.

They differ in how they **read JSON text** into the data model:

- **The Elixir library is the outlier.** It refuses lone surrogate escapes
  and numbers beyond binary64. It crashes on one integer literal. It has no
  public way to digest a JSON text. `qref.py`, Python and TypeScript all
  give the spec's WTF-8 strings and give +∞ for those numbers.
- **Rust has no JSON reader of its own.** Through `serde_json`, it refuses
  lone surrogates, and refuses large numbers unless `arbitrary_precision`
  is on. It silently keeps the last of repeated member names.
- **Repeated member names have four behaviours** across the readers. The
  vector generator keeps both members, while three of the libraries refuse
  the object. The spec leaves the case undefined.
- **Overflow is settled in practice but not in the spec.** Every reader
  that accepts `1e400` gives +∞, but the spec's wording reads literally as
  DBL_MAX.

The Sykes layer reads JSON itself, matches `qref.py`, Python and TypeScript
on every case below, and gives Quiddity the value to encode and digest. It
refuses repeated names, as its own spec requires.

## 1. One table

128-bit digests, first 8 hex digits. "err" is a refusal.

| JSON text | `qref.py` | Python | TypeScript | Rust (serde_json) | Rust + `arbitrary_precision` | Elixir |
|---|---|---|---|---|---|---|
| `"\ud800"` | 09909f42 | 09909f42 | 09909f42 | err | err | err |
| `"\udc00\ud800"` | b63f59ab | b63f59ab | b63f59ab | err | err | err |
| `1e400` | d4553536 (+∞) | d4553536 | d4553536 | err | d4553536 | err |
| `-1e400` | fca22aad (−∞) | fca22aad | fca22aad | err | fca22aad | err |
| `1.7976931348623159e308` | d4553536 | d4553536 | d4553536 | err | d4553536 | err |
| `1` and 400 zeros | d4553536 | d4553536 | d4553536 | err | d4553536 | **raises KeyError** |
| `{"k":1,"k":2}` | 2996e6e2 (both members) | err | err | a20d0530 (= `{"k":2}`) | a20d0530 | err |
| `{"k":1,"k":2}` | 2996e6e2 | err | err | a20d0530 | a20d0530 | err |
| `-9223372036854775809` | c7b5dd5b | c7b5dd5b | c7b5dd5b | c7b5dd5b | c7b5dd5b | c7b5dd5b |
| `18446744073709551617` | ea68dd72 | ea68dd72 | ea68dd72 | ea68dd72 | ea68dd72 | ea68dd72 |

How each column was read:

- **`qref.py`:** `qref.from_json`.
- **Python:** `quiddity.parse_json` then `digest`.
- **TypeScript:** `digestJson`.
- **Rust:** `serde_json::from_str::<Value>` then `.quiddity()`.
- **Elixir:** `Quiddity.JSON.decode` then `Quiddity.digest!`.

Reference values for the hashes in the table:

- `09909f42` is the digest of the bytes `ED A0 80`, which is the `values`
  vector "text lone high surrogate".
- `d4553536` is the digest of +∞, which is Appendix A's `+∞` row.

## 2. The Elixir library

### 2.1 Lone surrogate escapes are refused

```elixir
Quiddity.JSON.decode(~S("\ud800"))        #=> {:error, "not JSON: :unexpected_end"}
Quiddity.JSON.decode(~S("a\udc00"))       #=> {:error, "not JSON: {:unexpected_sequence, \"\\\\udc00\"}"}
Quiddity.JSON.decode(~S({"\ud800":1}))    #=> {:error, "not JSON: :unexpected_end"}
Quiddity.Identity.from_json(~S({"root":"any","domain":"\ud800"}))  #=> {:error, ... "not JSON" ...}
```

**What the spec says:** §2.7 maps a string to "its text (2.3), after
escapes are decoded", and §2.3 writes each lone surrogate as WTF-8.
Appendix B calls this out ("Lone surrogates: … Encoded as WTF-8"). The
other implementations agree with the spec (table).

**Cause:** OTP's `:json` decoder refuses unpaired surrogate escapes. A fix
needs either a string decoder of its own or a pre-pass that rewrites those
escapes.

### 2.2 Numbers beyond binary64 are refused as "not JSON"

**Examples:** `1e400`, `-1e400` and `1.7976931348623159e308`, as in the
table.

**What we measured:**
- These are valid JSON, and the other readers give ±∞ for them.
- In a differential against an exact rounding (§5), the library refused
  4,354 of 20,012 numbers. Every one of them was at or above the point
  where round-to-nearest overflows (about 1.7976931348623158e308).
- Below that point, all its digests were correct.

### 2.3 Crash on an integer literal beyond binary64

```elixir
Quiddity.JSON.decode("1" <> String.duplicate("0", 400))
#=> raises KeyError: key :original not found in: %ArgumentError{message: "... not a number ..."}
```

**Cause:**
1. `integer/1` calls `:erlang.float(n)` for an integer outside
   −2^63 … 2^64 − 1, which raises `badarg` beyond binary64's range.
2. The `rescue e in ErlangError` clause in `decode/1`
   (`lib/quiddity/json.ex`, line 28) catches it and reads `e.original`.
3. The exception it gets is an `ArgumentError`, which has no `original`
   field, so reading it raises `KeyError`.

The other readers give +∞ here.

### 2.4 No public way to digest a JSON text

Python has `parse_json`, and TypeScript has `parseJson` and `digestJson`.
Elixir's equivalent, `Quiddity.JSON`, is `@moduledoc false`, although the
library's own `test/vectors_test.exs` uses it.

Users are steered toward Elixir's `JSON` module instead:

- The README's "Identities as data" says an identity applies to "a map
  decoded from JSON".
- `examples/digest_json.exs` uses `Quiddity.digest(JSON.decode!(text), …)`.

Elixir's `JSON` doesn't follow §2.7:

| JSON text | Elixir `JSON.decode` | §2.7 |
|---|---|---|
| `18446744073709551617` | that integer, exactly: digest `884a561d…` | binary64 2^64, the integer 2^64: `ea68dd72…` (the `json` vector) |
| `{"k":1,"k":2}` | `%{"k" => 1}`, the second member dropped | undefined (§4 B2) |
| `"\ud800"` | refused | WTF-8 |

**Suggestion:** a public `Quiddity.digest_json/2` and
`Quiddity.parse_json/1`, like the Python and TypeScript ones, with the
example changed to use them.

### 2.5 ±∞ and NaN can't be given to `Quiddity.digest/1`

`Quiddity.digest!({:float, :infinity})` raises "a tuple has no data-model
value".

**Why it matters:** `Quiddity.Value`'s docs list
`{:float, :nan | :infinity | :neg_infinity}` as the data model's form for
floats the BEAM can't hold, but `Value.from/1` rejects them. Only a
hand-written `Quiddity.Encoder` can produce them; Sykes uses one.

**Suggestion:** accept them in `from/1`, or document that only an encoder
can produce them.

## 3. Rust

The crate digests a `serde_json::Value` (`features.rs`), but it has no JSON
reader of its own. So what a JSON text digests to depends on `serde_json`
and its features:

- **Lone surrogate escapes are always refused.** `serde_json` reports "lone
  leading surrogate in hex escape", because a Rust `String` can't hold one.
  To follow §2.3, the crate would need its own reader, as TypeScript has,
  or a `serde_json` value type that keeps WTF-8.
- **Large numbers depend on a feature.** Numbers beyond binary64 are refused
  ("number out of range") unless `arbitrary_precision` is on. With it on,
  `features.rs` gives ±∞, as its comment says ("rounding gives an
  infinity").
- **Repeated names keep the last member, silently.** Python, TypeScript and
  Elixir refuse the object instead.

## 4. The spec

### B1. Overflow: specify ±∞

§2.7 says "Converted to the nearest binary64 value (ties to even)".

- **Read literally**, `1e400`'s nearest binary64 value is DBL_MAX. That is a
  finite integer, so §2.2 makes it the *integer* 1797…(309 digits).
- **Every reader that accepts it** gives +∞ instead (table): `qref.py`,
  Python, TypeScript, and Rust with `arbitrary_precision`. That is IEEE 754
  roundTiesToEven, which the spec lists as a normative reference.

Saying "roundTiesToEven, so beyond the largest finite value it is ±∞" would
match the implementations.

### B2. Repeated member names: choose one behaviour

§2.7 only says "This mapping is defined for objects without duplicate
names". The readers do four different things:

| Behaviour | Readers |
|---|---|
| keep both, as a multiset | `qref.py` (`object_pairs_hook=Map`) |
| refuse | Python, TypeScript, Elixir library |
| keep the last | Rust (`serde_json`) |
| keep the first | Elixir's own `JSON` module (the example's route) |

The vector generator disagrees with three of the libraries, so a vector
here would currently fail somewhere. The spec should say which behaviour is
right. It should also say that names are compared after decoding, as in
`{"k":1,"k":2}`.

### B3. §2.7 is only a SHOULD

JSON digests agree across languages only if every implementation that reads
JSON follows the mapping, so this should be a MUST.

### B4. §3.8 and refusing a number

It's unclear whether "MAY impose lower limits on the size of values it
accepts" lets a reader refuse `1e400` or `1e99999999999`.

- **If it does,** the Rust and Elixir refusals conform, but digests then
  depend on the reader.
- **If it doesn't,** they are bugs.

### B5. Smaller points

- **Integers just outside the range.** `-9223372036854775809` rounds to
  exactly −2^63, so it equals `-9223372036854775808`. Likewise
  `18446744073709551617` equals 2^64. All readers agree on this; it is
  surprising enough for an informative note and a vector.
- **The bytes of the text.** RFC 8259 requires UTF-8. The spec doesn't say
  whether raw WTF-8 surrogate bytes (`ED A0 80`) in the text are an error
  or a string equal to `"\ud800"`.

## 5. What passed

- **Vectors:** all 31 `json` vectors, and the 15 string, bytes and
  code-point `values` vectors, pass at 128 bits in Elixir. That includes
  the lone-surrogate code-point vectors, given as bytes.
- **Rounding differential:** the Elixir library's
  `Quiddity.JSON.decode` + `Quiddity.digest!` was compared with an exact
  rational rounding to binary64 (ties to even) on 20,012 numbers:
  - 20,000 random decimals with 1–31 digits, optional fractions, and
    exponents near −340, −323, −308, 0, 22, 300 and 308;
  - 12 hard cases: 2^53 + 1 written as `.0`, the subnormal halfway points
    `2.4703282292062327e-324` and `…28e-324`, the smallest normal and
    DBL_MAX boundaries, and integers just above 2^64.

  There were **0 differing digests**. The only differences were §2.2's
  refusals.

## 6. Vectors to add to the `json` section

Values are from `qref.py` (128-bit digest, first 8 hex digits). The first
three groups need no spec change.

| Text | Expected |
|---|---|
| `"\ud800"` | 09909f42, as `values` "text lone high surrogate" |
| `"\udc00\ud800"` | b63f59ab, as `values` "text low then high surrogate" |
| `"a\udfff"` | as `values` "text surrogate after a scalar value" |
| `-9223372036854775809` | c7b5dd5b, equal to `-9223372036854775808` |
| `2.4703282292062328e-324` | the smallest subnormal |
| `2.4703282292062327e-324` | integer 0 |
| `1.7976931348623158e308` | DBL_MAX, as an integer |
| `1e400`, `1.7976931348623159e308`, `1` and 400 zeros | d4553536 (+∞), once B1 says so |
| `-1e400` | fca22aad (−∞), once B1 says so |
| `{"k":1,"k":2}`, `{"k":1,"k":2}` | once B2 is decided |

**What these would catch:**
- The surrogate rows catch §2.1 in Elixir and the Rust refusal.
- The overflow rows catch §2.2 and §2.3 in Elixir, and Rust without
  `arbitrary_precision`.
- The duplicate rows show the four-way split in B2.
