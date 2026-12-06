# Proposal: bounded entries (2026-12-05)

A proposal for a format change and its implementation. Adopted on
2026-12-05 as D24, with the recommendations of section 4, and implemented
as planned: Rust's dynamic identities read values as they are serialized,
with no tree (section 5), and `explain` shows a long child's digest with
its contents beneath it.

## 1. The problem

The canonical order (spec 2.5, D13) sorts a set's members and a map's
entries by their full encodings, and a container's encoding (3.6, 3.7) is
its children's full encodings in that order. So to hash a map, an
implementation must have every entry's bytes in hand, sorted: it holds
them, or encodes them again for each comparison.

D13 weighed this against per-entry hashing on CPU cost only ("costs a
SHA-256 per entry"); the memory it forces is mentioned once, as no change
("Sorting needs each entry encoded into a buffer … as before"). In
practice:

- Every implementation holds the encoding of each map and set it is
  inside, and, as built until today, copied it again at each level of
  nesting.
- Python, TypeScript and Elixir also hold the whole encoding of the value
  before hashing it. Rust streams into the hash, except under maps and
  sets.
- Rust's dynamic identities make two full copies of their input: the
  source tree (`identity/source.rs`, `Src`) and the data-model tree
  (`identity/value.rs`, `Val`) before encoding.

Measured (Python, a list of 200 records holding 60 MB of text): the current
package holds 65 MB extra while digesting it; the prototype of the rule
below holds 0.1 MB, in the same time.

## 2. The rule

Every child of a container (a list's item, a set's member, a map's key or
value) is written as its **contribution**:

```
C(x) = E(x)              if E(x) is at most 32 bytes
C(x) = S(x) ‖ [0x22]     otherwise
```

where `S(x)` is the structural digest of `x` (4.1), and `0x22` is a new tag,
used only here. Containers are encoded from their children's contributions,
and sorted by them:

```
E(list) = C(v1) ‖ … ‖ C(vn) ‖ u64be(n) ‖ [0x30]
E(set)  = C(m1) ‖ … ‖ C(mn) ‖ u64be(n) ‖ [0x31]   members in canonical order
E(map)  = C(k1) ‖ C(v1) ‖ … ‖ C(kn) ‖ C(vn) ‖ u64be(n) ‖ [0x32]
```

Canonical order (2.5) is the same as now, but on contributions: members by
`C(m)`; entries by `C(k)`, then `C(v)` among equal keys; byte strings
compared lexicographically, a proper prefix first.

Everything else is unchanged: scalars, `S(v)`, domains, text forms, the JSON
mapping, identities.

### What follows from it

- **One traversal, bounded state.** A child is written once, into a sink
  that keeps at most 32 bytes; past that it hashes what it has and streams
  the rest into that hash, keeping nothing. A container keeps its children's
  contributions (at most 33 bytes each) until it can sort them, and a list
  keeps none, since it writes each as it comes. Nothing larger than 33 bytes
  of the input is held anywhere, at any depth. Work grows with the input's
  size, never with its depth: each byte is hashed once, in the innermost
  large value that contains it, and each digest once more, by its parent.
- **A large value's contribution is its own digest.** So a value can be
  built from the inside out, as a JSON parser's hooks build it, from its
  children's contributions alone, and its digest read off the result. The
  prototype gives the same digest both ways on 5,000 random nested values.
- **Small containers encode as today.** A container whose children all
  encode to 32 bytes or fewer gives the same encoding, and digest, as now:
  2,000 random maps of small entries matched today's digests exactly. The
  examples in Appendix A are all of that kind, and keep their digests.
- **Redaction (R5) comes with it.** A large child is already represented by
  its digest, so whoever has the digest can compute the parent's digest
  without the child.
- **Encodings stay parseable from the end.** `0x22` is fixed-size (32 bytes
  before it), and no other encoding ends with it. Distinct values have
  distinct encodings, except through a SHA-256 collision, which digests
  already rely on.

## 3. The threshold

Measured with the prototype on 50,000 record-like values (ids, names,
emails, short titles, tags, an address, a timestamp), about 1.35 million
children:

| Threshold | Children hashed separately | Time (Python prototype) | Most held per map entry |
|---|---|---|---|
| 32 bytes | 16.1% | 0.90 s | 66 bytes |
| 64 bytes | 7.8% | 0.86 s | 130 bytes |
| 128 bytes | 3.7% | 0.85 s | 258 bytes |

A larger threshold saves a few percent of time here, and keeps more digests
as they are today, but lets a map hold up to the threshold's worth of each
entry: a copy of the input, which is what this change is meant to stop. At
32, a contribution is never larger than a digest, so what a map holds is a
table of digests and short values. The cost is one extra SHA-256 block or
two for each child of 33 bytes or more; Rust will feel that more than
Python, and should be benchmarked (section 6).

## 4. Decisions

1. **The threshold.** Recommended: **32 bytes**, as above.
2. **Lists included.** Recommended: **yes**. Without them, a list of large
   values must still be written in full inside its parent, so a JSON
   parser's hooks (which see a list only after its items) cannot work from
   contributions, and a list of records nested in a map would be held
   whole. One rule for every container is also simpler to specify.
3. **The tag and the digest.** Recommended: **`0x22`**, the tag R5 set aside
   for a digest standing in for a value, and **`S(x)`** itself as the
   digest, so that a large value's contribution is its digest.
4. **The version.** The format changes for every value with a child larger
   than 32 bytes, which is most real data. Recommended: keep `quiddity/1`,
   since the spec is a draft and every package is an alpha, and tell the
   one known outside user (Sykes, per the memo of 2026-12-04) that their
   digests change.
5. **Rust's dynamic identities.** They must stop building `Src` and `Val`
   (section 5). Recommended: apply an identity as a serde serializer, as the
   value arrives, and handle the three cases that need to see ahead (below)
   by applying every candidate at once, which costs time for those values
   but copies nothing. An alternative, a separate path for a borrowed
   `serde_json::Value` that can look things up directly, adds public API and
   is not needed for this change.
6. **`explain`.** A large child is now a digest in the encoding.
   Recommended: `explain`, which has the value, shows the digest and, under
   it, the child's own contents, so it explains as much as it does today.

## 5. Where each implementation copies, and the fix

Under the rule, every implementation writes into one of three sinks: the
**hash** (the value being digested), an **entry** sink (a child: at most 32
bytes kept, then its own hash), or a **buffer** (only for `encoding` and
`explain`, which return or show the bytes).

### Rust

| Now | Fix |
|---|---|
| `SetEncoder` and `Entries` buffer children's full encodings, and copy them into the parent's buffer when the parent is a map or set | an entry sink per child; tables of fixed-size contributions (`[u8; 33]` and a length: no allocation per child) |
| `ListEncoder` writes items straight through | an entry sink per item, its contribution written at once; no table |
| `FieldsEncoder` (derived structs) writes in place, ordered at expansion | values through entry sinks; the derive orders fields by their names' contributions, so names of 24 bytes or more are ordered by their digests, computed at expansion (`sha2` in `quiddity-derive`) |
| D21's buffered map for flattened structs | a table of contributions, like any map |
| `quiddity::serde`: maps and sequences buffered as above | the same sinks and tables |
| `Identity::digest`: builds `Src`, then `Val`, then encodes | an applier that is a serde `Serializer`: each value is read with its kind as it arrives and written into sinks. Kinds needing to see ahead: a union of object alternatives (chosen by member names), and internally or adjacently tagged unions whose tag comes after other members (serde writes the tag first; a `serde_json::Map` in key order may not). For these, the members are applied under every candidate at once, and the losers dropped when the choice is known: no copy, more work for those values only |

`no_std` without `alloc` keeps working for lists and derived structs (the
sinks are fixed-size); maps and sets need `alloc` for their tables, as now.
Public API: unchanged.

### Python

| Now | Fix |
|---|---|
| Everything writes into one `bytearray`, hashed at the end | a sink object with the bytearray's `+=` and `append`, so most writing code is unchanged; the hash sink at the top |
| Map entries written in place in key order (today's interim change), sets buffered per member | entry sinks per child; tables of contributions. Errors are reported in source order again |
| Declared classes: fields omitted when null or empty, checked on the written bytes | checked on the contribution (null and empty encodings are always short) |
| `digest_json`: objects as lists of parts, held until the end | the object hook returns the object's contribution; the top-level digest is read off the final contribution |
| `encoding()` returns bytes; `explain` | a buffer sink, as now |

### TypeScript

| Now | Fix |
|---|---|
| `Writer` grows one buffer, hashed at the end; `sha256()` is one-shot | an incremental `Sha256` class from the existing implementation; `Writer` gains hash and entry modes |
| Map entries in place in key order, set members buffered | entry sinks and contribution tables, as in Python |
| `identity.encoding()`, `explain` | buffer mode |

### Elixir

| Now | Fix |
|---|---|
| `Quiddity.Encoder` accumulates iodata, hashed at the end. Large binaries are referenced, but every small encoding is copied into the iodata, so a long list of numbers is held whole | the encoder's sink: `:crypto` hash state at the top, an entry state (at most 32 bytes, then its own hash) for children |
| Map values kept as iodata until sorted; sets flatten members | contribution tables |
| The identity applier returns iodata for each value | it writes into the encoder's sink, as Python's and TypeScript's appliers do |
| The derive's fields, `flatten`'s captured entries, the Ash bridge | contributions |

Public API: unchanged (`Quiddity.Encoder`'s functions stay).

## 6. Plan

1. **Spec and reference.** Spec text for 2.5, 3.1, 3.2 (the tag), 3.6, 3.7,
   a new section defining contributions, the informative note on order in
   2.5, section 6's notes on Rust's writers, and a new Appendix A row with a
   large child. `qref.py`, `qident.py` and `generate.py` implement the rule.
   New vectors: children of exactly 32 and 33 bytes (strings of 23 and 24
   bytes), a large key, equal keys with large values, a set of equal large
   members, a list of large items, nesting several levels deep, a struct
   field name of 24 bytes, and a top-level large value. All vectors
   regenerated; `DESIGN.md` gets a decision superseding D13's order on full
   encodings, with the reasoning above.
2. **Rust encoder**, then **Rust's dynamic identities** (the largest piece).
3. **Python**, **TypeScript**, **Elixir**, each against the new vectors.
4. **`explain`** in Python and TypeScript (the digest, then the child's
   contents), with the Python/TypeScript text parity check updated.
5. **Verification.**
   - Every implementation passes the regenerated vectors.
   - A cross-check of each implementation against the reference on several
     thousand random values, large and nested ones included.
   - Memory: an automated test in Rust (a counting allocator) and in Python
     (`tracemalloc`) that digesting about 100 MB of nested data holds no more
     than a small fixed amount; a one-off measurement in TypeScript and
     Elixir.
   - A Rust benchmark, before and after, on record-like data and on large
     nested data, to put a number on the per-child hashing at 32 bytes.

Rough size: the spec and reference are a day's work; Rust's encoder a day;
Rust's dynamic identities two or three; Python, TypeScript and Elixir about
a day each; `explain` and verification a day.

## 7. What changes for users

- Digests of values with a child larger than 32 bytes change: most records,
  any long string inside a container, most identities' own digests.
- `explain` shows large children as digests, with their contents beneath.
- Digesting no longer holds a copy of the input in any implementation.
- Errors under an identity are reported in the source's order again.
