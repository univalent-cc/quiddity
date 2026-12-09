//! Checks the encoder and digests against `test-vectors/quiddity-v1.json`,
//! at the root of the repository, outside this crate.
//!
//! The vectors are not part of the published crate. In a published crate
//! (recognized by the `.cargo_vcs_info.json` that `cargo package` adds),
//! these tests skip; anywhere else, a missing vectors file is a failure.

use std::string::{String, ToString};
use std::vec::Vec;
use std::{format, vec};

use serde_json::Value as Json;

use crate::{Digest, Digest64, Digest128, Encoder, Quiddity, QuiddityExt};

use std::path::Path;

/// A data-model value, parsed from the vectors' typed notation.
#[derive(Debug)]
enum Value {
    Null,
    Bool(bool),
    /// Two's-complement big-endian bytes, any length.
    Int(Vec<u8>),
    Float(f64),
    String(String),
    /// Text that may contain surrogates.
    CodePoints(Vec<u32>),
    Bytes(Vec<u8>),
    List(Vec<Value>),
    Set(Vec<Value>),
    Map(Vec<(Value, Value)>),
}

impl Quiddity for Value {
    fn encode(&self, e: &mut Encoder) {
        match self {
            Value::Null => e.null(),
            Value::Bool(b) => e.bool(*b),
            Value::Int(bytes) => e.int_twos_complement(bytes),
            Value::Float(x) => e.float(*x),
            Value::String(s) => e.str(s),
            Value::CodePoints(cps) => e.utf16(cps.iter().flat_map(|&cp| utf16_units(cp))),
            Value::Bytes(b) => e.bytes(b),
            Value::List(items) => {
                let mut l = e.list();
                for item in items {
                    l.item(item);
                }
            }
            Value::Set(members) => {
                let mut s = e.set();
                for member in members {
                    s.member(member);
                }
            }
            Value::Map(entries) => {
                let mut m = e.map();
                for (k, v) in entries {
                    m.entry(k, v);
                }
            }
        }
    }
}

fn parse(json: &Json) -> Value {
    let obj = json.as_object().expect("a value is an object");
    assert_eq!(obj.len(), 1, "a value has one key: {json}");
    let (kind, v) = obj.iter().next().unwrap();
    match kind.as_str() {
        "null" => Value::Null,
        "bool" => Value::Bool(v.as_bool().unwrap()),
        "int" => Value::Int(decimal_to_twos_complement(v.as_str().unwrap())),
        "float" => {
            let bits = u64::from_str_radix(v.as_str().unwrap(), 16).unwrap();
            Value::Float(f64::from_bits(bits))
        }
        "string" => Value::String(v.as_str().unwrap().to_string()),
        "code_points" => Value::CodePoints(
            v.as_array()
                .unwrap()
                .iter()
                .map(|cp| cp.as_u64().unwrap() as u32)
                .collect(),
        ),
        "bytes" => Value::Bytes(from_hex(v.as_str().unwrap())),
        "list" => Value::List(v.as_array().unwrap().iter().map(parse).collect()),
        "set" => Value::Set(v.as_array().unwrap().iter().map(parse).collect()),
        "map" => Value::Map(
            v.as_array()
                .unwrap()
                .iter()
                .map(|pair| (parse(&pair[0]), parse(&pair[1])))
                .collect(),
        ),
        other => panic!("unknown kind {other:?}"),
    }
}

/// A code point as UTF-16 code units: a surrogate as itself, so that
/// surrogates given separately can still form a pair.
fn utf16_units(cp: u32) -> Vec<u16> {
    match char::from_u32(cp) {
        Some(c) => c.encode_utf16(&mut [0; 2]).to_vec(),
        None => vec![cp as u16],
    }
}

/// A decimal integer of any size as two's-complement big-endian bytes.
fn decimal_to_twos_complement(s: &str) -> Vec<u8> {
    let (negative, digits) = match s.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, s),
    };
    // Magnitude, big-endian, with a leading zero byte for the sign.
    let mut bytes = vec![0u8];
    for d in digits.bytes() {
        let mut carry = u32::from(d - b'0');
        for b in bytes.iter_mut().rev() {
            let x = u32::from(*b) * 10 + carry;
            *b = x as u8;
            carry = x >> 8;
        }
        while carry > 0 {
            bytes.insert(0, carry as u8);
            carry >>= 8;
        }
        if bytes[0] & 0x80 != 0 {
            bytes.insert(0, 0);
        }
    }
    if negative {
        crate::number::negate(&mut bytes);
    }
    bytes
}

fn from_hex(s: &str) -> Vec<u8> {
    (0..s.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&s[i..i + 2], 16).unwrap())
        .collect()
}

fn to_hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn encoding(v: &Value) -> Vec<u8> {
    let mut e = Encoder::buffer(Vec::new());
    v.encode(&mut e);
    e.into_buffer()
}

/// The vectors, or `None` in a published crate, which does not include them.
fn vectors() -> Option<Json> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let path = root.join("../test-vectors/quiddity-v1.json");
    match std::fs::read_to_string(&path) {
        Ok(text) => Some(serde_json::from_str(&text).expect("the vectors file is valid JSON")),
        Err(_) if root.join(".cargo_vcs_info.json").exists() => {
            std::eprintln!("skipped: the test vectors are not part of the published crate");
            None
        }
        Err(err) => panic!("cannot read {}: {err}", path.display()),
    }
}

fn str_of<'a>(case: &'a Json, key: &str) -> &'a str {
    case[key]
        .as_str()
        .unwrap_or_else(|| panic!("{key} missing in {case}"))
}

#[test]
fn values() {
    let Some(vectors) = vectors() else { return };
    let cases = vectors["values"].as_array().unwrap();
    assert!(cases.len() > 50);
    for case in cases {
        let name = str_of(case, "name");
        let value = parse(&case["value"]);
        assert_eq!(
            to_hex(&encoding(&value)),
            str_of(case, "encoding"),
            "encoding of {name}"
        );
        let digest = value.quiddity();
        assert_eq!(
            digest.to_string(),
            str_of(case, "digest"),
            "digest of {name}"
        );
        assert_eq!(
            digest.mini().to_string(),
            str_of(case, "digest128"),
            "digest128 of {name}"
        );
        assert_eq!(
            digest.micro().to_string(),
            str_of(case, "digest64"),
            "digest64 of {name}"
        );
    }
}

/// Every integer of the `values` cases as a `num_bigint::BigInt`, and, if
/// it is not negative, a `BigUint`, digests as the case says.
#[cfg(feature = "num-bigint")]
#[test]
fn values_as_big_integers() {
    let Some(vectors) = vectors() else { return };
    let mut checked = 0;
    for case in vectors["values"].as_array().unwrap() {
        let Some(text) = case["value"]["int"].as_str() else {
            continue;
        };
        let name = str_of(case, "name");
        let big: num_bigint::BigInt = text.parse().unwrap();
        assert_eq!(big.quiddity().to_string(), str_of(case, "digest"), "{name}");
        if let Some(unsigned) = big.to_biguint() {
            assert_eq!(
                unsigned.quiddity().to_string(),
                str_of(case, "digest"),
                "{name}"
            );
        }
        checked += 1;
    }
    assert!(checked > 10);
}

#[test]
fn domains() {
    let Some(vectors) = vectors() else { return };
    for case in vectors["domains"].as_array().unwrap() {
        let name = str_of(case, "name");
        let structural = parse(&case["value"]).quiddity();
        assert_eq!(structural.to_string(), str_of(case, "structural"), "{name}");
        let digest = structural.in_domain(str_of(case, "label"));
        assert_eq!(digest.to_string(), str_of(case, "digest"), "{name}");
        assert_eq!(
            digest.mini().to_string(),
            str_of(case, "digest128"),
            "{name}"
        );
        assert_eq!(
            digest.micro().to_string(),
            str_of(case, "digest64"),
            "{name}"
        );
    }
}

/// JSON texts, mapped by spec 2.7, read into a `serde_json::Value` and
/// digested through its `Quiddity` impl.
///
/// Cases tagged `multiset` are skipped: a `Value` holds one value per member
/// name, so it cannot represent an object with a repeated member name (spec
/// 2.1), and it has already dropped a member before quiddity sees it. Those
/// cases are checked by `json_streamed`, which reads the text with no
/// intermediate value.
///
/// Cases tagged `beyond-binary64` are skipped: serde_json refuses a number
/// beyond the largest finite `f64` ("number out of range") unless its
/// `arbitrary_precision` feature is on, which these tests do not enable.
#[cfg(feature = "serde_json")]
#[test]
fn json() {
    let Some(vectors) = vectors() else { return };
    for case in vectors["json"].as_array().unwrap() {
        if tagged(case, "multiset") || tagged(case, "beyond-binary64") {
            continue;
        }
        let text = str_of(case, "text");
        let value: Json = serde_json::from_str(text).expect("valid JSON");
        assert_eq!(
            value.quiddity().to_string(),
            str_of(case, "digest"),
            "{text}"
        );
    }
}

/// Whether a vector case carries `tag` (see `test-vectors/generate.py`).
#[cfg(any(feature = "serde_json", feature = "serde"))]
fn tagged(case: &Json, tag: &str) -> bool {
    case["tags"]
        .as_array()
        .is_some_and(|tags| tags.iter().any(|t| t == tag))
}

/// JSON texts streamed through serde into `quiddity::serde`, with no
/// intermediate value: a repeated member name keeps every member (spec 2.1).
/// Cases tagged `beyond-binary64` are skipped, as in `json`: serde_json
/// refuses those numbers.
#[cfg(feature = "serde")]
#[test]
fn json_streamed() {
    struct Text<'a>(&'a str);
    impl serde::Serialize for Text<'_> {
        fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
            let mut de = serde_json::Deserializer::from_str(self.0);
            serde_transcode::transcode(&mut de, s)
        }
    }
    let Some(vectors) = vectors() else { return };
    for case in vectors["json"].as_array().unwrap() {
        if tagged(case, "beyond-binary64") {
            continue;
        }
        let text = str_of(case, "text");
        let digest = crate::serde::digest(&Text(text)).expect("valid JSON");
        assert_eq!(digest.to_string(), str_of(case, "digest"), "{text}");
    }
}

#[test]
fn text_forms() {
    let Some(vectors) = vectors() else { return };
    for case in vectors["text_forms"].as_array().unwrap() {
        let text = str_of(case, "text");
        let valid = case["valid"].as_bool().unwrap();
        let parsed = [
            text.parse::<Digest>().map(|d| d.to_string()),
            text.parse::<Digest128>().map(|d| d.to_string()),
            text.parse::<Digest64>().map(|d| d.to_string()),
        ];
        let accepted: Vec<&String> = parsed.iter().filter_map(|r| r.as_ref().ok()).collect();
        if valid {
            assert_eq!(accepted.len(), 1, "{text} parses as exactly one size");
            assert_eq!(
                *accepted[0],
                text.to_ascii_lowercase(),
                "{text} round-trips"
            );
        } else {
            assert!(accepted.is_empty(), "{text} is rejected");
        }
    }
}

/// An identity's JSON form, through its `Serialize` impl.
#[cfg(feature = "identity")]
fn to_json(id: &crate::identity::Identity) -> serde_json::Value {
    serde_json::to_value(id).unwrap()
}

/// An identity from its JSON form, through its `Deserialize` impl.
#[cfg(feature = "identity")]
fn from_json(doc: &serde_json::Value) -> Result<crate::identity::Identity, serde_json::Error> {
    serde_json::from_value(doc.clone())
}

/// Identities (spec 5): each identity's digest, which is computed with
/// `Identity`'s `Quiddity` impl (spec 5.10), and each source value's
/// encoding, digest or error.
///
/// The "custom_types" section is not read: its sources contain values of
/// types with their own identities, and a dynamic identity reads a Rust
/// value through serde, which does not carry the value's type (see
/// test-vectors/generate.py).
#[cfg(feature = "identity")]
#[test]
fn identities() {
    let Some(vectors) = vectors() else { return };
    let cases = vectors["identities"].as_array().unwrap();
    assert!(cases.len() > 20);
    for case in cases {
        let name = str_of(case, "name");
        let identity = from_json(&case["identity"]).unwrap_or_else(|e| panic!("{name}: {e}"));
        assert_eq!(
            identity.quiddity().to_string(),
            str_of(case, "identity_digest"),
            "identity digest of {name}"
        );
        let reloaded = from_json(&to_json(&identity)).unwrap();
        assert_eq!(reloaded, identity, "{name} round-trips");
        for c in case["cases"].as_array().unwrap() {
            let source = &c["source"];
            match identity.digest(source) {
                Ok(digest) => {
                    assert!(c.get("error").is_none(), "{name}: {source} must fail");
                    assert_eq!(
                        to_hex(&identity.encoding(source).unwrap()),
                        str_of(c, "encoding"),
                        "{name}: encoding of {source}"
                    );
                    assert_eq!(digest.to_string(), str_of(c, "digest"), "{name}: {source}");
                }
                Err(e) => assert!(c.get("error").is_some(), "{name}: {source} failed: {e}"),
            }
        }
    }
}

#[cfg(feature = "identity")]
#[test]
fn invalid_identities() {
    let Some(vectors) = vectors() else { return };
    for case in vectors["invalid_identities"].as_array().unwrap() {
        assert!(
            from_json(&case["identity"]).is_err(),
            "{} must be rejected",
            str_of(case, "name")
        );
    }
}

#[cfg(feature = "identity")]
#[test]
fn same_identity() {
    let Some(vectors) = vectors() else { return };
    for case in vectors["same_identity"].as_array().unwrap() {
        for json in case["identities"].as_array().unwrap() {
            let identity = from_json(json).unwrap();
            assert_eq!(
                identity.quiddity().to_string(),
                str_of(case, "identity_digest"),
                "{}",
                str_of(case, "name")
            );
        }
    }
}

/// The identity of identities (spec Appendix C), under itself: its digest
/// computed with `Identity`'s `Quiddity` impl equals its digest computed by
/// applying it, as an identity, to itself.
#[cfg(feature = "identity")]
#[test]
fn identity_of_identities() {
    use crate::identity::Identity;
    let Some(vectors) = vectors() else { return };
    let case = &vectors["identity_of_identities"];
    let meta = from_json(&case["identity"]).unwrap();
    let expected = str_of(case, "identity_digest");
    assert_eq!(meta.quiddity().to_string(), expected, "derived");
    assert_eq!(
        meta.digest(&meta).unwrap().to_string(),
        expected,
        "applied to itself"
    );
    // The identity exported from the `Identity` type (spec 6.8) agrees.
    let exported = <Identity as crate::Quiddity>::construct_identity().unwrap();
    assert_eq!(exported, meta, "exported is Appendix C");
    assert_eq!(
        exported.digest(&meta).unwrap().to_string(),
        expected,
        "exported"
    );
    // And for every identity in the vectors.
    for c in vectors["identities"].as_array().unwrap() {
        let identity = from_json(&c["identity"]).unwrap();
        for m in [&meta, &exported] {
            assert_eq!(
                m.digest(&identity).unwrap(),
                identity.quiddity(),
                "{}",
                str_of(c, "name")
            );
        }
    }
}

/// A value of one of Rust's types, with its encoding and digest.
type Made = (&'static str, Vec<u8>, Digest);

fn made<T: Quiddity + ?Sized>(type_name: &'static str, v: &T) -> Made {
    let mut e = Encoder::buffer(Vec::new());
    v.encode(&mut e);
    (type_name, e.into_buffer(), v.quiddity())
}

fn number(of: &Json, key: &str) -> i64 {
    of[key]
        .as_i64()
        .unwrap_or_else(|| panic!("{key} missing in {of}"))
}

fn ipv4(of: &Json) -> core::net::Ipv4Addr {
    let o: Vec<u8> = of["octets"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x.as_u64().unwrap() as u8)
        .collect();
    core::net::Ipv4Addr::new(o[0], o[1], o[2], o[3])
}

fn ipv6(of: &Json) -> core::net::Ipv6Addr {
    let s: Vec<u16> = of["segments"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x.as_u64().unwrap() as u16)
        .collect();
    core::net::Ipv6Addr::from(<[u16; 8]>::try_from(s).unwrap())
}

/// The `types` cases (spec 2.8) as values of each of Rust's own types that
/// holds such values, or why there is none: Rust has no such type, or it
/// needs a feature (an optional dependency) that this build does not have.
fn native(t: &str, of: &Json) -> Result<Vec<Made>, &'static str> {
    use core::net::{IpAddr, SocketAddr, SocketAddrV4, SocketAddrV6};
    Ok(match t {
        "digest" => {
            let b = from_hex(str_of(of, "hex"));
            match b.len() {
                32 => vec![made(
                    "Digest",
                    &Digest::from(<[u8; 32]>::try_from(b).unwrap()),
                )],
                16 => vec![made(
                    "Digest128",
                    &Digest128::from(<[u8; 16]>::try_from(b).unwrap()),
                )],
                _ => vec![made(
                    "Digest64",
                    &Digest64::from(<[u8; 8]>::try_from(b).unwrap()),
                )],
            }
        }
        "ipv4" => {
            let a = ipv4(of);
            vec![made("Ipv4Addr", &a), made("IpAddr", &IpAddr::V4(a))]
        }
        "ipv6" => {
            let a = ipv6(of);
            vec![made("Ipv6Addr", &a), made("IpAddr", &IpAddr::V6(a))]
        }
        "socket_v4" => {
            let a = SocketAddrV4::new(ipv4(of), number(of, "port") as u16);
            vec![
                made("SocketAddrV4", &a),
                made("SocketAddr", &SocketAddr::V4(a)),
            ]
        }
        "socket_v6" => {
            let a = SocketAddrV6::new(
                ipv6(of),
                number(of, "port") as u16,
                number(of, "flowinfo") as u32,
                number(of, "scope_id") as u32,
            );
            vec![
                made("SocketAddrV6", &a),
                made("SocketAddr", &SocketAddr::V6(a)),
            ]
        }
        #[cfg(all(feature = "std", unix))]
        "path" => {
            use std::os::unix::ffi::OsStrExt;
            let bytes = from_hex(str_of(of, "unix"));
            let os = std::ffi::OsStr::from_bytes(&bytes);
            vec![
                made("OsStr", os),
                made("OsString", &os.to_os_string()),
                made("Path", std::path::Path::new(os)),
                made("PathBuf", &std::path::PathBuf::from(os)),
            ]
        }
        #[cfg(not(all(feature = "std", unix)))]
        "path" => return Err("a path from a Unix path's bytes needs the std feature, on Unix"),
        #[cfg(feature = "chrono")]
        "date" => {
            let (y, m, d) = (number(of, "year"), number(of, "month"), number(of, "day"));
            let date = chrono::NaiveDate::from_ymd_opt(y as i32, m as u32, d as u32).unwrap();
            vec![made("chrono::NaiveDate", &date)]
        }
        #[cfg(not(feature = "chrono"))]
        "date" => {
            return Err("Rust's dates are chrono's, an optional dependency: the chrono feature");
        }
        #[cfg(feature = "uuid")]
        "uuid" => {
            let b = from_hex(str_of(of, "hex"));
            let u = uuid::Uuid::from_bytes(<[u8; 16]>::try_from(b).unwrap());
            vec![made("uuid::Uuid", &u)]
        }
        #[cfg(not(feature = "uuid"))]
        "uuid" => {
            return Err(
                "Rust's UUIDs are the uuid crate's, an optional dependency: the uuid feature",
            );
        }
        #[cfg(feature = "rust_decimal")]
        "decimal" => {
            let coefficient: i128 = str_of(of, "coefficient").parse().unwrap();
            let scale = u32::try_from(-number(of, "exponent")).unwrap();
            let mut d = rust_decimal::Decimal::from_i128_with_scale(coefficient, scale);
            d.set_sign_negative(number(of, "sign") == 1);
            vec![made("rust_decimal::Decimal", &d)]
        }
        #[cfg(not(feature = "rust_decimal"))]
        "decimal" => {
            return Err(
                "Rust's decimals are rust_decimal's, an optional dependency: the rust_decimal feature",
            );
        }
        "year_month" => return Err("Rust has no type for a year and month, nor has chrono"),
        "month_day" => return Err("Rust has no type for a month and day, nor has chrono"),
        _ => panic!("a type this test does not know: {t}"),
    })
}

/// The tags of the `types` cases whose values Rust's types cannot hold (see
/// test-vectors/generate.py), and a check that they cannot: if a type comes
/// to hold such a value, the check fails, and the case must be run.
#[cfg_attr(not(feature = "rust_decimal"), allow(unused_variables))]
fn rust_types_cannot(tag: &str, of: &Json) -> bool {
    match tag {
        // Its scale is never negative: a positive exponent is lost.
        #[cfg(feature = "rust_decimal")]
        "decimal-positive-exponent" => {
            let text = format!("{}E{}", str_of(of, "coefficient"), number(of, "exponent"));
            let d = rust_decimal::Decimal::from_scientific(&text).unwrap();
            assert_eq!(d.scale(), 0, "{text}");
            true
        }
        #[cfg(feature = "rust_decimal")]
        "decimal-infinity-or-nan" => {
            let text = str_of(of, "special");
            assert!(text.parse::<rust_decimal::Decimal>().is_err(), "{text}");
            true
        }
        // `Ipv6Addr` and `IpAddr` have no zone: one does not parse.
        "ip-zone" => {
            let text = format!("{}%{}", ipv6(of), str_of(of, "zone"));
            assert!(text.parse::<core::net::Ipv6Addr>().is_err(), "{text}");
            assert!(text.parse::<core::net::IpAddr>().is_err(), "{text}");
            true
        }
        _ => false,
    }
}

#[test]
fn types() {
    let Some(vectors) = vectors() else { return };
    for case in vectors["types"].as_array().unwrap() {
        let name = str_of(case, "name");
        let of = &case["of"];
        let tags = case["tags"].as_array().map(Vec::as_slice).unwrap_or(&[]);
        let cannot: Vec<bool> = tags
            .iter()
            .map(|t| rust_types_cannot(t.as_str().unwrap(), of))
            .collect();
        if cannot.contains(&true) {
            continue;
        }
        let Ok(values) = native(str_of(case, "type"), of) else {
            continue;
        };
        for (type_name, encoding, digest) in values {
            assert_eq!(
                to_hex(&encoding),
                str_of(case, "encoding"),
                "{name}, as a {type_name}"
            );
            assert_eq!(
                digest.to_string(),
                str_of(case, "digest"),
                "{name}, as a {type_name}"
            );
            assert_eq!(digest.mini().to_string(), str_of(case, "digest128"));
            assert_eq!(digest.micro().to_string(), str_of(case, "digest64"));
        }
    }
}
