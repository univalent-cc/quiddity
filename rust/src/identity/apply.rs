//! Applying an identity to a source value (spec 5.4 to 5.8), as the value
//! is serialized: each value is read with its kind as serde hands it over,
//! and written at once, a container's children as their contributions
//! (spec 3.6), so that nothing of the source is held.
//!
//! The source is read in the forms serde_json gives it, so that a value and
//! its `serde_json::Value` form have the same digest: a unit variant is a
//! string, any other variant an object with one member, bytes an array of
//! integers, a map key a string. Where a `serde_json::Value` cannot hold a
//! value, it is kept: integers beyond 64 bits, and non-finite floats.
//!
//! A value is serialized exactly once, as a streaming source (JSON text
//! read through a transcoder) can only be: a member no field reads is
//! serialized too, to nothing. What reads a value is a set of readers
//! (`Node`), to which a driving serializer (`Drive`) passes serde's events:
//! a scalar, an array's start, items and end, an object's start, members and
//! end. For an item or a member, each reader names the readers it wants for
//! its value, and the value is serialized once, into all of them.
//!
//! Most kinds want one reader for a member. Three need an object's members
//! before they know how to read them: a union of object kinds, told apart by
//! their members' names (spec 5.7), and internally and adjacently tagged
//! unions whose tag comes after other members. For those, each member is
//! read under every candidate as it comes, and the others are dropped once
//! the choice is known: more work for those values, and still no copy.

use alloc::borrow::ToOwned;
use alloc::collections::BTreeMap;
use alloc::format;
use alloc::string::{String, ToString};
use alloc::vec;
use alloc::vec::Vec;
use core::fmt;

use ::serde::ser::{self, Serialize};

use super::load::{Claims, Types, claims, object_alternatives, required, resolve};
use super::text;
use super::value::{Decimal, scaled_float};
use super::{
    ApplyError, BytesText, Field, Identity, Kind, MapKind, ObjectKind, Omit, Style, TagEncoding,
    TaggedKind, Unit, Variant,
};
use crate::Encoder;
use crate::encoder::{Contribution, contribution_of, key_contribution, tag};

/// Writes `value`, read with `id`, into `e`: its encoding (spec 3).
pub(crate) fn apply<T: Serialize + ?Sized>(
    id: &Identity,
    value: &T,
    e: &mut Encoder,
) -> Result<(), ApplyError> {
    let cx = Cx {
        defs: &id.definitions,
    };
    let mut nodes = [Node::Value(ValueNode::new(
        &id.root,
        "$".to_owned(),
        false,
        e.fork(),
    ))];
    let r = value.serialize(Drive {
        cx,
        nodes: &mut nodes,
    });
    let [Node::Value(node)] = nodes else {
        unreachable!("the value's reader")
    };
    match r.and_then(|()| node.finish()) {
        Ok(written) => {
            *e = written;
            Ok(())
        }
        Err(Fail::Apply(a)) => Err(a),
        // A failing `Serialize` impl, or a value serde_json cannot write.
        Err(Fail::Custom(m)) => Err(ApplyError {
            path: "$".into(),
            message: format!("the value could not be serialized: {m}"),
        }),
    }
}

// --- Errors --------------------------------------------------------------------

/// Why a value could not be read: a value that does not fit its kind, or a
/// failure of serde's, which a value's `Serialize` impl reports.
#[derive(Debug)]
enum Fail {
    Apply(ApplyError),
    Custom(String),
}

impl fmt::Display for Fail {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Fail::Apply(e) => fmt::Display::fmt(e, f),
            Fail::Custom(m) => f.write_str(m),
        }
    }
}

impl core::error::Error for Fail {}

impl ser::Error for Fail {
    fn custom<T: fmt::Display>(msg: T) -> Self {
        Fail::Custom(msg.to_string())
    }
}

type R<T> = core::result::Result<T, Fail>;

fn err(path: &str, message: impl Into<String>) -> Fail {
    Fail::Apply(ApplyError {
        path: path.to_owned(),
        message: message.into(),
    })
}

// --- Source types and kinds ------------------------------------------------------

/// The type of a source value (spec 5.2).
#[derive(Clone, Copy, PartialEq, Eq)]
enum Ty {
    Null,
    Boolean,
    Number,
    String,
    Array,
    Object,
}

impl Ty {
    fn types(self) -> Types {
        match self {
            Ty::Null => Types::NULL,
            Ty::Boolean => Types::BOOLEAN,
            Ty::Number => Types::NUMBER,
            Ty::String => Types::STRING,
            Ty::Array => Types::ARRAY,
            Ty::Object => Types::OBJECT,
        }
    }

    fn name(self) -> &'static str {
        match self {
            Ty::Null => "null",
            Ty::Boolean => "boolean",
            Ty::Number => "number",
            Ty::String => "string",
            Ty::Array => "array",
            Ty::Object => "object",
        }
    }
}

fn kind_name(k: &Kind) -> &'static str {
    match k {
        Kind::Null => "null",
        Kind::Bool => "bool",
        Kind::Integer => "integer",
        Kind::Number => "number",
        Kind::String => "string",
        Kind::Uuid => "uuid",
        Kind::Path => "path",
        Kind::Any => "any",
        Kind::Bytes(_) => "bytes",
        Kind::Instant(_) => "instant",
        Kind::Duration(_) => "duration",
        Kind::List(_) => "list",
        Kind::Set(_) => "set",
        Kind::Tuple(_) => "tuple",
        Kind::Map(_) => "map",
        Kind::Object(_) => "object",
        Kind::Union(_) => "union",
        Kind::Tagged(_) => "tagged union",
        Kind::Ref(_) => "reference",
        Kind::Identity(_) => "nested identity",
        Kind::Recursive => "recursive kind",
    }
}

/// `any`, for the members and items `any` reads.
static ANY: Kind = Kind::Any;

/// The kind a value is read with, once references are followed and a
/// union's alternative is chosen by the value's type; or, for an object
/// that a union's object kinds tell apart by its members, those
/// alternatives.
enum Picked<'k> {
    Kind(&'k Kind),
    Objects(&'k [Kind]),
}

#[derive(Clone, Copy)]
struct Cx<'k> {
    defs: &'k BTreeMap<String, Kind>,
}

impl<'k> Cx<'k> {
    fn claims(self, k: &Kind) -> Claims {
        // The identity is valid, so this cannot fail.
        claims(k, self.defs, &mut Vec::new()).expect("a valid identity")
    }

    fn pick(self, k: &'k Kind, t: Ty, path: &str) -> R<Picked<'k>> {
        let k = resolve(k, self.defs);
        if let Kind::Union(alts) = k {
            if t == Ty::Object && object_alternatives(alts, self.defs).is_some_and(|o| o.len() > 1)
            {
                return Ok(Picked::Objects(alts));
            }
            for natively in [true, false] {
                for a in alts {
                    let c = self.claims(a);
                    let accepts = if natively { c.native } else { c.conversion };
                    if accepts.contains(t.types()) {
                        return self.pick(a, t, path);
                    }
                }
            }
            return Err(err(
                path,
                format!("no alternative of the union accepts a {}", t.name()),
            ));
        }
        let c = self.claims(k);
        if !c.native.union(c.conversion).contains(t.types()) {
            return Err(err(
                path,
                format!("{} does not accept a {}", kind_name(k), t.name()),
            ));
        }
        Ok(Picked::Kind(k))
    }

    /// The kind of a value whose type is not object.
    fn pick_kind(self, k: &'k Kind, t: Ty, path: &str) -> R<&'k Kind> {
        match self.pick(k, t, path)? {
            Picked::Kind(k) => Ok(k),
            Picked::Objects(_) => unreachable!("only objects are told apart by their members"),
        }
    }
}

// --- Writing values --------------------------------------------------------------

fn write_list(e: &mut Encoder, items: &[Contribution]) {
    for c in items {
        e.write_contribution(c);
    }
    e.write_len_tag(items.len(), tag::LIST);
}

/// A map of entries given as contributions, in canonical order (spec 2.5).
fn write_map(e: &mut Encoder, mut entries: Vec<(Contribution, Contribution)>) {
    entries.sort_unstable();
    for (k, v) in &entries {
        e.write_contribution(k);
        e.write_contribution(v);
    }
    e.write_len_tag(entries.len(), tag::MAP);
}

/// A source number, as serde gives it.
#[derive(Clone, Copy)]
enum Num {
    I(i128),
    U(u128),
    F(f64),
}

impl Num {
    /// The integer, if the value is one within `i128`: a float with an
    /// integer value is that integer (spec 2.2, 2.7).
    fn as_i128(self) -> Option<i128> {
        /// 2^127, the first float beyond `i128`.
        const LIMIT: f64 = 170_141_183_460_469_231_731_687_303_715_884_105_728.0;
        match self {
            Num::I(i) => Some(i),
            Num::U(u) => i128::try_from(u).ok(),
            // Within i128, the cast truncates, which leaves an integer as it is.
            #[allow(clippy::cast_possible_truncation, reason = "checked to be exact")]
            Num::F(x) if (-LIMIT..LIMIT).contains(&x) && (x as i128) as f64 == x => Some(x as i128),
            Num::F(_) => None,
        }
    }

    /// The integer, if this is one from 0 to `u64::MAX`.
    fn as_u64(self) -> Option<u64> {
        self.as_i128().and_then(|i| u64::try_from(i).ok())
    }

    /// As text, for error messages.
    fn display(self) -> String {
        match (self, self.as_i128()) {
            (_, Some(i)) => format!("{i}"),
            (Num::F(x), _) => format!("{x}"),
            _ => "an integer beyond 128 bits".to_owned(),
        }
    }

    /// The number as it is (spec 2.2).
    fn write(self, e: &mut Encoder) {
        match self {
            Num::I(i) => e.int(i),
            Num::U(u) => e.int(u),
            Num::F(x) => e.float(x),
        }
    }

    /// The number as a number kind reads it: as it is, or, if `raw`, a
    /// float with its own bits, even if it is an integer or NaN.
    fn write_number(self, raw: bool, e: &mut Encoder) {
        match self {
            Num::F(x) if raw => {
                e.write(&x.to_bits().to_be_bytes());
                e.write(&[tag::FLOAT]);
            }
            n => n.write(e),
        }
    }

    /// The number as an integer, if its value is one; nothing written if
    /// not.
    fn write_integer(self, e: &mut Encoder) -> bool {
        if let Num::F(x) = self {
            if crate::number::Integral::of(x).is_none() {
                return false;
            }
        }
        // An integral float is written as its integer.
        self.write(e);
        true
    }
}

/// A source value that is not an array or an object.
#[derive(Clone, Copy)]
enum Scalar<'s> {
    Null,
    Bool(bool),
    Num(Num),
    Str(&'s str),
}

impl Scalar<'_> {
    fn ty(&self) -> Ty {
        match self {
            Scalar::Null => Ty::Null,
            Scalar::Bool(_) => Ty::Boolean,
            Scalar::Num(_) => Ty::Number,
            Scalar::Str(_) => Ty::String,
        }
    }
}

/// A scalar read with `k`, a kind that accepts its type; a number kind's
/// float written unnormalized if `raw`.
fn write_scalar(k: &Kind, path: &str, s: Scalar<'_>, raw: bool, e: &mut Encoder) -> R<()> {
    match (k, s) {
        (Kind::Any, s) => match s {
            Scalar::Null => e.null(),
            Scalar::Bool(b) => e.bool(b),
            Scalar::Num(n) => n.write(e),
            Scalar::Str(s) => e.str(s),
        },
        (Kind::Null, _) => e.null(),
        (Kind::Bool, Scalar::Bool(b)) => e.bool(b),
        (Kind::Bool, Scalar::Str(s)) => {
            e.bool(text::bool(s).ok_or_else(|| err(path, format!("not a boolean: {s:?}")))?);
        }
        (Kind::Integer, Scalar::Num(n)) => {
            if !n.write_integer(e) {
                return Err(err(path, format!("not an integer: {}", n.display())));
            }
        }
        (Kind::Integer, Scalar::Str(s)) => {
            let bytes = Decimal::parse(text::trim(s))
                .ok_or(())
                .and_then(|d| d.integer(0))
                .ok()
                .flatten()
                .ok_or_else(|| err(path, format!("not an integer: {s:?}")))?;
            e.int_twos_complement(&bytes);
        }
        (Kind::Number, Scalar::Num(n)) => n.write_number(raw, e),
        (Kind::Number, Scalar::Str(s)) => number_text(s, path)?.write_number(raw, e),
        (Kind::String | Kind::Path, Scalar::Str(s)) => e.str(s),
        (Kind::Uuid, Scalar::Str(s)) => {
            e.str(&text::uuid(s).ok_or_else(|| err(path, format!("not a UUID: {s:?}")))?);
        }
        (Kind::Bytes(o), Scalar::Str(s)) => {
            let t = text::trim(s);
            let bytes = if o.text == Some(BytesText::Hex) {
                text::hex(t)
            } else {
                text::base64(t)
            };
            e.bytes(&bytes.ok_or_else(|| err(path, format!("not valid bytes text: {s:?}")))?);
        }
        (Kind::Instant(o) | Kind::Duration(o), s) => {
            e.int(time(s, o.unit, matches!(k, Kind::Instant(_)), path)?);
        }
        (Kind::Tagged(t), Scalar::Str(name)) => {
            // A unit variant, by name (spec 5.8).
            let (name, var) = variant(t, name, path)?;
            if var.kind.is_some() {
                return Err(err(path, format!("variant {name:?} needs a value")));
            }
            write_label(t, name, var, e);
        }
        _ => {
            return Err(err(
                path,
                format!("{} does not accept a {}", kind_name(k), s.ty().name()),
            ));
        }
    }
    Ok(())
}

/// A number's text (spec 5.5) as spec 2.7 gives it as a JSON number.
fn number_text(s: &str, path: &str) -> R<Num> {
    if let Some(x) = text::special_number(s) {
        return Ok(Num::F(x));
    }
    json_number(text::trim(s)).ok_or_else(|| err(path, format!("not a number: {s:?}")))
}

/// A JSON number's text as spec 2.7 maps it: an integer if it has no
/// fraction or exponent and fits in 64 bits, else the nearest binary64.
fn json_number(text: &str) -> Option<Num> {
    let d = Decimal::parse(text)?;
    if d.plain_integer {
        if let Ok(i) = d.body.parse::<i64>() {
            return Some(Num::I(i.into()));
        }
        if let Ok(u) = d.body.parse::<u64>() {
            return Some(Num::I(u.into()));
        }
    }
    d.body.parse().ok().map(Num::F)
}

/// An instant or a duration (spec 5.5) given as a number or text, as
/// integer nanoseconds.
fn time(s: Scalar<'_>, unit: Option<Unit>, instant: bool, path: &str) -> R<i128> {
    let what = if instant { "instant" } else { "duration" };
    match s {
        Scalar::Num(n) => {
            let unit =
                unit.ok_or_else(|| err(path, format!("a number as an {what} needs a unit")))?;
            let scale = unit.exponent();
            match n {
                Num::F(x) => match scaled_float(x, scale) {
                    Ok(Some(ns)) => Ok(ns),
                    Ok(None) => Err(err(path, "not a whole number of nanoseconds")),
                    Err(()) => Err(err(path, "out of range")),
                },
                _ => n
                    .as_i128()
                    .and_then(|i| i.checked_mul(10i128.pow(scale)))
                    .ok_or_else(|| err(path, "out of range")),
            }
        }
        Scalar::Str(s) => {
            let t = text::trim(s);
            if let (Some(unit), Some(d)) = (unit, Decimal::parse(t)) {
                let bytes = match d.integer(unit.exponent()) {
                    Ok(Some(b)) => b,
                    Ok(None) => return Err(err(path, "not a whole number of nanoseconds")),
                    Err(()) => return Err(err(path, "out of range")),
                };
                return small(&bytes).ok_or_else(|| err(path, "out of range"));
            }
            let parsed = if instant {
                text::instant(t)
            } else {
                text::duration(t)
            };
            parsed.map_err(|m| err(path, m))
        }
        _ => Err(err(
            path,
            format!("{what} does not accept a {}", s.ty().name()),
        )),
    }
}

/// Two's-complement bytes as an `i128`, if they fit.
fn small(bytes: &[u8]) -> Option<i128> {
    let b = crate::number::minimal(bytes);
    if b.len() > 16 {
        return None;
    }
    let fill = if b[0] & 0x80 != 0 { 0xFF } else { 0 };
    let mut buf = [fill; 16];
    buf[16 - b.len()..].copy_from_slice(b);
    Some(i128::from_be_bytes(buf))
}

// --- Tagged unions ---------------------------------------------------------------

fn variant<'k>(t: &'k TaggedKind, name: &str, path: &str) -> R<(&'k str, &'k Variant)> {
    t.variants
        .get_key_value(name)
        .map(|(n, var)| (n.as_str(), var))
        .ok_or_else(|| err(path, format!("unknown variant {name:?}")))
}

/// A variant's label (spec 5.8): its discriminant, if the union is encoded
/// by them, otherwise its name.
fn write_label(t: &TaggedKind, name: &str, var: &Variant, e: &mut Encoder) {
    match var.discriminant {
        Some(d) if t.encode_as == Some(TagEncoding::Int) => e.int(d),
        _ => e.str(var.rename.as_deref().unwrap_or(name)),
    }
}

fn label(t: &TaggedKind, name: &str, var: &Variant) -> Contribution {
    contribution_of(|e| write_label(t, name, var, e)).0
}

// --- Fields ----------------------------------------------------------------------

/// Whether a field's value is quantized (spec 5.6), and so is read whole
/// before it is written.
fn quantized(f: &Field) -> bool {
    f.quantize.is_some() || f.decimals.is_some()
}

/// A field's value, given as its encoding, quantized as its `quantize` or
/// `decimals` says (spec 5.6), as a contribution. The identity is valid, so
/// the value is of a kind that applies.
fn quantize(encoding: &[u8], f: &Field) -> Contribution {
    use crate::quantize::{self as q, Decimal as Quantized};
    let int = |bytes: &[u8], step: u64| {
        let mut out = vec![0u8; bytes.len() + 9];
        let r = crate::number::minimal(q::int(bytes, step, &mut out)).to_vec();
        contribution_of(|e| e.int_twos_complement(&r)).0
    };
    let decimal = |d: Quantized| match d {
        Quantized::Float(x) => contribution_of(|e| e.float(x)).0,
        Quantized::Bytes(b) => contribution_of(|e| e.int_twos_complement(&b)).0,
        Quantized::Int { n, zeros } => {
            let mut buf = [0u8; q::INT_BUF];
            let r = crate::number::minimal(q::scaled(n, zeros, &mut buf)).to_vec();
            contribution_of(|e| e.int_twos_complement(&r)).0
        }
    };
    let n = encoding.len();
    let float = || {
        let bits = encoding[..8].try_into().expect("a float's 8 bytes");
        f64::from_bits(u64::from_be_bytes(bits))
    };
    match (encoding.last(), f.quantize, f.decimals) {
        (Some(&tag::INT), Some(step), _) => int(&encoding[..n - 9], step),
        (Some(&tag::FLOAT), _, Some(d)) => decimal(q::f64(float(), d)),
        (Some(&tag::INT), _, Some(d)) if d < 0 => {
            let bytes = &encoding[..n - 9];
            // A number kind's integer is within 64 bits (spec 2.7), so a step
            // beyond 10^19 leaves 0, or one step below 0 for a negative value.
            let k = d.unsigned_abs();
            if k <= 19 {
                int(bytes, 10u64.pow(k))
            } else if bytes.first().is_some_and(|b| b & 0x80 != 0) {
                decimal(Quantized::Int { n: -1, zeros: k })
            } else {
                contribution_of(|e| e.int(0)).0
            }
        }
        // Not quantized: a float is written as floats are (spec 2.2).
        (Some(&tag::FLOAT), _, _) => contribution_of(|e| e.float(float())).0,
        _ => contribution_of(|e| e.write(encoding)).0,
    }
}

/// Whether a field whose value's contribution is `c` is left out (spec
/// 5.6): null or empty, as it says. Both encodings are short, so their
/// contributions are the encodings themselves.
fn omitted(c: &Contribution, f: &Field) -> bool {
    let b = c.as_bytes();
    let null = b == [tag::NULL];
    let empty = b.len() == 9
        && b[..8].iter().all(|&x| x == 0)
        && [tag::STRING, tag::LIST, tag::SET, tag::MAP].contains(&b[8]);
    (f.omit.contains(&Omit::None) && null) || (f.omit.contains(&Omit::Empty) && empty)
}

/// A path's units (spec 5.5), written as a string as they come: bytes on
/// Unix, and on Windows UTF-16 code units, as their WTF-8 bytes (spec 2.3).
struct Units {
    platform: &'static str,
    limit: u64,
    /// The string's length so far.
    len: usize,
    /// On Windows, a high surrogate whose pair may come next.
    high: Option<u16>,
}

impl Units {
    fn message(&self) -> String {
        format!(
            "{} is an array of integers from 0 to {}",
            self.platform, self.limit
        )
    }

    fn push(&mut self, n: Option<Num>, e: &mut Encoder, path: &str) -> R<()> {
        let u = n
            .and_then(Num::as_u64)
            .filter(|u| *u <= self.limit)
            .ok_or_else(|| err(path, self.message()))?;
        if self.limit == 255 {
            e.write(&[u as u8]);
            self.len += 1;
            return Ok(());
        }
        let u = u as u16;
        if let Some(h) = self.high.take() {
            if (0xDC00..0xE000).contains(&u) {
                let c = 0x10000 + ((u32::from(h) - 0xD800) << 10) + (u32::from(u) - 0xDC00);
                self.char(char::from_u32(c).expect("a surrogate pair's code point"), e);
                return Ok(());
            }
            self.lone(h, e);
        }
        match u {
            0xD800..0xDC00 => self.high = Some(u),
            0xDC00..0xE000 => self.lone(u, e),
            _ => self.char(char::from_u32(u.into()).expect("not a surrogate"), e),
        }
        Ok(())
    }

    fn char(&mut self, c: char, e: &mut Encoder) {
        let mut buf = [0; 4];
        let s = c.encode_utf8(&mut buf);
        e.write(s.as_bytes());
        self.len += s.len();
    }

    /// An unpaired surrogate: the three bytes UTF-8's scheme gives it.
    fn lone(&mut self, u: u16, e: &mut Encoder) {
        e.write(&[
            0xE0 | (u >> 12) as u8,
            0x80 | ((u >> 6) & 0x3F) as u8,
            0x80 | (u & 0x3F) as u8,
        ]);
        self.len += 3;
    }

    fn finish(&mut self, e: &mut Encoder) {
        if let Some(h) = self.high.take() {
            self.lone(h, e);
        }
        e.write_len_tag(self.len, tag::STRING);
    }
}

// --- Readers ---------------------------------------------------------------------

/// The readers of an item or a member, given back, once its value is
/// written, to the reader that asked for them.
type Children<'c, 'k> = dyn Iterator<Item = Node<'k>> + 'c;

/// A reader of one value, given serde's events for it.
enum Node<'k> {
    /// A value read with a kind.
    Value(ValueNode<'k>),
    /// A number or a string: a time's seconds, a tag's variant, a byte.
    Probe(ProbeNode),
    /// A path's units.
    Units(UnitsNode),
}

impl<'k> Node<'k> {
    fn scalar(&mut self, cx: Cx<'k>, s: Scalar<'_>) {
        match self {
            Node::Value(v) => v.scalar(cx, s),
            Node::Probe(p) => p.scalar(s),
            Node::Units(u) => u.ok = Some(false),
        }
    }

    /// Bytes: written as they are, if read as bytes; otherwise an array of
    /// integers.
    fn bytes(&mut self, cx: Cx<'k>, v: &[u8]) {
        if let Node::Value(n) = self {
            if n.bytes(cx, v) {
                return;
            }
        }
        self.begin_seq(cx);
        let mut children = Vec::new();
        for &b in v {
            let k = self.element(&mut children);
            for c in &mut children {
                c.scalar(cx, Scalar::Num(Num::I(b.into())));
            }
            self.element_done(&mut children.drain(..), k);
        }
        self.end_seq();
    }

    fn begin_seq(&mut self, cx: Cx<'k>) {
        match self {
            Node::Value(v) => v.begin_seq(cx),
            Node::Probe(p) => p.got = None,
            Node::Units(u) => u.ok = u.ok.or(Some(true)),
        }
    }

    /// Adds to `out` the readers this one wants for its next item, and says
    /// how many.
    fn element(&mut self, out: &mut Vec<Node<'k>>) -> usize {
        match self {
            Node::Value(v) => v.element(out),
            Node::Probe(_) => 0,
            Node::Units(u) => u.element(out),
        }
    }

    /// Gives this reader back the `n` readers it wanted for its item.
    fn element_done(&mut self, children: &mut Children<'_, 'k>, n: usize) {
        let mut mine = children.take(n);
        match self {
            Node::Value(v) => v.element_done(&mut mine),
            Node::Units(u) => u.element_done(&mut mine),
            Node::Probe(_) => {}
        }
        mine.for_each(drop);
    }

    fn end_seq(&mut self) {
        match self {
            Node::Value(v) => v.end_seq(),
            Node::Units(u) => u.end(),
            Node::Probe(_) => {}
        }
    }

    fn begin_map(&mut self, cx: Cx<'k>) {
        match self {
            Node::Value(v) => v.begin_map(cx),
            Node::Probe(p) => p.got = None,
            Node::Units(u) => u.ok = Some(false),
        }
    }

    /// Adds to `out` the readers this one wants for the value of the
    /// member `name`, and says how many.
    fn member(&mut self, cx: Cx<'k>, name: &str, out: &mut Vec<Node<'k>>) -> usize {
        match self {
            Node::Value(v) => v.member(cx, name, out),
            _ => 0,
        }
    }

    /// Gives this reader back the `n` readers it wanted for the member
    /// `name`.
    fn member_done(&mut self, cx: Cx<'k>, name: &str, children: &mut Children<'_, 'k>, n: usize) {
        let mut mine = children.take(n);
        if let Node::Value(v) = self {
            v.member_done(cx, name, &mut mine);
        }
        mine.for_each(drop);
    }

    fn end_map(&mut self, cx: Cx<'k>) {
        if let Node::Value(v) = self {
            v.end_map(cx);
        }
    }
}

/// A value read with `kind`, written into `e`; a quantized field's number
/// written `raw` (`write_scalar`).
struct ValueNode<'k> {
    kind: &'k Kind,
    path: String,
    raw: bool,
    e: Encoder,
    state: State<'k>,
}

enum State<'k> {
    Start,
    Seq(SeqState<'k>),
    Obj(Obj<'k>),
    Done,
    Failed(Fail),
}

impl<'k> ValueNode<'k> {
    fn new(kind: &'k Kind, path: String, raw: bool, e: Encoder) -> ValueNode<'k> {
        ValueNode {
            kind,
            path,
            raw,
            e,
            state: State::Start,
        }
    }

    /// A reader for a container's child: what is wanted is its
    /// contribution, or, if `whole`, its encoding (a quantized field's,
    /// short).
    fn child(kind: &'k Kind, path: String, whole: bool) -> Node<'k> {
        let e = if whole {
            Encoder::buffer(Vec::new())
        } else {
            Encoder::entry()
        };
        Node::Value(ValueNode::new(kind, path, whole, e))
    }

    /// What was written, or why the value could not be read.
    fn finish(self) -> R<Encoder> {
        match self.state {
            State::Done => Ok(self.e),
            State::Failed(f) => Err(f),
            _ => unreachable!("a value is read whole before it is finished"),
        }
    }

    fn set(&mut self, r: R<State<'k>>) {
        self.state = r.unwrap_or_else(State::Failed);
    }

    fn scalar(&mut self, cx: Cx<'k>, s: Scalar<'_>) {
        if !matches!(self.state, State::Start) {
            return;
        }
        let r = cx
            .pick_kind(self.kind, s.ty(), &self.path)
            .and_then(|k| write_scalar(k, &self.path, s, self.raw, &mut self.e));
        self.set(r.map(|()| State::Done));
    }

    /// Writes bytes read as bytes; false if they are read as an array of
    /// integers.
    fn bytes(&mut self, cx: Cx<'k>, v: &[u8]) -> bool {
        if !matches!(self.state, State::Start) {
            return true;
        }
        match cx.pick_kind(self.kind, Ty::Array, &self.path) {
            Ok(Kind::Bytes(_)) => {
                self.e.bytes(v);
                self.state = State::Done;
                true
            }
            _ => false,
        }
    }

    fn begin_seq(&mut self, cx: Cx<'k>) {
        if !matches!(self.state, State::Start) {
            return;
        }
        let r = cx
            .pick_kind(self.kind, Ty::Array, &self.path)
            .and_then(|k| SeqState::new(k, &self.path));
        self.set(r.map(State::Seq));
    }

    fn element(&mut self, out: &mut Vec<Node<'k>>) -> usize {
        match &mut self.state {
            State::Seq(s) => s.element(&self.path, out),
            _ => 0,
        }
    }

    fn element_done(&mut self, children: &mut Children<'_, 'k>) {
        if let State::Seq(s) = &mut self.state {
            if let Err(f) = s.element_done(&self.path, children, &mut self.e) {
                self.state = State::Failed(f);
            }
        }
    }

    fn end_seq(&mut self) {
        match core::mem::replace(&mut self.state, State::Done) {
            State::Seq(s) => {
                let r = s.end(&self.path, &mut self.e);
                self.set(r.map(|()| State::Done));
            }
            other => self.state = other,
        }
    }

    fn begin_map(&mut self, cx: Cx<'k>) {
        if !matches!(self.state, State::Start) {
            return;
        }
        let r = cx
            .pick(self.kind, Ty::Object, &self.path)
            .and_then(|p| Obj::new(cx, p, self.path.clone(), &self.e));
        self.set(r.map(State::Obj));
    }

    fn member(&mut self, cx: Cx<'k>, name: &str, out: &mut Vec<Node<'k>>) -> usize {
        let State::Obj(o) = &mut self.state else {
            return 0;
        };
        let before = out.len();
        match o.member(cx, name, out) {
            Ok(n) => n,
            Err(f) => {
                out.truncate(before);
                self.state = State::Failed(f);
                0
            }
        }
    }

    fn member_done(&mut self, cx: Cx<'k>, name: &str, children: &mut Children<'_, 'k>) {
        if let State::Obj(o) = &mut self.state {
            if let Err(f) = o.member_done(cx, name, children) {
                self.state = State::Failed(f);
            }
        }
    }

    fn end_map(&mut self, cx: Cx<'k>) {
        match core::mem::replace(&mut self.state, State::Done) {
            State::Obj(o) => {
                let r = o.end(cx, &mut self.e);
                self.set(r.map(|()| State::Done));
            }
            other => self.state = other,
        }
    }
}

/// What the value reader among `children`, which was asked for, wrote.
fn written(children: &mut Children<'_, '_>) -> R<Encoder> {
    match children.next() {
        Some(Node::Value(v)) => v.finish(),
        _ => unreachable!("a value's reader was asked for"),
    }
}

/// The contribution of what the value reader among `children` wrote.
fn written_contribution(children: &mut Children<'_, '_>) -> R<Contribution> {
    written(children).map(Encoder::into_contribution)
}

/// A scalar read with `k` on its own (a map's key, a missing field's null),
/// written as `ValueNode::child` says.
fn read_scalar(cx: Cx<'_>, k: &Kind, path: String, whole: bool, s: Scalar<'_>) -> R<Encoder> {
    let Node::Value(mut v) = ValueNode::child(k, path, whole) else {
        unreachable!("a value's reader")
    };
    v.scalar(cx, s);
    v.finish()
}

/// A number or a string, read where only one is expected.
struct ProbeNode {
    /// Whether a string is wanted.
    strings: bool,
    got: Option<Probed>,
}

enum Probed {
    Num(Num),
    Str(String),
}

impl ProbeNode {
    fn node<'k>(strings: bool) -> Node<'k> {
        Node::Probe(ProbeNode { strings, got: None })
    }

    fn scalar(&mut self, s: Scalar<'_>) {
        self.got = match s {
            Scalar::Num(n) => Some(Probed::Num(n)),
            Scalar::Str(s) if self.strings => Some(Probed::Str(s.to_owned())),
            _ => None,
        };
    }

    fn num(&self) -> Option<Num> {
        match self.got {
            Some(Probed::Num(n)) => Some(n),
            _ => None,
        }
    }

    fn into_string(self) -> Option<String> {
        match self.got {
            Some(Probed::Str(s)) => Some(s),
            _ => None,
        }
    }
}

/// The probe among `children`, which was asked for.
fn probed(children: &mut Children<'_, '_>) -> ProbeNode {
    match children.next() {
        Some(Node::Probe(p)) => p,
        _ => unreachable!("a probe was asked for"),
    }
}

/// A path's units (spec 5.5), written as a string into `e` as they come.
struct UnitsNode {
    path: String,
    units: Units,
    e: Encoder,
    /// Whether the value is an array whose items so far are units; none
    /// before it starts.
    ok: Option<bool>,
}

impl UnitsNode {
    fn element<'k>(&mut self, out: &mut Vec<Node<'k>>) -> usize {
        if self.ok != Some(true) {
            return 0;
        }
        out.push(ProbeNode::node(false));
        1
    }

    fn element_done(&mut self, children: &mut Children<'_, '_>) {
        if let Some(Node::Probe(p)) = children.next() {
            if self.units.push(p.num(), &mut self.e, &self.path).is_err() {
                self.ok = Some(false);
            }
        }
    }

    fn end(&mut self) {
        if self.ok == Some(true) {
            self.units.finish(&mut self.e);
        }
    }

    fn finish(self) -> R<Encoder> {
        if self.ok == Some(true) {
            Ok(self.e)
        } else {
            Err(err(&self.path, self.units.message()))
        }
    }
}

// --- Arrays ----------------------------------------------------------------------

/// An array being read with a kind, item by item.
struct SeqState<'k> {
    count: usize,
    how: SeqHow<'k>,
}

enum SeqHow<'k> {
    /// A list's items, or `any`'s, written as they come.
    List(&'k Kind),
    /// A set's members' contributions, sorted at the end.
    Set(&'k Kind, Vec<Contribution>),
    Tuple(&'k [Kind]),
    /// Bytes, as integers from 0 to 255.
    Bytes,
}

impl<'k> SeqState<'k> {
    fn new(k: &'k Kind, path: &str) -> R<SeqState<'k>> {
        let how = match k {
            Kind::List(item) => SeqHow::List(item),
            Kind::Any => SeqHow::List(&ANY),
            Kind::Set(item) => SeqHow::Set(item, Vec::new()),
            Kind::Tuple(kinds) => SeqHow::Tuple(kinds),
            Kind::Bytes(_) => SeqHow::Bytes,
            _ => {
                return Err(err(
                    path,
                    format!("{} does not accept an array", kind_name(k)),
                ));
            }
        };
        Ok(SeqState { count: 0, how })
    }

    fn element(&mut self, path: &str, out: &mut Vec<Node<'k>>) -> usize {
        let i = self.count;
        self.count += 1;
        let item = match &self.how {
            SeqHow::List(k) | SeqHow::Set(k, _) => *k,
            // Items beyond the tuple's are counted, for the message.
            SeqHow::Tuple(kinds) => match kinds.get(i) {
                Some(k) => k,
                None => return 0,
            },
            SeqHow::Bytes => {
                out.push(ProbeNode::node(false));
                return 1;
            }
        };
        out.push(ValueNode::child(item, format!("{path}[{i}]"), false));
        1
    }

    fn element_done(
        &mut self,
        path: &str,
        children: &mut Children<'_, 'k>,
        e: &mut Encoder,
    ) -> R<()> {
        match &mut self.how {
            SeqHow::List(_) => e.write_contribution(&written_contribution(children)?),
            SeqHow::Set(_, members) => members.push(written_contribution(children)?),
            SeqHow::Tuple(kinds) => {
                if self.count <= kinds.len() {
                    e.write_contribution(&written_contribution(children)?);
                }
            }
            SeqHow::Bytes => {
                let b = probed(children)
                    .num()
                    .and_then(Num::as_u64)
                    .filter(|b| *b <= 255)
                    .ok_or_else(|| err(path, "bytes are integers from 0 to 255"))?;
                e.write(&[b as u8]);
            }
        }
        Ok(())
    }

    fn end(self, path: &str, e: &mut Encoder) -> R<()> {
        match self.how {
            SeqHow::List(_) => e.write_len_tag(self.count, tag::LIST),
            SeqHow::Set(_, mut members) => {
                members.sort_unstable();
                for c in &members {
                    e.write_contribution(c);
                }
                e.write_len_tag(members.len(), tag::SET);
            }
            SeqHow::Tuple(kinds) => {
                if kinds.len() != self.count {
                    return Err(err(
                        path,
                        format!("expected {} items, found {}", kinds.len(), self.count),
                    ));
                }
                e.write_len_tag(self.count, tag::LIST);
            }
            SeqHow::Bytes => e.write_len_tag(self.count, tag::STRING),
        }
        Ok(())
    }
}

// --- Objects ---------------------------------------------------------------------

/// What reads an object's members. Nothing is written until the object
/// ends, but a path's units.
enum Obj<'k> {
    Fields(Fields<'k>),
    Map(MapObj<'k>),
    Any(Vec<(Contribution, Contribution)>, String),
    Path(PathObj),
    Time(TimeObj),
    External(External<'k>),
    Internal(Internal<'k>),
    Adjacent(Adjacent<'k>),
    Union(UnionObj<'k>),
}

impl<'k> Obj<'k> {
    /// What reads an object with `picked`, to be written into an encoder of
    /// the sort `e` is.
    fn new(cx: Cx<'k>, picked: Picked<'k>, path: String, e: &Encoder) -> R<Obj<'k>> {
        let k = match picked {
            Picked::Objects(alts) => return UnionObj::new(cx, alts, path, e).map(Obj::Union),
            Picked::Kind(k) => k,
        };
        Ok(match k {
            Kind::Object(o) => Obj::Fields(Fields::new(o, None, path)),
            Kind::Map(m) => Obj::Map(MapObj {
                m,
                path,
                entries: Vec::new(),
            }),
            Kind::Any => Obj::Any(Vec::new(), path),
            Kind::Path => Obj::Path(PathObj {
                path,
                out: Some(e.fork()),
                count: 0,
                bad: false,
                failed: None,
            }),
            Kind::Instant(_) | Kind::Duration(_) => Obj::Time(TimeObj {
                instant: matches!(k, Kind::Instant(_)),
                path,
                count: 0,
                secs: (0, None),
                nanos: (0, None),
            }),
            Kind::Tagged(t) => match t.style.unwrap_or(Style::External) {
                Style::External => Obj::External(External {
                    t,
                    path,
                    count: 0,
                    first: None,
                    pending: None,
                }),
                Style::Internal => Obj::Internal(Internal {
                    t,
                    tag: t.tag.as_deref().unwrap_or(""),
                    path,
                    tag_seen: 0,
                    chosen: None,
                    cands: None,
                }),
                Style::Adjacent => Obj::Adjacent(Adjacent {
                    t,
                    tag: t.tag.as_deref().unwrap_or(""),
                    content: t.content.as_deref().unwrap_or(""),
                    path,
                    tag_seen: 0,
                    content_seen: 0,
                    chosen: None,
                    pending: Vec::new(),
                    content_values: Vec::new(),
                }),
            },
            _ => {
                return Err(err(
                    &path,
                    format!("{} does not accept an object", kind_name(k)),
                ));
            }
        })
    }

    /// Adds to `out` the readers wanted for the member `name`'s value, and
    /// says how many.
    fn member(&mut self, cx: Cx<'k>, name: &str, out: &mut Vec<Node<'k>>) -> R<usize> {
        match self {
            Obj::Fields(f) => f.member(name, out),
            Obj::Map(m) => {
                out.push(ValueNode::child(
                    &m.m.value,
                    format!("{}.{name}", m.path),
                    false,
                ));
                Ok(1)
            }
            Obj::Any(_, path) => {
                out.push(ValueNode::child(&ANY, format!("{path}.{name}"), false));
                Ok(1)
            }
            Obj::Path(p) => Ok(p.member(name, out)),
            Obj::Time(t) => Ok(t.member(name, out)),
            Obj::External(x) => Ok(x.member(name, out)),
            Obj::Internal(x) => x.member(cx, name, out),
            Obj::Adjacent(x) => x.member(name, out),
            Obj::Union(u) => Ok(u.member(cx, name, out)),
        }
    }

    /// The readers wanted for the member `name`, its value written.
    fn member_done(&mut self, cx: Cx<'k>, name: &str, children: &mut Children<'_, 'k>) -> R<()> {
        match self {
            Obj::Fields(f) => f.member_done(name, children),
            Obj::Map(m) => {
                let p = format!("{}.{name}", m.path);
                let k = read_scalar(cx, &m.m.key, p, false, Scalar::Str(name))?;
                let v = written_contribution(children)?;
                m.entries.push((k.into_contribution(), v));
                Ok(())
            }
            Obj::Any(entries, _) => {
                entries.push((key_contribution(name), written_contribution(children)?));
                Ok(())
            }
            Obj::Path(p) => {
                p.member_done(children);
                Ok(())
            }
            Obj::Time(t) => {
                t.member_done(name, children);
                Ok(())
            }
            Obj::External(x) => {
                x.member_done(children);
                Ok(())
            }
            Obj::Internal(x) => x.member_done(name, children),
            Obj::Adjacent(x) => x.member_done(name, children),
            Obj::Union(u) => {
                u.member_done(cx, name, children);
                Ok(())
            }
        }
    }

    fn end(self, cx: Cx<'k>, e: &mut Encoder) -> R<()> {
        match self {
            Obj::Fields(f) => f.end(cx, e, None),
            Obj::Map(m) => {
                write_map(e, m.entries);
                Ok(())
            }
            Obj::Any(entries, _) => {
                write_map(e, entries);
                Ok(())
            }
            Obj::Path(p) => p.end(e),
            Obj::Time(t) => t.end(e),
            Obj::External(x) => x.end(e),
            Obj::Internal(x) => x.end(cx, e),
            Obj::Adjacent(x) => x.end(e),
            Obj::Union(u) => u.end(cx, e),
        }
    }
}

/// An object kind's fields (spec 5.6), each member's value's contribution
/// held until the object ends. `skip` is a member to leave out: an
/// internally tagged union's tag.
struct Fields<'k> {
    obj: &'k ObjectKind,
    skip: Option<&'k str>,
    path: String,
    /// How many members each field was given, by its position.
    seen: Vec<u32>,
    /// Without `order`: the map's entries.
    entries: Vec<(Contribution, Contribution)>,
    /// With `order`: each field's value, by its position among the fields.
    slots: Vec<Option<Contribution>>,
}

impl<'k> Fields<'k> {
    fn new(obj: &'k ObjectKind, skip: Option<&'k str>, path: String) -> Fields<'k> {
        let n = obj.fields.len();
        Fields {
            obj,
            skip,
            path,
            seen: vec![0; n],
            entries: Vec::new(),
            slots: if obj.order.is_some() {
                vec![None; n]
            } else {
                Vec::new()
            },
        }
    }

    /// The field a member named `name` is, and its position.
    fn field(&self, name: &str) -> Option<(usize, &'k Field)> {
        if self.skip == Some(name) {
            return None;
        }
        let obj = self.obj;
        obj.fields
            .iter()
            .enumerate()
            .find(|(_, (n, _))| n.as_str() == name)
            .map(|(i, (_, f))| (i, f))
    }

    fn member(&mut self, name: &str, out: &mut Vec<Node<'k>>) -> R<usize> {
        let Some((i, f)) = self.field(name) else {
            return Ok(0);
        };
        let p = format!("{}.{name}", self.path);
        // A member given more than once has an entry for each value in a
        // map, but a list has one position for it.
        if self.obj.order.is_some() && self.seen[i] > 0 {
            return Err(err(
                &p,
                format!(
                    "the member {name:?} is given more than once, and a list has one position for it"
                ),
            ));
        }
        self.seen[i] += 1;
        out.push(ValueNode::child(&f.kind, p, quantized(f)));
        Ok(1)
    }

    fn member_done(&mut self, name: &str, children: &mut Children<'_, 'k>) -> R<()> {
        let Some((i, f)) = self.field(name) else {
            return Ok(());
        };
        let c = field_contribution(f, written(children)?);
        self.put(i, name, c);
        Ok(())
    }

    fn put(&mut self, i: usize, name: &str, c: Contribution) {
        let obj = self.obj;
        let f = obj.fields.values().nth(i).expect("a field");
        if omitted(&c, f) {
            return;
        }
        if obj.order.is_some() {
            self.slots[i] = Some(c);
        } else {
            let key = f.rename.as_deref().unwrap_or(name);
            self.entries.push((key_contribution(key), c));
        }
    }

    /// Whether the field `name` was given a member.
    fn has(&self, name: &str) -> bool {
        self.obj
            .fields
            .keys()
            .position(|n| n == name)
            .is_some_and(|i| self.seen[i] > 0)
    }

    /// Writes the object, with `extra` among its entries: an internally
    /// tagged union's tag.
    fn end(
        mut self,
        cx: Cx<'k>,
        e: &mut Encoder,
        extra: Option<(Contribution, Contribution)>,
    ) -> R<()> {
        // A missing member is read as null.
        let obj = self.obj;
        for (i, (name, f)) in obj.fields.iter().enumerate() {
            if self.seen[i] == 0 {
                let p = format!("{}.{name}", self.path);
                let written = read_scalar(cx, &f.kind, p, quantized(f), Scalar::Null)?;
                self.put(i, name, field_contribution(f, written));
            }
        }
        match &obj.order {
            Some(order) => {
                let null = contribution_of(|e| e.null()).0;
                let items: Vec<Contribution> = order
                    .iter()
                    .map(|n| {
                        let i = obj.fields.keys().position(|k| k == n).expect("a field");
                        self.slots[i].unwrap_or(null)
                    })
                    .collect();
                write_list(e, &items);
            }
            None => {
                self.entries.extend(extra);
                write_map(e, self.entries);
            }
        }
        Ok(())
    }
}

/// A field's value's contribution, from what its reader wrote: quantized,
/// if the field says so, from its whole encoding.
fn field_contribution(f: &Field, written: Encoder) -> Contribution {
    if quantized(f) {
        quantize(&written.into_buffer(), f)
    } else {
        written.into_contribution()
    }
}

/// A map kind's entries (spec 5.6).
struct MapObj<'k> {
    m: &'k MapKind,
    path: String,
    entries: Vec<(Contribution, Contribution)>,
}

/// A path given as an object with one member, `Unix` or `Windows`, whose
/// value is an array of units (spec 5.5), as serde writes an `OsString`.
/// The path is written as it comes into its own encoder, which takes the
/// value's encoder's place at the end.
struct PathObj {
    path: String,
    out: Option<Encoder>,
    count: u32,
    /// A member that is not a platform.
    bad: bool,
    failed: Option<Fail>,
}

impl PathObj {
    fn member<'k>(&mut self, name: &str, out: &mut Vec<Node<'k>>) -> usize {
        self.count += 1;
        let (platform, limit) = match (self.count, name) {
            (1, "Unix") => ("Unix", 255),
            (1, "Windows") => ("Windows", 65_535),
            (1, _) => {
                self.bad = true;
                return 0;
            }
            _ => return 0,
        };
        out.push(Node::Units(UnitsNode {
            path: self.path.clone(),
            units: Units {
                platform,
                limit,
                len: 0,
                high: None,
            },
            e: self.out.take().expect("the path's encoder"),
            ok: None,
        }));
        1
    }

    fn member_done(&mut self, children: &mut Children<'_, '_>) {
        if let Some(Node::Units(u)) = children.next() {
            match u.finish() {
                Ok(e) => self.out = Some(e),
                Err(f) => self.failed = Some(f),
            }
        }
    }

    fn end(mut self, e: &mut Encoder) -> R<()> {
        if self.count != 1 || self.bad {
            return Err(err(
                &self.path,
                "a path object has exactly one member, Unix or Windows",
            ));
        }
        if let Some(f) = self.failed.take() {
            return Err(f);
        }
        *e = self.out.take().expect("the path's encoder");
        Ok(())
    }
}

/// An instant or a duration given as an object of its seconds and
/// nanoseconds, as serde writes a `SystemTime` or a `Duration` (spec 5.5).
struct TimeObj {
    instant: bool,
    path: String,
    count: usize,
    /// How many times each member was given, and its first value.
    secs: (u32, Option<Option<u64>>),
    nanos: (u32, Option<Option<u64>>),
}

impl TimeObj {
    fn names(&self) -> (&'static str, &'static str) {
        if self.instant {
            ("secs_since_epoch", "nanos_since_epoch")
        } else {
            ("secs", "nanos")
        }
    }

    fn slot(&mut self, name: &str) -> Option<&mut (u32, Option<Option<u64>>)> {
        let (secs, nanos) = self.names();
        if name == secs {
            Some(&mut self.secs)
        } else if name == nanos {
            Some(&mut self.nanos)
        } else {
            None
        }
    }

    fn member<'k>(&mut self, name: &str, out: &mut Vec<Node<'k>>) -> usize {
        self.count += 1;
        let Some(slot) = self.slot(name) else {
            return 0;
        };
        slot.0 += 1;
        if slot.0 > 1 {
            return 0;
        }
        out.push(ProbeNode::node(false));
        1
    }

    fn member_done(&mut self, name: &str, children: &mut Children<'_, '_>) {
        if let Some(Node::Probe(p)) = children.next() {
            let n = p.num().and_then(Num::as_u64);
            if let Some(slot) = self.slot(name) {
                slot.1 = Some(n);
            }
        }
    }

    fn end(self, e: &mut Encoder) -> R<()> {
        let (secs, nanos) = self.names();
        // Counting a repeated name each time, so that one is an error.
        if self.count != 2 || self.secs.0 == 0 || self.nanos.0 == 0 {
            return Err(err(
                &self.path,
                format!("expected exactly the members {secs} and {nanos}"),
            ));
        }
        let s = self
            .secs
            .1
            .flatten()
            .ok_or_else(|| err(&self.path, format!("{secs} is an integer, at least 0")))?;
        let n = self
            .nanos
            .1
            .flatten()
            .filter(|n| *n < 1_000_000_000)
            .ok_or_else(|| {
                err(
                    &self.path,
                    format!("{nanos} is an integer from 0 to 999999999"),
                )
            })?;
        e.int(i128::from(s) * 1_000_000_000 + i128::from(n));
        Ok(())
    }
}

/// An externally tagged union given as an object of one member, the
/// variant's name and its value (spec 5.8).
struct External<'k> {
    t: &'k TaggedKind,
    path: String,
    count: usize,
    /// The first member's label and value, or why it has none.
    first: Option<R<(Contribution, Contribution)>>,
    /// The first member's variant, while its value is read.
    pending: Option<(&'k str, &'k Variant)>,
}

impl<'k> External<'k> {
    fn member(&mut self, name: &str, out: &mut Vec<Node<'k>>) -> usize {
        self.count += 1;
        if self.count > 1 {
            return 0;
        }
        let (vname, var) = match variant(self.t, name, &self.path) {
            Ok(v) => v,
            Err(f) => {
                self.first = Some(Err(f));
                return 0;
            }
        };
        let Some(k) = &var.kind else {
            self.first = Some(Err(err(
                &self.path,
                format!("unit variant {vname:?} has a value"),
            )));
            return 0;
        };
        self.pending = Some((vname, var));
        out.push(ValueNode::child(k, format!("{}.{name}", self.path), false));
        1
    }

    fn member_done(&mut self, children: &mut Children<'_, 'k>) {
        if let Some((vname, var)) = self.pending.take() {
            let label = label(self.t, vname, var);
            self.first = Some(written_contribution(children).map(|v| (label, v)));
        }
    }

    fn end(self, e: &mut Encoder) -> R<()> {
        let Some(first) = self.first.filter(|_| self.count == 1) else {
            return Err(err(
                &self.path,
                "an externally tagged value is a string or an object with one member",
            ));
        };
        let (l, v) = first?;
        if self.t.encode_as == Some(TagEncoding::Int) {
            write_list(e, &[l, v]);
        } else {
            write_map(e, vec![(l, v)]);
        }
        Ok(())
    }
}

/// A candidate reading of an object, before the choice between candidates
/// is known: what it read, why it failed, and how many readers it wanted
/// for the member being read.
struct Cand<'k, T> {
    name: &'k str,
    reading: T,
    failed: Option<Fail>,
    pending: usize,
}

/// A variant's reading of an internally tagged object: its object kind,
/// without the tag; none for a unit variant.
fn internal_cand<'k>(
    cx: Cx<'k>,
    tag: &'k str,
    path: &str,
    name: &'k str,
    var: &'k Variant,
) -> Option<Cand<'k, Fields<'k>>> {
    let k = var.kind.as_ref()?;
    let Kind::Object(obj) = resolve(k, cx.defs) else {
        unreachable!("checked when the identity was built")
    };
    Some(Cand {
        name,
        reading: Fields::new(obj, Some(tag), path.to_owned()),
        failed: None,
        pending: 0,
    })
}

/// An internally tagged union (spec 5.8): the tag member names the variant,
/// whose object kind reads the other members. Until the tag comes, they are
/// read under every variant's object kind.
struct Internal<'k> {
    t: &'k TaggedKind,
    tag: &'k str,
    path: String,
    tag_seen: usize,
    chosen: Option<(&'k str, &'k Variant)>,
    cands: Option<Vec<Cand<'k, Fields<'k>>>>,
}

impl<'k> Internal<'k> {
    fn member(&mut self, cx: Cx<'k>, name: &str, out: &mut Vec<Node<'k>>) -> R<usize> {
        if name == self.tag {
            self.tag_seen += 1;
            if self.tag_seen > 1 {
                return Err(err(
                    &self.path,
                    format!("the member {:?} is given more than once", self.tag),
                ));
            }
            out.push(ProbeNode::node(true));
            return Ok(1);
        }
        let (tag, path, chosen) = (self.tag, self.path.as_str(), self.chosen);
        let cands = self.cands.get_or_insert_with(|| match chosen {
            Some((vname, var)) => internal_cand(cx, tag, path, vname, var)
                .into_iter()
                .collect(),
            None => self
                .t
                .variants
                .iter()
                .filter_map(|(n, var)| internal_cand(cx, tag, path, n, var))
                .collect(),
        });
        let mut total = 0;
        for c in cands {
            c.pending = 0;
            if c.failed.is_some() {
                continue;
            }
            let before = out.len();
            match c.reading.member(name, out) {
                Ok(n) => {
                    c.pending = n;
                    total += n;
                }
                // The variant is known: its errors are the value's.
                Err(f) if chosen.is_some() => return Err(f),
                Err(f) => {
                    out.truncate(before);
                    c.failed = Some(f);
                }
            }
        }
        Ok(total)
    }

    fn member_done(&mut self, name: &str, children: &mut Children<'_, 'k>) -> R<()> {
        if name == self.tag {
            let vname = probed(children)
                .into_string()
                .ok_or_else(|| err(&self.path, "a variant's name is a string"))?;
            let (vname, var) = variant(self.t, &vname, &self.path)?;
            self.chosen = Some((vname, var));
            if let Some(cands) = &mut self.cands {
                cands.retain(|c| c.name == vname);
            }
            return Ok(());
        }
        let chosen = self.chosen.is_some();
        for c in self.cands.iter_mut().flatten() {
            let n = core::mem::take(&mut c.pending);
            let mut mine = children.take(n);
            let r = if c.failed.is_none() && n > 0 {
                c.reading.member_done(name, &mut mine)
            } else {
                Ok(())
            };
            mine.for_each(drop);
            if let Err(f) = r {
                if chosen {
                    return Err(f);
                }
                c.failed = Some(f);
            }
        }
        Ok(())
    }

    fn end(self, cx: Cx<'k>, e: &mut Encoder) -> R<()> {
        let Some((vname, var)) = self.chosen else {
            return Err(err(
                &self.path,
                format!("missing the tag member {:?}", self.tag),
            ));
        };
        let tag_entry = (key_contribution(self.tag), label(self.t, vname, var));
        if var.kind.is_none() {
            write_map(e, vec![tag_entry]);
            return Ok(());
        }
        let cand = match self
            .cands
            .and_then(|cs| cs.into_iter().find(|c| c.name == vname))
        {
            Some(c) => c,
            // No member but the tag.
            None => {
                internal_cand(cx, self.tag, &self.path, vname, var).expect("a variant with a kind")
            }
        };
        if let Some(f) = cand.failed {
            return Err(f);
        }
        cand.reading.end(cx, e, Some(tag_entry))
    }
}

/// An adjacently tagged union (spec 5.8): the tag member names the variant,
/// and the content member is its value. Content that comes before the tag
/// is read under every variant's kind.
struct Adjacent<'k> {
    t: &'k TaggedKind,
    tag: &'k str,
    content: &'k str,
    path: String,
    tag_seen: usize,
    content_seen: usize,
    chosen: Option<(&'k str, &'k Variant)>,
    /// The variants the content is being read with.
    pending: Vec<&'k str>,
    /// The content's contribution under each variant it was read with.
    content_values: Vec<(&'k str, R<Contribution>)>,
}

impl<'k> Adjacent<'k> {
    fn member(&mut self, name: &str, out: &mut Vec<Node<'k>>) -> R<usize> {
        if name == self.tag {
            self.tag_seen += 1;
            if self.tag_seen > 1 {
                return Err(err(
                    &self.path,
                    format!("the member {:?} is given more than once", self.tag),
                ));
            }
            out.push(ProbeNode::node(true));
            return Ok(1);
        }
        if name != self.content {
            return Ok(0);
        }
        self.content_seen += 1;
        if self.content_seen > 1 {
            return Ok(0);
        }
        let p = format!("{}.{}", self.path, self.content);
        let t = self.t;
        let variants: Vec<(&'k str, &'k Variant)> = match self.chosen {
            Some(c) => vec![c],
            None => t.variants.iter().map(|(n, v)| (n.as_str(), v)).collect(),
        };
        self.pending.clear();
        for (vname, var) in variants {
            if let Some(k) = &var.kind {
                out.push(ValueNode::child(k, p.clone(), false));
                self.pending.push(vname);
            }
        }
        Ok(self.pending.len())
    }

    fn member_done(&mut self, name: &str, children: &mut Children<'_, 'k>) -> R<()> {
        if name == self.tag {
            let vname = probed(children)
                .into_string()
                .ok_or_else(|| err(&self.path, "a variant's name is a string"))?;
            let (vname, var) = variant(self.t, &vname, &self.path)?;
            self.chosen = Some((vname, var));
            self.content_values.retain(|(n, _)| *n == vname);
            return Ok(());
        }
        for vname in core::mem::take(&mut self.pending) {
            self.content_values
                .push((vname, written_contribution(children)));
        }
        Ok(())
    }

    fn end(self, e: &mut Encoder) -> R<()> {
        let Some((vname, var)) = self.chosen else {
            return Err(err(
                &self.path,
                format!("missing the tag member {:?}", self.tag),
            ));
        };
        let tag_entry = (key_contribution(self.tag), label(self.t, vname, var));
        if var.kind.is_none() {
            write_map(e, vec![tag_entry]);
            return Ok(());
        }
        if self.content_seen > 1 {
            return Err(err(
                &self.path,
                format!("the member {:?} is given more than once", self.content),
            ));
        }
        let Some((_, value)) = self.content_values.into_iter().find(|(n, _)| *n == vname) else {
            return Err(err(
                &self.path,
                format!("missing the content member {:?}", self.content),
            ));
        };
        write_map(e, vec![tag_entry, (key_contribution(self.content), value?)]);
        Ok(())
    }
}

/// A union whose object kinds are told apart by their members' names (spec
/// 5.7): each member is read under every object alternative that has a
/// field of its name, and under every alternative that converts objects.
struct UnionObj<'k> {
    path: String,
    cands: Vec<UnionCand<'k>>,
}

/// A union's candidate, and for an object alternative, its object kind and
/// whether every member so far is one of its fields.
type UnionCand<'k> = (Cand<'k, Obj<'k>>, Option<(&'k ObjectKind, bool)>);

impl<'k> UnionObj<'k> {
    fn new(cx: Cx<'k>, alts: &'k [Kind], path: String, e: &Encoder) -> R<UnionObj<'k>> {
        let mut cands = Vec::new();
        for a in alts {
            let (reading, object) = match resolve(a, cx.defs) {
                Kind::Object(o) => (
                    Obj::Fields(Fields::new(o, None, path.clone())),
                    Some((o, true)),
                ),
                _ if cx.claims(a).conversion.contains(Types::OBJECT) => {
                    let picked = cx.pick(a, Ty::Object, &path)?;
                    (Obj::new(cx, picked, path.clone(), e)?, None)
                }
                _ => continue,
            };
            cands.push((
                Cand {
                    name: "",
                    reading,
                    failed: None,
                    pending: 0,
                },
                object,
            ));
        }
        Ok(UnionObj { path, cands })
    }

    fn member(&mut self, cx: Cx<'k>, name: &str, out: &mut Vec<Node<'k>>) -> usize {
        let mut total = 0;
        for (c, object) in &mut self.cands {
            c.pending = 0;
            if c.failed.is_some() {
                continue;
            }
            if let Some((o, fits)) = object {
                if !*fits {
                    continue;
                }
                if !o.fields.contains_key(name) {
                    // Not this alternative's: it is not read further.
                    *fits = false;
                    continue;
                }
            }
            let before = out.len();
            match c.reading.member(cx, name, out) {
                Ok(n) => {
                    c.pending = n;
                    total += n;
                }
                Err(f) => {
                    out.truncate(before);
                    c.failed = Some(f);
                }
            }
        }
        total
    }

    fn member_done(&mut self, cx: Cx<'k>, name: &str, children: &mut Children<'_, 'k>) {
        for (c, _) in &mut self.cands {
            let n = core::mem::take(&mut c.pending);
            let mut mine = children.take(n);
            if c.failed.is_none() && n > 0 {
                if let Err(f) = c.reading.member_done(cx, name, &mut mine) {
                    c.failed = Some(f);
                }
            }
            mine.for_each(drop);
        }
    }

    fn end(self, cx: Cx<'k>, e: &mut Encoder) -> R<()> {
        let fits = |c: &Cand<'k, Obj<'k>>, o: &ObjectKind| {
            let Obj::Fields(f) = &c.reading else {
                unreachable!("an object alternative reads fields")
            };
            required(o, cx.defs)
                .expect("a valid identity")
                .iter()
                .all(|r| f.has(r))
        };
        let mut chosen = None;
        let mut conversion = None;
        for (i, (c, object)) in self.cands.iter().enumerate() {
            match object {
                Some((o, true)) if chosen.is_none() && fits(c, o) => chosen = Some(i),
                None if conversion.is_none() => conversion = Some(i),
                _ => {}
            }
        }
        let Some(i) = chosen.or(conversion) else {
            return Err(err(
                &self.path,
                "the object fits none of the union's object alternatives",
            ));
        };
        let (c, _) = self.cands.into_iter().nth(i).expect("a candidate");
        if let Some(f) = c.failed {
            return Err(f);
        }
        c.reading.end(cx, e)
    }
}

// --- The driving serializer --------------------------------------------------------

/// The name under which serde_json's `arbitrary_precision` feature writes a
/// number, as a struct with one field of this name holding its text.
const NUMBER_TOKEN: &str = "$serde_json::private::Number";

/// The name under which serde_json's `raw_value` feature writes raw JSON.
const RAW_TOKEN: &str = "$serde_json::private::RawValue";

/// Passes serde's events for one value to `nodes`, its readers.
struct Drive<'n, 'k> {
    cx: Cx<'k>,
    nodes: &'n mut [Node<'k>],
}

impl<'k> Drive<'_, 'k> {
    fn scalar(self, s: Scalar<'_>) -> R<()> {
        for n in self.nodes {
            n.scalar(self.cx, s);
        }
        Ok(())
    }

    fn num(self, n: Num) -> R<()> {
        self.scalar(Scalar::Num(n))
    }
}

/// Serializes `value`, an item's or a member's, once, into `children`.
fn drive<'k, T: Serialize + ?Sized>(cx: Cx<'k>, children: &mut [Node<'k>], value: &T) -> R<()> {
    value.serialize(Drive {
        cx,
        nodes: children,
    })
}

/// For the member `name`: asks each of `nodes` for its readers, serializes
/// `value` into them, and gives each its own back.
fn member<'k, T: Serialize + ?Sized>(
    cx: Cx<'k>,
    nodes: &mut [Node<'k>],
    buf: &mut Buffers<'k>,
    name: &str,
    value: &T,
) -> R<()> {
    buf.children.clear();
    buf.counts.clear();
    for n in nodes.iter_mut() {
        buf.counts.push(n.member(cx, name, &mut buf.children));
    }
    drive(cx, &mut buf.children, value)?;
    let mut it = buf.children.drain(..);
    for (n, &k) in nodes.iter_mut().zip(&buf.counts) {
        n.member_done(cx, name, &mut it, k);
    }
    Ok(())
}

/// For an item: as `member`.
fn element<'k, T: Serialize + ?Sized>(
    cx: Cx<'k>,
    nodes: &mut [Node<'k>],
    buf: &mut Buffers<'k>,
    value: &T,
) -> R<()> {
    buf.children.clear();
    buf.counts.clear();
    for n in nodes.iter_mut() {
        buf.counts.push(n.element(&mut buf.children));
    }
    drive(cx, &mut buf.children, value)?;
    let mut it = buf.children.drain(..);
    for (n, &k) in nodes.iter_mut().zip(&buf.counts) {
        n.element_done(&mut it, k);
    }
    Ok(())
}

/// The readers wanted for one item or member, and how many each reader
/// wanted; kept from one to the next, so as not to allocate for each.
#[derive(Default)]
struct Buffers<'k> {
    children: Vec<Node<'k>>,
    counts: Vec<usize>,
}

impl<'n, 'k> ser::Serializer for Drive<'n, 'k> {
    type Ok = ();
    type Error = Fail;
    type SerializeSeq = DriveSeq<'n, 'k>;
    type SerializeTuple = DriveSeq<'n, 'k>;
    type SerializeTupleStruct = DriveSeq<'n, 'k>;
    type SerializeTupleVariant = DriveVariant<'n, 'k>;
    type SerializeMap = DriveMap<'n, 'k>;
    type SerializeStruct = DriveStruct<'n, 'k>;
    type SerializeStructVariant = DriveVariant<'n, 'k>;

    fn serialize_bool(self, v: bool) -> R<()> {
        self.scalar(Scalar::Bool(v))
    }

    fn serialize_i8(self, v: i8) -> R<()> {
        self.num(Num::I(v.into()))
    }

    fn serialize_i16(self, v: i16) -> R<()> {
        self.num(Num::I(v.into()))
    }

    fn serialize_i32(self, v: i32) -> R<()> {
        self.num(Num::I(v.into()))
    }

    fn serialize_i64(self, v: i64) -> R<()> {
        self.num(Num::I(v.into()))
    }

    fn serialize_i128(self, v: i128) -> R<()> {
        self.num(Num::I(v))
    }

    fn serialize_u8(self, v: u8) -> R<()> {
        self.num(Num::I(v.into()))
    }

    fn serialize_u16(self, v: u16) -> R<()> {
        self.num(Num::I(v.into()))
    }

    fn serialize_u32(self, v: u32) -> R<()> {
        self.num(Num::I(v.into()))
    }

    fn serialize_u64(self, v: u64) -> R<()> {
        self.num(Num::I(v.into()))
    }

    fn serialize_u128(self, v: u128) -> R<()> {
        self.num(Num::U(v))
    }

    /// Widened exactly, as serde_json does: `0.1f32` is not `0.1f64`.
    fn serialize_f32(self, v: f32) -> R<()> {
        self.num(Num::F(v.into()))
    }

    fn serialize_f64(self, v: f64) -> R<()> {
        self.num(Num::F(v))
    }

    fn serialize_char(self, v: char) -> R<()> {
        self.scalar(Scalar::Str(v.encode_utf8(&mut [0; 4])))
    }

    fn serialize_str(self, v: &str) -> R<()> {
        self.scalar(Scalar::Str(v))
    }

    /// An array of integers, as serde_json writes bytes.
    fn serialize_bytes(self, v: &[u8]) -> R<()> {
        for n in self.nodes {
            n.bytes(self.cx, v);
        }
        Ok(())
    }

    fn serialize_none(self) -> R<()> {
        self.scalar(Scalar::Null)
    }

    fn serialize_some<T: Serialize + ?Sized>(self, value: &T) -> R<()> {
        value.serialize(self)
    }

    fn serialize_unit(self) -> R<()> {
        self.scalar(Scalar::Null)
    }

    fn serialize_unit_struct(self, _name: &'static str) -> R<()> {
        self.scalar(Scalar::Null)
    }

    fn serialize_unit_variant(
        self,
        _name: &'static str,
        _index: u32,
        variant: &'static str,
    ) -> R<()> {
        self.scalar(Scalar::Str(variant))
    }

    fn serialize_newtype_struct<T: Serialize + ?Sized>(
        self,
        _name: &'static str,
        value: &T,
    ) -> R<()> {
        value.serialize(self)
    }

    /// `{variant: value}`.
    fn serialize_newtype_variant<T: Serialize + ?Sized>(
        self,
        _name: &'static str,
        _index: u32,
        variant: &'static str,
        value: &T,
    ) -> R<()> {
        let cx = self.cx;
        for n in self.nodes.iter_mut() {
            n.begin_map(cx);
        }
        member(cx, self.nodes, &mut Buffers::default(), variant, value)?;
        for n in self.nodes.iter_mut() {
            n.end_map(cx);
        }
        Ok(())
    }

    fn serialize_seq(self, _len: Option<usize>) -> R<DriveSeq<'n, 'k>> {
        for n in self.nodes.iter_mut() {
            n.begin_seq(self.cx);
        }
        Ok(DriveSeq {
            cx: self.cx,
            nodes: self.nodes,
            buf: Buffers::default(),
        })
    }

    fn serialize_tuple(self, len: usize) -> R<DriveSeq<'n, 'k>> {
        self.serialize_seq(Some(len))
    }

    fn serialize_tuple_struct(self, _name: &'static str, len: usize) -> R<DriveSeq<'n, 'k>> {
        self.serialize_seq(Some(len))
    }

    /// `{variant: [items]}`.
    fn serialize_tuple_variant(
        self,
        _name: &'static str,
        _index: u32,
        variant: &'static str,
        _len: usize,
    ) -> R<DriveVariant<'n, 'k>> {
        DriveVariant::new(self, variant, Node::begin_seq)
    }

    /// A map, whose readers are told it has begun at its first key: unless
    /// that key is the name under which serde_json's `arbitrary_precision`
    /// feature reads a number from JSON text, as a map with one member
    /// holding its text.
    fn serialize_map(self, _len: Option<usize>) -> R<DriveMap<'n, 'k>> {
        Ok(DriveMap {
            cx: self.cx,
            nodes: self.nodes,
            buf: Buffers::default(),
            key: None,
            start: MapStart::Unbegun,
        })
    }

    fn serialize_struct(self, name: &'static str, _len: usize) -> R<DriveStruct<'n, 'k>> {
        if name == NUMBER_TOKEN {
            return Ok(DriveStruct::Number {
                drive: self,
                n: None,
            });
        }
        if name == RAW_TOKEN {
            return Err(<Fail as ser::Error>::custom(
                "raw JSON values are not supported",
            ));
        }
        for n in self.nodes.iter_mut() {
            n.begin_map(self.cx);
        }
        Ok(DriveStruct::Map(DriveMap {
            cx: self.cx,
            nodes: self.nodes,
            buf: Buffers::default(),
            key: None,
            start: MapStart::Begun,
        }))
    }

    /// `{variant: {fields}}`.
    fn serialize_struct_variant(
        self,
        _name: &'static str,
        _index: u32,
        variant: &'static str,
        _len: usize,
    ) -> R<DriveVariant<'n, 'k>> {
        DriveVariant::new(self, variant, Node::begin_map)
    }
}

/// An array's items, each serialized once into the readers that want it.
struct DriveSeq<'n, 'k> {
    cx: Cx<'k>,
    nodes: &'n mut [Node<'k>],
    buf: Buffers<'k>,
}

impl DriveSeq<'_, '_> {
    fn item<T: Serialize + ?Sized>(&mut self, value: &T) -> R<()> {
        element(self.cx, self.nodes, &mut self.buf, value)
    }

    fn finish(self) -> R<()> {
        for n in self.nodes {
            n.end_seq();
        }
        Ok(())
    }
}

impl ser::SerializeSeq for DriveSeq<'_, '_> {
    type Ok = ();
    type Error = Fail;

    fn serialize_element<T: Serialize + ?Sized>(&mut self, value: &T) -> R<()> {
        self.item(value)
    }

    fn end(self) -> R<()> {
        self.finish()
    }
}

impl ser::SerializeTuple for DriveSeq<'_, '_> {
    type Ok = ();
    type Error = Fail;

    fn serialize_element<T: Serialize + ?Sized>(&mut self, value: &T) -> R<()> {
        self.item(value)
    }

    fn end(self) -> R<()> {
        self.finish()
    }
}

impl ser::SerializeTupleStruct for DriveSeq<'_, '_> {
    type Ok = ();
    type Error = Fail;

    fn serialize_field<T: Serialize + ?Sized>(&mut self, value: &T) -> R<()> {
        self.item(value)
    }

    fn end(self) -> R<()> {
        self.finish()
    }
}

/// An object's members, each value serialized once into the readers that
/// want it.
struct DriveMap<'n, 'k> {
    cx: Cx<'k>,
    nodes: &'n mut [Node<'k>],
    buf: Buffers<'k>,
    /// A key written by itself, before its value (`serialize_key`).
    key: Option<String>,
    start: MapStart,
}

/// Whether a map's readers have been told it has begun.
enum MapStart {
    Begun,
    /// Not before its first key: see `Drive::serialize_map`.
    Unbegun,
    /// It is serde_json's arbitrary-precision number, read from its text
    /// once that has come.
    Number(Option<Num>),
}

impl DriveMap<'_, '_> {
    fn entry<T: Serialize + ?Sized>(&mut self, key: &str, value: &T) -> R<()> {
        match self.start {
            MapStart::Begun => {}
            MapStart::Unbegun if key == NUMBER_TOKEN => {
                self.start = MapStart::Number(number_of_text(self.cx, value)?);
                return Ok(());
            }
            MapStart::Unbegun => {
                for n in self.nodes.iter_mut() {
                    n.begin_map(self.cx);
                }
                self.start = MapStart::Begun;
            }
            MapStart::Number(_) => return Err(invalid_number()),
        }
        member(self.cx, self.nodes, &mut self.buf, key, value)
    }

    fn finish(self) -> R<()> {
        match self.start {
            MapStart::Begun => {}
            MapStart::Unbegun => {
                for n in self.nodes.iter_mut() {
                    n.begin_map(self.cx);
                }
            }
            MapStart::Number(n) => {
                let n = n.ok_or_else(invalid_number)?;
                return Drive {
                    cx: self.cx,
                    nodes: self.nodes,
                }
                .num(n);
            }
        }
        for n in self.nodes {
            n.end_map(self.cx);
        }
        Ok(())
    }
}

/// The number serde_json's arbitrary-precision number `value`, its text, is
/// as spec 2.7 maps JSON numbers, if it is one.
fn number_of_text<T: Serialize + ?Sized>(cx: Cx<'_>, value: &T) -> R<Option<Num>> {
    let mut text = [ProbeNode::node(true)];
    drive(cx, &mut text, value)?;
    let [Node::Probe(p)] = text else {
        unreachable!("a probe")
    };
    Ok(p.into_string().as_deref().and_then(json_number))
}

fn invalid_number() -> Fail {
    <Fail as ser::Error>::custom("an arbitrary-precision number is not valid")
}

impl ser::SerializeMap for DriveMap<'_, '_> {
    type Ok = ();
    type Error = Fail;

    fn serialize_key<T: Serialize + ?Sized>(&mut self, key: &T) -> R<()> {
        self.key = Some(with_key(key, |k| Ok(k.to_owned()))?);
        Ok(())
    }

    fn serialize_value<T: Serialize + ?Sized>(&mut self, value: &T) -> R<()> {
        let key = self.key.take().ok_or_else(|| {
            <Fail as ser::Error>::custom("a map value was written before its key")
        })?;
        self.entry(&key, value)
    }

    fn serialize_entry<K: Serialize + ?Sized, V: Serialize + ?Sized>(
        &mut self,
        key: &K,
        value: &V,
    ) -> R<()> {
        with_key(key, |k| self.entry(k, value))
    }

    fn end(self) -> R<()> {
        self.finish()
    }
}

/// A struct: an object, or serde_json's arbitrary-precision number.
enum DriveStruct<'n, 'k> {
    Map(DriveMap<'n, 'k>),
    Number {
        drive: Drive<'n, 'k>,
        n: Option<Num>,
    },
}

impl ser::SerializeStruct for DriveStruct<'_, '_> {
    type Ok = ();
    type Error = Fail;

    fn serialize_field<T: Serialize + ?Sized>(&mut self, key: &'static str, value: &T) -> R<()> {
        match self {
            DriveStruct::Map(m) => member(m.cx, m.nodes, &mut m.buf, key, value),
            DriveStruct::Number { drive: d, n } => {
                let text = number_of_text(d.cx, value)?;
                if key == NUMBER_TOKEN {
                    *n = text;
                }
                Ok(())
            }
        }
    }

    fn end(self) -> R<()> {
        match self {
            DriveStruct::Map(m) => m.finish(),
            DriveStruct::Number { drive, n } => drive.num(n.ok_or_else(invalid_number)?),
        }
    }
}

/// `{variant: …}`, a tuple or struct variant, whose value's items or fields
/// come one by one after it: they are given to the readers `nodes` want for
/// the member `variant`.
struct DriveVariant<'n, 'k> {
    cx: Cx<'k>,
    nodes: &'n mut [Node<'k>],
    variant: &'static str,
    /// The readers of the variant's value, and how many each node wanted.
    inner: Buffers<'k>,
    buf: Buffers<'k>,
}

impl<'n, 'k> DriveVariant<'n, 'k> {
    fn new(
        d: Drive<'n, 'k>,
        variant: &'static str,
        begin: fn(&mut Node<'k>, Cx<'k>),
    ) -> R<DriveVariant<'n, 'k>> {
        let cx = d.cx;
        let mut inner = Buffers::default();
        for n in d.nodes.iter_mut() {
            n.begin_map(cx);
            let k = n.member(cx, variant, &mut inner.children);
            inner.counts.push(k);
        }
        for c in &mut inner.children {
            begin(c, cx);
        }
        Ok(DriveVariant {
            cx,
            nodes: d.nodes,
            variant,
            inner,
            buf: Buffers::default(),
        })
    }

    fn finish(mut self, end: fn(&mut Node<'k>, Cx<'k>)) -> R<()> {
        let cx = self.cx;
        for c in &mut self.inner.children {
            end(c, cx);
        }
        let mut it = self.inner.children.drain(..);
        for (n, &k) in self.nodes.iter_mut().zip(&self.inner.counts) {
            n.member_done(cx, self.variant, &mut it, k);
        }
        drop(it);
        for n in self.nodes.iter_mut() {
            n.end_map(cx);
        }
        Ok(())
    }
}

impl ser::SerializeTupleVariant for DriveVariant<'_, '_> {
    type Ok = ();
    type Error = Fail;

    fn serialize_field<T: Serialize + ?Sized>(&mut self, value: &T) -> R<()> {
        element(self.cx, &mut self.inner.children, &mut self.buf, value)
    }

    fn end(self) -> R<()> {
        self.finish(|n, _| n.end_seq())
    }
}

impl ser::SerializeStructVariant for DriveVariant<'_, '_> {
    type Ok = ();
    type Error = Fail;

    fn serialize_field<T: Serialize + ?Sized>(&mut self, key: &'static str, value: &T) -> R<()> {
        member(self.cx, &mut self.inner.children, &mut self.buf, key, value)
    }

    fn end(self) -> R<()> {
        self.finish(Node::end_map)
    }
}

// --- Map keys --------------------------------------------------------------------

fn key_error() -> Fail {
    <Fail as ser::Error>::custom(
        "a map key must be a string, a boolean, an integer or a unit variant",
    )
}

/// Calls `f` with a map key's text, as serde_json writes a key: a string,
/// or the text of a boolean or an integer. Float keys, which serde_json
/// writes as text, are not accepted.
fn with_key<K: Serialize + ?Sized, O>(key: &K, f: impl FnOnce(&str) -> R<O>) -> R<O> {
    key.serialize(Key(f))
}

struct Key<F>(F);

impl<F> Key<F> {
    fn text<O>(self, s: &str) -> R<O>
    where
        F: FnOnce(&str) -> R<O>,
    {
        (self.0)(s)
    }
}

macro_rules! key_integers {
    ($($method:ident $t:ty),*) => {$(
        fn $method(self, v: $t) -> R<O> {
            self.text(&v.to_string())
        }
    )*};
}

impl<F: FnOnce(&str) -> R<O>, O> ser::Serializer for Key<F> {
    type Ok = O;
    type Error = Fail;
    type SerializeSeq = ser::Impossible<O, Fail>;
    type SerializeTuple = ser::Impossible<O, Fail>;
    type SerializeTupleStruct = ser::Impossible<O, Fail>;
    type SerializeTupleVariant = ser::Impossible<O, Fail>;
    type SerializeMap = ser::Impossible<O, Fail>;
    type SerializeStruct = ser::Impossible<O, Fail>;
    type SerializeStructVariant = ser::Impossible<O, Fail>;

    key_integers!(serialize_i8 i8, serialize_i16 i16, serialize_i32 i32, serialize_i64 i64,
        serialize_i128 i128, serialize_u8 u8, serialize_u16 u16, serialize_u32 u32,
        serialize_u64 u64, serialize_u128 u128);

    fn serialize_bool(self, v: bool) -> R<O> {
        self.text(if v { "true" } else { "false" })
    }

    fn serialize_f32(self, _v: f32) -> R<O> {
        Err(key_error())
    }

    fn serialize_f64(self, _v: f64) -> R<O> {
        Err(key_error())
    }

    fn serialize_char(self, v: char) -> R<O> {
        self.text(v.encode_utf8(&mut [0; 4]))
    }

    fn serialize_str(self, v: &str) -> R<O> {
        self.text(v)
    }

    fn serialize_bytes(self, _v: &[u8]) -> R<O> {
        Err(key_error())
    }

    fn serialize_none(self) -> R<O> {
        Err(key_error())
    }

    fn serialize_some<T: Serialize + ?Sized>(self, _value: &T) -> R<O> {
        Err(key_error())
    }

    fn serialize_unit(self) -> R<O> {
        Err(key_error())
    }

    fn serialize_unit_struct(self, _name: &'static str) -> R<O> {
        Err(key_error())
    }

    fn serialize_unit_variant(
        self,
        _name: &'static str,
        _index: u32,
        variant: &'static str,
    ) -> R<O> {
        self.text(variant)
    }

    fn serialize_newtype_struct<T: Serialize + ?Sized>(
        self,
        _name: &'static str,
        value: &T,
    ) -> R<O> {
        value.serialize(self)
    }

    fn serialize_newtype_variant<T: Serialize + ?Sized>(
        self,
        _name: &'static str,
        _index: u32,
        _variant: &'static str,
        _value: &T,
    ) -> R<O> {
        Err(key_error())
    }

    fn serialize_seq(self, _len: Option<usize>) -> R<Self::SerializeSeq> {
        Err(key_error())
    }

    fn serialize_tuple(self, _len: usize) -> R<Self::SerializeTuple> {
        Err(key_error())
    }

    fn serialize_tuple_struct(
        self,
        _name: &'static str,
        _len: usize,
    ) -> R<Self::SerializeTupleStruct> {
        Err(key_error())
    }

    fn serialize_tuple_variant(
        self,
        _name: &'static str,
        _index: u32,
        _variant: &'static str,
        _len: usize,
    ) -> R<Self::SerializeTupleVariant> {
        Err(key_error())
    }

    fn serialize_map(self, _len: Option<usize>) -> R<Self::SerializeMap> {
        Err(key_error())
    }

    fn serialize_struct(self, _name: &'static str, _len: usize) -> R<Self::SerializeStruct> {
        Err(key_error())
    }

    fn serialize_struct_variant(
        self,
        _name: &'static str,
        _index: u32,
        _variant: &'static str,
        _len: usize,
    ) -> R<Self::SerializeStructVariant> {
        Err(key_error())
    }
}
