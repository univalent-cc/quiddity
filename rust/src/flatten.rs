//! `flatten` (D21): a field whose members are written into the map of the
//! struct that contains it, as serde's `flatten` writes them, so that the
//! digest is that of the flattened object.

use alloc::vec::Vec;

use crate::encoder::{Contribution, Entries, key_contribution, tag};
use crate::{Encoder, IdentityMarker, Quiddity};

/// The map of a struct with a flattened field: its own fields and the
/// flattened members, in canonical order (spec 2.5) once finished.
#[must_use = "a flattened map is written by `finish`"]
pub struct Flattened<'e> {
    e: &'e mut Encoder,
    entries: Entries,
    /// The type being digested, for the message about a repeated key.
    type_name: &'static str,
    /// Its fields' names whose encodings are longer than 32 bytes, which
    /// are written as their digests (spec 3.6): kept so that the message
    /// about a repeated key can name one. Shorter keys are read back.
    long_names: Vec<&'static str>,
}

/// The map of a struct of type `type_name` with a flattened field.
pub fn flattened<'e>(e: &'e mut Encoder, type_name: &'static str) -> Flattened<'e> {
    Flattened {
        e,
        entries: Entries::default(),
        type_name,
        long_names: Vec::new(),
    }
}

impl Flattened<'_> {
    /// Adds the member `name`, whose value is the one value `f` writes.
    pub fn field_with(&mut self, name: &'static str, f: impl FnOnce(&mut Encoder)) {
        // A name of 24 bytes or more encodes to more than 32 bytes.
        if name.len() >= 24 {
            self.long_names.push(name);
        }
        self.entries.key_with(|e| e.str(name));
        self.entries.value_with(f);
    }

    /// Adds the member `name`, as [`field_with`](Self::field_with) does,
    /// given the contribution of its key, which the derive computes.
    pub fn field_with_key(
        &mut self,
        name: &'static str,
        key: &'static [u8],
        f: impl FnOnce(&mut Encoder),
    ) {
        if name.len() >= 24 {
            self.long_names.push(name);
        }
        self.entries.key(Contribution::from_slice(key));
        self.entries.value_with(f);
    }

    /// Adds the member `name`, as `field_with_unless_empty` does, given the
    /// contribution of its key.
    pub fn field_with_key_unless_empty(
        &mut self,
        name: &'static str,
        key: &'static [u8],
        f: impl FnOnce(&mut Encoder),
    ) {
        let (value, ()) = crate::encoder::contribution_of(f);
        if value.is_null_or_empty() {
            return;
        }
        if name.len() >= 24 {
            self.long_names.push(name);
        }
        self.entries.key(Contribution::from_slice(key));
        self.entries.value(value);
    }

    /// Adds the member `name`, as `field_with_key` does, unless its value is
    /// null: the derive's `omit_none` (spec 5.11).
    pub fn field_with_key_unless_null(
        &mut self,
        name: &'static str,
        key: &'static [u8],
        f: impl FnOnce(&mut Encoder),
    ) {
        let (value, ()) = crate::encoder::contribution_of(f);
        if value.is_null() {
            return;
        }
        if name.len() >= 24 {
            self.long_names.push(name);
        }
        self.entries.key(Contribution::from_slice(key));
        self.entries.value(value);
    }

    /// Adds the member `name`, whose value is the one value `f` writes,
    /// unless that value is null or an empty string, list, set or map: the
    /// derive's `omit_empty` (spec 5.11).
    pub fn field_with_unless_empty(&mut self, name: &'static str, f: impl FnOnce(&mut Encoder)) {
        let (value, ()) = crate::encoder::contribution_of(f);
        if value.is_null_or_empty() {
            return;
        }
        if name.len() >= 24 {
            self.long_names.push(name);
        }
        self.entries.key_with(|e| e.str(name));
        self.entries.value(value);
    }

    /// Adds an entry with key and value under identity `I`.
    pub fn entry_as<I, K, V>(&mut self, key: &K, value: &V)
    where
        I: IdentityMarker,
        K: Quiddity<I> + ?Sized,
        V: Quiddity<I> + ?Sized,
    {
        self.entries
            .key_with(|e| <K as Quiddity<I>>::encode(key, e));
        self.entries
            .value_with(|e| <V as Quiddity<I>>::encode(value, e));
    }

    /// Adds the entries of the one value `f` writes (spec 5.11): none if it
    /// is null, and a map's entries, taken from its encoding, which can be
    /// read from its end (spec 3.1). `what` names the value for the message
    /// if it is anything else, which panics.
    pub fn value_with(&mut self, what: &str, f: impl FnOnce(&mut Encoder)) {
        let mut e = Encoder::buffer(Vec::new());
        f(&mut e);
        let encoding = e.into_buffer();
        match encoding.as_slice() {
            [tag::NULL] => {}
            [body @ .., c0, c1, c2, c3, c4, c5, c6, c7, tag::MAP] => {
                let count = u64::from_be_bytes([*c0, *c1, *c2, *c3, *c4, *c5, *c6, *c7]);
                let mut children = Vec::new();
                let mut end = body.len();
                while end > 0 {
                    let len = contribution_len(&body[..end]);
                    children.push(&body[end - len..end]);
                    end -= len;
                }
                assert_eq!(
                    children.len() as u64,
                    2 * count,
                    "quiddity: a malformed map"
                );
                for pair in children.rchunks(2) {
                    // Read from the end, each pair is (value, key).
                    self.entries.key(Contribution::from_slice(pair[1]));
                    self.entries.value(Contribution::from_slice(pair[0]));
                }
            }
            _ => self.cannot_flatten(what),
        }
    }

    /// Panics: `what` has no members to flatten, as serde reports when
    /// serializing it.
    pub fn cannot_flatten(&self, what: &str) -> ! {
        panic!(
            "quiddity: cannot flatten {what} while digesting `{}`: its value is neither null \
             nor a map, so it has no members to flatten (spec 5.11)",
            self.type_name
        );
    }

    /// Writes the map.
    ///
    /// # Panics
    ///
    /// If a key is written twice: a flattened member with the name of
    /// another field.
    pub fn finish(self) {
        let type_name = self.type_name;
        let long_names = self.long_names;
        self.entries.write_sorted_unique(self.e, |key| {
            let key = key_text(key, &long_names);
            panic!(
                "quiddity: the key {key} is written twice while digesting `{type_name}`: a \
                 flattened field (`#[quiddity(flatten)]` or `#[serde(flatten)]`) has a member \
                 with the same name as another field. Its JSON form would have a repeated key, \
                 which has no single meaning (spec 2.7). Rename one of them."
            )
        });
    }
}

/// The length of the contribution (spec 3.6) at the end of `bytes`: an
/// encoding of at most 32 bytes, or a digest, each read from its tag back
/// (spec 3.1).
fn contribution_len(bytes: &[u8]) -> usize {
    let n = bytes.len();
    let count = || {
        let c: [u8; 8] = bytes[n - 9..n - 1].try_into().unwrap();
        u64::from_be_bytes(c) as usize
    };
    match bytes[n - 1] {
        tag::NULL | tag::FALSE | tag::TRUE => 1,
        tag::FLOAT => 9,
        tag::DIGEST => 33,
        tag::INT | tag::STRING => 9 + count(),
        t @ (tag::LIST | tag::SET | tag::MAP) => {
            let children = if t == tag::MAP { 2 * count() } else { count() };
            let mut end = n - 9;
            for _ in 0..children {
                end -= contribution_len(&bytes[..end]);
            }
            n - end
        }
        t => panic!("quiddity: an encoding with the unknown tag {t:#04x}"),
    }
}

/// A key's contribution (spec 3.6) as text for a message: a string key
/// quoted, any other key described. A key whose encoding is longer than 32
/// bytes is written as its digest: it is named if it is one of `long_names`,
/// and otherwise shown as that digest.
fn key_text(encoding: &[u8], long_names: &[&str]) -> alloc::string::String {
    use alloc::format;
    if let ([digest @ .., 0x22], 33) = (encoding, encoding.len()) {
        if let Some(name) = long_names
            .iter()
            .find(|n| key_contribution(n).as_bytes() == encoding)
        {
            return format!("{name:?}");
        }
        let hex: alloc::string::String = digest.iter().map(|b| format!("{b:02x}")).collect();
        return format!("with digest sha256:{hex}");
    }
    if let [content @ .., l0, l1, l2, l3, l4, l5, l6, l7, 0x20] = encoding {
        let len = u64::from_be_bytes([*l0, *l1, *l2, *l3, *l4, *l5, *l6, *l7]);
        if len == content.len() as u64 {
            return format!("{:?}", alloc::string::String::from_utf8_lossy(content));
        }
    }
    "(not a string)".into()
}
