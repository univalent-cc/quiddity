# quiddity

*Quiddity* (n.): the essence of a thing; what makes it *what it is*, as
distinct from its incidental properties.

Quiddity computes stable digests of values based on meaning annotations.
A digest is the same in every language that implements quiddity, on every
platform, and in every release.

Properties of `quiddity` include:

- **stability** across processes, platforms, languages and releases. The
  encoding is documented in [`QUIDDITY_SPEC.md`](QUIDDITY_SPEC.md), and the
  same value has the same digest in every implementation.
- **control over fields**. Limit the hash to specified fields, so incidental
  fields like timestamps, hints, caches, etc. don't affect the digest.
- **support for multiple identities**. The same struct may be hashed differently
  depending on the purpose of the digest.  Different digest identities may allow
  for different field subsets, field encoding parameters, etc.

## Concepts

The fields and parameters that inform the digest logic are an *identity*.
A *digest* is computed from a value under an identity.

The examples in this section use the Rust crate's identity API, which builds
an identity at run time, and uses it to digest dynamic (e.g. JSON) values with
it. Each language's implementation offers the same base set of operations.

The Rust API also allows identities to be declared with a derive macro, for
static compilation of the digest function.  See the [Rust README](rust/README.md).

### Digests

A quiddity digest is a SHA-256 hash of what a value means, and should be
invariant to the details of how it is represented. Values with the same
essential content have the same digest, regardless of key order, container
type, number formatting, and non-essential additional fields (timestamps, caches, etc.).

A digest is written as `sha256:<64 hex digits>`, and can be shortened to 128
or 64 bits (`sha256-128:…`, `sha256-64:…`). 64 bits is enough to compare two
known values, but not for large collections or where collisions could be
forged.

### Identities

An identity provides instructions for which fields belong in a digest and
how to encode them.

```rust
use quiddity::identity::{Field, Identity, Kind};
use serde_json::json;

// Define an Identity for the Author type
let author = Identity::new(Kind::object([
    ("name", Kind::String),
    ("born", Kind::Integer),
])?)?
.named("Author");

// Define an Identity for the Book type, which includes the `author` Identity
let book = Identity::new(Kind::object([
    ("title", Field::new(Kind::String)),
    ("authors", Field::new(Kind::list(author))),
    ("pages", Field::new(Kind::Integer)),
])?)?
.named("Book");

// Use the `book` identity to digest the JSON
let digest = book.digest(&json!({
    "title": "Moby Dick",
    "authors": [{"name": "Herman Melville", "born": 1819}],
    "pages": 635,
    "last_opened": "2026-10-14T09:30:00Z", // not a field: not part of the digest
}))?;

println!("{digest}"); // sha256:63b4703a…
```

#### Identities are portable

An identity is plain data. Written as JSON, it can be read by every
implementation, and a Rust type can export its derived identity this way. An
identity has a digest of its own, which every implementation computes the
same way:

```rust
let id = Identity::new(Kind::object([("title", Kind::String)])?)?;
let json = id.to_json();
// {"root": {"object": {"fields": {"title": {"kind": "string"}}}}}
assert_eq!(Identity::from_json(&json)?, id);
```

### Digest Encoding Behavior

The goal of quiddity is to inform the digest based on the essential meaning
of the values, without being influenced by properties of the representation,
like the container type, or by ephemeral fields.

Values are digested according to the following rules:

- Numbers are digested by value, not by type: `5`, `5.0` and `5e0` have
  the same digest. So do `-0.0` and `0`, and every NaN. A boolean is not a
  number: `true` and `1` have different digests.
- Integers are exact at any size. A JSON number beyond 64 bits is the
  exception: many JSON parsers cannot hold it, so it is read as the nearest
  64-bit float, in every language. To send a larger integer in JSON, write
  it as a string, such as `"18446744073709551617"`. An identity that
  expects an integer reads that string as the exact integer.
- A map is digested by its entries, not by the order it lists them in. A
  map with string keys has the same digest as an object with those field
  names.
- Sets are likewise unordered, but a set is not a list. Lists are digested
  in order; reordering the items changes the digest.
- Inside a list, set or map, a value whose encoding is longer than 32 bytes
  is written as its own digest.
- Text and binary data are both strings. Text is digested as its UTF-8
  bytes.
- Strings are not Unicode-normalized: `é` as one code point and as `e` plus
  a combining accent are different strings, with different digests.
  Normalize text before hashing if it may contain both.
- A field that is missing is read as null. A field can be left out when it
  is null or empty, so that adding it does not change the digests of
  existing values.
- An instant is digested as the integer number of nanoseconds since the
  Unix epoch, and a duration as an integer number of nanoseconds, whatever
  form they are written in. See [Times and durations](#times-and-durations).

An identity reads the forms values are commonly written in: the text `"1"`
where an integer is expected, RFC 3339 text for an instant, base64 for
bytes. It never turns a value into text, which would choose a spelling the
source did not. A value of the wrong shape is an error.

```rust
let id = Identity::new(Kind::object([
    ("count", Kind::Integer),
    ("at", Kind::instant()),
    ("tags", Kind::set(Kind::String)),
])?)?;
let a = id.digest(&json!({"count": 5, "at": "2024-01-01T00:00:00Z", "tags": ["x", "y"]}))?;
let b = id.digest(&json!({"tags": ["y", "x"], "at": "2024-01-01T01:00:00+01:00", "count": "5.0"}))?;
assert_eq!(a, b);
```

#### Maps vs. lists

The same record is often an object in one system and an array or tuple in
another, for example `{"title": "Dune", "pages": 412}` vs. `["Dune", 412]`.
In order to give both the same digest, we allow an identity to support explicit
order lists. Values are then digested as a list in the specified order, and
field names are not digested at all.

```rust
let book = Identity::new(Kind::object_as_list([
    ("title", Kind::String),
    ("pages", Kind::Integer),
])?)?;
let pair = Identity::new(Kind::tuple([Kind::String, Kind::Integer])?)?;

// The object is digested as the list ["Dune", 412], whatever order its fields are in.
assert_eq!(
    book.digest(&json!({"pages": 412, "title": "Dune"}))?,
    pair.digest(&json!(["Dune", 412]))?,
);
```

A field can now be renamed without changing the digest, but the digest is now
sensitive to the list order. In an identity's JSON form, the field order is declared
as the object's `order` member, `"order": ["title", "pages"]`, and names every
field once.

#### Key collisions and multi-set behavior

Sometimes a map will end up with key digest collisions.  This can happen for a number
of reasons, usually when native key objects are distinct but are digested to the
same value.  Such as the keys `"a"/b"a"` in Python, or `:a/"a"` in Elixir, or when
a Rust `Eq` trait impl behaves differently from the `Quiddity` impl leading to a
collision of digests. This can also happen because of key digest rules, for example
an identity that treats map keys as integers leads to key collisions in this
json: `{"1": "x", "1.0": "y"}`. Incoming json data may just contain duplicate keys,
and some native objects are fundamentally multi-sets.

Because the problem is unavoidable, **Quiddity will digest all key-value pairs
at a given key, ordered deterministically based on their values.**

Also, identities with special behavior on keys, such as explicit order lists, tagged
unions, etc. will throw an error when duplicate keys are encountered.

Duplicate keys come with pitfalls well beyond Quiddity's behavior.  Many formats
will throw errors or remove duplicates in unanticipated ways, so, when possible,
avoiding key collisions is generally the best practice.

#### Unions and tagged data

A *union* lets a value be one of several kinds, such as a page count that
is usually a number but sometimes the text `"unknown"`. The value's type
determines how it is interpreted.

```rust
let counter = Identity::new(Kind::union([Kind::Integer, Kind::String])?)?;
let integer = Identity::new(Kind::Integer)?;

// 42 is read as an integer, and has the same digest as in a plain integer field.
assert_eq!(counter.digest(&json!(42))?, integer.digest(&json!(42))?);

// "unknown" is read as a string.
assert!(counter.digest(&json!("unknown")).is_ok());

// The string "42" is also read as a string because the union has a string variant
assert_ne!(counter.digest(&json!("42"))?, counter.digest(&json!(42))?);
```

A *tagged union* allows the data to specify its variant.  The declared variant
dictates which encoding logic is selected.

```rust
let counter = Identity::new(Kind::internally_tagged("type", [
    ("Int", Some(Kind::object([("id", Kind::Integer)])?)),
    ("Str", Some(Kind::object([("id", Kind::String)])?)),
])?)?;

assert_eq!(
    counter.digest(&json!({"type": "Int", "id": 42}))?,
    counter.digest(&json!({"type": "Int", "id": "42"}))?,
);
```

The example uses an *internal* tag. An identity can instead use an
*external* tag, e.g. `{"Int": {"id": 42}}`, or an *adjacent* tag,
e.g. `{"type": "Int", "content": {"id": 42}}`.

#### Quantization

Measurements, prices and timestamps often differ in ways that don't
matter: a float's last digits, a timestamp's milliseconds. A field can be
*quantized*: its value is rounded down to a grid before it is digested, so
values in the same band have the same digest.

```rust
let reading = Identity::new(Kind::object([
    ("price", Field::new(Kind::Number).decimals(2)),
    ("count", Field::new(Kind::Integer).quantize(100)),
    ("at", Field::new(Kind::instant()).quantize(1_000_000_000)), // to the second
])?)?;
let a = reading.digest(&json!({"price": 12.989, "count": 149, "at": "2024-01-01T00:00:00.75Z"}))?;
let b = reading.digest(&json!({"price": 12.98, "count": 100, "at": "2024-01-01T00:00:00Z"}))?;
assert_eq!(a, b);
```

Values are rounded down, so 99 and 100 fall in different bands: values on
either side of a band's edge have different digests, however close they
are. A float is taken as the decimal it is written as, so `2.67` stays
`2.67`.

#### Times and durations

Quiddity natively represents instants and durations with nanosecond precision.

When normalizing from time types that use separate fields, e.g. years, months,
days, hours, etc., Quiddity uses a 12-month year and a mean Gregorian month
of 2 629 746 seconds.

Nanosecond precision is seldom desired and may give practically equal times different
digests. Additionally, many languages and libraries have underlying data types that are
not capable of nanosecond precision.

Therefore it is recommended to use a `quantize` option to specify the meaningful
time increment. Quantizing a field to the appropriate precision, such as to the
second for a timestamp or to the day for a loan period, will give these values
the same digest.

Care must be taken when sending time types between languages
because there is a lot of variation across the string representations of
equivalent values. Identities read RFC 3339 instants and ISO 8601 durations,
but not every variant of them. It is beyond the scope of Quiddity to try to interpret
all the flavors of stringified time values, so it is recommended to digest time
in data types native to each language, such as `Date` in JavaScript, `datetime`
in Python, `DateTime` in Elixir, `SystemTime` in Rust, etc.

#### Domains

Sometimes we want to encode type or provenance information into a digest.
By default, a digest only depends on the contents of a type, so two
types with the same field names and values would have the same digest.

This could be a problem when digests are signed. For example, if a
signature over the digest of a `Payment` is accepted as authorizing that
payment, the same signature must not also verify the `Refund`, even though
both types contain exactly the same fields. A domain makes the digests also
depend on the domain name:

```rust
let fields = Kind::object([("to", Kind::String), ("amount", Kind::Integer)])?;
let mut payment = Identity::new(fields)?;
let mut refund = payment.clone();
payment.set_domain("example.payment")?;
refund.set_domain("example.refund")?;

let value = json!({"to": "bob", "amount": 100});
assert_ne!(payment.digest(&value)?, refund.digest(&value)?);
```

An identity has no domain unless one is explicitly set. A digest in a
domain is computed in two steps: the structural digest of the contents is
computed first, then the domain label is hashed into the digest.
Identities may share a domain. The domain is applied to the top-level
value only; nested values are digested structurally.

IMPORTANT: Domains do not make digests unforgeable: the encoding is public,
and anyone can compute any digest in any domain. A domain allows a digest
to encode provenance, so that a secure signature cannot be reused for a
value of another kind.

### Stability

The encoding is specified in [`QUIDDITY_SPEC.md`](QUIDDITY_SPEC.md), and
its hash inputs name its version (`quiddity/1`). Every implementation is
tested against the vectors in [`test-vectors/`](test-vectors/), and an
implementation's compatible releases do not change the digest of any value.

## Language Support

The Quiddity implementations offer both dynamic and static APIs depending on the host
language.  For example Rust has both a derive macro to digest static structures and
a runtime API to digest free-form value structures.  The static API will be a lot
more efficient.

Every implementation is tested against the shared vectors in
[`test-vectors/`](test-vectors/).

### Elixir

The packages in [`elixir/`](elixir/) include:

- [`quiddity`](elixir/quiddity): digests of Elixir values and structs, with
  options declared on the struct.
- Identities built in code, read from and written to JSON, and exported
  from structs.
- [`ash_quiddity`](elixir/ash_quiddity): an Ash extension that derives an identity
  from a resource's definition.

### Python

The package [`quiddity-digest`](python/), imported as `quiddity`, includes:

- Digests of Python values, dataclasses, attrs classes and pydantic models.
- Options declared on fields with `Annotated` markers.
- Identities written as types, read from and written to JSON, and exported
  from declared classes.
- No dependencies; pydantic support is an optional extra.

### Rust

The Rust crate in [`rust/`](rust/) includes:

- A derive macro to generate encodings at compile time.
- Implementations for most `std` types
- Optional features for types from `serde_json`, `indexmap`, `uuid`, `bytes` and `url`.
- Support for any type that implements serde's `Serialize`.
- Identities built at run time and read from JSON, and
  identities exported from derived types.
- Compatibility with `no_std` environments.

### TypeScript and JavaScript

The npm package in [`typescript/`](typescript/) includes:

- Digests of JavaScript values, including `Date`, `Set`, `Map`, `bigint`
  and Temporal types.
- Identities built in code, with their TypeScript types inferred.
- Identities checked against existing types at compile time.
- Identities read from and written to JSON.
- No dependencies, and only standard ECMAScript, so it is not tied to Node.

## Alternatives to Quiddity

This section lists libraries and formats that address parts of the same
problem, what each provides, and where each differs from `quiddity`.

The problem has three parts:

1. **Selection**: declaring which fields matter for the digest.
2. **Stability**: a specified encoding that does not change.
3. **Equivalence**: comparability between different container types, permits an evolving schema.

### Summary

| Library or format | Languages | Field selection | Stable encoding | Survives evolution | Run-time identities | JSON values | Quantization |
|---|---|---|---|---|---|---|---|
| `derive-where`, `educe` | Rust | on the type | no | — | no | — | no |
| `digestible` | Rust | on the type | no | no | no | yes | no |
| `object-hash` | JavaScript | per call | by policy, not specified | no | yes, a function | yes | no |
| `ohash` | JavaScript | no | not specified | no | no | yes | no |
| Stable stringifiers | JavaScript | no | not specified | no | no | yes | no |
| `hashstructure` | Go | on the type | not specified | partly | no | no | no |
| `DeepHash` (deepdiff) | Python | per call | not documented | no | yes, paths and types | yes | yes (significant digits, truncated datetimes) |
| `borsh` | Rust, JavaScript, others | on the type | yes, specified | no (positional) | no | no (example only) | no |
| BCS, DAG-CBOR | Rust, Go, JavaScript, Python, others | via serde in Rust (also removes it from JSON) | yes | no | no | via serde | no |
| JCS (RFC 8785) | many | projection structs, or a field picker | yes, RFC 8785 | partly | with a run-time field picker | yes | no |
| EIP-712 | Solidity, JavaScript, Rust, Python, Go, Elixir | a type, as data | yes, specified | no (positional) | yes, a JSON type | yes | no |
| `stable-hash` | Rust | no | yes | yes | no | no | no |
| objecthash | Python, C, Go, Ruby, JavaScript | no (redaction instead) | yes, specified | no | no | yes | no |
| Ion Hash | Java, JavaScript, Python, Go, .NET, Rust | no | yes, specified | no | no | via Ion | no |
| `term_to_binary`, hashed | Erlang, Elixir | no | no | no | no | no | no |
| `quiddity` | Rust, Python, Elixir, TypeScript | on the type, or as data | yes, specified | yes | yes, JSON | yes, unordered keys | yes, per field |

### Object hashers

These hash one language's own values, some with options for which fields
count and which containers are unordered. None has a specified encoding, so
none can be recomputed in another language.

- [`object-hash`](https://github.com/puleos/object-hash) (JavaScript).
  Fields are excluded per call, with an `excludeKeys` function. Objects and
  sets are unordered by default, and arrays can be. The default hash is
  SHA-1. Since version 1.1.8, a change to hash values is a semver-major
  release.
- [`ohash`](https://github.com/unjs/ohash) (JavaScript, from the UnJS
  project). `hash` serializes a value and hashes it with SHA-256. It has no options for
  which fields count. Its documentation says the serialization "uses best
  efforts to generate stable serialized values" and "is not designed for
  security purposes". Version 2 changed the serialization, so every hash
  changed, and version 2.0.5 changed it again for typed arrays.
- [`hashstructure`](https://github.com/mitchellh/hashstructure) (Go).
  Struct tags exclude a field (`hash:"ignore"`), treat a slice as a set
  (`hash:"set"`), or hash a field's `String()` output (`hash:"string"`). An
  option skips fields holding zero values, so adding a field can leave old
  hashes unchanged. The hash is 64-bit FNV, which is not cryptographic. Its
  v2 format replaced v1 to fix collisions. The repository was archived in
  July 2024.
- [`DeepHash`](https://zepworks.com/deepdiff/current/deephash.html), part of
  `deepdiff` (Python). Fields are excluded per call, by path (with
  wildcards), by type, or by a callback. Iterable order is ignored by
  default, and an option makes `10` and `10.0` hash the same. The default
  hash is SHA-256. Its documentation does not say whether hashes are stable
  across versions.

### Rust derives that skip fields from `std::hash::Hash`

[`derive-where`](https://crates.io/crates/derive-where),
[`educe`](https://crates.io/crates/educe) and
[`derivative`](https://crates.io/crates/derivative) derive `Hash` (among
other traits) with fields skipped. They provide selection, for uses such as
`HashMap` keys and in-memory deduplication.

They do not provide stable digests, because `std::hash::Hash` does not: how
a type feeds a `Hasher` is unspecified, and has varied by platform (`usize`
is written at native width) and by Rust version (how strings are
terminated). [`rustc-stable-hash`](https://crates.io/crates/rustc-stable-hash)
publishes rustc's stable hasher, which fixes the hasher but not what `Hash`
feeds into it. rustc's `HashStable` derive, which has an `ignore` attribute,
is internal to the compiler. `derivative`'s last release was in 2021;
`derive-where` and `educe` are maintained.

[`digestible`](https://crates.io/crates/digestible) has an API similar to
`quiddity`'s: a derive, `#[digestible(skip)]`, `digest_with` for foreign
types, optional type headers for domain separation, any
[`digest`](https://crates.io/crates/digest) hash function, and a
`serde_json::Value` impl. As of 0.3.0, its digests are not stable:

- `HashMap` and `HashSet` are digested in iteration order, which Rust
  randomizes per process.
- Strings are not length-prefixed, so `("ke", "yvalue")` and
  `("key", "value")` produce the same digest.
- Enum variants and JSON kinds are not tagged: JSON `null` and `false` both
  digest as a single `0` byte.
- Byte order is a type parameter, and `digest_native` uses the machine's.

These are properties of its encoding, so fixing them would change every
digest the crate produces.

### Canonical serialization formats

A canonical format encodes each value as exactly one byte string, and a hash
of that string is a stable digest. These formats provide stability.
Except in EIP-712, selection comes from the format's skip attribute, which
also removes the field from the format, and allows one choice of fields per
type.

- [`borsh`](https://borsh.io) (NEAR; "Binary Object Representation
  Serializer for Hashing"). A binary format with a written specification,
  implemented in Rust, JavaScript and other languages. The Rust crate has
  its own derive, with `#[borsh(skip)]`. It is maintained, widely used
  (including by Solana), sorts hash maps before encoding, and rejects NaN.
  Its derive is separate from serde's, so skipping a field from borsh does
  not affect JSON serialization. It supports one choice of fields per type.
  Its encoding is positional: adding, removing or reordering a field
  changes every digest, as does `u32` → `u64`. The Rust crate has no
  `serde_json::Value` impl; one was proposed and declined in favour of an
  example (near/borsh-rs#312, #317), so `Value` fields need
  `#[borsh(serialize_with = …)]`. That example encodes object keys in map
  order.
- [BCS](https://crates.io/crates/bcs) (Binary Canonical Serialization,
  from Diem; used by Aptos and Sui, whose SDKs implement it in other
  languages). In Rust it is driven by serde, so a field is skipped with
  `#[serde(skip)]`, which also removes it from JSON serialization. Aptos
  has derives in `aptos-core` (`CryptoHasher`, `BCSCryptoHash`) that prefix
  a per-type salt for domain separation. Positional, like borsh.
- [DAG-CBOR](https://ipld.io/specs/codecs/dag-cbor/spec/) (IPLD). The
  canonical CBOR used for content addressing in IPFS, implemented in Go,
  JavaScript, Rust and other languages. The Rust crate,
  [`serde_ipld_dagcbor`](https://crates.io/crates/serde_ipld_dagcbor), is
  serde-driven, with the same skip behaviour. Its content identifiers
  (CIDs) interoperate with the IPLD ecosystem.
- SSZ and its Merkle hash, as used by Ethereum consensus and implemented by
  each consensus client (Rust:
  [`ethereum_ssz`](https://crates.io/crates/ethereum_ssz) and
  [`tree_hash`](https://crates.io/crates/tree_hash)). A Merkle root allows
  proving one field without revealing the others. Designed for Ethereum's
  fixed schemas.
- [EIP-712](https://eips.ethereum.org/EIPS/eip-712), the hash of typed
  data that Ethereum wallets sign, implemented in Solidity, JavaScript,
  Rust, Python, Go and Elixir. Its type is data, a JSON list of each
  struct's members, and the hash covers only the members it lists, so one
  value can be hashed under different types. A domain separator keeps
  different applications' hashes apart. Positional, like borsh, and the
  type's own encoding is part of the hash, so adding, renaming or
  reordering a member changes every hash. Its types are Solidity's: it has
  no maps, sets, floating-point numbers or optional members.

Protocol Buffers has a deterministic serialization mode, but its
documentation states that it is
[not canonical](https://protobuf.dev/programming-guides/serialization-not-canonical/):
the bytes can change with the schema, build flags or library version. It
recommends a fingerprint function that names the fields that matter.

Erlang's `erlang:phash2` gives the same hash for the same term on every
machine and ERTS version. It has no field selection, and its result has at
most 32 bits.

In Erlang and Elixir, a common way to get a longer digest is to hash a
term's external format: `:crypto.hash(:sha256, :erlang.term_to_binary(term))`.
That format is a serialization, not a canonical encoding. Map entries were
written in an order that could differ between equal maps until OTP 24.1
added a `deterministic` option. OTP 26 changed the default encoding of
atoms to UTF-8, which changed the bytes of terms containing atoms. It has
no field selection.

### JSON canonicalization (RFC 8785)

The JSON Canonicalization Scheme (JCS) specifies sorted object keys,
ECMAScript number formatting, and fixed string escaping. It encodes each
value as exactly one JSON string, which provides stability. It is
implemented in many languages, so any of them can recompute a digest. In
Rust, [`serde_jcs`](https://crates.io/crates/serde_jcs) and
[`serde_json_canonicalizer`](https://crates.io/crates/serde_json_canonicalizer)
implement it for serde values.

JCS specifies an encoding, not which fields are encoded. With serde,
selecting fields means `#[serde(skip)]`, which also changes the type's JSON
serialization. The common pattern is a second, borrowing struct holding the
fields that count, serialized with JCS and then hashed. Which fields count is
then recorded in that second struct, one per identity, and kept in step with
the original by hand. Adding a field changes every digest unless the field is
skipped when empty, and renaming a field always does.

In JavaScript, stable stringifiers serve the same purpose:
[`fast-json-stable-stringify`](https://github.com/epoberezkin/fast-json-stable-stringify),
[`safe-stable-stringify`](https://github.com/BridgeAR/safe-stable-stringify)
and [`json-stable-stringify`](https://github.com/ljharb/json-stable-stringify)
write object keys in sorted order, and the result is often hashed. None
specifies how numbers and strings are written, so a digest of the result
can be recomputed only with the same library.

### Schema-tolerant and structural hashing

- [`stable-hash`](https://crates.io/crates/stable-hash) (The Graph, Rust).
  Hashes are addressed by each field's position in the structure, a field
  at its default value contributes nothing (so adding an optional field
  leaves old hashes unchanged), and integers can widen. It provides
  stability and evolution. Its `impl_stable_hash!` macro destructures the
  struct, so every field must be listed: it has no skipping and no named
  identities. Its last release was in 2022.
- [objecthash](https://github.com/benlaurie/objecthash) (Ben Laurie). Hashes
  each field and combines the hashes, so that a digest can be checked with
  some fields redacted, and computed the same way from JSON, protobuf or
  other encodings. The original repository has implementations in Python,
  C, Go and Ruby, and there is a JavaScript port. The Rust ports,
  [`objecthash`](https://crates.io/crates/objecthash) and
  [`blot`](https://crates.io/crates/blot), have had no releases since 2017
  and 2018.
- [Ion Hash](https://amazon-ion.github.io/ion-hash/) (Amazon). A specified
  hash of Amazon Ion values, independent of whether they are stored as Ion
  text or binary. It is implemented in Java, JavaScript, Python, Go and
  .NET, and experimentally in Rust (`ion-rs`). It hashes whole values: it
  has no field selection and no domains, and Ion's types (such as integer,
  decimal and float) are part of the hash.
