# Proposal: the shared vectors through every static API (2026-12-07)

Status: proposed. The Rust harness is implemented (2026-12-07) as
`test-vectors/rust_static.py`, which generates
`rust/tests/static_vectors/generated.rs`, an integration test of the crate
that `cargo test --all-features` runs: in Python rather than in a
`build.rs`, since building each native value uses the reference to read
leaves and to choose union alternatives and variants, and with no change to
the vector file. The generated file records the vector file's SHA-256, and
the tests fail when it is stale. Elixir's is implemented likewise
(`test-vectors/elixir_static.py`, writing `test/static_vectors_test.exs`
and, so that their typespecs can be read, the structs in
`test/support/static_vectors_structs.ex`); its fields are declared with
typespecs where one says what the identity says, and with `kind:`
otherwise. The `declared` section is implemented (`test-vectors/qdecl.py`),
with Rust and Elixir harnesses. Python's is implemented likewise
(`test-vectors/python_static.py`, writing `python/tests/test_static_vectors.py`),
through both of its static routes: declared classes (dataclasses with
markers), whose export and digests are checked, and kinds written as types
(TypedDicts and the like), whose identity's export and digests are checked;
where Python has no type for a kind, the annotation holds an identity, as
Elixir's `kind:` does. It found that "omit when empty" kept null in Rust and
Elixir but not in Python (now left out everywhere), and that Python had no
declared form of an object with `order` (now `@digestible(encode_as="list")`).

## Goal

Every implementation does the same thing, whichever of its APIs is used:
the dynamic identities (an identity read from its JSON form and applied to
source values) and the static APIs (a type declared in the language, whose
values are digested through it). Today the shared vectors test the dynamic
side in all four languages. The static side is tested only by each
language's own tests, and across languages only by the examples printing
the same digests and by a few exported identities.

The identity vectors already describe, as data, most of what the static
APIs declare in code. So the shared vectors can be translated into each
language's static API, rather than written again for it.

## The static APIs

| Language | Static API | Exported as an identity by |
|---|---|---|
| Rust | `#[derive(Quiddity)]` structs and enums, with attributes (spec 6) | `<T as Quiddity<I>>::construct_identity()` |
| Python | declared classes (dataclass, attrs, pydantic) with `Annotated` markers and `@q.digestible`; kinds written as types (`q.Identity(SomeTypedDict)`) | `q.identity_of(cls)`; `identity.to_json()` |
| Elixir | structs deriving `Quiddity.Digester` with `fields:` options | `Quiddity.identity/2` |
| TypeScript | identities built in code (`q.object(...)`), and classes carrying one as `static [q.identity]` | the built identity itself |

In Rust a declared type decides how each value is read. In Python and
Elixir a declared type's options (renames, omissions, quantization, sets,
nesting) apply when digesting, but its field types are used only for its
exported identity; values are digested as they are. TypeScript has no
separate declarative layer: `rename_all` and `flatten` bridge gaps between
Rust's types and data formats that TypeScript's types do not have, and are
not needed there.

## The checks

For each identity vector, each language's static harness:

1. **Translates** the identity into native declarations (below). Every
   object becomes a declared type, every `ref` a named one.
2. **Checks the translation by export.** The declared type's exported
   identity MUST equal the vector's identity in canonical form, and its
   digest the vector's `identity_digest`. This shows the static form means
   what the identity means, including the field types that Python and
   Elixir use only for export.
3. **Digests native instances statically.** For each case group that has
   a digest, an instance of the declared type is built from the group's
   expected data-model value, with native types (a `datetime` for an
   instant, a `set` for a set, …), and its static digest
   (`value.quiddity()`, `q.digest(instance)`, `Quiddity.digest!/1`)
   MUST equal the group's digest. The expected value can always be fed
   back: a quantized value is already on its grid and is unchanged (5.6),
   an omitted field is built as null or empty and is omitted again, and a
   renamed key maps back to its field through the declaration.

   In Rust, also: the exported identity applied to the native instance
   through serde gives the same digest, as `tests/export.rs` checks for
   hand-written types.

Source values are not used for the static checks. They exercise the
conversions of the dynamic layer (`"635"` as an integer, RFC 3339 text as
an instant), which a static type does not do; a harness converting them
would reimplement the code under test. For the same reason, cases that
MUST fail are not checked statically: they are failures to read a source,
and a static type cannot hold most of those sources.

The `values` vectors are checked statically too, where a harness does not
already: each value built natively and digested with no identity.

## Changes to the vector file

Each case group with a digest gains `value`: its expected data-model
value, in the typed notation of the `values` section, before encoding.
The encoding alone is not enough: a long child appears in it only as its
digest (3.6), and its kind (an instant or an integer) is not recorded.
The generator computes it with qident, as it computes the encoding. No
field is added that lets a harness pass over cases.

## Per language

**Rust.** A derive is compile-time, so the harness generates code: a
dev-only crate `rust/test-crates/static-vectors`, like
`arbitrary-precision`, whose `build.rs` reads the vector file and writes a
type for each object, `ref` and union of each identity, an instance for
each case group, and a test for each identity. The main crate's build is
unaffected, and the generated code always follows the vectors. Mapping:
object → struct (`encode_as = list` with `order`); `["null", T]` →
`Option<T>`; other unions → `untagged` enums; tagged unions → enums with
`tag`, `content`, `rename` and discriminants; `list` → `Vec`; `set` →
`Vec` with `encode_as = set` on a field, else a set type; `map` →
`BTreeMap`; `tuple` → a tuple; `integer` → `i128`; `number` → `f64`;
`bytes` → `bytes::Bytes`; `uuid`, `path`, `instant`, `duration` → `Uuid`,
`PathBuf`, `SystemTime`, `Duration`; `any` → `serde_json::Value`. Field
options → attributes. The integer type is chosen per field from the values
it must hold.

**Python.** Declarations are built at run time: `dataclasses.make_dataclass`
with `Annotated` markers and `@q.digestible`, and, separately, the same
identity as types (`TypedDict`, `Annotated`, `Literal` unions) through
`q.Identity(type)`, so both static routes are checked against the vector.
An object with `order` is a `NamedTuple` with its fields in that order.

**Elixir.** Structs are created at test time (`Module.create`) with
`@derive {Quiddity.Digester, …}`; protocols are not consolidated in tests.
Field kinds are given with `kind:` rather than typespecs, which in-memory
modules do not have; `typespec_test.exs` covers typespecs.

**TypeScript.** The identity is built through the builder
(`q.object`, `.rename()`, …) from its JSON form and MUST equal it; a class
carrying it as its static identity is instantiated from each expected
value and digested. A generated `.ts` file can also check at compile time
that each expected value has the type the builder infers for its
identity.

## What may not translate

Two kinds of things, which the harnesses must tell apart:

- **Gaps in an API**, to be fixed rather than excused. Likely, to be
  confirmed by the coverage report below:
  - Python's types express only internally tagged unions (`Tagged(tag)`),
    not external or adjacent ones, nor `encode_as` `"int"`.
  - Elixir's derive has no list form for a struct (`order`).
  - Exported flattening differs: Rust inlines a flattened struct's fields
    into the exported object; Elixir's export rejects `flatten`.
    Python's is to be checked.
- **Limits of a language's native types**, such as:
  - Python's `datetime` and `timedelta`, and Elixir's `DateTime`, hold
    microseconds, so an instant or duration with sub-microsecond
    nanoseconds has no native value;
  - JavaScript's `Date` holds milliseconds (Temporal, behind a flag, holds
    nanoseconds);
  - Rust's `i128` and `u128` bound integers, and a Rust `String` cannot
    hold a lone surrogate;
  - the BEAM has no NaN or infinities.

Each limit is a named rule in the harness, with its reason, listed for
approval one by one. A harness that cannot translate a vector or build a
value for a reason not on its list fails. Each run reports how many
identities, case groups and values it checked, and how many each rule
excused.

## Static-only features

`flatten`, `skip`, `rename_all`, named identities with options scoped to
them, and quantization or omission applied to values not already on the
grid have nothing to be translated from. A small section `declared` of
hand-designed vectors covers them: a declaration in neutral terms (fields,
their types and options, type options), instances in the typed notation,
and digests. The generator computes each digest by lowering the
declaration to an identity (a skipped field is not listed, `rename_all`
becomes renames, a flattened struct's fields join the object) and applying
it with qident. Rust, Python and Elixir harnesses build the declarations
as they build translated ones; TypeScript has no such features. Spec
section 6 describes these options for Rust only; the section's
declarations follow the options as the Rust, Python and Elixir APIs share
them.

## Order of work

1. A coverage report, changing no code: for each identity vector, case
   group and value, whether each language's static API can express it,
   and why not if it cannot. This confirms the gaps and limits above.
2. Decisions on the gaps it finds.
3. The generator's `value` for each case group.
4. The harnesses: Python and Elixir first, then TypeScript, then Rust's
   generated crate.
5. The `declared` section.
