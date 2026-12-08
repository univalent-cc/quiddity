# Proposal: declared types in the shared part of the spec (2026-12-08)

Status: 5.11 is in the spec (2026-12-08), with flatten defined in full
(DESIGN.md, D21) after the maintainer asked for a common definition. The
export decision below was taken as recommended, (a). In section 6, only the
`omit_empty` and new `flatten` rows cite 5.11; the other rows still restate
the shared rules in Rust terms, which is left to do.

Later the same day: section 6 is now a mapping of 5.11, which defines
record types (as maps or lists), tagged unions and flatten for every
language; Python and Elixir implement declared tagged unions in every style
(DESIGN.md, D21).

## Why

The maintainer's rule (2026-12-08): the spec may have language-specific
sections, but behaviour that every language shares belongs in the shared
part (sections 2 to 5), and a language section only maps that language
onto it.

Today the behaviour of declared types (Rust's derive, Python's declared
classes, Elixir's derive and so on) is stated only in section 6, the Rust
mapping, in Rust terms. The `declared` test vectors (section 7) test it in
every language with declared types. Their meaning is given only by
`test-vectors/qdecl.py`, whose comment cites "spec 6.5". Some of it is in no
part of the spec at all: `flatten` appears in the vectors, in qdecl.py and
in all three implementations, and nowhere in the spec.

## What changes

1. A new section, **5.11 Declared types**, language-neutral (text below).
   It is numbered 5.11 so that no existing section number changes. About 87
   places in code and docs cite "6.x" and would all stay valid.
2. Section 6 keeps only the Rust mapping: attribute syntax, which Rust types
   are allowed where, compile errors, `PhantomData`, tuple, newtype and unit
   structs, enums, the `serde` feature, and the table of exported Rust types.
   Where a 6.x row now restates a shared rule, it cites 5.11 instead. For
   example, the `omit_empty` row becomes: "As 5.11's *omit when empty*. On
   an `Option<T>`, `None` is null, and `Some(x)` is omitted when `x` is
   empty. The field's type MUST be one that can be empty, … otherwise
   compile error."
3. Section 7's `declared` paragraph says "the declared types of 5.11"
   instead of "section 6 for Rust". qdecl.py and its comments cite 5.11.
4. Rust, Python and Elixir docs that cite 6.x for a shared rule are changed
   to cite 5.11. That is a comment and doc change only, with no code
   change.

No behaviour changes, no test changes, and the vectors are not
regenerated: every rule below is one that all three implementations already
follow and the `declared` vectors already test, except where marked
**Decision needed**.

## Draft text of 5.11

> ### 5.11 Declared types
>
> An implementation MAY let a type be declared in its language, such as a
> struct or class, and digest values of the type without an identity being
> given at run time. The declaration names the type's fields and each
> field's options. This section gives what a declared type's value is.
> Sections for each language (section 6 for Rust) say how a type is declared,
> and which of its language's types a field may have.
>
> **Identities.** A declared type has the primary identity, and MAY declare
> others, each with a name. Each field option applies under every identity
> of the type, or under the identities it lists. A type's domain (4.2), if
> it declares one, applies to a value digested at the top level, and not to
> one nested in another's field.
>
> **Value.** Under an identity, the value of a declared type is a map. A
> field **participates** unless it is skipped under that identity. The map
> has one entry for each participating field that is not omitted. The
> entry's key is the field's key, and its value is the field's value, read
> as below. It is an error for two entries to have the same key. A type
> declared to be encoded as a list is instead the list of its participating
> fields' values, in the order they are declared; on such a type, the
> options to omit a field and to flatten it are errors.
>
> **Keys.** A field's key is its rename under the identity, if it has one.
> Otherwise it is the field's name, in the type's case convention if it
> declares one. A convention renames a name written in snake_case: …
> *(the eight conventions, with the rule for each, as qdecl.py's `rename`
> gives them)*.
>
> **Field options:**
>
> | Option | Meaning |
> |---|---|
> | skip | The field does not participate. |
> | rename `k` | The field's key is `k`. |
> | identity `J` | A value of a declared type that the field holds is digested under that type's identity `J`, and so are those held in the field's lists, sets, maps and optional values. Without it, they are digested under their type's primary identity, whatever identity the containing type is being digested under. |
> | omit when null | The field's entry is left out when its value is null. |
> | omit when empty | The field's entry is left out when its value is null, or an empty string, list, set or map, as the identity's `omit` conditions `"none"` and `"empty"` together (5.6). A declared type's value is empty when it is an empty map, as when all its fields are omitted. |
> | quantize `q`, decimals `d` | As an object field's `quantize` and `decimals` (5.6). |
> | set | The field's value, a list, is digested as the set of its items. |
> | flatten | The field's value, a map or a declared type's map, is not an entry. Its entries are entries of the containing map instead, and a key written twice is an error. |
>
> **Exported identity.** An implementation MAY export a declared type's
> identity under each of its identities. It is an object kind with a field
> for each participating field, with the field's key as its `rename` where
> it is not its name. It has `order` if the type is encoded as a list, and
> the field's `quantize` and `decimals`. *Omit when null* exports as the
> condition `"none"`. *Omit when empty* exports as `"none"` and `"empty"`,
> with the field's kind made to accept null (`{"union": ["null", k]}`) if it
> does not already. A field digested under another identity exports as a
> reference to the definition of its type under that identity.

## Decision needed: flattened fields in exported identities

The implementations disagree, so 5.11 cannot state one rule until the
maintainer chooses:

| Implementation | A flattened declared type | A flattened map |
|---|---|---|
| Rust | its fields are written into the exported object | (to be checked) |
| Python | its fields are written into the exported object | export fails |
| Elixir | export fails | export fails |

Options:

- **(a)** A flattened declared type's fields are written into the exported
  object, and a flattened map makes export fail, since no object kind can
  describe its members. This is Rust's and Python's behaviour. Elixir
  would change to match, and would need a test change (to be listed before
  editing).
- **(b)** Any flattened field makes export fail. Rust and Python would
  change.

**Recommendation: (a).** It loses nothing that an object kind can
express.

## Not in this proposal

Enums and tagged unions (6.4) stay in section 6 for now. They differ most
between the languages: Python's types write only internally tagged unions,
and some Rust forms (tuple variants, discriminants) have no counterpart in
other languages. Moving them is a separate proposal.
