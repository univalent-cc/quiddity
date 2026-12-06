//! Digests of any `Serialize` value (spec 6.7), with the `serde` feature.
//!
//! A serializer that writes serde's data model into an [`Encoder`], in the
//! shapes serde gives values: so a `Serialize` value has the same digest as
//! the equivalent `Quiddity` value.

use alloc::string::{String, ToString};
use core::fmt;

use ::serde::ser::{self, Serialize};

use crate::encoder::{Contribution, Entries, INLINE_MAX, contribution_of, key_contribution, tag};
use crate::{Digest, Encoder, ListEncoder};

/// The structural digest of `value`, through its `Serialize` impl.
///
/// # Errors
///
/// Returns the error `value`'s `Serialize` impl returns, if any.
pub fn digest<T: Serialize + ?Sized>(value: &T) -> Result<Digest, Error> {
    let mut e = Encoder::new();
    encode(value, &mut e)?;
    Ok(e.finish())
}

/// Writes `value` through its `Serialize` impl, for manual `Quiddity` impls
/// and `with` functions.
///
/// # Errors
///
/// Returns the error `value`'s `Serialize` impl returns, if any. The
/// encoder's contents are then unspecified.
pub fn encode<T: Serialize + ?Sized>(value: &T, e: &mut Encoder) -> Result<(), Error> {
    value.serialize(Serializer { e })
}

/// [`encode`], panicking on error: for `encode_as = serde`, inside the
/// infallible `quiddity()`.
#[doc(hidden)]
pub fn encode_or_panic<T: Serialize + ?Sized>(value: &T, e: &mut Encoder) {
    if let Err(err) = encode(value, e) {
        panic!("quiddity: a `Serialize` impl failed while computing a digest: {err}");
    }
}

/// An error from a `Serialize` impl.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Error(String);

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl core::error::Error for Error {}

impl ser::Error for Error {
    fn custom<T: fmt::Display>(msg: T) -> Self {
        Error(msg.to_string())
    }
}

/// The serializer that writes into an [`Encoder`]. Hidden: used by the
/// derive for `serialize_with` (D21).
#[doc(hidden)]
pub struct Serializer<'a> {
    e: &'a mut Encoder,
}

/// Writes a value through `f`, a serde `serialize_with` function applied to
/// the bridge's serializer, panicking on error: for the derive's
/// `serde_attributes` mode, inside the infallible `quiddity()`.
#[doc(hidden)]
pub fn encode_with_or_panic(e: &mut Encoder, f: impl FnOnce(Serializer<'_>) -> Result<(), Error>) {
    if let Err(err) = f(Serializer { e }) {
        panic!("quiddity: a `serialize_with` function failed while computing a digest: {err}");
    }
}

/// Writes `value` through its `Serialize` impl.
fn serialize_into<T: Serialize + ?Sized>(value: &T, e: &mut Encoder) -> Result<(), Error> {
    value.serialize(Serializer { e })
}

/// Writes the single-entry map `{variant: value}`, from the value's
/// contribution (spec 3.6).
fn write_variant(e: &mut Encoder, variant: &str, value: &Contribution) {
    e.write_contribution(&key_contribution(variant));
    e.write_contribution(value);
    e.write_len_tag(1, tag::MAP);
}

impl<'a> ser::Serializer for Serializer<'a> {
    type Ok = ();
    type Error = Error;
    type SerializeSeq = Seq<'a>;
    type SerializeTuple = Seq<'a>;
    type SerializeTupleStruct = Seq<'a>;
    type SerializeTupleVariant = VariantSeq<'a>;
    type SerializeMap = Map<'a>;
    type SerializeStruct = Map<'a>;
    type SerializeStructVariant = Map<'a>;

    fn is_human_readable(&self) -> bool {
        true
    }

    fn serialize_bool(self, v: bool) -> Result<(), Error> {
        self.e.bool(v);
        Ok(())
    }

    fn serialize_i8(self, v: i8) -> Result<(), Error> {
        self.e.int(v);
        Ok(())
    }

    fn serialize_i16(self, v: i16) -> Result<(), Error> {
        self.e.int(v);
        Ok(())
    }

    fn serialize_i32(self, v: i32) -> Result<(), Error> {
        self.e.int(v);
        Ok(())
    }

    fn serialize_i64(self, v: i64) -> Result<(), Error> {
        self.e.int(v);
        Ok(())
    }

    fn serialize_i128(self, v: i128) -> Result<(), Error> {
        self.e.int(v);
        Ok(())
    }

    fn serialize_u8(self, v: u8) -> Result<(), Error> {
        self.e.int(v);
        Ok(())
    }

    fn serialize_u16(self, v: u16) -> Result<(), Error> {
        self.e.int(v);
        Ok(())
    }

    fn serialize_u32(self, v: u32) -> Result<(), Error> {
        self.e.int(v);
        Ok(())
    }

    fn serialize_u64(self, v: u64) -> Result<(), Error> {
        self.e.int(v);
        Ok(())
    }

    fn serialize_u128(self, v: u128) -> Result<(), Error> {
        self.e.int(v);
        Ok(())
    }

    fn serialize_f32(self, v: f32) -> Result<(), Error> {
        self.e.float(f64::from(v));
        Ok(())
    }

    fn serialize_f64(self, v: f64) -> Result<(), Error> {
        self.e.float(v);
        Ok(())
    }

    fn serialize_char(self, v: char) -> Result<(), Error> {
        self.e.str(v.encode_utf8(&mut [0; 4]));
        Ok(())
    }

    fn serialize_str(self, v: &str) -> Result<(), Error> {
        self.e.str(v);
        Ok(())
    }

    fn serialize_bytes(self, v: &[u8]) -> Result<(), Error> {
        self.e.bytes(v);
        Ok(())
    }

    fn serialize_none(self) -> Result<(), Error> {
        self.e.null();
        Ok(())
    }

    fn serialize_some<T: Serialize + ?Sized>(self, value: &T) -> Result<(), Error> {
        value.serialize(self)
    }

    fn serialize_unit(self) -> Result<(), Error> {
        self.e.null();
        Ok(())
    }

    fn serialize_unit_struct(self, _name: &'static str) -> Result<(), Error> {
        self.e.null();
        Ok(())
    }

    fn serialize_unit_variant(
        self,
        _name: &'static str,
        _index: u32,
        variant: &'static str,
    ) -> Result<(), Error> {
        self.e.str(variant);
        Ok(())
    }

    fn serialize_newtype_struct<T: Serialize + ?Sized>(
        self,
        _name: &'static str,
        value: &T,
    ) -> Result<(), Error> {
        value.serialize(self)
    }

    fn serialize_newtype_variant<T: Serialize + ?Sized>(
        self,
        _name: &'static str,
        _index: u32,
        variant: &'static str,
        value: &T,
    ) -> Result<(), Error> {
        let (c, result) = contribution_of(|e| serialize_into(value, e));
        result?;
        write_variant(self.e, variant, &c);
        Ok(())
    }

    fn serialize_seq(self, _len: Option<usize>) -> Result<Seq<'a>, Error> {
        Ok(Seq {
            list: self.e.list(),
        })
    }

    fn serialize_tuple(self, _len: usize) -> Result<Seq<'a>, Error> {
        Ok(Seq {
            list: self.e.list(),
        })
    }

    fn serialize_tuple_struct(self, _name: &'static str, _len: usize) -> Result<Seq<'a>, Error> {
        Ok(Seq {
            list: self.e.list(),
        })
    }

    fn serialize_tuple_variant(
        self,
        _name: &'static str,
        _index: u32,
        variant: &'static str,
        _len: usize,
    ) -> Result<VariantSeq<'a>, Error> {
        Ok(VariantSeq {
            e: self.e,
            variant,
            list: Encoder::entry(),
            count: 0,
        })
    }

    fn serialize_map(self, _len: Option<usize>) -> Result<Map<'a>, Error> {
        Ok(Map {
            e: self.e,
            entries: Entries::default(),
            variant: None,
            number: Number::Unknown,
        })
    }

    fn serialize_struct(self, name: &'static str, _len: usize) -> Result<Map<'a>, Error> {
        Ok(Map {
            e: self.e,
            entries: Entries::default(),
            variant: None,
            number: if name == NUMBER_TOKEN {
                Number::Yes(None)
            } else {
                Number::No
            },
        })
    }

    fn serialize_struct_variant(
        self,
        _name: &'static str,
        _index: u32,
        variant: &'static str,
        _len: usize,
    ) -> Result<Map<'a>, Error> {
        Ok(Map {
            e: self.e,
            entries: Entries::default(),
            variant: Some(variant),
            number: Number::No,
        })
    }

    fn collect_str<T: fmt::Display + ?Sized>(self, value: &T) -> Result<(), Error> {
        self.e.display(value);
        Ok(())
    }
}

/// A sequence, tuple or tuple struct: a list.
#[doc(hidden)]
pub struct Seq<'a> {
    list: ListEncoder<'a>,
}

impl Seq<'_> {
    fn element<T: Serialize + ?Sized>(&mut self, value: &T) -> Result<(), Error> {
        let mut result = Ok(());
        self.list.item_with(|e| result = serialize_into(value, e));
        result
    }
}

impl ser::SerializeSeq for Seq<'_> {
    type Ok = ();
    type Error = Error;

    fn serialize_element<T: Serialize + ?Sized>(&mut self, value: &T) -> Result<(), Error> {
        self.element(value)
    }

    fn end(self) -> Result<(), Error> {
        Ok(())
    }
}

impl ser::SerializeTuple for Seq<'_> {
    type Ok = ();
    type Error = Error;

    fn serialize_element<T: Serialize + ?Sized>(&mut self, value: &T) -> Result<(), Error> {
        self.element(value)
    }

    fn end(self) -> Result<(), Error> {
        Ok(())
    }
}

impl ser::SerializeTupleStruct for Seq<'_> {
    type Ok = ();
    type Error = Error;

    fn serialize_field<T: Serialize + ?Sized>(&mut self, value: &T) -> Result<(), Error> {
        self.element(value)
    }

    fn end(self) -> Result<(), Error> {
        Ok(())
    }
}

/// A tuple variant: `{variant: [values]}`. The list is written into an
/// entry of its own as its elements come, since the map holds it as one
/// contribution (spec 3.6).
#[doc(hidden)]
pub struct VariantSeq<'a> {
    e: &'a mut Encoder,
    variant: &'static str,
    list: Encoder,
    count: usize,
}

impl ser::SerializeTupleVariant for VariantSeq<'_> {
    type Ok = ();
    type Error = Error;

    fn serialize_field<T: Serialize + ?Sized>(&mut self, value: &T) -> Result<(), Error> {
        let (c, result) = contribution_of(|e| serialize_into(value, e));
        result?;
        self.list.write_contribution(&c);
        self.count += 1;
        Ok(())
    }

    fn end(mut self) -> Result<(), Error> {
        self.list.write_len_tag(self.count, tag::LIST);
        write_variant(self.e, self.variant, &self.list.into_contribution());
        Ok(())
    }
}

/// A map, struct or struct variant: entries sorted when it ends. For a
/// struct variant, `{variant: {fields}}`.
#[doc(hidden)]
pub struct Map<'a> {
    e: &'a mut Encoder,
    entries: Entries,
    variant: Option<&'static str>,
    number: Number,
}

/// The name of the one member under which serde_json's
/// `arbitrary_precision` feature writes a number, holding its text: in a
/// struct of this name, or, when its deserializer reads JSON text, in a map.
const NUMBER_TOKEN: &str = "$serde_json::private::Number";

/// Whether a map or struct is serde_json's arbitrary-precision number.
enum Number {
    No,
    /// A map whose first key has not come yet.
    Unknown,
    /// The number, with its text once it has come.
    Yes(Option<String>),
}

fn invalid_number() -> Error {
    Error("an arbitrary-precision number is not valid".into())
}

impl Map<'_> {
    fn field<T: Serialize + ?Sized>(&mut self, key: &'static str, value: &T) -> Result<(), Error> {
        if let Number::Yes(text) = &mut self.number {
            if key != NUMBER_TOKEN || text.is_some() {
                return Err(invalid_number());
            }
            *text = Some(value.serialize(NumberText)?);
            return Ok(());
        }
        self.entries.key_with(|e| e.str(key));
        self.entries.value_with(|e| serialize_into(value, e))
    }

    fn finish(self) -> Result<(), Error> {
        if let Number::Yes(text) = self.number {
            let text = text.ok_or_else(invalid_number)?;
            return if json_number(self.e, &text) {
                Ok(())
            } else {
                Err(invalid_number())
            };
        }
        match self.variant {
            None => self.entries.write_sorted(self.e),
            Some(variant) => {
                let (map, ()) = contribution_of(|e| self.entries.write_sorted(e));
                write_variant(self.e, variant, &map);
            }
        }
        Ok(())
    }
}

impl ser::SerializeMap for Map<'_> {
    type Ok = ();
    type Error = Error;

    fn serialize_key<T: Serialize + ?Sized>(&mut self, key: &T) -> Result<(), Error> {
        match self.number {
            Number::No => self.entries.key_with(|e| serialize_into(key, e)),
            Number::Yes(_) => Err(invalid_number()),
            Number::Unknown => {
                // The first key: a number's, if it is that name. Such a key
                // is longer than 32 bytes, so it is told by its digest.
                let (c, r) = contribution_of(|e| serialize_into(key, e));
                r?;
                if c.as_bytes().len() > INLINE_MAX && c == key_contribution(NUMBER_TOKEN) {
                    self.number = Number::Yes(None);
                } else {
                    self.number = Number::No;
                    self.entries.key(c);
                }
                Ok(())
            }
        }
    }

    fn serialize_value<T: Serialize + ?Sized>(&mut self, value: &T) -> Result<(), Error> {
        match &mut self.number {
            Number::Yes(text @ None) => {
                *text = Some(value.serialize(NumberText)?);
                Ok(())
            }
            Number::Yes(Some(_)) => Err(invalid_number()),
            _ => self.entries.value_with(|e| serialize_into(value, e)),
        }
    }

    fn end(self) -> Result<(), Error> {
        self.finish()
    }
}

impl ser::SerializeStruct for Map<'_> {
    type Ok = ();
    type Error = Error;

    fn serialize_field<T: Serialize + ?Sized>(
        &mut self,
        key: &'static str,
        value: &T,
    ) -> Result<(), Error> {
        self.field(key, value)
    }

    fn end(self) -> Result<(), Error> {
        self.finish()
    }
}

impl ser::SerializeStructVariant for Map<'_> {
    type Ok = ();
    type Error = Error;

    fn serialize_field<T: Serialize + ?Sized>(
        &mut self,
        key: &'static str,
        value: &T,
    ) -> Result<(), Error> {
        self.field(key, value)
    }

    fn end(self) -> Result<(), Error> {
        self.finish()
    }
}

/// Writes a JSON number's text as serde_json reads it without
/// `arbitrary_precision` (spec 6.6), as its `Number` impl does: an integer
/// within `i64` or `u64`, or else the nearest `f64`. Returns false, writing
/// nothing, if `text` is not a number.
fn json_number(e: &mut Encoder, text: &str) -> bool {
    let chars = |b: u8| b.is_ascii_digit() || matches!(b, b'-' | b'+' | b'.' | b'e' | b'E');
    if !text.starts_with(|c: char| c == '-' || c.is_ascii_digit()) || !text.bytes().all(chars) {
        return false;
    }
    if let Ok(i) = text.parse::<i64>() {
        e.int(i);
    } else if let Ok(u) = text.parse::<u64>() {
        e.int(u);
    } else if let Ok(x) = text.parse::<f64>() {
        e.float(x);
    } else {
        return false;
    }
    true
}

/// Reads the text of serde_json's arbitrary-precision number: a string.
struct NumberText;

macro_rules! not_number_text {
    ($($method:ident $($t:ty)?),*) => {$(
        fn $method(self $(, _: $t)?) -> Result<String, Error> {
            Err(invalid_number())
        }
    )*};
}

impl ser::Serializer for NumberText {
    type Ok = String;
    type Error = Error;
    type SerializeSeq = ser::Impossible<String, Error>;
    type SerializeTuple = ser::Impossible<String, Error>;
    type SerializeTupleStruct = ser::Impossible<String, Error>;
    type SerializeTupleVariant = ser::Impossible<String, Error>;
    type SerializeMap = ser::Impossible<String, Error>;
    type SerializeStruct = ser::Impossible<String, Error>;
    type SerializeStructVariant = ser::Impossible<String, Error>;

    fn serialize_str(self, v: &str) -> Result<String, Error> {
        Ok(v.to_string())
    }

    fn collect_str<T: fmt::Display + ?Sized>(self, value: &T) -> Result<String, Error> {
        Ok(value.to_string())
    }

    not_number_text!(serialize_bool bool, serialize_i8 i8, serialize_i16 i16, serialize_i32 i32,
        serialize_i64 i64, serialize_u8 u8, serialize_u16 u16, serialize_u32 u32,
        serialize_u64 u64, serialize_f32 f32, serialize_f64 f64, serialize_char char,
        serialize_bytes &[u8], serialize_none, serialize_unit, serialize_unit_struct &'static str);

    fn serialize_some<T: Serialize + ?Sized>(self, _: &T) -> Result<String, Error> {
        Err(invalid_number())
    }

    fn serialize_unit_variant(
        self,
        _: &'static str,
        _: u32,
        _: &'static str,
    ) -> Result<String, Error> {
        Err(invalid_number())
    }

    fn serialize_newtype_struct<T: Serialize + ?Sized>(
        self,
        _: &'static str,
        _: &T,
    ) -> Result<String, Error> {
        Err(invalid_number())
    }

    fn serialize_newtype_variant<T: Serialize + ?Sized>(
        self,
        _: &'static str,
        _: u32,
        _: &'static str,
        _: &T,
    ) -> Result<String, Error> {
        Err(invalid_number())
    }

    fn serialize_seq(self, _: Option<usize>) -> Result<Self::SerializeSeq, Error> {
        Err(invalid_number())
    }

    fn serialize_tuple(self, _: usize) -> Result<Self::SerializeTuple, Error> {
        Err(invalid_number())
    }

    fn serialize_tuple_struct(
        self,
        _: &'static str,
        _: usize,
    ) -> Result<Self::SerializeTupleStruct, Error> {
        Err(invalid_number())
    }

    fn serialize_tuple_variant(
        self,
        _: &'static str,
        _: u32,
        _: &'static str,
        _: usize,
    ) -> Result<Self::SerializeTupleVariant, Error> {
        Err(invalid_number())
    }

    fn serialize_map(self, _: Option<usize>) -> Result<Self::SerializeMap, Error> {
        Err(invalid_number())
    }

    fn serialize_struct(self, _: &'static str, _: usize) -> Result<Self::SerializeStruct, Error> {
        Err(invalid_number())
    }

    fn serialize_struct_variant(
        self,
        _: &'static str,
        _: u32,
        _: &'static str,
        _: usize,
    ) -> Result<Self::SerializeStructVariant, Error> {
        Err(invalid_number())
    }
}
