# quiddity — design notes

This file records design decisions, the alternatives considered, and
constraints on the implementation. The README describes behaviour; this file
records why, and what the implementation must honour that the README does
not mention.

**Status convention.** Everything the README states before its
`## Attributes` heading is settled. Everything from that heading on is still
open to change, as are the open items and desiderata below.

## Origin

`quiddity` began as a design question in cog-gateway (`HUMAN-DESIGN.md`,
H-3). A human cogitator must check that an answer was given to the question
currently asked, not an earlier version of it with the same tag. The proposed
check was a content digest over the fields that define the question (brief,
questions, rows, document digests), excluding those that do not (tags,
priority, limits, routing), sent back by the client as an HTTP precondition
(`If-Match`, `412 Precondition Failed`).

Existing code computes such digests by hand. In the ULC project, a
provision's checksum is SHA-256 over its text alone, excluding its label,
address and span, so that renumbering does not read as a change of
substance. Which fields count is known only to a hand-written function. The
aim of `quiddity` is to declare it on the type instead.

## Goal: implementable in other languages

Implementations in other languages are out of scope for the first version,
but the design should not prevent them. A digest must be computable from a
value's data and a set of strings, without reference to Rust. In practice:

- Everything that enters a digest is defined in `QUIDDITY_SPEC.md` in terms of a
  language-neutral data model (null, boolean, number, string, bytes, list,
  set, map), not Rust types. Rust-specific forms (`Option`, tuples, structs,
  enums) are defined by how they map onto it.
- Labels are strings: domains (D4) and field names after
  `rename`. Defaults derived from Rust identifiers are acceptable, because
  only the resulting string enters the digest.
- Implementation constraints, such as not allocating (below), belong to the
  Rust implementation, not to the format. Format choices should be easy to
  implement elsewhere; this bore on D13.

## D1. Write a new crate

The README's Alternatives section surveys the existing crates. The deciding
points:

- No crate combines field selection on the type, a specified stable
  encoding, and tolerance of schema changes.
- `borsh` came closest: field selection with `#[borsh(skip)]` (independent
  of serde), a specification, maintained. It was rejected because:
  - an impl for `serde_json::Value` is a hard requirement. borsh's
    maintainers declined one (near/borsh-rs#312) in favour of an example
    (#317), and the orphan rule prevents adding it outside borsh, so every
    `Value` field would need `serialize_with` or a newtype;
  - one choice of fields per type, with no named identities;
  - positional encoding, so adding a field changes every digest.
- `digestible` has the intended API, but its encoding is not stable
  (iteration-order maps, no length prefixes, untagged variants). Fixing it
  would replace the encoding and change every signature, i.e. a rewrite of a
  single-author crate.

## D2. Name

`quiddity`: the scholastic term for what makes a thing what it is, as
distinct from its incidental properties. `identity-hash` was rejected: the
crate name is taken, and "identity hasher" already means a pass-through
`Hasher` in Rust (`identity-hash`, `nohash-hasher`).

## D3. Identities are selected by marker types

An identity is a zero-sized type deriving `IdentityMarker`, and a type with
identity `I` implements `Quiddity<I>`. Call sites write
`value.quiddity_as::<I>()`.

A marker has no name of its own. Identities are not hashed (D4), and a
digest cannot be inspected for the identity that produced it, so a name
would have no use in a digest. Where a marker needs to be displayed, its
`Debug` impl uses the Rust type's name.

Alternatives considered:

- **A′: the identity as a value whose type drives dispatch**
  (`value.quiddity(&Meaning)`), which would allow parameterized identities.
- **String names** (`quiddity_as("meaning")`): typos become run-time errors,
  and nothing checks that a type supports an identity.
- **Generated methods** (`meaning_quiddity()`): the identity cannot be a
  generic parameter.
- **Per-type enums** (`TaskIdentity::Meaning`): an identity is not one thing
  across types, so nested values need a mapping at every level.
- **Run-time identity constants** (`const MEANING: Identity`): an identity
  passes naturally to nested values, but "this type does not support this
  identity" becomes a run-time fallback or error.

Marker types were chosen because the compiler checks that a type supports an
identity, and an identity can be a generic parameter
(`fn f<I: IdentityMarker, T: Quiddity<I>>`). Accepted costs:

- Identities are not parameterized.
- A nested value is digested under its own primary identity unless its field
  has `identity = I`. Decided over passing the enclosing identity down (which
  would make a nested type lacking that identity a compile error unless its
  field says `identity = Primary`): the chosen rule always compiles, and a
  trait bound cannot express "the same identity if the nested type has it,
  otherwise its primary one" without specialization.

A further option, listing each identity's fields on the container
(`identity(meaning = [prompt, inputs])`) instead of annotating fields, is
independent of the selection mechanism and was not adopted.

## D4. Labels: identities are not hashed; domains are opt-in

**Identities do not enter the hash.** An identity exists to give
instructions for building the encoding: which fields, under which names,
with which parameters. It already affects the digest through those. Two
identities that produce the same encoding for a value are, for that value,
the same, and give the same digest. So a `Task` digested under `Meaning`
equals the digest of a JSON object with the same fields and values.

**A domain is hashed in only when set.** A type has no domain unless
`domain = "…"` is set. With one, the digest is computed in two steps:

```
structural = SHA-256( structural tag ‖ version ‖ encoding of the value )
in domain  = SHA-256( domain tag ‖ version ‖ length ‖ domain label ‖ structural )
```

The two inputs start with different tags, so a structural digest can never
equal an in-domain one by construction, and the length prefix keeps one
label from being a prefix of another.

**Domains apply to the top-level digest only.** A nested value contributes
its encoding, never its digest, so its own type's domain plays no part.
This needs no code: the domain step happens in `quiddity_as`, which nested
values never pass through. One mechanism, no special case.

Known limitation: a domain protects the digest of a value of its type, not
of values containing one. `Envelope<Payment>` and `Envelope<Refund>` with the
same fields have the same digest, even with a domain on `Envelope`. An enum
field (`Action::Payment(..)`) does distinguish them, since the variant name
is encoded. Rejected alternatives, both of which close the gap:

- An inline domain marker before each nested value whose type has a domain,
  with the two-step form kept at the top level: two mechanisms for one
  concept.
- An inline marker everywhere, top level included: one mechanism, but a
  digest could then no longer be raised into a domain from the digest
  alone.

Consequences:

- A type without a domain pays nothing; a type with one pays one extra
  SHA-256 block (64 bytes) per digest.
- A `Digest` is the hash bytes and nothing else (W2 is met trivially).
- A structural digest can be raised into a domain from the digest alone,
  without the value: `digest.in_domain("example.task")`. This is how a
  struct with a domain is compared with untyped data: digest the JSON value,
  then raise it into the struct's domain.
- Raising is one-way. An in-domain digest cannot be lowered, and nothing in
  its bytes says whether it is in a domain, or which. There is no API for
  the structural digest of a type that has a domain: a type is given a
  domain because its digests belong in it, and comparing it with untyped
  data raises the other side instead.

**What a domain is for.** There are two kinds of collision:

1. A hash collision: different encodings with the same SHA-256. This is
   negligible and the domain does nothing about it.
2. An encoding collision: different values with the same encoding, which
   therefore always have the same digest. Across types, values with the same
   field names and values encode identically, because the encoding ignores
   Rust types. This is intended: it is what makes a struct comparable with
   a map, a JSON value or another representation of the same data.

A domain makes a digest commit to the kind of thing it was computed from. It
matters in one situation: when digests are signed or authorized by someone
holding a secret key. If Alice signs the digest of `Payment { to: Bob,
amount: 100 }`, and `Refund { to: Bob, amount: 100 }` has the same digest,
Bob can present the refund with Alice's signature, and it verifies. Bob
forges nothing; he reuses a real signature under another meaning. With
domains, the refund's digest differs and the signature does not verify.
This is the purpose of EIP-712's domain separator and Aptos's per-type BCS
salts. Secondarily, a domain keeps types apart in a store keyed by digest,
which is a matter of avoiding mistakes, not attacks.

`quiddity` provides no secrets and no resistance to forgery. Anyone can
compute any digest, in any domain; the encoding is public. That is why
raising a digest into a domain is harmless: the protection in the case above
comes from the signer's key, and a domain only fixes what the signature
means.

**Why not default to the type name.** It separates types that should match
(`Task` and `TaskRef`), changes digests when a type is renamed or moved
(contradicting stability; `std::any::type_name` is not even stable across
compilers), and protects only authors who have not considered the question.

**Rejected: carrying labels in the `Digest`.** A `Digest` holding its
domain (and identity) beside the hash would allow introspection and
comparison of digests from unlike types after the fact, but costs space in
every digest, an interning registry to deserialize labels without
allocating (`&'static str` literals are not guaranteed one address each, so
comparison would also need a byte-comparison fallback), and gives no
protection to signatures unless the label is hashed in anyway. The
structural digest plus raising covers the use case of comparing a struct
with JSON, because whoever knows the JSON is meant to be a `Task` can raise
its digest into `Task`'s domain.

## D5. Encoding decisions

- **Fields are keyed by name and sorted, by default** (see D6). Field order
  does not need to be free (it is acceptable for it to affect a digest), but
  keying by name makes it free, and keying by name is what allows `rename`
  and adding fields without changing digests.
- **Absent is not null.** A `None` field hashes as null, as JSON's `null`
  does. With `none_as_missing` it hashes as a missing key instead, so adding
  the field is not a change. Empty collections are not omitted
  automatically; other values are omitted only with `omit_if = path`
  (`stable-hash` omits all defaults).
- **Numbers are encoded by value** (D14). Integer width does not matter, a
  float exactly equal to an integer encodes as that integer, `-0.0` as `0`,
  and all NaNs alike, so computing a digest cannot fail.
- **JSON object keys are unordered.** RFC 8259 defines objects as unordered.
  serde_json's `preserve_order` feature changes `Map` iteration order, and
  Cargo unifies features across the dependency graph, so any crate can turn
  it on; the digest must not depend on it.
- **No Unicode normalization.** Normalizing would make distinct strings
  equal and add a dependency on Unicode tables. Documented, and left to the
  caller.
- **SHA-256 only**, displayed as `sha256:<hex>` (the same form ULC uses).

## D6. Shapes: `encode_as`

Every value is encoded as a shape of the data model (null, boolean, number,
string, bytes, list, set, map). Rust types map onto shapes as serde maps
them onto JSON by default, so a value's digest equals that of its serde JSON
form:

| Rust | Default shape | `encode_as` alternative |
|---|---|---|
| Struct with named fields | map: field name to value | `list` |
| Tuple struct | list | none (no names for a map) |
| Newtype `struct Id(T)` | its single field | none |
| Unit struct | null | none |
| Enum, unit variant | string: the variant's name | `int` |
| Enum, variant with data | map: `{name: data}` (serde's external tagging) | `int` |

**Naming.** The attribute is a single valued one, `encode_as = <shape>`,
rather than one flag per shape (`hash_as_list`, …): the default can be
written explicitly, which reads better when scoped (`encode_as = list,
encode_as(Meaning) = map`), and contradictory flags cannot be written.
"encode", not "hash" or "digest": a nested value is never digested; the
attribute decides the shape of its encoding, which matches `Quiddity::encode`
and `Encoder`. `transparent` is kept for single-named-field structs, as in
serde.

**`encode_as = display`.** Any type implementing `Display` can be encoded as
its `Display` output, a string: on a type definition (derive), or on a
field, where it is the easy route for foreign types (the orphan rule). It
is a separate value, not an extension of `string`, because `string` on an
enum already means "the variant's name", which differs from the enum's
`Display` output. The output is streamed into the hasher as it is
formatted, and its length written after it (D14), so it is formatted once,
without allocating. `encode_as` is
otherwise a type-level attribute; `display` and `serde` (D11) are the
values allowed on fields.

**Struct as map (default).** Exactly the encoding of a map with string keys:
same tag, same ordering. A struct, a `HashMap<String, _>`, a
`BTreeMap<String, _>` and a JSON object with the same entries have the same
digest. This is what lets a Rust struct be compared with data from dynamic
languages.

**Struct as list.** Pure positional: every field, in declaration order,
with no names, so it equals a tuple or list of the same values. It is for
performance, with ordinary hashing behaviour and no guarantees: adding,
removing or reordering fields changes digests, and the struct no longer
equals a map. Renaming a field does not change digests.

A field id scheme (`#[quiddity(id = 3)]`, as in protobuf) was considered,
keeping omission and adding fields while dropping names, and rejected: the
map default already gives the schema-change guarantees, and the list shape
is for those who do not want them.

**Enum as string (default).** Matches serde's JSON, survives reordering
variants, and works with `rename`.

**Enum as int.** A variant's integer is its Rust discriminant: the value
written in the enum, or else one more than the previous variant's, starting
at 0. Writing discriminants explicitly makes reordering safe. A variant with
data is a two-element list `[discriminant, data]` (JSON has no integer map
keys, so `{3: data}` was rejected).

**`omit_if = path`.** Omits the field when `path(&value)` returns `true`,
as serde's `skip_serializing_if` does. For adding a field that is not an
`Option` (`retries: u32`, `tags: Vec<String>`) without changing existing
digests, and for matching JSON that leaves out empty or zero values. It
replaces an earlier `omit_default`, which would have built
`Default::default()` and compared with it: possibly allocating (against the
no-allocation constraint), needing `PartialEq`, and of unbounded cost. With
`omit_if` the user chooses the check and owns its cost.
`none_as_missing` is the special case `omit_if = Option::is_none`, kept as
its own attribute because it is the common case and pairs with JSON's null
versus a missing key.

**`none_as_missing`.** Without it, a `None` field hashes as JSON `null`
would. With it, `None` hashes as a missing key would. The derive cannot
check that a field is an `Option` by its tokens (aliases, paths and
re-exports defeat a syntactic check), so the attribute expands to a call
through a trait implemented for `Option<T>`; any other type fails to
compile. There is no std trait for "nullable".

Open questions:

- `none_as_missing` and `omit_if` under `encode_as = list` have no meaning
  (a position cannot be missing). Proposed: a compile error.

Changed 2026-12-07, from translating the identity vectors into derived
types (history/proposal-static-vectors-2026-12-07.md): `encode_as = set`
takes only sequences and sets (a sealed trait, `SetItems`). It took any
type whose reference iterates, so an `Option`, a `Result` or `Bytes`
compiled and was written as a set of zero or one value, or of byte
integers, while its export refused it; an optional set is a `Vec` with
`omit_empty`. And a struct with named fields but none of them, with
`encode_as = list`, is the empty list its export describes, not null;
spec 6.3 said such a struct is null, though the derive wrote `struct S {}`
as an empty map, as every other implementation writes a declared type with
no fields. And `omit_empty` applies to a field of a derived type: whether
the value is empty is decided by its encoding, from the contribution the
field is written as (an empty string, list, set or map), so it is written
once, under the identity it is digested with; `IsEmpty` only marks the
types that can be empty, so that `omit_empty` on an integer or a bool
still fails to compile. Python, TypeScript and Elixir already allowed it,
as spec 5.6 does.

Changed 2026-12-07, decided by the maintainer from the Python harness:
`omit_empty` leaves out null as well as an empty value, in every static API
(Rust's derive, Elixir's derive, Python's `OmitEmpty`, which already did,
history/PYTHON.md, PP4): for an `Option<T>`, `None` as well as `Some` of an
empty value. All three exported such a field as omitted when null and when
empty, since a member left out of the JSON form reads as null; Rust and
Elixir kept a null in the digest, so a declared type's digest differed from
its export's digest of its JSON form, and the same declaration gave Python
a different digest. An identity's `"omit": ["empty"]` without `"none"`
still keeps null (spec 5.6): it has no static form where the value is null,
an approved limit of each harness (`qdecl.EMPTY_KEEPS_NULL`). The digests of
values with a null in such a field change.

## D7. Trait structure

The primary identity, the one `quiddity()` uses, is a marker type like any
other, `Primary`, so `Quiddity<I>` is always parameterized. (Rejected names:
`Default`, which clashes with the prelude's `Default` trait; `Whole`, since
skipped fields are not part of it; `Base`, which suggests a minimal subset
that other identities build on.) Sketch:

```rust
pub trait IdentityMarker: 'static {}

/// The primary identity: the one `quiddity()` uses.
pub struct Primary;
impl IdentityMarker for Primary {}

/// How a value is encoded under identity `I`. Written by the derive, or by hand.
pub trait Quiddity<I: IdentityMarker = Primary> {
    /// A const, so a type without a domain pays nothing at run time.
    const DOMAIN: Option<&'static str> = None;

    fn encode(&self, e: &mut Encoder);
}

/// What callers use.
pub trait QuiddityExt {
    fn quiddity(&self) -> Digest
    where
        Self: Quiddity<Primary>,
    {
        self.quiddity_as::<Primary>()
    }

    fn quiddity_as<I: IdentityMarker>(&self) -> Digest
    where
        Self: Quiddity<I>,
    {
        let mut e = Encoder::new(); // wraps a SHA-256 state; writes the tag and version
        <Self as Quiddity<I>>::encode(self, &mut e);
        let structural = e.finish();
        match <Self as Quiddity<I>>::DOMAIN {
            None => structural,             // resolved at compile time
            Some(d) => structural.in_domain(d),
        }
    }
}
impl<T: ?Sized> QuiddityExt for T {}

// Leaves and containers implement every identity, so that `identity = I` works
// through `Vec`, `Option`, maps and so on.
impl<I: IdentityMarker> Quiddity<I> for u64 { /* … */ }
impl<I: IdentityMarker, T: Quiddity<I>> Quiddity<I> for Vec<T> { /* … */ }
```

The derive emits one `impl Quiddity<X> for T` per identity (`Primary` plus
each one listed in `identities(...)`), with that identity's fields sorted by
name at expansion time.

**Encoder API.** Primitives: `null`, `bool`, `int` (any primitive
integer, through the sealed `Integer` trait), `int_twos_complement` (an
integer of any size, as big-endian two's-complement bytes, the form
`num_bigint` produces), `float` (normalized), `str`, `bytes`, and `display`.
Streams: `str_stream()` (a `fmt::Write`) and `bytes_stream()` (an
`io::Write` with `std`), which write the length when they end. Composites:
`list()`, `set()` and `map()` (the last two need `alloc` and sort their
entries, D13), and `fields()`, a map with `&'static str` keys written in
canonical order without buffering, checked in debug builds. Each writer
has `item`/`member`/`entry`/`field`, an `_as::<I, _>` form, and a `_with`
form taking a closure that writes one value. A writer ends when it is
finished or dropped, so forgetting `finish()` cannot corrupt an encoding.

**Bounds in derived impls.** For a generic type, the derive adds
`T: Quiddity<J>` for each type parameter `T` that appears in a field written
through its own impl under identity `J`, as serde does for `Serialize`.
Type parameters inside `PhantomData<…>` get no bound, so `Id<T>` with a
`PhantomData<T>` field does not require `T: Quiddity`. Bounds on field
types themselves were rejected: they make recursive types (`struct Node {
children: Vec<Node> }`) overflow the trait solver.

**Why `QuiddityExt` is a separate trait.** The caller-facing methods must
live on a trait implemented once per type. A type implements `Quiddity<I>`
once per identity, so a method provided by `Quiddity<I>` exists once per
identity: `task.quiddity()` would fail with E0283 as soon as the type
declares a second identity (a trait's default type parameter takes no part
in inference), and the turbofish in `quiddity_as::<I>()` cannot reach a
parameter of the trait. A blanket-implemented `QuiddityExt` also means no
implementer can change how a digest is assembled (encoding, then domain);
Rust has no `final` methods.

## D8. Every attribute can be scoped to identities

Any attribute, on a type, field or variant, except `identities(…)`, can be
limited to identities by naming them in parentheses after the attribute:
`skip(Meaning)`, `rename(Meaning) = "question"`, `skip(Meaning, Routing)`.
This replaces the earlier `only(…)` and `except(…)` field attributes:
`except(Meaning)` is `skip(Meaning)`, and `only(Meaning)` is
`skip(Primary)` (plus any other named identities to leave it out of).

In scope lists the derive recognizes `Primary` by name, so it need not be
imported, and it means `quiddity::Primary` even if the user has another
type of that name in scope. A user marker type named `Primary` is rejected.

Rules:

- Identities do not inherit from one another; the primary identity is not
  a base for the others. An unscoped attribute applies to every identity,
  the primary one included. A scoped attribute applies to the identities it
  names, replacing the unscoped form for them. So `skip` on a timestamp
  leaves it out of every identity, and a `rename` is written once.
- Every attribute has the form `name[(Identity, …)] [= value]`. A flag
  written without a value means `= true`, so a scoped `= false` can undo an
  unscoped flag for one identity.

The `name(Identity) = value` form is not standard `syn::Meta` syntax, so the
derive needs its own attribute parser (`darling` will not parse it as is).

Open:

- Whether a scoped `domain` (a different domain per identity) is useful, or
  should be an error. Since identities are not hashed (D4), a scoped domain
  would be the way to make two identities' digests differ deliberately.

## D9. Shorter digests

`Digest::mini()` gives the first 128 bits (`Digest128`), and
`Digest::micro()` the first 64 bits (`Digest64`). The size is chosen where
the digest is used (an ETag, a key), not on the type. Shorter digests save
space, not time: SHA-256 is computed in full.

Rejected:

- A crate-wide feature flag. Cargo unifies features across the dependency
  graph, so one crate enabling it would change the digests of every crate
  using `quiddity` in that build; Cargo expects features to be additive. A
  `--cfg` set by the final application is still global.
- A per-type attribute (`digest_bits = 128`). It ties the size to the type,
  while different uses of one type want different sizes. Not needed given
  the methods; can be added later as sugar (an associated type on
  `Quiddity<I>`, since an associated const cannot be a const generic
  argument on stable Rust).

Details:

- A shortened structural digest is a prefix of the full one.
- `in_domain` is defined on the full `Digest` only: domain first, then
  shorten. This keeps one rule, and makes `x.in_domain(d).mini()` the only
  way to get a short in-domain digest, so short digests always agree.
- Text forms state the size: `sha256-128:`, `sha256-64:`.
- 64 bits suits comparing a known pair, not large keyspaces (birthday bound
  about 2^32) or adversarial uses (D4).
- Names: `mini`/`micro` chosen; `half`/`quarter` and `to_128`/`to_64` were
  alternatives.

## D10. Optional features for other crates

Criteria for a built-in impl behind a feature:

1. Users put the type in their own structs, where the orphan rule would
   otherwise force `with` or `encode_as = display` on every field.
2. Its values map onto the data model without a judgment call.
3. Its API is stable. Each optional dependency ties `quiddity` to that
   crate's major versions: a new major version needs a new feature, and an
   old one cannot be removed without a breaking release.

Shipped: `serde_json`, `indexmap` (`IndexMap`, `IndexSet`), `uuid` (the
hyphenated lowercase string, as serde writes it in JSON, so a `Uuid` equals
its JSON form; 16 bytes via `with`), `bytes` (`Bytes`, `BytesMut` as the
bytes kind; the `bytes` crate is maintained by the tokio project but is a
separate crate), `url` (its string form).

`Bytes` is the bytes kind while `Vec<u8>` is a list of numbers: `Vec<u8>` is
an instance of `Vec<T>`, and its serde JSON form is an array, while `Bytes`
exists to hold binary data. So a `Bytes` does not equal the JSON array a
serializer writes for it.

Deferred until requested (the README invites issues and pull requests;
meanwhile the `serde` feature, D11, covers most of them):

- Time types (`time`, `jiff`): instants and durations would use the
  integer nanoseconds of spec 2.6 (D18), so that they digest the same as
  `SystemTime` and `Duration`, and naive date-times and times of day as
  spec 2.6 maps them. (`chrono` is implemented, behind its feature.)
- `rust_decimal`: exact decimals are neither integers nor floats in the
  data model.
- Other formats' value types (`toml::Value`, `serde_yaml::Value`,
  `ciborium::Value`, `rmpv::Value`, `bson::Bson`): each has kinds outside
  the data model (BSON's `ObjectId`, `Decimal128`, datetimes; YAML's
  non-string keys and tags; TOML's datetimes) needing mapping decisions.
- `smallvec`, `arrayvec`: plain sequences, cheap to add.

Out of scope: `ndarray`, `polars`. The mapping is ambiguous, the
dependencies heavy (Polars breaks its API often), and a per-value tagged
encoding is the wrong tool for millions of elements; users hash raw buffers.

## D11. The `serde` feature

Behind its own `serde` feature, separate from `serde_json`. A direct
implementation of `serde::Serializer` that writes into the `Encoder`, not a
detour through `serde_json::Value`. The detour would build the whole value
in memory before hashing, and would digest its JSON rendering rather than
the value: bytes would become arrays, NaN and the infinities would be
rejected, integers wider than 64 bits would fail without serde_json's
`arbitrary_precision`, and non-string map keys would be stringified or
rejected.

The one `serde` feature (requiring `alloc`) also provides `Serialize` and
`Deserialize` for `Digest`, `Digest128` and `Digest64`, as their text forms.
A separate feature for the serializer was considered and rejected: it would
only serve `no_std` users without an allocator who serialize digests.

API: `encode_as = serde`, on a type or a field, available only with the
feature; `quiddity::serde::digest(&value) -> Result<Digest, Error>` for any
`Serialize` value; and `quiddity::serde::encode(&value, &mut Encoder)` for
manual impls.

Rules:

- serde's data model follows the D6 shapes: unit as null, newtype as its
  inner value, tuple and sequence as a list, struct and map as a map, unit
  variant as its name, other variants as `{name: data}`. A `Serialize`
  value must encode exactly as the equivalent native or derived value;
  test this across the std impls.
- `serialize_bytes` is the bytes kind; `i128`/`u128` are integers; a field
  left out by `skip_serializing_if` is a missing key.
- Errors: `Serialize` impls may fail (a mutably borrowed `RefCell`, a
  poisoned `Mutex`, a custom impl or `serialize_with` that returns an
  error). `digest` returns the error. Through `encode_as = serde` or
  `encode`, the failure happens inside the infallible `quiddity()` /
  `quiddity_as()`, which panic; documented. A recorded error with
  `try_quiddity()` was considered and rejected as over-built for a rare
  case.
- Allocation: serde delivers map entries and struct fields once, in its
  own order, so they are sorted into a buffer, as for any unordered map
  (D13). Sequences of unknown length need no buffer, because counts are
  written after the items (D14).

Changed 2026-12-06: serde_json's `arbitrary_precision` feature, which Cargo
turns on for every crate in a build once one asks for it, writes a number
as a struct named `$serde_json::private::Number` holding its text, and its
deserializer, streaming JSON text, gives one as a map with that one key.
`quiddity::serde` digested both as maps. It now reads either as the number
its text is, as the `Value` impl does (spec 6.6); a map whose first key is
that name is a number, as serde_json's own `Value` reads it, and any other
member is an error. The identity applier (D19) read the struct form and
now reads the map form too. Found when a workspace test run unified the
feature into the tests that stream JSON text.

## D12. `no_std` tiers: `std` and `alloc` features

`default = ["std", "derive"]`, and `std` enables `alloc`, so all three are on by
default. `derive` re-exports the macros from `quiddity-derive`; turning it
off avoids compiling the proc macro, for crates with only manual impls.
With default features off, the crate is `no_std` and needs no allocator.
This costs little because hashing never allocates (see the constraint
below), and it serves firmware or embedded code that verifies signed
records by digest, bootloaders and kernels, and some WebAssembly targets.
It is a CI check (a build for a `no_std` target), not a headline feature.

- Core only: the `Encoder` (the `sha2` crate is `no_std`), `Digest`,
  `Digest128`, `Digest64` and their text forms (`core::fmt`), the derive
  and traits, integers, floats, `bool`, `char`, `&str`, slices, arrays,
  tuples, `Option`, references, and `encode_as = display` (two-pass
  formatting needs only `core::fmt`).
- `alloc`: `String`, `Vec`, `VecDeque`, `Box`, `Rc`, `Arc`, `Cow`,
  `BTreeMap`, `BTreeSet`. Required by `serde_json` (which supports `no_std`
  with `alloc`), `serde` (the bridge buffers, D11), `indexmap` and `bytes`.
- `std`: `HashMap` and `HashSet`. Required by `url` (assumed; recent `url`
  versions may support `no_std`, to be checked). `uuid` needs neither.

## Guideline: hashing avoids allocation

Hashing should not allocate without good reason: no buffering out of
convenience. The `Encoder` streams into a fixed-size SHA-256 state. The
accepted exception is sorting an unordered map or set (D13), a different
order of cost that needs a buffer; every unordered map type needs `alloc`
anyway, so the `no_std` core (D12) is unaffected. Otherwise:

- Struct fields are sorted at macro-expansion time, not at run time.
- Lengths and counts are written after the items they describe (D14), so
  nothing needs to be known in advance: not a stream's length, not a
  `Display` output's length, not how many fields `omit_if` and
  `none_as_missing` leave out.

Checked 2026-12-07: digesting a derived value makes no allocation, whatever
attributes it uses (`tests/derive_alloc.rs` counts them), except
`encode_as = set`, `flatten` and the serde bridge, each one buffer to sort
entries, and field types whose own impls sort (maps and sets). And the
derive writes each field's key as its contribution (3.6), computed when it
expands, rather than encoding the name on every digest, which for a name of
24 bytes or more meant a SHA-256 each time: a struct with eight fields
digests 28% faster with 1-byte names and 58% faster with 30-byte names, a
book with nested chapters 23% faster, and tagged enums 14–20% faster.
In debug builds the fields writer checks each key against its name.

## D13. Canonical order of map entries and set members

Set members are ordered by their encodings, and map entries by the
encodings of their keys, then of their values, compared as byte strings
(lexicographically, a proper prefix first). Duplicates are kept.

The requirement is that the same values give the same digest whatever
container holds them: a `HashMap` under any seed, a `BTreeMap`, an
`IndexMap` in any insertion order, a JSON object. Any total order on values
defined by the spec meets it, and the order never appears in a digest, so
the cheapest order to implement correctly is the right one. Comparing
encodings is a `memcmp` in every language; it is sound because encodings
are injective, so equal bytes means equal values.

Natural value order (numbers by value, strings by code point, kinds by a
fixed rank) was the first choice and was dropped after the prior-art review
(D16): it needs a comparator across kinds, numbers and nested values in
every implementation, where a subtle mistake gives silently wrong digests.
No canonical form reviewed sorts by value: CBOR and Preserves sort by
encoded bytes (Preserves does so even though its data model defines a value
order), Ion Hash and objecthash by per-entry hashes, and `stable-hash`
avoids sorting with an additive hash. Sorting by per-entry hashes costs a
SHA-256 per entry; an additive hash is unusual and harder to specify.

Consequences:

- Sorting needs each entry encoded into a buffer (`alloc`), as before; only
  the comparison is cheaper. (Superseded by D24, which sorts by
  contributions of at most 33 bytes, so that no entry's full encoding is
  held.)
- A `BTreeMap` cannot stream in its own order, because Rust's `Ord` almost
  never matches encoded-byte order (a negative integer's encoding starts
  with `0xFF`). Every map and set is sorted.
- The derive sorts a struct's field entries at expansion time, by the
  encodings of their keys, which it can compute. For names without U+0000
  this is code-point order. `Encoder::fields()` checks the order in debug
  builds.

Changed 2026-12-05: keys that collide keep both entries, in every
implementation. Two keys that are distinct in a language can be the same
data-model value: `"a"` and `b"a"` in Python, `:a` and `"a"` or `1` and
`1.0` in Elixir, `1` and `1n` in TypeScript, a Rust key type whose `Eq`
tells apart values its `Quiddity` impl encodes the same. An identity's
conversions do it too: under a `map` with `integer` keys, `"1"` and `"1.0"`
are both 1. The map then holds both entries, which spec 2.1's multiset
already allows; the sort above makes the result deterministic whatever
order the source gives them in, and nothing is dropped. Python, TypeScript
and Elixir reported an error instead (Python's PP7), but Rust's
`Quiddity::encode` cannot return one, and keeping one entry would give two
different maps the same digest. The collision comes from how quiddity reads
the keys, not from the source, so quiddity has no grounds to refuse it.

Where an identity needs a single value for a member name, a name given
more than once is an error: a field of an object with `order`, which has
one position in the list; a tagged union's `tag` and `content`; and the
members of an instant, duration or path written as an object. Without
`order`, an object field reads each value and the map keeps an entry for
each. A repeated name that the identity does not read is left out, as any
unlisted member is. The derive's `flatten` is unchanged: a struct whose
flattened member has the name of another field panics (Rust) or is an error
(Python, Elixir) on every digest, so it cannot pass a test.

JSON text with a repeated member name is read the same way where quiddity
rides along with the language's own parser and sees every member: Python's
`digest_json` (`json.loads` with `object_pairs_hook`), Elixir's
`Quiddity.JSON.decode_value` (OTP's `:json` with `object_finish`), and JSON
streamed into `quiddity::serde` in Rust keep every member, so
`{"k":1,"k":2}` has the digest of a map with both entries, in any order; the
`json` vectors check it. quiddity has no JSON parser of its own. Where a
language's parser cannot show every member, as `JSON.parse` cannot,
quiddity offers no path from JSON text: TypeScript digests what `JSON.parse`
gives, which keeps the last. `json.loads` without a hook and
`serde_json::Value` also keep the last, Elixir's `JSON` the first.

## D14. Encoding framing and numbers

**Everything at the end.** Each value's encoding ends with its own
description: payload, then its length or count if variable, then its kind
tag.

| Kind | Encoding |
|---|---|
| fixed-size values | payload ‖ tag |
| string, bytes (including streams), integer | content ‖ length ‖ tag |
| list, map | items ‖ count ‖ tag |

The encoding is unambiguous because it can be read backwards from the end:
the tag says what kind of value just ended, the length or count says how far
back it reaches. For that, trailing lengths and counts are fixed-width
(8 bytes, big-endian); LEB128 cannot be read backwards reliably. A length
prefix would only serve a decoder reading forwards, and nothing decodes a
digest's input. With lengths at the end, streams and `Display` output are
hashed as they arrive, structs need no pre-pass to count their fields, and
serde sequences of unknown length need no buffer. SHA-256's length
extension is irrelevant: it matters only when a secret is hashed in, and
there are none (D4).

A stream is an API, not a kind: `Encoder::bytes_stream()` (or a string
equivalent) returns a writer, and finishing it writes the length and tag. A
file streamed in has the same digest as the same bytes in memory.

**Integers** have arbitrary precision, encoded as the minimal two's
complement big-endian bytes of ASN.1 DER's INTEGER (X.690 §8.3), followed by
the length and tag. `i128` and `u128` are native; a big-integer feature
could be added without a format change.

**Floats** exactly equal to an integer, at any magnitude, are that integer
(`1e300` included; `-0.0` is the integer 0). Other floats are IEEE 754
binary64, big-endian; `f32` is widened exactly. +∞ is `0x7FF0000000000000`,
−∞ `0xFFF0000000000000`, and every NaN `0x7FF8000000000000`.

## D15. Scope of QUIDDITY_SPEC

`QUIDDITY_SPEC.md` (named to stand apart from other projects' `SPEC.md`
files) uses the conventions of formal specifications: English with RFC 2119
keywords, precise notation for byte layouts, normative test vectors in a
machine-readable file. No machine-checked proofs. Four layers:

1. the data model;
2. the encoding;
3. digests, domains and shortening;
4. the Rust mapping: std and feature types, the derive and its attributes.

Layers 1 to 3 are normative for any implementation. Layer 4 binds only the
Rust crate, and is kept separate.

## D16. Prior-art review

Reviewed before implementation: Ion Hash, CBOR deterministic encoding
(RFC 8949 section 4.2) and dCBOR, Preserves, JCS (RFC 8785), objecthash and
`stable-hash`.

Confirmed:

- **Integral floats as integers** (D14). dCBOR requires the same reduction,
  and a single NaN. Ion and Preserves keep floats and integers distinct;
  JCS makes every number a double.
- **Lengths, not escaping** (D14). Ion Hash delimits values with begin and
  end bytes and escapes them inside values; its list formula omits the
  escaping, leaving the framing of nested lists ambiguous. Postfix lengths
  need no escaping.
- **No Unicode normalization.** Ion and JCS do not normalize; objecthash
  offers NFC only as a separate, optional step.
- **Deferring a pluggable hash** (W6). Ion Hash leaves the hash function to
  the caller and records it nowhere; the `sha256:` text prefix leaves room
  to add algorithms later.
- **Top-level domains** (D4). Ion hashes annotations wherever they occur,
  which is the nested behaviour D4 rejected.

Changed:

- **Canonical order**: by encoded bytes, not by value (D13).
- **`arbitrary_precision` numbers**: digest as without the feature (see the
  drafting choices below).

Recorded for later:

- **Exact decimals** (R4): Ion's decimal kind, where precision is
  significant (`1.0` and `1.00` differ), is the model.
- **Redaction** (R5), from objecthash.

## D17. One string kind for text and bytes

Decided after implementation, before publication. The data model had
separate string (text) and bytes kinds, tags `0x20` and `0x21`. They are
now one kind, a sequence of bytes, with tag `0x20`; text is its UTF-8
bytes.

- A digest is never decoded, so the distinction served only to tell text
  from binary data with the same bytes. Types are not hashed elsewhere
  either (D4), and `1.0` and `1` are already equal.
- Elixir and Erlang do not distinguish text from binaries. With two kinds,
  their implementations would have to guess, and would disagree with Rust
  whenever binary data happened to be valid UTF-8.
- Paths and OS strings become simple: the platform's bytes, which for a
  valid UTF-8 path are the same string as a `str`.
- Text with lone surrogates (ill-formed UTF-16 from JavaScript, Java,
  .NET or Windows) is now encoded as WTF-8 instead of being rejected, so
  encoding a string cannot fail. The `invalid_strings` vectors became
  ordinary values.

This departs from CBOR, Ion and Preserves (D16), which keep text and bytes
apart because they are decoded back into typed values.

## D18. Times, durations and more standard library types

Instants and durations are integer nanoseconds (spec 2.6): an instant
counts from the Unix epoch, in POSIX time. Other languages produce the same
integer exactly (Python's `time_ns`, Elixir's `DateTime.to_unix(dt,
:nanosecond)`, Go's `UnixNano`, Java's `Instant`), and an integer does not
depend on the precision a source keeps. The alternatives were rejected:
serde's `{secs, nanos}` maps are Rust-specific; RFC 3339 text needs a
canonical form for fractional digits and offsets, and a formatter; floats
cannot hold current instants to the nanosecond. `Instant` is not
implemented: it has no fixed epoch, so its value means nothing outside the
process.

Also added, following serde's JSON forms where they are well defined:
IP and socket addresses (RFC 5952 text), `Result`, the range types and
`Bound`, `Wrapping`, `Saturating`, `Reverse`, `Cell`, the atomics,
`LinkedList`, `Pin`, `Infallible`, `CStr` and `CString`, and the path and
OS string types. Not implemented: `BinaryHeap` (no canonical order),
`RefCell`, `Mutex` and `RwLock` (reading them can panic or block),
`OnceCell` and `OnceLock`.

## D19. Dynamic identities (in progress)

Started 2026-10-13. This section is being worked through; nothing in it is
implemented yet.

### Goal

Digest dynamic values, such as a `serde_json::Value`, with the same field
selection the derive gives static types. In Rust the main target is
`serde_json::Value`, but the design is not limited to it. The same design
serves languages without static typing (Python, Elixir), where it is the
primary API rather than an addition.

The intended invariant: a derived type `T` exports, per identity, a dynamic
identity `S`, and for any value whose JSON form is faithful,

```
value.quiddity_as::<I>() == S.digest(to_json(value))
```

This can be tested in every language, and any failure marks a place where
the static and dynamic designs disagree.

### Decided

- **The dynamic form is primary.** The selection rules (identities, fields,
  skipping, renaming, omission, encodings, nesting) move from the Rust
  section of the spec to a language-neutral section. The Rust derive is
  defined by reference to them.
- **Export from static types, per identity.** Each identity of a derived
  type can be exported as a dynamic identity object.
- **Identities are the schema objects.** The dynamic API has no separate
  notion of identities: one object describes one identity. A type with
  several identities exports several objects.
- **A dynamic identity can carry a domain** (4.2), applied at the top level
  as for static types.
- **Keys the identity does not list are skipped by default.** This matches
  static types, where a field not in the struct does not exist. The rule can
  be set at the top level of an identity object.
- **Fields refer to sub-identities or to spec-defined encodings.** In the
  static form, a field has a type and the type has a `Quiddity` impl. In the
  dynamic form, a field has a sub-identity (inline or by reference) or names
  an encoding defined in the spec.
- **Conversions are explicit.** Where a static type's encoding differs from
  its JSON form (for example `SystemTime`, integer nanoseconds, against an
  RFC 3339 string or serde's map), either the Rust type declares a
  compatible encoding (such as `encode_as = display`), or the exported
  identity names a conversion that the dynamic side applies (for example,
  parse a time string and convert it to nanoseconds).
- **Discriminated unions are needed.** A dynamic identity must be able to
  describe an enum whose variants have different shapes, as JSON represents
  them.
- **Unlisted keys: future-proofed for "include".** v1 implements only
  skipping unlisted keys, but the document has an explicit rule for them
  whose only accepted value is "skip", and a per-field `skip` is reserved
  for when "include" is added. An implementation MUST reject an identity
  document containing a key or value it does not know, since ignoring one
  would change digests without notice.
- **Missing and null follow `omit_none`.** A listed field that is missing
  from the value, or is null, is treated as a `None`: by default it is
  encoded as null, and with `omit_none` (formerly `none_as_missing`) its
  entry is omitted. This is the static rule for `Option` fields, applied to
  fields whose type is unknown.
- **Every field has an explicit kind.** The kinds are the scalars (`null`,
  `bool`, `integer`, `number`, `string`), the spec types (`bytes`,
  `instant`, `duration`, `uuid`), `list(k)`, `set(k)` and `map(k)`, a
  reference to an identity, a union (tagged enum), and `any`. `any` is the
  explicit catch-all, needed where the static field type is itself a
  dynamic value (`serde_json::Value`) and for opaque parts of hand-written
  identities; it encodes the value as it is. There is no implicit default.
  Explicit kinds make a mismatch fail rather than silently change the
  digest: JSON `"5"` where an `integer` is expected is converted, and a
  value that cannot be is an error.
- **Nested identities.** Every sub-identity is an identity in its own
  right, with its own rule for unlisted keys (default: skip). Named
  definitions live at the root of a document, and every reference
  resolves there; a sub-identity may therefore use definitions its parent
  document holds. Export collects every reachable type into the root
  table, qualifying names where two types share one.
- **Unions of kinds.** A union lists alternative kinds that a value's
  JSON type tells apart (null, boolean, number, string, array, object). Each
  alternative claims JSON types natively (`integer`: numbers) and by
  conversion (`integer`: strings). A union is valid when no JSON type is
  claimed natively by two alternatives, or by conversion by two; a native
  claim beats a claim by conversion. Validity is checked when the identity
  is loaded, and order never matters. So `integer | string`,
  `bool | string`, `string | ref(Row)` and `null | T` are valid, and
  `ref(A) | ref(B)` and `list(A) | list(B)` are not (use a tagged union). A
  union encodes the chosen alternative's value, without a tag. `null | T`
  is how `Option<T>` exports. This is the model of TypeScript's unions and
  of validation libraries such as zod.
- **`any`** encodes a value as it is, structurally. It is the export of a
  static field that is itself a dynamic value (`serde_json::Value`), where
  it keeps the static and dynamic digests equal. Nothing else exports as
  `any`; below it there is no selection, conversion or validation, so
  hand-written identities should prefer unions and references.
- **`omit_none` applies to any type that can be null**: `Option`, `()`,
  `serde_json::Value`, and references and smart pointers to them. Done.
  `Some(None)` is not omitted (only the outer `None` is), which keeps the
  check a simple trait method rather than a second encoding pass.
- **Checking untagged enums.** The derive rejects overlaps it can see from
  syntax (two unit variants, identical field types, two struct variants,
  two tuple variants of equal length), and `construct_identity()` performs
  the full check. A compile-time check through a hidden associated const
  was rejected: its errors appear only in `cargo build`, not `cargo check`
  or rust-analyzer (as with the `transparent` check); every impl would
  carry facts about serde's JSON form; manual impls could not sensibly
  declare it; and it would duplicate what export computes. A purely static
  user is not warned about overlaps the syntax does not show, as with
  serde's untagged enums.
- **Enum tagging.** External (the current form), internal (`tag`) and
  adjacent (`tag` and `content`), with serde's attribute names and serde's
  restrictions on internal tagging. Untagged enums are supported when their
  variants are told apart by JSON type, as for unions of kinds: the derive
  gains `untagged`, a variant overlap is a compile error, and the enum
  exports as a union. Untagged enums with overlapping variants are not
  supported, since the dynamic side would have to guess. `encode_as = int`
  combines with the tagged styles; the tag value is then the
  discriminant.
- **Value types.** The read-only view of a dynamic value covers the whole
  data model and the spec types, so a value that holds bytes or a time
  natively (CBOR, TOML, a Python `datetime`) is read without conversion.
- **Conversions.** Each spec kind defines, in the spec, the source forms it
  accepts and how each is converted. A form is accepted automatically when
  the value's own kind identifies it; where it does not (an integer
  instant's unit, hex against base64 text), the identity declares it.
  Anything else is an error, never a guess. The goal: common formats work
  without the user having to think about it. Draft vocabulary:

  | Kind | Accepted automatically | Needs a declaration |
  |---|---|---|
  | `instant` | RFC 3339 text, read as UTC without an offset; serde's `SystemTime` map | an integer, with its unit |
  | `duration` | ISO 8601 `PnDTnHnMnS`; serde's `Duration` map | an integer, with its unit |
  | `bytes` | an array of integers 0 to 255; base64 text (standard or URL-safe, padded or not) | hex text |
  | `integer` | a number; decimal text, if exactly an integer (`"5"`, `"5.0"`) | |
  | `number` | a number; decimal text; NaN and infinities spelled `nan`, `inf`, `infinity`, `∞`, signed with `+`, `-` or U+2212 `−`, case-insensitively | |
  | `uuid` | hyphenated, simple, braced or URN text, any case | |

  Map keys use the same kinds, so integer keys written as JSON strings are
  converted back. Conversions from text trim surrounding ASCII whitespace.
  Leniency is deliberate where it creates no ambiguity: every accepted
  spelling maps to one value, and only where the kind is declared.
  Declarations (a unit, hex) select how a value is read.
- **The identity's own digest is a test of the crate.** `Identity` derives
  `Quiddity` with portable attributes only. Its exported identity, applied
  to any identity document, must give the same digest as
  `Identity::quiddity()` (a fixed point), and every language must agree on
  it.
- **Digesting a dynamic value can fail**, for example when a value does not
  have the shape its identity describes or a conversion cannot parse it.
- **Conversions are in the first version.** Spec-defined encodings such as
  a time encoding parse a rendered value (for example an RFC 3339 string)
  and encode it as the spec defines (integer nanoseconds, 2.6). This is the
  purpose of the spec's defined encodings.
- **Export.** The `Quiddity` trait gains a provided method,
  `construct_identity()`, which the derive implements for each identity.
  The name says it is not an accessor: it builds a structure of nested
  allocations, may be costly, and can fail, so it returns a `Result`.
  It fails if the identity uses a Rust-specific attribute or custom
  function (`with`, `omit_if = path`, `encode_as = display` or `serde`), or
  reaches a type that cannot describe itself, since such an identity could
  not be written out and used in another language. Identities can also be
  created and modified directly through an `Identity` API; construction
  from annotated types is a second, less error-prone path to the same
  objects.
- **An identity has its own digest.**
- **Custom code.** In Rust, custom encodings are written with the derive
  (`with`, `omit_if = path`, `encode_as`); a Rust `Identity` holds no
  functions. Implementations in other languages MAY let an identity hold
  functions as extensions. An identity holding a function has no portable
  document form.

### Choices made while drafting spec section 5

Drafted 2026-10-13 as spec section 5 (Identities), with the Rust export
rules as 6.8 and the identity of identity documents as Appendix C. The Rust
mapping moved from section 5 to section 6. Choices made in the draft:

- **Document shape.** Top-level `quiddity` (version 1), `root`,
  `domain` and `definitions`. The domain belongs to the document, since a
  domain applies only at the top level (D4); definitions carry none.
  (Changed by D22: there is no `quiddity` member.)
- **Kinds are written externally tagged**: a string for kinds without
  options, an object with one member otherwise. `instant` and `duration`
  are always objects (`{"instant": {}}`), so that each kind has one
  spelling. This is the derive's own enum form, which lets a Rust type for
  documents derive `Quiddity` directly.
- **Fields are an object keyed by name**, not an array: field order does
  not matter for map encoding, and JSON member order is not reliable. A
  list-encoded object names its order in an `order` array.
- **A field's name is its key in the source; `rename` is its key in the
  result.** This mirrors `rename` in the derive. Export assumes a type's
  serde names equal its quiddity keys, which the README's advice to use
  the same `rename_all` for both ensures.
- **Omission is a set of conditions**, `"omit": ["none", "empty"]`, and a
  union's alternatives are a set: their order never matters.
- **`unlisted` is optional, with the default `"skip"`.** Rejecting any
  unknown member or value is what protects older implementations when
  `"include"` is added; requiring the member explicitly is not needed.
- **Defaults are normalized on load**, and the digest of an identity is
  defined on the canonical form, which omits them.
- **The digest of an identity is its digest under Appendix C's identity**,
  which describes identity documents and is described by itself, in the
  domain `quiddity.identity`. Sets (unions, omissions) and maps (fields,
  variants, definitions) make it independent of order.
- **A `tuple` kind** was added, for Rust tuples and tuple structs, whose
  JSON form is a fixed-length array of different kinds.
- **`uuid` claims strings natively**, so `string | uuid` is not a valid
  union: both read strings.
- **Conversions recognize; they never render.** A conversion turns a
  rendering of a kind's value (text for a time, a number or a boolean) into
  that value; each accepted form denotes one value, recovering information
  the text carries. Rendering a value as text would invent a spelling the
  source did not choose (`true` against `"True"`), so `string` accepts only
  strings. `bool` accepts `true`, `t`, `yes`, `y`, `on`, `1` and `false`,
  `f`, `no`, `n`, `off`, `0`, case-insensitively.
- **Unions stay unordered.** Ordered first-match unions were considered,
  so that `bool | string` could read `"yes"` as `true`. They were rejected
  as unneeded complexity: a conversion applies only where no alternative
  accepts the value as it is, so `"yes"` under `bool | string` is the
  string, and under `bool` alone it is `true`. This also keeps exported
  untagged enums faithful to serde without an ordering rule.
- **Conversions.** A leap second (`:60`) is read as the first second of
  the next minute, as Ruby and chrono read it. Parsers disagree: Python,
  JavaScript, Go and Elixir reject it; jiff clamps it to `:59`, keeping
  the fraction; the `time` crate clamps it to `23:59:59.999999999`.
  (Tested 2026-10-13: Python 3.12, Node 24, Elixir on OTP 28, Ruby 2.6,
  chrono 0.4, jiff 0.2, time 0.3; Go from its issue tracker.) It was first
  an error, following the languages that reject it; that was changed
  (2026-10-26) because a leap second is a valid time, and a value that
  only some languages can represent still has a digest. Quiddity is not
  an interchange format: what matters is that a value representable in
  two languages digests the same in both. For the same reason, text
  without an offset is read as UTC, as naive date-times are (spec 2.6).
  With a declared unit, an instant or duration also accepts decimal text,
  read exactly. Integers from text may be of any size; implementations may
  limit sizes (3.8).
- **A `path` kind** for `Path`, `PathBuf`, `OsStr` and `OsString`. An
  identity says that a path is expected, not what it is; the kind reads
  serde's forms (a string for `Path`; `{"Unix": [bytes]}` or
  `{"Windows": [UTF-16 units]}` for `OsStr`) and gives the bytes the static
  encoding gives (6.2): raw on Unix, WTF-8 on Windows.

Clarified 2026-12-07, from a review of section 5 against the vectors that
added cases for each rule's edges. Where the prose was silent or loose, it
now states what the reference and the implementations do: decimal text has
at most one sign (`+-1` is not a number) and ASCII digits, as do date-times
and durations; U+2212 stands for `-` only in the three words for −∞, not
in `−nan`; base64 ignores the bits of its last character beyond the
encoded bytes; a field's name may be empty but a `rename`, `tag` or
`content` may not; an internally tagged variant's object has no field
whose name or key is the tag; an adjacently tagged variant that is not a
unit variant needs `content` even if its kind accepts null, and a unit
variant ignores it; `quantize` and `decimals` follow `ref`s at any depth.
The review also found implementations that disagreed with prose that was
already clear: the reference accepted `−nan`, and so had all four
implementations, which copied it; the reference accepted non-ASCII digits
in times, through Python's `\d`; and Rust accepted `null` for an optional
member of an identity (serde reads it into an `Option` as absent; 5.9
rejects it) and refused `97.0` where an integer was needed (2.7 makes it
97). Each was fixed to the prose.

Changed 2026-12-07: with `encode_as` `"int"` a variant may not have a
`rename` (other than its name). The result identifies a variant by its
discriminant and the source by its name, so a rename did nothing, and two
variants renamed alike were accepted; Rust's derive already refused the
latter. In Rust a variant's `rename` is still allowed with `int`: it is the
name the exported identity reads, as serde names it (6.8).

### Rust implementation (first part)

The `identity` feature (`derive` and `serde_json`) implements spec section
5 for `serde_json::Value`: `quiddity::identity::{Identity, Kind, …}`,
loading and validating documents, the canonical form, `to_json`, a small
builder (`Kind::object`, `Kind::optional`, `Field::omit`, …), and
`Identity::digest`. `Identity` and its parts derive `Quiddity` (the crate
derives for itself through `extern crate self as quiddity`), and the
vectors confirm the fixed point: every identity's derived digest equals the
digest of its document under Appendix C's identity, including Appendix C's
own. Value types other than `serde_json::Value` are not done yet; export
is described below.

Changed 2026-10-14: `identity` no longer requires `derive`, so that each
works without the other. `Identity` and its parts implement `Quiddity` by
hand, beside each type, with the encodings the derive gave them.
`Identity`'s exported identity is Appendix C written out as a fixed
structure (`meta_identity`), nested into an export with `Exporter::nest`;
the vectors check that it equals Appendix C's document. The identity
errors implement `core::error::Error`, so they need no `std`.

Changed 2026-10-14: `Identity::digest` takes any `Serialize` value. A
serializer (`identity/source.rs`) builds a source tree in the forms
serde_json gives values, and the identity is applied to the tree, so a
value has the digest of its `serde_json::Value`, and a `Value` digests as
before. Where a `Value` cannot hold a value, the tree keeps it, following
the spec rather than `Value`: integers beyond 64 bits (spec 2.2) and
non-finite floats. An `f32` is widened exactly, as serde_json does by
default; with `arbitrary_precision`, a `Value` holds an `f32`'s shortest
text instead. A repeated key keeps both values, as `quiddity::serde` does
(changed 2026-12-05, D13), where `serde_json::to_value` keeps the last.
The tree is a copy, even of a `Value`: an identity needs lookahead (union
alternatives, internal tags), and stable Rust cannot specialize on a
`Value` input. `identity` requires `serde`.

Changed 2026-12-06 (D24): `Identity::digest` builds no tree. The applier
(`identity/apply.rs`) is a serde serializer that reads each value with its
kind as serde gives it, in the same forms as before, and writes it at once,
a container's children as their contributions: nothing of the input is
held. A value is serialized exactly once, as a streaming source (JSON text
through a transcoder) can only be; a member no field reads is serialized to
nothing. The lookahead an identity needs (a union of object kinds told
apart by their members, an internally or adjacently tagged union whose tag
comes after other members) is met without a copy: each member is read
under every candidate as it comes, and the others are dropped once the
choice is known, which costs time for those values only.

Changed 2026-10-14: `identity` no longer requires `serde_json`. `Identity`
and its parts derive `Serialize` and `Deserialize`, whose shape is the
document's (as the derived `Quiddity` impls' was, which the fixed point
confirmed). `Identity` deserializes through `try_from` a `Document`, which
takes the canonical form and checks the identity (spec 5.3, 5.9);
`ObjectKind` reads `unlisted` through `from` an `Object`; a repeated `omit`
condition is an error. The hand-written reader and writer are gone, and
any serde format reads and writes documents. Structural errors are now
serde's: with a position when read from text, without a `$` path.
`from_json` and `to_json` remain behind `serde_json`. Float map keys,
which serde_json writes as text, are an error when digesting, rather than
duplicating serde_json's float formatting.

Found while implementing: serde_json's default float parser is not
correctly rounded (`9007199254740993.0` became 2^53 + 2), which spec 2.7
forbids. Quiddity never parses JSON itself: it digests the `Value` the
caller parsed, whose `f64` is fixed by then. Enabling `float_roundtrip`
through quiddity's `serde_json` feature was considered and rejected, since
it would change how every crate in the user's build parses; the caller who
parses chooses the parser. The README and spec 6.6 say so, and quiddity's
own tests enable `float_roundtrip` as a dev-dependency feature. Workspace
test runs had hidden the bug, because the `arbitrary-precision` test crate
unifies a feature that parses exactly.
Discriminants are limited to 64 bits, the range of JSON integers that
serde_json reads exactly.

### Objects told apart by their keys

Decided 2026-10-14, implemented in spec 5.7, `qident.py`, the vectors and
the Rust crate. A union may have several object alternatives (object kinds
or references to them) if a source object can fit at most one of them. An
object fits an alternative if all its member names are the alternative's
fields and all the alternative's required fields (those whose kinds do not
accept null) are members. Two alternatives `A` and `B` are ambiguous, and
the union invalid, exactly when `required(A) ⊆ fields(B)` and
`required(B) ⊆ fields(A)`, which is checked when the identity is loaded.

serde's `untagged` tries variants in order and takes the first that
deserializes; with structs ignoring unknown fields, a variant with optional
fields can match data another variant wrote. For a digest that would be a
silent mismatch, and order-dependent. Fitting by key sets is
order-independent and decided at load time, while still covering
TypeScript's common `{x, y} | {w, h}` unions. Objects that name their
variant in a member (`"type": "Rect"`) are internally tagged unions, which
needed nothing new. With a single object alternative this is not needed,
and does not apply: every object is read with that alternative, so one
without its required fields is an error even beside a kind that converts
objects, such as `instant` (made explicit in spec 5.7, 2026-12-07).

The derive allows untagged struct variants with different keys, rejects
identical key sets at compile time, and leaves the rest to export.

### Rust implementation (second part): export

`Quiddity::construct_identity()` (with the `identity` feature) and a hidden
`__describe` method, implemented for the std and feature types and by the
derive; the derive wraps its `__describe` in `__if_identity!`, which
expands to nothing without the feature, since a derive cannot see the
features of the crate it targets. `Exporter::define` gives every derived
type (and identity) a definition, which also handles recursive types. The
derive gained `tag`, `content` and `untagged` (serde's forms, checked
against serde's own output through the serde bridge), with syntactic
overlap checks for untagged enums; internally tagged enums support unit
and struct variants only, since a newtype variant would need its inner
map merged with the tag.

Findings:

- A field with `omit_empty` exports as `null | k` with `omit: [none,
  empty]`: serde's `skip_serializing_if` leaves the member out, which reads
  as null.
- `untagged` variants whose values coincide (`Small(u8)`, `Large(u64)`)
  export successfully: their union merges to `integer`, faithfully, since
  `Small(5)` and `Large(5)` already share a digest. Real overlaps (two
  objects) fail at export.
- The `Identity` type's exported identity differs from Appendix C in
  wording (fixed sets of strings become tagged unions) but gives the same
  digests on every canonical document; tested on all the vectors.

Changed 2026-12-07: an exported definition is named alike in every
language: the type's name, then `/` and the identity's name if it is not the
primary identity, in snake_case (Rust's marker `Meaning` is `meaning`, as
Python's and Elixir's identities are usually named), and a type whose name
another type in the export has is told apart by its module path. Elixir
added no identity to the name and told types apart by a number (`Edition_2`).
Identities that mean the same now have the same digest whichever language
exported them.

### The Rust API for composing and changing identities

Decided and implemented 2026-10-14. Not a builder: an `Identity` can be
changed at any time, and every state the API reaches is valid.

- **Nesting, not names.** A field's kind can be another `Identity`
  (`Kind::list(row)`); it becomes a definition of the identity it is placed
  in, under its name (`Identity::named`) or, without one, inlined. Equal
  definitions are reused, and different ones with the same name get a
  suffix (`Row_2`). `Kind::Ref` holds an opaque `RefName` that only nesting
  and recursion create, so no reference can refer to a missing definition.
  `named` was kept so that people inspecting an identity see type names
  rather than generated ones. A named identity's root is its own
  definition under that name (`{"ref": "Row"}`), so the name is part of its
  document, survives `to_json`/`from_json` and serde, and is part of its
  digest; `name()` reads it from the root. There is no state outside the
  document.
- **Recursion:** `Kind::recursive()` is the identity being built; its root
  becomes its own definition. Mutual recursion comes only from documents
  and export.
- **Constructors check what they build** and return `Result`:
  `Kind::object(fields)` and `object_as_list(fields)` take every field at
  once from an iterator (so a list-encoded object's order is the order
  given), `union`, `tuple`, `map`, `externally_tagged`,
  `internally_tagged(tag, …)`, `adjacently_tagged(tag, content, …)` and
  `by_discriminant`. Empty unions and tuples are errors. A kind containing
  `recursive()` is checked once placed in an identity. `list`, `set`,
  `optional` and the scalars cannot fail.
- **`Field`** is the one helper struct: `Field::new`, `Field::optional`
  (`null | k`, omitted when null), `Field::omit_empty`, `.rename(key)`.
- **Changes:** `set_root`, `set_field`/`remove_field` (root object),
  `set_field_in`/`remove_field_in` (a defined object), `set_domain`,
  `clear_domain`. Each re-checks the whole identity; one that fails changes
  nothing. `definition(name)` returns a definition as an identity of its
  own, as it was before it was nested.
- **Unreachable definitions drop out** of the canonical form (spec 5.3),
  so removing the last use of a type removes its definition, and an
  identity's digest reflects only what affects value digests.

### Authoring: a normalized format, with convenience in each language

Decided 2026-10-13. The identity document keeps exactly one spelling per
meaning; there is no syntactic sugar in the format (no `"optional": true`,
no field written as a bare kind). Convenience belongs in each language's
API: a builder in Rust, and zod-like helpers in JavaScript (for example
`q.object({tags: q.optional(q.set(q.string))})`) and Python, each producing
the canonical document. Reasons:

- Sugar in the format must be desugared identically by every
  implementation, and grows the canonical form, the vectors and every
  loader. Avro is the precedent: its shorthand made a separate "Parsing
  Canonical Form" necessary before schemas could be fingerprinted. OpenAPI
  added `nullable: true` in 3.0 and removed it in 3.1 in favour of type
  unions, because two spellings caused tooling disagreements.
- Most identities will be exported from static types or built in code, not
  written as JSON by hand. zod, pydantic and protobuf users do not write
  the interchange form either.
- If hand-authoring proves painful, the most valuable sugar would be a
  field written as its bare kind (`"brief": "string"`). It could be added
  later as a loading rule that rewrites to the canonical form, without
  changing any digest.

The collection kinds keep their short names (`set`, `list`); builders hide
them.

### Reference implementation

`test-vectors/qident.py` implements spec section 5, and `generate.py`
writes its vectors (`identities`, `invalid_documents` (now
`invalid_identities`, D22), `same_identity`,
`identity_of_identities`), taking Appendix C and the 5.3 example from the
spec text so that they cannot drift. The generator asserts every equality
the spec promises (sources in a group digest the same, groups differ) and
that every invalid document is rejected. Appendix C validates under its
own rules and has a digest under itself.

### Open questions

1. **Name of the dynamic identity type.** Decided: `Identity`. The spec
   already defines an identity as what "selects, for a type, which fields
   are encoded and how", and the static marker is `IdentityMarker`, so the
   pair reads `IdentityMarker` (compile time) and `Identity` (run time).
   Rust's scoping makes the short name safe; languages with a flat
   namespace may use a prefixed name such as `QIdentity`. Alternatives
   considered: `Schema` (suggests JSON Schema validation), `Profile`,
   `Lens`, `Projection`, `Essence`, `Form`; `Quiddity` is taken by the
   trait.
2. **Unordered arrays.** A `HashSet` field serializes to a JSON array in
   iteration order, which varies by process. The exported identity marks
   such an array as a set. Done in the derive as `encode_as = set` for
   sequence fields.
3. **The vocabulary of spec-defined encodings and conversions.** *(Decided above.)* A starting
   set: instant and duration (2.6) from RFC 3339 text and from serde's
   forms, bytes from base64 or hex, and UUID normalization.
4. **Representation of enums and discriminated unions.** *(Decided above.)* Externally tagged
   (`{"Variant": value}`, the derive's current form), internally tagged
   (`{"type": "Variant", ...}`), adjacently tagged, and untagged, as serde
   offers. Whether the derive gains `tag = "..."` to match.
5. **Declarative omission predicates.** `null`, `empty` (an empty string,
   list or map), and possibly "equal to a given value", shared by both
   forms. Done in the derive as `omit_none` (renamed from
   `none_as_missing`) and `omit_empty`.
   Path-based `omit_if` and `with` remain Rust-only, since a portable
   identity cannot hold a function. Whether a predicate can be set once at
   the type or identity level.
6. **`rename_all` in the derive.** Done, with serde's conventions and
   rules, tested against serde for every convention.
7. **How the unlisted-keys rule applies to nested objects** *(Decided above.)*: per identity
   object, inherited, or top level only.
8. **The portable document format**: an identity written as JSON, loadable
   by every implementation. Its structure, how attribute scoping maps onto
   it now that each object is one identity, how sub-identities are
   referenced, and how list encoding fixes field order (JSON object order
   is not reliable).
9. **Rust API.** A read-only value trait (kind, string, number, list items,
   map entries) implemented for `serde_json::Value` first, then other value
   types. Whether an identity can also drive the serde bridge, applying it
   to any `Serialize` type. Names: `Identity::from_json`, `digest`,
   `T::identity()`, `T::identity_as::<I>()`.
10. **Null.** *(Decided above.)* `None` stays null by default (decided in D5 and D6, and relied on
    by Appendix B of the spec). To confirm that the dynamic default is the
    same, with omission available through the predicates of question 5.
11. **Validation.** The derive's compile errors (duplicate keys, an
    attribute given twice, conflicting encodings) become errors when an
    identity object is loaded. Which checks carry over, and which become
    impossible without types.

## D20. Resolution and tolerant digests (planned)

Discussed 2026-10-14; to be taken up after the dynamic identities (D19) are
implemented. Nothing here is specified or implemented yet.

### Goal

Digests that are robust against numerical noise: a float parsed one bit
off, accumulated floating-point error, a timestamp recorded a few
milliseconds apart. This fits the crate's purpose, digesting what is
essential about a value, and applies to every numeric kind: integers,
numbers, instants and durations.

### The limit

No digest can give equal results for every pair of values within a
tolerance: "within ε" is not transitive, and digest equality is (a chain
a ≈ b ≈ c ≈ … would force everything to one digest). Every technique either
has boundaries, where an arbitrarily small change flips the digest, or
gives up a single digest. Surveyed: quantize-then-hash (deepdiff's
`DeepHash` `significant_digits`), offset grids and multi-probe hashing
(Lv et al. 2007), locality-sensitive hashing (probabilistic, for similarity
search), fuzzy extractors (cryptographic, need stored helper data), and
exact representations at the source (integer cents, spec 2.6's integer
nanoseconds).

### Part 1 as implemented: quantization (2026-10-14)

Decided after discussion, replacing the "resolution" sketch below:

- **Name:** quantization. Two field members, in identity documents and as
  derive attributes: `quantize` (a positive integer step, for integers,
  and for instants and durations in nanoseconds) and `decimals` (a power
  of ten, for numbers, from −300 to 300).
- **A field attribute, not a kind option.** Like `rename` and `omit`, it
  belongs to the field, so kinds keep one spelling (`"integer"` stays a
  string) and the derive and the document match: the attribute applies to
  the field's value directly, or through an `Option` (`null | k`). Not to
  the elements of collections (use a newtype).
- **Rounding:** floor (toward negative infinity) everywhere, the band
  containing the value; truncation toward zero would make the band at zero
  twice as wide. Computed exactly. The quantized value is encoded in the
  kind's own unit, so a value already on the grid is unchanged.
- **Floats are taken as the shortest decimal that rounds to them** (what
  JSON writers emit: Python's `repr`, JavaScript's `toString`, Rust's
  `Display`), not their exact binary value. Found by the vectors: the float
  written `2.67` is stored as 2.6699999…, which floors to 2.66 on its exact
  value. An `f32` uses its own shortest binary32 decimal.
  Changed 2026-12-07: a float equal to an integer is that integer (spec
  2.2), and is quantized on its own value, so `1e23` with `decimals` −2,
  which is 99 999 999 999 999 991 611 392, becomes …611 300. Python,
  TypeScript and Elixir did so already, normalizing before they quantize;
  Rust rounded the shortest decimal (`1e23`) and wrote the result back as a
  float, which the new vectors found. `src/quantize.rs` now floors such a
  float's exact integer, still without allocating.
- **Rust:** `src/quantize.rs` does the arithmetic without allocating (floor
  on two's-complement integers of any length; shortest decimals from
  `{:e}`); the derive uses two traits, `Quantize` and `Decimals`, so a
  misuse is a compile error naming the attribute. A quantized field
  without a name (tuple struct, newtype) cannot be exported.

### Part 1: resolution

A declared grid step per numeric value; the value is rounded to it before
encoding. Useful on its own, and compatible with everything that exists,
including `If-Match`.

| Kind | Option | Example |
|---|---|---|
| integer | `step` | `{"integer": {"step": 1000}}` |
| number | `step` (decimal text, so `0.01` is exact) or significant `digits` | `{"number": {"step": "0.01"}}`, `{"number": {"digits": 6}}` |
| instant | `step`, a duration | `{"instant": {"step": "PT1S"}}` |
| duration | `step`, a duration | `{"duration": {"step": "PT1M"}}` |

The derive gets a matching field attribute (for example
`#[quiddity(resolution = "0.01")]`, `#[quiddity(resolution = "1s")]`).
Choices:

- **The rounded value is encoded in the kind's own unit**, not as a bin
  index: an instant stays nanoseconds (a multiple of 10^9 at one-second
  resolution), and a number rounded to 0.01 is the binary64 value nearest
  the rounded decimal. A value already at the resolution therefore digests
  the same with or without the option.
- **Rounding is exact**: on the exact binary value of a float, on exact
  decimals and on exact nanoseconds, so that every language puts a value
  in the same bin (Python: `Decimal(float)`; Rust needs a short exact
  routine).
- **Rounding mode**: numbers and integers round to nearest, ties to even
  ("to two decimal places"); instants and durations truncate toward
  negative infinity ("to the second"). An override such as
  `"mode": "floor"` can come later if needed.
- Significant digits are a logarithmic grid; the mechanism is the same.

### Part 2: tolerant comparison (field-isolating digests)

Revised 2026-10-14 after a survey and further discussion; supersedes the
budgeted neighbor sets first recorded here. Not to be implemented until
Part 1 is done.

**Survey.** Randomly shifted grids (E2LSH, `⌊(x + b)/w⌋`) are
probabilistic: close values can miss. Multi-probe LSH (Lv et al., VLDB
2007) probes neighbouring buckets of a whole-vector key, whose number grows
exponentially with dimension. Distance-sensitive Bloom filters (Kirsch and
Mitzenmacher, ALENEX 2006) answer "is any member near x?" and inherit
LSH's false negatives. Similarity digests (TLSH, ssdeep) score byte
streams heuristically. Fuzzy extractors and secure sketches (quantization
with helper data; zero-leakage helper data, de Groot et al.) recover an
exact key from a noisy reading using public helper data from a reference
reading. All of them combine every value into one key, for lookup; that is
where the 2^n comes from.

**The design: keep each field's hash separate.** A tolerant digest is not
one hash but a small table:

- an **exact part**: the digest of the record with its tolerant values left
  out; it must be equal;
- for each tolerant value, its **band hashes**: its band in each of `k`
  grids of width `w` (the field's resolution), shifted by `w/k`, each
  hashed together with the exact part and the value's path (so that a band
  hash means nothing outside its record, and low-range values cannot be
  found by trying candidates).

Two tolerant digests match when the exact parts are equal and, for each
tolerant value separately, at least one grid's band hashes agree. Each
field picks its own grid at comparison time, so nothing needs a hash for
every combination of grids: the size is `k · n`, not `2^n`. With `k`
grids, values closer than `w·(1 − 1/k)` always match, values `w` or more
apart never match, and the range between is uncertain (`k = 2`: always
below `w/2`). The uncertain range never disappears; `k` narrows it. Worked
example: `price` (resolution 1.0) 12.98 and 13.01 differ in grid A (bands
12, 13) and agree in grid B; `weight` (0.1) 5.03 and 5.04 agree in grid A;
the records match.

**Points from the discussion:**

- The band width is part of the identity, per field. A digest is always
  computed under one identity, and two digests are only compared under the
  same one, so there is never a need to reconcile different band widths.
  Including the identity's digest in a tolerant digest makes a mismatch
  detectable.
- Matching is a comparison, not equality, and is not transitive (values
  within tolerance of each other in a chain need not be within tolerance
  of each other). No digest can make closeness transitive; a design with a
  reference side and per-value hint bits (fuzzy-extractor style: one
  digest plus one bit per value, the reference choosing for each value the
  grid in which it sits far from an edge) was considered and set aside in
  favour of this symmetric one, which needs no reference.
- A tolerant digest has no fixed size: it grows with the number of
  tolerant values, and an identity's number of fields is not capped. The
  band hashes can be small (32 bits or less), since the exact part does the
  heavy lifting.
- A further idea: store each value's band number in one grid as a small
  integer (for example 16 bits, wrapping), offset by a key derived from the
  exact part, and compare by "equal or adjacent" (±1). One number per value
  instead of `k` hashes; values closer than `w` always match and values
  `2w` or more apart never do. Adjacency survives the keyed offset, but
  differences between bands are visible.
- Tolerant values need a stable path (a field, a list index, a tuple
  position); values inside sets or map keys have none, since changing a
  value changes its place in the canonical order.
- The exact digest with every tolerant value rounded to its first-grid
  band (Part 1's digest) remains usable as an exact key for lookup; it
  finds records in the same bands, not neighbours across an edge. Indexing
  each record under one combined key per grid catches more neighbours
  cheaply, without a guarantee when several values are near edges. Finding
  any stored record within tolerance is the hard LSH problem and is out of
  scope.

### Order of work

Quantization (Part 1) is implemented. The tolerant comparison (Part 2)
later, as a separate feature built on it.

## D21. Serde attributes in the derive (planned)

Discussed and implemented 2026-10-14: `flatten`, then the
`serde_attributes` mode (`quiddity-derive/src/serde_attrs.rs`). Beyond the
plan below: serde's `tag` on a struct (its name under the tag) is
followed; a variant's `skip` and `skip_serializing` are ignored (serde
fails to serialize such a variant, so there is no wire form to match); a
variant's `untagged`, `serialize_with` and `with` digest the whole type
through its `Serialize` impl.

Added 2026-10-15: the mode is a compile error on a type with no
`#[serde(…)]` attribute on it, its variants or its fields. A crate with an
optional `serde` feature gates serde's attributes with `cfg_attr` along
with serde's derive, since `#[serde]` is a helper attribute of serde's
derives only. In a build without the feature, the derive saw no serde
attributes and digested the type by its Rust names, so its digests
differed between the crate's builds, silently. Requiring `Serialize` was
considered and not taken: a type may derive `Deserialize` without
`Serialize`, and "`Serialize` or `Deserialize`" can be checked only for
non-generic types. The check misses a type whose serde attributes are
only partly gated. On a type with no serde attributes the mode had no
effect, so removing it leaves digests unchanged.

### Goal

One set of attributes on a type that serves both its identity and its
wire form. A type that derives `Serialize` and `Quiddity` today repeats
its renames and skips in both derives, and they drift. Field skipping and
renaming are most of the value. Replaces the deferred
`QuiddityFromSerialize`, a separate derive: this is the normal `Quiddity`
derive, with a mode.

### The mode

- **`#[quiddity(serde_attributes)]`** on a type turns it on. Without it,
  the derive ignores serde's attributes, as now.
- **Scoped as every attribute is:** bare, it applies to every identity;
  `serde_attributes(Meaning)` to the named identities. The other identities
  behave normally.
- **For the identities it applies to, serde's attributes are read as their
  quiddity equivalents.** Serde's attributes that do not affect
  serialization are ignored.
- **A quiddity attribute that has a serde counterpart is an error if it
  applies to an identity in the mode, whether or not serde's attribute is
  present.** The serde attributes are then the one source of truth for
  those identities, and nothing has to be compared for agreement. A digest
  meant to differ from the wire form belongs to an identity without the
  mode.
- **For identities outside the mode, those attributes are allowed**,
  scoped to them. With `serde_attributes(Primary)`, `skip(Meaning)` is
  allowed; a bare `skip`, which also applies to `Primary`, is an error
  whose message suggests scoping it to the other identities (`skip(Meaning,
  Routing)`). Identities outside the mode do not see serde's attributes at
  all: they use the Rust names unless they have their own scoped
  `rename`s, even where serde renames for the wire.
- **Quiddity attributes that serde cannot express mix in freely:**
  `domain`, `identities`, `identity = A`, `quantize`, `decimals`,
  `encode_as` (`set`, `display`, an enum's `int`).
- **Attributes, not encodings.** The mode changes keys, omissions and
  enum shapes. A field's type is still digested by its `Quiddity` impl: a
  `Duration` is nanoseconds, though serde writes `{"secs", "nanos"}`.
  Nested types still implement `Quiddity` or are skipped. (Exported
  identities already read serde's forms of such types, so the export
  invariant holds.) `encode_as = serde` remains the way to digest a
  serialized form.

### Mapping

| serde | quiddity |
|---|---|
| `rename_all`, `rename_all_fields` | `rename_all` (on the type; on every variant's fields) |
| `rename` | `rename` |
| `rename(serialize = …, deserialize = …)`, and the same for `rename_all` | the `serialize` side |
| `tag`, `content`, `untagged` (on the type or a variant) | the same |
| `transparent` | `transparent` |
| `skip`, `skip_serializing` | `skip` |
| `skip_serializing_if = "path"` | `omit_none` or `omit_empty` for the paths below, else `omit_if = path` |
| `serialize_with = "f"`, `with = "m"` | the field digested by `f`, or `m::serialize`, through the serde bridge (as `encode_as = serde`); needs the `serde` feature |
| `into = "T"` | the type digested through its `Serialize` impl (type-level `encode_as = serde`) |
| `flatten` | `flatten` (below) |
| `remote`, `getter` | an error (below) |
| deserialize-only (`default`, `alias`, `deny_unknown_fields`, `borrow`, `skip_deserializing`, `deserialize_with`, `other`, `from`, `try_from`, …), `bound`, `crate`, `expecting` | ignored |
| anything else | an error: a serde attribute this version does not know, which means the `serde` version bound let in an incompatible serde |

Quiddity attributes with a serde counterpart, errors in the mode:
`rename`, `rename_all`, `tag`, `content`, `untagged`, `transparent`,
`skip`, `omit_none`, `omit_empty`, `omit_if`, `with`, `encode_as = serde`,
`flatten`.

### `skip_serializing_if`

`omit_if` gives the same digest for any path, but an identity with
`omit_if` cannot be exported: a document cannot hold a Rust function.
`skip_serializing_if = "Option::is_none"` is common, so the derive maps the
standard predicates natively, by the path's text with whitespace removed,
bare or with its standard module path (`std::`, `alloc::`, `core::`):

- `Option::is_none` → `omit_none`.
- `is_empty` of `Vec`, `VecDeque`, `String`, `str`, `[_]` (`<[_]>`),
  `HashMap`, `HashSet`, `BTreeMap`, `BTreeSet`, and with their features
  `IndexMap`, `IndexSet` and `serde_json::Map` → `omit_empty`.

These decide exactly as the function does (`Option::is_none` is false for
`Some(None)`, which `omit_none` keeps). A field whose type only derefs to
one of these (`MyVec` with `Vec::is_empty`) then fails to compile for lack
of the emptiness trait, rather than digesting wrongly; documented, not
handled.

### `flatten`

A native field attribute, `#[quiddity(flatten)]`, usable without the mode;
`#[serde(flatten)]` maps to it. Other languages see the flattened object,
so the digest must be that object's.

- **Encoding:** a struct with a flattened field is encoded as a buffered
  map, sorted at run time, since the flattened keys are not known where
  the outer type is derived. A map with string keys digests as an object
  (spec 2.5), so the digest is the flattened object's. Other structs keep
  the presorted field writer.
- **Two hidden members of `Quiddity`**, as `__describe` and
  `ABSENT_AS_FIELD` are: `__encode_entries` writes a value's members into
  the parent's map, and `__FLATTENABLE` says whether the type has members.
  The derive checks `__FLATTENABLE` for each flattened field with a
  `const` assertion, so flattening a type without members fails to build
  (in a build, not in `cargo check`), with a message pointing at the
  field. A separate `Flatten` trait was implemented first and removed: it
  added a second impl per type and identity, and bounds on generic types.
  The derive overrides the members for structs encoded as a map, and for
  enums: externally
  tagged, `{variant: content}` (a unit variant panics, as serde reports
  it); internally tagged, the tag and the struct variant's fields;
  adjacently tagged, the tag and content; untagged, a struct variant's
  fields or nothing for a unit variant (other variants panic). Enums with
  integer tags and types encoded through `Display` or `Serialize` keep the
  defaults. Maps override them with their entries (serde's catch-all
  `HashMap<String, Value>`); `Option` writes nothing for `None`; references
  and smart pointers forward.
- **A key written twice** (an outer field and a flattened member with one
  name) cannot be detected when deriving. It panics while digesting, since
  its JSON form has a repeated key, which has no single meaning (spec 2.7):
  "quiddity: the key "id" is written twice while digesting `Order`: a
  flattened field (`#[quiddity(flatten)]` or `#[serde(flatten)]`) has a
  member with the same name as another field. Its JSON form would have a
  repeated key, which has no single meaning (spec 2.7). Rename one of
  them."
- **Not with `encode_as = list`, nor in tuple structs or tuple variants:**
  compile errors. serde's flatten is always a map, and its derive rejects
  both.
- **Export:** a flattened struct's object kind merges into the parent's
  fields. A flattened map cannot be expressed (documents have no field for
  "the remaining members"); export fails with a message saying so.

Changed 2026-12-08: flatten is specified for every language, in spec 5.11
(declared types), which it had not been: its rules lived only here and in
each language's docs. The maintainer asked for a common definition, vectors
that test it, and fixes for what they turn up. The definition follows what
Rust did, and the other languages agreed with it except where noted:

- A flattened field's value is null (no entries), a map (its entries), or
  a declared value encoded as a map (its entries under the field's
  identity, with its own skips, keys, omissions and flattened fields, and
  not its domain). Anything else is an error.
- A key written twice is an error however it arises: two fields, a field
  and a flattened member, two flattened members, at any depth. Only keys
  written count: a field skipped or omitted under the identity, or a null
  flattened value, writes none. Python counted omitted fields; fixed.
- Export merges a flattened declared type's fields, under the field's
  identity, and fails for a flattened map or optional value, and for keys
  written twice. Elixir refused every flattened field; it now merges as
  Rust and Python do (and ash_quiddity for an embedded resource that is not
  `allow_nil?`). Elixir also exported a nested struct whose own export
  failed as `any`; it now fails, as Rust and Python do.

The `declared` vectors gained 17 flatten entries, and every entry now has
the root type's export under each identity (`exports`, `export_errors`) and
the identities under which digesting a value fails (`errors`, replacing
`error: true`, since a key can be written twice under one identity only).

Changed 2026-12-08, later: the maintainer asked for section 6 to be a slim
mapping of the common spec, for vectors of a record type encoded as a list,
and for flattening enums to be in the common section. 5.11 now defines
declared types in full: record types (as a map or a list), tagged unions
(the forms of variant, labels, discriminants, the styles of 5.8 and
untagged), case conventions for fields and variants, and their export,
including definition names. 6.3 to 6.5 and 6.8 map Rust's structs, enums
and attributes onto it and keep only what is Rust's own. Flatten is one
rule for every value: null adds no entries, a map adds its entries, and
anything else is an error; a tagged union adds what its style gives. Rust
followed it except for enums with integer labels and untagged newtype
variants, which it refused (at compile time, or with a panic) though their
values can be maps; a type's default `__encode_entries` now reads the
entries of any value that is a map from its encoding, which spec 3.1 lets
be read from its end, so those, and types encoded through serde, flatten
as 5.11 says. The `declared` vectors gained records encoded as lists,
tagged unions in each style and with integer labels, variant names in each
convention, and flattened tagged unions of each kind.

Python and Elixir had no declared form for some of them, and Python's union
export read only the primary identity. These were gaps in the
implementations, not limits of the languages, and the maintainer asked for
them to be implemented rather than excused: Python's `@q.digestible(style=...)`
and Elixir's `Quiddity.Union` declare tagged unions in every style, as a
class with subclasses and as a module with variant structs (PYTHON.md;
ELIXIR.md). No exception was added to the harnesses.

Changed 2026-12-08, last: Rust's `omit_none` decided "null" as
`Option::is_none` does, so `Some(None)`, or `Some` of a transparent value
whose field is `None`, was kept though its value is null; Python and Elixir,
and Rust's own `omit_empty`, decide from the value's encoding. The
maintainer agreed that Rust follow 5.11: `None` is still skipped without
being encoded, and any other value is left out if its encoding is null. 6.5
no longer records the exception, and `omit_none_on_nullable_types` in
`rust/tests/derive.rs` now expects `d: Some(None)` to be omitted.

The maintainer also asked that section 6 cover only what is Rust's own.
Transparent record types, which all three static APIs have, are now in
5.11: one participating field under each identity, whose value is the
type's; no definition of its own on export, its kind being its field's;
and no export if the field is quantized, since a kind has no quantization.
Section 6 dropped what restated sections 2, 4, 5.5 and 5.11 (canonical
order, the hash input, path bytes, UUID text, the rules of omit and
flatten, and the list of tagged-union requirements), and states once that
5.11's errors are compile errors where the syntax shows them and panics
otherwise. New `declared` vectors: transparent types as fields, at the top
level in a domain, with a field that differs by identity, holding a nested
type under an identity, holding null under omit when null and when empty,
and with a quantized field (an export error). They found that Rust
exported a newtype or transparent struct as a definition of its own, which
made an optional one holding an optional an invalid union, and exported a
quantized field of a named transparent struct without its quantization;
that Python exported the latter too; and that Elixir did, and dropped a
transparent root type's domain. All fixed.

Then, at the maintainer's request: Rust's derive refused `encode_as = set`
with `identity`, though 5.11 lets a field's identity apply to the items of
its sets; it now digests the items under the identity, at no extra cost
(a set's items are collected to be sorted in any case), and a `declared`
vector tests it. The mappings of types that several languages share but
only section 6 described (UUIDs, digests, paths, IP and socket addresses),
and those no section described (calendar dates, which Python, Elixir and
TypeScript write as ISO 8601 text, and decimals, which Python and Elixir
write as General Decimal Arithmetic's to-scientific-string), are now spec
2.8, beside times and durations (2.6); section 6 points there. The derive's
compile-error snapshots are those of the default build, and the test now
runs only in that build: without `std`, the compiler's suggestions lack
`HashSet`, and the optional features add to them.

Then (maintainer's direction): quiddity digests the values a language's own
types hold; how a type stores or parses them, such as the calendar a date
is counted in, is not quiddity's concern, beyond digesting the same value
alike whatever type holds it. The vectors gained a `types` section: values
of the types of spec 2.8 given by their parts (a date by its year, month
and day), with their digests, which each language makes in every type it
has for them (qtypes.py describes the parts). Each language's test lists,
with reasons, the types it has no type for, and the types whose type comes
from an optional dependency (Rust's `uuid` and `chrono` features; Elixir's
`decimal`, now an optional dependency as Jason is, and present in its
tests). Values that a language's types cannot hold carry tags, as
`multiset` does: `year-outside-1-to-9999` (Python's `date`),
`unnormalized-path` (Python's `pathlib`) and `ip-zone` (Rust's `Ipv6Addr`).
A test for a tagged case checks that the type cannot hold the value, so a
type that comes to hold it must be tested. Rust's chrono feature gained
`NaiveDate`, digested as its text.

Then: Rust gained the optional features `rust_decimal` (a `Decimal` as the
text of spec 2.8, which `Decimal`'s own `Display` and serde forms are not
for values below 10^-6) and `num-bigint` (`BigInt` and `BigUint` of
num-bigint 0.4, which most crates use, as integers). The maintainer chose
rust_decimal over bigdecimal for its API, a 16-byte `Copy` value at 1.x,
and its maintenance; serde support mattered too. The `types` vectors tag
the decimals it cannot hold (`decimal-positive-exponent`,
`decimal-infinity-or-nan`), and Rust's vector tests digest every integer of
the `values` cases as a `BigInt` and a `BigUint`.

### `remote` and `getter`

A `remote` derive serializes another type, so the type it is on has no
serialized form to follow. `getter` is only valid with `remote`. Error,
on the `remote` attribute:

```
error: `#[serde(remote = "Other")]` is not supported with `#[quiddity(serde_attributes)]`
  = note: a remote derive serializes `Other`, not `OtherDef`, so `OtherDef` has no serialized form to follow
  = help: remove `Quiddity` from this derive: fields of type `Other` marked
          `#[serde(with = "OtherDef")]` are digested through it, with the `serde` feature
  = help: or implement `Quiddity` for a wrapper of `Other` by hand
```

### Limits

A derive cannot see the other derives in its `#[derive(...)]` list, nor
hand-written `Serialize` impls. The mode cannot detect `serde_repr`'s
`Serialize_repr` (an enum as its integer) or any `Serialize` impl that
departs from serde's attributes; such types say so with quiddity's own
attributes (`encode_as = int`) or do not use the mode.

## D22. Identities are data structures, not documents

Decided 2026-10-15. An identity is a value: nested maps, lists and
strings. JSON is the form in which it passes between implementations, as
text is a form of a number. Section 5 of the spec was written as if it
defined a file format, the "identity document"; it now defines the
structure, and describes its JSON form.

- **No version member.** Individual data types carry no version; the
  encoding has one (spec 3.1). The `quiddity: 1` member is removed. An
  implementation already rejects members it does not define (spec 5.3),
  so an identity that uses a later version's members fails to load in an
  earlier implementation, which is what a version would have provided.
- **Integers are integers.** `quantize`, `decimals` and `discriminant` are
  integers in the structure, so in JSON they are written as integers.
  `5.0` there is a type error, as `null` would be. Spec 2.7, which reads
  `1.0` as the integer 1, is about values being digested, not about an
  identity's own members. `qident.py` and the Elixir package had applied
  it (ELIXIR.md, P6); the Rust crate already rejected `5.0`.
- **Consequences.** Every identity's digest changed, since Appendix C's
  identity lost its `quiddity` field and its root definition is now
  `Identity`. The vectors' `invalid_documents` group is now
  `invalid_identities`, entries carry `identity` (pairs, `identities`)
  rather than `document`, and new vectors reject a version member and
  integers written as floats. The wording "identity document" is gone
  from the spec, READMEs, documentation and error messages; `from_json`
  and `to_json` keep their names, which say what they do.

## D23. Typed values inside dynamic identities

Decided 2026-12-05; revised the same day.

A dynamic identity decides only what it states. Wherever it says nothing,
the value's own type decides; the default data mapping applies only where
there is no type information.

In Rust a dynamic identity reads a value through serde (`Identity::digest`
takes any `Serialize` value), and serde erases the type: a `Picture` inside
a value is only its serialized form by the time the identity sees it, and
its `Quiddity` impl cannot be consulted. Static and dynamic digests meet
through D19's invariant, `value.quiddity_as::<I>() == S.digest(to_json(value))`,
not by mixing. That is a limitation of the serde path, not a principle. In
Python, TypeScript and Elixir a value keeps its type while an identity is
applied to it, and quiddity uses it.

Example: a type `Picture` whose encoder digests an image for rough
similarity rather than its exact bytes. A map of pictures digested without
an identity uses `Picture`'s encoder for each value. So does a map of
pictures under an identity that reads the map as a list (an object kind
with `order`) and gives its values the kind `any`: the identity states the
shape, and says nothing about the values, so the fact that they are
pictures is not lost.

The rules, when an identity reaches a value whose type has its own digest
(a struct with a `Quiddity.Digester` implementation in Elixir, a declared
class or `__quiddity__` in Python, a class with a static identity in
TypeScript):

1. Under `any`, at any depth, the value is digested by its own type.
2. Under any other kind, the identity takes precedence: the value is read
   as its plain data (in Elixir, a map of the struct's fields), as the
   identity reads any source. An object kind reads its fields, whether it
   was written inline or nested from another identity: once nested, an
   identity is part of the outer identity's data, and the two cannot be
   told apart. A kind that does not accept an object fails with its
   ordinary error.

The standard library's own types are not "typed values" in this sense:
they are the source types of spec 5.2. A date-time is an instant, a set a
set, a decimal a string, whether or not the language implements them
through the same encoding interface, so a date-time under an `instant` kind
is read as an instant.

State on 2026-12-05: Elixir, TypeScript and Python follow both rules, and
the test vectors' "custom_types" section checks them in each. Python read
a declared class as its declared entries, and a class with `__quiddity__`
as the value that method returns, under every kind, which broke rule 2; it
now reads both as their attributes under any kind but `any`.

## D24. Containers write long children as their digests

Decided 2026-12-05; supersedes D13's order on full encodings. The analysis
and measurements are in `proposal-bounded-entries-2026-12-05.md`.

A list, set or map writes each child (item, member, key, value) as its
contribution: its encoding if that is at most 32 bytes, otherwise its
structural digest followed by the tag `0x22` (spec 3.6). Sets and maps are
sorted by contributions (2.5).

D13 ordered children by their full encodings and weighed per-entry hashing
on CPU cost only. It did not weigh what that order forces: to hash a map,
an implementation must hold its entries' full encodings, or encode them
again for each comparison; as built, every implementation held them, and
copied them again at each level of nesting. On a value holding 60 MB of
text, the Python package held 65 MB while digesting it.

With contributions, a container holds at most 33 bytes of each child, a
list none; each value is encoded once, in one pass; and the work grows with
the input's size, not its depth. A long child's contribution is its own
digest, so a value can also be built from the inside out, as a JSON
parser's hooks build it. Containers whose children all encode to 32 bytes
or fewer encode as before, and keep their digests.

The threshold is 32 so that a contribution is never larger than a digest:
what a container holds is a table of digests and short values. A larger
threshold would save a little hashing (on record-like data, 16% of children
are hashed separately at 32, 4% at 128) but would let a container hold that
much of each child.

## Features under consideration

### F1. Overriding a type's digest from a dynamic identity

Adopted on 2026-12-05, without a flag, as D23's rule 2: an identity's
explicit kind takes precedence over a type's own digest, and `any` defers
to it.

## To revisit

### R4. Richer kinds

The data model is JSON-shaped plus bytes and sets, because comparing Rust
values with JSON is the main use case, and each extra kind (timestamp,
decimal, UUID) breaks equivalence with JSON for its values, which JSON
carries as strings. Proposed: keep the core model as is, but make it
extensible in the way CBOR's tags are, so that typed kinds can be added in
later versions without disturbing existing digests.

The first candidate is an exact decimal (for `rust_decimal`, and for
serde_json numbers that binary64 rounds), modelled on Ion's decimal, where
precision is significant. Tag `0x12` is free for it.

### R5. Redaction (potential future addition)

Not needed now. objecthash lets part of a value be replaced by its hash
while the overall digest stays the same, so that one field can be shown
without revealing the others. Applied to every node, this needs a hash per
value and a different encoding; quiddity's flat encoding does not offer it.

An opt-in form is a small, purely additive extension:

- A **digest kind** (e.g. tag `0x22`) whose content is the 32-byte
  structural digest of a value.
- A field attribute, `redactable`, under which the field is always encoded
  as the digest of its value, never as the value itself.
- An `Encoder` method that writes a digest already in hand, so that a
  verifier given the redacted form can rebuild the parent's encoding and
  check the top-level digest.

Fields without the attribute cost nothing. Marking a field `redactable`
changes the type's digests, so it is chosen when the type is designed, like
`domain`. A struct with a redactable field no longer has the digest of the
plain JSON object, unless the JSON side marks that value the same way.

The digest of a guessable value (a boolean, an age) reveals it: the value
can be found by hashing each candidate. objecthash adds a random 32-byte
salt to each value for this; with quiddity, a value to be hidden would need
to be stored with a salt, by the caller.


## Desiderata

Wanted, but not yet committed to. If the trade-offs turn out badly, they may
be dropped or changed.

### W2. No space for a domain in a `Digest` that has none

Met by D4: a domain is hashed in, not carried, so no `Digest` holds one.

### W4. Reading labels from a digest

Reading a digest's domain (or the type it came from) at run time is not
possible under D4: a digest is hash bytes only. Within a program, a type
parameter (`Digest<I>`, or a domain marker) could label digests at no run-time
cost; for stored digests, the text form could carry labels
(`example.task:sha256:…`). Not needed for comparing a struct with JSON (D4).
Undecided.

### W7. Identities for dynamic data

An identity as runtime data (field inclusion and exclusion, renames,
omission rules, nested identities) that can be applied to a dynamic value
such as a `serde_json::Value`, giving exactly the digest the derive gives the
equivalent struct under that identity. Written as data (e.g. JSON), such an
identity could be shared between languages, which a Rust derive cannot.
It depends only on spec layers 1 to 3 (D15), so it can be designed after the
spec, as a module or a separate crate. A separate issue.

### W6. Pluggable hash function (deferred)

Making the hash function a parameter (e.g. generic over the `digest`
crate's trait) is easy to build, but every supported algorithm becomes part
of the format: digests of different algorithms cannot be compared or
converted, the text form must name the algorithm, the domain step must use
the same one, other-language implementations must support each, and a
non-cryptographic choice (xxh3) gives up collision resistance. Speed gains
are mostly for large values; for JSON-sized data the cost is dominated by
encoding. Deferred: SHA-256 only, until there is a need.

## Notes carried into QUIDDITY_SPEC

Details collected before the spec was written. Each is now stated precisely
in `QUIDDITY_SPEC.md`, which is authoritative where the two differ.

Prior art: reviewed in D16.

Details:

- Strings formatted from `Display` (`encode_as = display`) are encoded
  exactly as other strings (D6).
- An identity is not part of a digest. It determines which fields are
  encoded and how, and affects the digest only through them (D4). Two
  identities that encode a value the same way give it the same digest; a
  `Task` digest under `Meaning` equals the digest of a JSON object with the
  same fields and values. Renaming a marker type does not change digests.
- A nested value is digested under its own primary identity unless its
  field has `identity = I` (D3).
- Domain framing: distinct tags for the structural and in-domain hash
  inputs, and a length-prefixed label (D4).
- Domains apply to the top-level digest only (D4).
- The data model and the mapping of Rust forms onto it (Goal section), with
  the default shapes and `encode_as` rules (D6).
- Framing (D14): each value ends with its tag, preceded by its fixed-width
  length or count when variable; the tag values are chosen in the spec.
- Canonical order of map entries and set members (D13).
- Numbers (D14): DER integers, exactly-integral floats as integers,
  binary64 otherwise, canonical infinities and NaN.
- Leaf mappings stated in the README's "Implementations on std types":
  `Vec<u8>` and `[u8; N]` are lists of numbers, as in serde's JSON (bytes
  only via `with` and `Encoder::bytes`); `bool` is not a number; `char` is a
  one-character string; `()` is null; `Box`/`Rc`/`Arc`/`&` are transparent;
  `f32` is widened to `f64` by value, so `0.1f32` and `0.1f64` differ.
- Schema changes and their effect on digests, for a struct encoded as a map
  and an enum encoded as strings (the defaults). Removed from the README in
  favour of the spec; the list is examples, not a complete statement:

  | Change | Digest |
  |---|---|
  | Reorder fields or enum variants | unchanged |
  | Rename a field or variant, with `rename = "<old name>"` | unchanged |
  | Rename or move the type | unchanged |
  | Add an `Option` field with `none_as_missing` whose value is `None` | unchanged |
  | Add a field with `omit_if` whose value passes the check | unchanged |
  | Change `T` to `Option<T>` (the value being `Some`) | unchanged |
  | Widen an integer (`u32` → `u64`, `i32` → `i128`) | unchanged |
  | Change `f32` → `f64`, for values `f32` represents exactly | unchanged |
  | Change an integer to a float, with an integral value | unchanged |
  | Switch between `Vec<T>`, `[T; N]`, `VecDeque<T>` and slices | unchanged |
  | Switch between `HashMap`, `BTreeMap` and `IndexMap` | unchanged |
  | Switch between `String`, `&str`, `Box<str>` and `Cow<str>` | unchanged |
  | Wrap in `Box`, `Rc`, `Arc` or `&` | unchanged |
  | Add a field with any other value | changed |
  | Change a field's value | changed |
  | Change a list into a set (`Vec<T>` → `BTreeSet<T>`) | changed |
  | Add, remove or change the `domain` | changed |
  
  For a struct with `encode_as = list`, renaming a field leaves its digests
  unchanged, and any other change to its fields changes them. For an enum
  with `encode_as = int`, renaming a variant leaves its digests unchanged, and
  reordering variants changes them unless their discriminants are written
  explicitly.

## Choices made while drafting QUIDDITY_SPEC

Decided in the draft, open to review:

- Tags: null `0x01`, false `0x02`, true `0x03`, integer `0x10`, float
  `0x11`, string `0x20`, bytes `0x21`, list `0x30`, set `0x31`, map `0x32`.
- Hash input prefixes: `quiddity/1/value` (structural) and
  `quiddity/1/domain`; the domain input is prefix ‖ label ‖ u64be(label
  length) ‖ structural digest. Domain labels must be non-empty.
- Text forms: lowercase prefixes and hex on output; uppercase hex accepted
  on input.
- A `Digest` used as a value is the string of its text form (equal to its
  serde JSON form).
- `PhantomData<T>` is null as a value. As a field of a derived struct or
  variant it is absent, as if skipped (decided after the draft: a phantom
  field carries no data, so it should not appear in the encoding; null was
  the fallback had this been awkward to implement). Implementation: a hidden
  associated const on `Quiddity` (`const ABSENT_AS_FIELD: bool = false`,
  `true` for `PhantomData`) that the derive tests, rather than matching the
  type's name, so that type aliases and generic parameters instantiated with
  `PhantomData` behave the same. The `transparent` field count then needs a
  post-monomorphization const assertion for generic field types.
- `none_as_missing` and `omit_if` on a list-encoded struct are compile
  errors. A scoped `domain` is allowed (only `identities` cannot be
  scoped).
- Strings with surrogate code points are rejected, not repaired.
- serde_json `arbitrary_precision` numbers digest as they would without the
  feature: an integer within `i64` or `u64` is that integer, and anything
  else is rounded to binary64 and normalized. Like `preserve_order`, the
  feature can be enabled by any crate in the dependency graph, so a digest
  must not depend on it. JCS and I-JSON also round to binary64. serde_json
  itself keeps the text under the feature; exact decimals belong to R4.
- The serde serializer reports `is_human_readable() == true`, so types such
  as `Uuid` and timestamps serialize as their string forms, matching JSON.
- The worked examples in the spec's Appendix A, and the normative vectors
  in `test-vectors/quiddity-v1.json`, come from the Python implementation
  in `test-vectors/qref.py` (`generate.py --check` detects a stale vectors
  file). The
  vectors use a typed JSON notation, since plain JSON cannot express bytes,
  sets, non-string keys or a float distinct from an integer. If the vectors
  and the spec's prose disagree, the prose wins.

## Open items

- `QUIDDITY_SPEC.md`: drafted (version 1, draft) and read through. Test
  vectors are in `test-vectors/`. The directory is named for the
  conventional term (BLAKE3, CBOR, Wycheproof); `conformance` usually names a
  test harness, which this is not.
- R4: richer kinds (exact decimals first).
- R5: redaction (potential future addition).
- W6: pluggable hash function (deferred).
- W7: identities for dynamic data: done as D19 (spec section 5, the Rust
  `identity` feature).
- W4: labels readable from digests (typed `Digest<I>`, text form).
- License: MIT for now.
- **`Identity`'s serde impls go through `serde_json::Value`** (2026-10-14).
  `Deserialize` reads a `Value`, then calls `from_json`, which allocates
  twice and needs a self-describing format; `Serialize` writes `to_json()`.
  Neither is necessary: the document's shape is serde's default enum
  representation (a unit variant as its name, a newtype variant as
  `{"name": value}`), so `Identity`, `Kind` and the option types could
  derive both, with `rename_all = "snake_case"`, `deny_unknown_fields`,
  `skip_serializing_if` for optional members, `#[serde(skip)]` on
  `Kind::Identity` and `Kind::Recursive`, and `#[serde(try_from = …)]` to
  validate and canonicalize after reading. That reads without an
  intermediate `Value`, and works with formats that are not
  self-describing (as their own encoding of an identity; the identity's
  digest is defined on the document either way). Costs: serde's syntax
  errors are less precise than `from_json`'s paths, and there would be two
  parsers, so the invalid-document vectors should run through both. Left
  as it is for now.
- **Three thin wrapper types could become struct variants of `Kind`**:
  `MapKind` (`Kind::Map { key, value }`), `TimeOptions`
  (`Kind::Instant { unit }`, `Kind::Duration { unit }`) and `BytesOptions`
  (`Kind::Bytes { text }`), with the same encodings, so no digest changes;
  the identity module's public types would go from 18 to 15. Not decided.
- **Deferred from D19:** removing the "Draft" marker from spec section 5.
  (Done since: `Identity::digest` takes any `Serialize` value, without
  building a `serde_json::Value`. `QuiddityFromSerialize`, a separate
  derive reading serde's attributes, is replaced by D21's mode of the
  normal derive.)
- **D21:** serde attributes in the derive, `#[quiddity(serde_attributes)]`,
  and a native `flatten`: implemented.
- **`identity` without `serde/derive`:** `Identity` and its parts derive
  `Serialize` and `Deserialize`, so `identity` pulls in `serde_derive`.
  Projects that need `identity` are mostly multi-language services, which
  nearly always have `serde_derive` already; embedded users are expected
  to use the static `Quiddity` impls, which are faster and need no
  allocation. If build time matters to someone, hand-written impls
  would remove the dependency: a `Deserialize` visitor that builds the
  source tree (as serde_json's `Value` does), a reader from the tree to
  an `Identity` (the earlier hand-written parser, on the tree), and a
  `Serialize` impl, about 480 lines. A separate `identity_serde`
  feature that gates the impls was considered and not taken: without it,
  `identity` could not read or write documents at all.
- **D20:** resolution and tolerant digests, after the README rework.
- **README:** the root README's examples are placeholders until the
  composition API suggests a compact style for Python, Elixir and
  JavaScript.
- **Other languages:** Python and Elixir implementations, tested against
  `test-vectors/`.
