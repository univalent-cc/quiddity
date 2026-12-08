//! The `Encoder`: writes values in the encoding of `QUIDDITY_SPEC.md`
//! section 3, straight into a SHA-256 state. A container's children are each
//! written into a sink of their own that keeps at most 32 bytes, and the
//! container writes their contributions (spec 3.6): nothing larger than 33
//! bytes of a value is held, at any depth.

#[cfg(feature = "alloc")]
use alloc::vec::Vec;
use core::cmp::Ordering;
use core::fmt;

use sha2::Digest as _;
use sha2::Sha256;

use crate::digest::Digest;
use crate::number::{self, Integer};
use crate::{IdentityMarker, Primary, Quiddity};

/// Kind tags (spec 3.2).
pub(crate) mod tag {
    pub const NULL: u8 = 0x01;
    pub const FALSE: u8 = 0x02;
    pub const TRUE: u8 = 0x03;
    pub const INT: u8 = 0x10;
    pub const FLOAT: u8 = 0x11;
    pub const STRING: u8 = 0x20;
    pub const DIGEST: u8 = 0x22;
    pub const LIST: u8 = 0x30;
    #[cfg(feature = "alloc")]
    pub const SET: u8 = 0x31;
    pub const MAP: u8 = 0x32;
}

/// Prefix of the structural digest's hash input (spec 4.1).
const VALUE_PREFIX: &[u8] = b"quiddity/1/value";

/// A container writes a child whose encoding is at most this many bytes as
/// it is, and a longer one as its digest (spec 3.6).
pub(crate) const INLINE_MAX: usize = 32;

/// A child's contribution `C(x)` (spec 3.6): its encoding, if that is at
/// most 32 bytes, or else its digest and the tag `0x22`. Containers write
/// their children as these, and sort them by these (spec 2.5).
#[derive(Clone, Copy)]
pub(crate) struct Contribution {
    bytes: [u8; INLINE_MAX + 1],
    len: u8,
}

impl Contribution {
    pub(crate) fn as_bytes(&self) -> &[u8] {
        &self.bytes[..usize::from(self.len)]
    }

    /// A contribution given as its bytes, as the derive computes a key's.
    #[cfg(feature = "alloc")]
    pub(crate) fn from_slice(bytes: &[u8]) -> Contribution {
        let mut c = Contribution {
            bytes: [0; INLINE_MAX + 1],
            len: bytes.len() as u8,
        };
        c.bytes[..bytes.len()].copy_from_slice(bytes);
        c
    }

    /// Whether this is the encoding of null: what the derive's `omit_none`
    /// leaves out (spec 5.11).
    pub(crate) fn is_null(&self) -> bool {
        self.as_bytes() == [tag::NULL]
    }

    /// Whether this is the encoding of null, or of an empty string, list,
    /// set or map (a count of 0, then the tag): what the derive's
    /// `omit_empty` leaves out (spec 5.11).
    pub(crate) fn is_null_or_empty(&self) -> bool {
        match self.as_bytes() {
            [tag::NULL] => true,
            [0, 0, 0, 0, 0, 0, 0, 0, t] => matches!(*t, tag::STRING | tag::LIST | 0x31 | tag::MAP),
            _ => false,
        }
    }
}

impl PartialEq for Contribution {
    fn eq(&self, other: &Self) -> bool {
        self.as_bytes() == other.as_bytes()
    }
}

impl Eq for Contribution {}

impl PartialOrd for Contribution {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

impl Ord for Contribution {
    fn cmp(&self, other: &Self) -> Ordering {
        self.as_bytes().cmp(other.as_bytes())
    }
}

/// The contribution of the one value `f` writes, and `f`'s result.
pub(crate) fn contribution_of<R>(f: impl FnOnce(&mut Encoder) -> R) -> (Contribution, R) {
    let mut e = Encoder::entry();
    let r = f(&mut e);
    (e.into_contribution(), r)
}

/// The contribution of the string `name`, a field's key.
pub(crate) fn key_contribution(name: &str) -> Contribution {
    contribution_of(|e| e.str(name)).0
}

/// Writes a value's encoding.
///
/// An `Encoder` is handed to [`Quiddity::encode`] and to `with` functions.
/// It writes one value: a primitive (`null`, `bool`, `int`, `float`, and a
/// string with `str` or `bytes`), or a composite (`list`, `set`, `map`, `fields`) whose writer
/// encodes the items.
pub struct Encoder {
    sink: Sink,
}

enum Sink {
    /// The value being digested.
    Hash(Sha256),
    /// A container's child, whose contribution is wanted.
    Entry(Entry),
    /// The bytes themselves, for an encoding that is returned.
    #[cfg(feature = "alloc")]
    Buffer(Vec<u8>),
}

/// A child's encoding: its first 32 bytes, and past that its hash, into
/// which the rest is written and of which nothing more is kept.
struct Entry {
    buf: [u8; INLINE_MAX],
    len: usize,
    hash: Option<Sha256>,
}

impl Encoder {
    /// An encoder for a structural digest (spec 4.1).
    pub(crate) fn new() -> Self {
        let mut hash = Sha256::new();
        hash.update(VALUE_PREFIX);
        Encoder {
            sink: Sink::Hash(hash),
        }
    }

    /// The structural digest of what was written.
    pub(crate) fn finish(self) -> Digest {
        match self.sink {
            Sink::Hash(hash) => Digest::from_bytes(hash.finalize().into()),
            _ => unreachable!("finish called on an encoder that does not hash"),
        }
    }

    /// An encoder for a container's child, whose contribution is read with
    /// [`into_contribution`](Self::into_contribution).
    pub(crate) fn entry() -> Self {
        Encoder {
            sink: Sink::Entry(Entry {
                buf: [0; INLINE_MAX],
                len: 0,
                hash: None,
            }),
        }
    }

    /// A new encoder of the same sort as this one: for a value that may be
    /// written in more than one way until one is chosen, each written into
    /// its own encoder, the chosen one then taking this one's place.
    #[cfg(feature = "identity")]
    pub(crate) fn fork(&self) -> Encoder {
        match self.sink {
            Sink::Hash(_) => Encoder::new(),
            Sink::Entry(_) => Encoder::entry(),
            Sink::Buffer(_) => Encoder::buffer(Vec::new()),
        }
    }

    /// The contribution of what was written into an entry.
    pub(crate) fn into_contribution(self) -> Contribution {
        let Sink::Entry(entry) = self.sink else {
            unreachable!("into_contribution called on an encoder that is not an entry")
        };
        let mut bytes = [0u8; INLINE_MAX + 1];
        match entry.hash {
            None => {
                bytes[..entry.len].copy_from_slice(&entry.buf[..entry.len]);
                Contribution {
                    bytes,
                    len: entry.len as u8,
                }
            }
            Some(hash) => {
                bytes[..INLINE_MAX].copy_from_slice(&hash.finalize());
                bytes[INLINE_MAX] = tag::DIGEST;
                Contribution {
                    bytes,
                    len: (INLINE_MAX + 1) as u8,
                }
            }
        }
    }

    #[cfg(feature = "alloc")]
    pub(crate) fn buffer(buf: Vec<u8>) -> Self {
        Encoder {
            sink: Sink::Buffer(buf),
        }
    }

    #[cfg(feature = "alloc")]
    pub(crate) fn into_buffer(self) -> Vec<u8> {
        match self.sink {
            Sink::Buffer(buf) => buf,
            _ => unreachable!("into_buffer called on an encoder that does not buffer"),
        }
    }

    pub(crate) fn write(&mut self, bytes: &[u8]) {
        match &mut self.sink {
            Sink::Hash(hash) => hash.update(bytes),
            Sink::Entry(entry) => match &mut entry.hash {
                Some(hash) => hash.update(bytes),
                None if entry.len + bytes.len() <= INLINE_MAX => {
                    entry.buf[entry.len..entry.len + bytes.len()].copy_from_slice(bytes);
                    entry.len += bytes.len();
                }
                None => {
                    // Longer than 32 bytes: from here on it is hashed.
                    let mut hash = Sha256::new();
                    hash.update(VALUE_PREFIX);
                    hash.update(&entry.buf[..entry.len]);
                    hash.update(bytes);
                    entry.hash = Some(hash);
                }
            },
            #[cfg(feature = "alloc")]
            Sink::Buffer(buf) => buf.extend_from_slice(bytes),
        }
    }

    /// Writes a child's contribution, as a container does.
    pub(crate) fn write_contribution(&mut self, c: &Contribution) {
        self.write(c.as_bytes());
    }

    pub(crate) fn write_len_tag(&mut self, len: usize, tag: u8) {
        self.write(&(len as u64).to_be_bytes());
        self.write(&[tag]);
    }

    /// Writes null.
    pub fn null(&mut self) {
        self.write(&[tag::NULL]);
    }

    /// Writes a boolean.
    pub fn bool(&mut self, value: bool) {
        self.write(&[if value { tag::TRUE } else { tag::FALSE }]);
    }

    /// Writes an integer of any primitive integer type.
    pub fn int(&mut self, value: impl Integer) {
        let mut buf = [0u8; number::INT_BUF];
        let content = value.twos_complement(&mut buf);
        self.int_twos_complement(content);
    }

    /// Writes an integer given as big-endian two's-complement bytes, of any
    /// length. Redundant leading sign bytes are removed, and an empty slice
    /// is zero. This is the form `num_bigint::BigInt::to_signed_bytes_be`
    /// produces.
    pub fn int_twos_complement(&mut self, bytes: &[u8]) {
        let content = number::minimal(bytes);
        self.write(content);
        self.write_len_tag(content.len(), tag::INT);
    }

    /// Writes a number given as an `f64`. A value exactly equal to an
    /// integer is written as that integer, and every NaN as the same NaN
    /// (spec 2.2). An `f32` is widened with `f64::from`.
    pub fn float(&mut self, value: f64) {
        if value.is_nan() {
            self.write(&number::CANONICAL_NAN.to_be_bytes());
            self.write(&[tag::FLOAT]);
        } else if let Some(int) = number::Integral::of(value) {
            let mut buf = [0u8; number::FLOAT_INT_BUF];
            self.int_twos_complement(int.twos_complement(&mut buf));
        } else {
            self.write(&value.to_bits().to_be_bytes());
            self.write(&[tag::FLOAT]);
        }
    }

    /// Writes a string of text, as its UTF-8 bytes.
    pub fn str(&mut self, value: &str) {
        self.bytes(value.as_bytes());
    }

    /// Writes a string of bytes. Text and bytes are the same kind (spec
    /// 2.3): `bytes(b"abc")` writes the same as `str("abc")`. (`Vec<u8>` and
    /// `[u8]` as values are lists of integers; this is the way to write
    /// binary data as a string.)
    pub fn bytes(&mut self, value: &[u8]) {
        self.write(value);
        self.write_len_tag(value.len(), tag::STRING);
    }

    /// Writes a string supplied in pieces, through [`core::fmt::Write`].
    /// The digest is the same as for the whole string written with
    /// [`str`](Self::str).
    pub fn str_stream(&mut self) -> StrStream<'_> {
        StrStream { e: self, len: 0 }
    }

    /// Writes a string of bytes supplied in pieces. The digest is the same
    /// as for the whole string written with [`bytes`](Self::bytes).
    pub fn bytes_stream(&mut self) -> BytesStream<'_> {
        BytesStream { e: self, len: 0 }
    }

    /// Writes text given as UTF-16 code units, which may be ill-formed, as
    /// its WTF-8 bytes (spec 2.3).
    #[cfg(any(all(windows, feature = "std"), all(test, feature = "alloc")))]
    pub(crate) fn utf16(&mut self, units: impl IntoIterator<Item = u16>) {
        let mut s = self.bytes_stream();
        wtf8(units, |b| s.push(b));
    }

    /// Writes the string produced by `value`'s `Display` impl.
    ///
    /// # Panics
    ///
    /// If the `Display` impl returns an error, as `ToString` does.
    pub fn display<T: fmt::Display + ?Sized>(&mut self, value: &T) {
        let mut s = self.str_stream();
        fmt::Write::write_fmt(&mut s, format_args!("{value}"))
            .expect("a Display implementation returned an error unexpectedly");
        s.finish();
    }

    /// Writes a list. Items are written through the returned writer, in
    /// order.
    pub fn list(&mut self) -> ListEncoder<'_> {
        ListEncoder { e: self, count: 0 }
    }

    /// Writes a set. Members may be written in any order; they are sorted
    /// (spec 2.5).
    #[cfg(feature = "alloc")]
    pub fn set(&mut self) -> SetEncoder<'_> {
        SetEncoder {
            e: self,
            members: Vec::new(),
        }
    }

    /// Writes a map. Entries may be written in any order; they are sorted
    /// (spec 2.5).
    #[cfg(feature = "alloc")]
    pub fn map(&mut self) -> MapEncoder<'_> {
        MapEncoder {
            e: self,
            entries: Entries::default(),
        }
    }

    /// Writes a map whose keys are strings known in advance, such as a
    /// struct's field names, without buffering. Fields must be written in
    /// canonical order (spec 2.5): for names shorter than 24 bytes and
    /// without U+0000, code-point order; a name of 24 bytes or more is
    /// ordered by its digest. Debug builds check it.
    pub fn fields(&mut self) -> FieldsEncoder<'_> {
        FieldsEncoder {
            e: self,
            count: 0,
            #[cfg(debug_assertions)]
            last: None,
        }
    }
}

/// Writes a string in pieces. Created by [`Encoder::str_stream`]; the
/// string ends when this is finished or dropped.
pub struct StrStream<'e> {
    e: &'e mut Encoder,
    len: usize,
}

impl StrStream<'_> {
    /// Appends `s` to the string.
    pub fn push(&mut self, s: &str) {
        self.e.write(s.as_bytes());
        self.len += s.len();
    }

    /// Ends the string. Dropping the writer does the same.
    pub fn finish(self) {}
}

impl fmt::Write for StrStream<'_> {
    fn write_str(&mut self, s: &str) -> fmt::Result {
        self.push(s);
        Ok(())
    }
}

impl Drop for StrStream<'_> {
    fn drop(&mut self) {
        self.e.write_len_tag(self.len, tag::STRING);
    }
}

/// Writes a string of bytes in pieces. Created by [`Encoder::bytes_stream`];
/// the string ends when this is finished or dropped.
pub struct BytesStream<'e> {
    e: &'e mut Encoder,
    len: usize,
}

impl BytesStream<'_> {
    /// Appends `bytes` to the string.
    pub fn push(&mut self, bytes: &[u8]) {
        self.e.write(bytes);
        self.len += bytes.len();
    }

    /// Ends the string. Dropping the writer does the same.
    pub fn finish(self) {}
}

#[cfg(feature = "std")]
impl std::io::Write for BytesStream<'_> {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        self.push(buf);
        Ok(buf.len())
    }

    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

impl Drop for BytesStream<'_> {
    fn drop(&mut self) {
        self.e.write_len_tag(self.len, tag::STRING);
    }
}

/// The WTF-8 bytes (spec 2.3) of UTF-16 code units, which may be
/// ill-formed, passed to `push` piece by piece.
#[cfg(any(all(windows, feature = "std"), all(test, feature = "alloc")))]
pub(crate) fn wtf8(units: impl IntoIterator<Item = u16>, mut push: impl FnMut(&[u8])) {
    for unit in char::decode_utf16(units) {
        match unit {
            Ok(c) => push(c.encode_utf8(&mut [0; 4]).as_bytes()),
            Err(err) => {
                // The three bytes UTF-8's scheme gives the code point.
                let u = err.unpaired_surrogate();
                push(&[
                    0xE0 | (u >> 12) as u8,
                    0x80 | ((u >> 6) & 0x3F) as u8,
                    0x80 | (u & 0x3F) as u8,
                ]);
            }
        }
    }
}

/// Writes the items of a list. Created by [`Encoder::list`]; the list ends
/// when this is finished or dropped.
pub struct ListEncoder<'e> {
    e: &'e mut Encoder,
    count: usize,
}

impl ListEncoder<'_> {
    /// Appends `item`, under its primary identity.
    pub fn item<T: Quiddity + ?Sized>(&mut self, item: &T) {
        self.item_as::<Primary, T>(item);
    }

    /// Appends `item`, under identity `I`.
    pub fn item_as<I: IdentityMarker, T: Quiddity<I> + ?Sized>(&mut self, item: &T) {
        self.item_with(|e| <T as Quiddity<I>>::encode(item, e));
    }

    /// Appends the one value that `f` writes.
    pub fn item_with(&mut self, f: impl FnOnce(&mut Encoder)) {
        let (c, ()) = contribution_of(f);
        self.e.write_contribution(&c);
        self.count += 1;
    }

    /// Ends the list. Dropping the writer does the same.
    pub fn finish(self) {}
}

impl Drop for ListEncoder<'_> {
    fn drop(&mut self) {
        self.e.write_len_tag(self.count, tag::LIST);
    }
}

/// Writes the members of a set. Created by [`Encoder::set`]; the set ends
/// when this is finished or dropped.
#[cfg(feature = "alloc")]
pub struct SetEncoder<'e> {
    e: &'e mut Encoder,
    /// The members' contributions.
    members: Vec<Contribution>,
}

#[cfg(feature = "alloc")]
impl SetEncoder<'_> {
    /// Adds `member`, under its primary identity.
    pub fn member<T: Quiddity + ?Sized>(&mut self, member: &T) {
        self.member_as::<Primary, T>(member);
    }

    /// Adds `member`, under identity `I`.
    pub fn member_as<I: IdentityMarker, T: Quiddity<I> + ?Sized>(&mut self, member: &T) {
        self.member_with(|e| <T as Quiddity<I>>::encode(member, e));
    }

    /// Adds the one value that `f` writes.
    pub fn member_with(&mut self, f: impl FnOnce(&mut Encoder)) {
        self.members.push(contribution_of(f).0);
    }

    /// Ends the set. Dropping the writer does the same.
    pub fn finish(self) {}
}

#[cfg(feature = "alloc")]
impl Drop for SetEncoder<'_> {
    fn drop(&mut self) {
        self.members.sort_unstable();
        for c in &self.members {
            self.e.write_contribution(c);
        }
        self.e.write_len_tag(self.members.len(), tag::SET);
    }
}

/// Writes the entries of a map. Created by [`Encoder::map`]; the map ends
/// when this is finished or dropped.
#[cfg(feature = "alloc")]
pub struct MapEncoder<'e> {
    e: &'e mut Encoder,
    entries: Entries,
}

#[cfg(feature = "alloc")]
impl MapEncoder<'_> {
    /// Adds an entry, with key and value under their primary identities.
    pub fn entry<K, V>(&mut self, key: &K, value: &V)
    where
        K: Quiddity + ?Sized,
        V: Quiddity + ?Sized,
    {
        self.entry_as::<Primary, K, V>(key, value);
    }

    /// Adds an entry, with key and value under identity `I`.
    pub fn entry_as<I, K, V>(&mut self, key: &K, value: &V)
    where
        I: IdentityMarker,
        K: Quiddity<I> + ?Sized,
        V: Quiddity<I> + ?Sized,
    {
        self.entry_with(
            |e| <K as Quiddity<I>>::encode(key, e),
            |e| <V as Quiddity<I>>::encode(value, e),
        );
    }

    /// Adds an entry whose key is the one value `key` writes, and whose
    /// value is the one value `value` writes.
    pub fn entry_with(&mut self, key: impl FnOnce(&mut Encoder), value: impl FnOnce(&mut Encoder)) {
        self.entries.key_with(key);
        self.entries.value_with(value);
    }

    /// Ends the map. Dropping the writer does the same.
    pub fn finish(self) {}
}

#[cfg(feature = "alloc")]
impl Drop for MapEncoder<'_> {
    fn drop(&mut self) {
        core::mem::take(&mut self.entries).write_sorted(self.e);
    }
}

/// A map's entries, as contributions, held for sorting. Keys and values can
/// be added in separate steps, as serde supplies them.
#[cfg(feature = "alloc")]
#[derive(Default)]
pub(crate) struct Entries {
    entries: Vec<(Contribution, Contribution)>,
    /// A key whose value has not been added yet.
    pending: Option<Contribution>,
}

#[cfg(feature = "alloc")]
impl Entries {
    /// Adds the key of a new entry: the one value `f` writes.
    pub(crate) fn key_with<R>(&mut self, f: impl FnOnce(&mut Encoder) -> R) -> R {
        let (c, r) = contribution_of(f);
        self.key(c);
        r
    }

    /// Adds the key of a new entry, from its contribution.
    pub(crate) fn key(&mut self, c: Contribution) {
        assert!(
            self.pending.is_none(),
            "quiddity: a map key was added without its value"
        );
        self.pending = Some(c);
    }

    /// Adds the value of the entry whose key was just added.
    pub(crate) fn value_with<R>(&mut self, f: impl FnOnce(&mut Encoder) -> R) -> R {
        let (c, r) = contribution_of(f);
        self.value(c);
        r
    }

    /// Adds the value of the entry whose key was just added, from its
    /// contribution.
    pub(crate) fn value(&mut self, c: Contribution) {
        let key = self
            .pending
            .take()
            .expect("quiddity: a map value was added without a key");
        self.entries.push((key, c));
    }

    /// Writes the map as [`Entries::write_sorted`] does, calling
    /// `duplicate` with the contribution of a key written twice, if any.
    pub(crate) fn write_sorted_unique(mut self, e: &mut Encoder, duplicate: impl FnOnce(&[u8])) {
        self.entries.sort_unstable();
        if let Some(w) = self.entries.windows(2).find(|w| w[0].0 == w[1].0) {
            duplicate(w[0].0.as_bytes());
        }
        self.write_sorted(e);
    }

    /// Writes the map: its entries in canonical order (spec 2.5), then the
    /// count and tag.
    pub(crate) fn write_sorted(mut self, e: &mut Encoder) {
        self.entries.sort_unstable();
        for (k, v) in &self.entries {
            e.write_contribution(k);
            e.write_contribution(v);
        }
        e.write_len_tag(self.entries.len(), tag::MAP);
    }
}

/// Writes the fields of a map with string keys known in advance. Created by
/// [`Encoder::fields`]; the map ends when this is finished or dropped.
pub struct FieldsEncoder<'e> {
    e: &'e mut Encoder,
    count: usize,
    /// The last field's key's contribution and name, to check the order.
    #[cfg(debug_assertions)]
    last: Option<(Contribution, &'static str)>,
}

impl FieldsEncoder<'_> {
    /// Adds the field `name`, with `value` under its primary identity.
    pub fn field<T: Quiddity + ?Sized>(&mut self, name: &'static str, value: &T) {
        self.field_as::<Primary, T>(name, value);
    }

    /// Adds the field `name`, with `value` under identity `I`.
    pub fn field_as<I: IdentityMarker, T: Quiddity<I> + ?Sized>(
        &mut self,
        name: &'static str,
        value: &T,
    ) {
        self.field_with(name, |e| <T as Quiddity<I>>::encode(value, e));
    }

    /// Adds the field `name`, whose value is the one value `f` writes.
    pub fn field_with(&mut self, name: &'static str, f: impl FnOnce(&mut Encoder)) {
        let (value, ()) = contribution_of(f);
        self.field_contribution(name, &value);
    }

    /// Adds the field `name`, whose value is the one value `f` writes,
    /// unless that value is null or an empty string, list, set or map: the
    /// derive's `omit_empty` (spec 5.11). The value is written once, whatever
    /// its type.
    #[doc(hidden)]
    pub fn field_with_unless_empty(&mut self, name: &'static str, f: impl FnOnce(&mut Encoder)) {
        let (value, ()) = contribution_of(f);
        if !value.is_null_or_empty() {
            self.field_contribution(name, &value);
        }
    }

    /// Adds the field `name`, as [`field_with`](Self::field_with) does, given
    /// the contribution of its key, which the derive computes when it
    /// expands (spec 3.6), so that it is not computed on every digest.
    #[doc(hidden)]
    pub fn field_with_key(
        &mut self,
        name: &'static str,
        key: &'static [u8],
        f: impl FnOnce(&mut Encoder),
    ) {
        let (value, ()) = contribution_of(f);
        self.write_field(name, key, &value);
    }

    /// Adds the field `name`, as [`field_with_unless_empty`](Self::field_with_unless_empty)
    /// does, given the contribution of its key.
    #[doc(hidden)]
    pub fn field_with_key_unless_empty(
        &mut self,
        name: &'static str,
        key: &'static [u8],
        f: impl FnOnce(&mut Encoder),
    ) {
        let (value, ()) = contribution_of(f);
        if !value.is_null_or_empty() {
            self.write_field(name, key, &value);
        }
    }

    /// Adds the field `name`, as [`field_with_key`](Self::field_with_key)
    /// does, unless its value is null: the derive's `omit_none` (spec 5.11).
    #[doc(hidden)]
    pub fn field_with_key_unless_null(
        &mut self,
        name: &'static str,
        key: &'static [u8],
        f: impl FnOnce(&mut Encoder),
    ) {
        let (value, ()) = contribution_of(f);
        if !value.is_null() {
            self.write_field(name, key, &value);
        }
    }

    fn field_contribution(&mut self, name: &'static str, value: &Contribution) {
        self.write_field(name, key_contribution(name).as_bytes(), value);
    }

    /// Writes an entry: `key`, the contribution of the key `name`, and the
    /// value's contribution.
    #[cfg_attr(not(debug_assertions), allow(unused_variables))]
    fn write_field(&mut self, name: &'static str, key: &[u8], value: &Contribution) {
        #[cfg(debug_assertions)]
        {
            let c = key_contribution(name);
            assert_eq!(
                c.as_bytes(),
                key,
                "quiddity: the key of field {name:?} is not its contribution"
            );
            if let Some((last, last_name)) = self.last {
                assert!(
                    last < c,
                    "quiddity: field {name:?} written after {last_name:?}; \
                     fields must be written in canonical order, without repeats",
                );
            }
            self.last = Some((c, name));
        }
        self.e.write(key);
        self.e.write_contribution(value);
        self.count += 1;
    }

    /// Ends the map. Dropping the writer does the same.
    pub fn finish(self) {}
}

impl Drop for FieldsEncoder<'_> {
    fn drop(&mut self) {
        self.e.write_len_tag(self.count, tag::MAP);
    }
}

/// Compares two keys as a map orders them: by their contributions (spec 2.5).
#[cfg(test)]
pub(crate) fn cmp_key_contributions(a: &str, b: &str) -> Ordering {
    key_contribution(a).cmp(&key_contribution(b))
}

/// Appends what `f` writes to `buf`.
#[cfg(all(test, feature = "alloc"))]
fn encode_into(buf: Vec<u8>, f: impl FnOnce(&mut Encoder)) -> Vec<u8> {
    let mut e = Encoder::buffer(buf);
    f(&mut e);
    e.into_buffer()
}

#[cfg(test)]
mod tests {
    use super::{Encoder, cmp_key_contributions};
    use core::cmp::Ordering::*;
    #[cfg(feature = "alloc")]
    use std::vec::Vec;

    #[cfg(feature = "alloc")]
    fn encoding(f: impl FnOnce(&mut Encoder)) -> Vec<u8> {
        super::encode_into(Vec::new(), f)
    }

    #[cfg(feature = "alloc")]
    #[test]
    fn fields_equal_map() {
        let fields = encoding(|e| {
            let mut f = e.fields();
            f.field_with("end", |e| e.int(15));
            f.field_with("start", |e| e.int(10));
        });
        let map = encoding(|e| {
            let mut m = e.map();
            m.entry_with(|e| e.str("start"), |e| e.int(10));
            m.entry_with(|e| e.str("end"), |e| e.int(15));
        });
        assert_eq!(fields, map);
    }

    #[cfg(feature = "alloc")]
    #[test]
    fn streams_equal_whole() {
        assert_eq!(
            encoding(|e| {
                let mut s = e.str_stream();
                s.push("hello, ");
                s.push("world");
            }),
            encoding(|e| e.str("hello, world")),
        );
        assert_eq!(
            encoding(|e| {
                let mut s = e.bytes_stream();
                s.push(&[1, 2]);
                s.push(&[3]);
            }),
            encoding(|e| e.bytes(&[1, 2, 3])),
        );
        assert_eq!(encoding(|e| e.display(&42u8)), encoding(|e| e.str("42")));
        assert_eq!(encoding(|e| e.bytes(b"abc")), encoding(|e| e.str("abc")));
    }

    #[cfg(feature = "alloc")]
    #[test]
    fn numbers_by_value() {
        assert_eq!(encoding(|e| e.float(1.0)), encoding(|e| e.int(1u8)));
        assert_eq!(encoding(|e| e.float(-0.0)), encoding(|e| e.int(0i64)));
        assert_eq!(encoding(|e| e.int(-1i8)), encoding(|e| e.int(-1i128)));
        assert_eq!(
            encoding(|e| e.int(255u8)),
            encoding(|e| e.int_twos_complement(&[0, 0, 0xFF]))
        );
        assert_eq!(
            encoding(|e| e.float(f64::from(0.5f32))),
            encoding(|e| e.float(0.5))
        );
    }

    #[cfg(debug_assertions)]
    #[test]
    #[should_panic(expected = "canonical order")]
    fn fields_out_of_order() {
        let mut e = Encoder::new();
        let mut f = e.fields();
        f.field_with("start", |e| e.null());
        f.field_with("end", |e| e.null());
    }

    #[test]
    fn key_order() {
        assert_eq!(cmp_key_contributions("end", "start"), Less);
        assert_eq!(cmp_key_contributions("a", "ab"), Less);
        assert_eq!(cmp_key_contributions("aa", "b"), Less);
        assert_eq!(cmp_key_contributions("a\0", "a"), Less);
        assert_eq!(cmp_key_contributions("a", "a"), Equal);
    }
}
