//! Exported identities (spec 6.8): a value's derived digest equals the
//! digest of its serde JSON form under its type's exported identity; and
//! the enum tagging styles (spec 6.4) match serde's.

#![cfg(all(
    feature = "std",
    feature = "identity",
    feature = "derive",
    feature = "serde"
))]

use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::net::IpAddr;
use std::path::PathBuf;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use quiddity::identity::Identity;
use quiddity::{IdentityMarker, Primary, Quiddity, QuiddityExt};
use serde::Serialize;

/// An identity's JSON form, through its `Serialize` impl.
fn to_json(id: &Identity) -> serde_json::Value {
    serde_json::to_value(id).unwrap()
}

#[derive(IdentityMarker)]
pub struct Meaning;

/// The derived digest under `I` equals the digest of the serde JSON form
/// under the exported identity, and the serde bridge agrees.
fn check<T, I>(value: &T)
where
    T: Quiddity<I> + Serialize,
    I: IdentityMarker,
{
    let identity = <T as Quiddity<I>>::construct_identity().unwrap_or_else(|e| panic!("{e}"));
    let json = serde_json::to_value(value).unwrap();
    let dynamic = identity
        .digest(&json)
        .unwrap_or_else(|e| panic!("{e}\n{json}\n{}", to_json(&identity)));
    assert_eq!(
        value.quiddity_as::<I>(),
        dynamic,
        "\n{json}\n{:#}",
        to_json(&identity)
    );
    // Digested directly, without the `Value`, the same.
    assert_eq!(identity.digest(value).unwrap(), dynamic);
}

#[derive(Serialize, Quiddity)]
#[serde(rename_all = "camelCase")]
#[quiddity(
    identities(Meaning),
    rename_all = "camelCase",
    domain = "example.question"
)]
struct Question {
    brief: String,
    rows: Vec<Row>,
    #[serde(skip_serializing_if = "Option::is_none")]
    #[quiddity(omit_none)]
    note: Option<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    #[quiddity(omit_empty)]
    attachments: Vec<String>,
    #[quiddity(encode_as = set)]
    tags: Vec<String>,
    labels: BTreeSet<String>,
    asked_at: SystemTime,
    timeout: Duration,
    weights: BTreeMap<u32, f64>,
    shape: Shape,
    #[quiddity(skip(Meaning))]
    priority: u8,
    #[quiddity(identity = Meaning)]
    parent: Option<Box<Question>>,
}

#[derive(Serialize, Quiddity)]
#[quiddity(identities(Meaning))]
struct Row {
    label: String,
    value: f64,
    pair: (u8, String),
    #[quiddity(skip(Meaning))]
    host: IpAddr,
    path: PathBuf,
}

#[derive(Serialize, Quiddity)]
#[serde(rename_all = "snake_case")]
#[quiddity(identities(Meaning), rename_all = "snake_case")]
enum Shape {
    Empty,
    Circle(f64),
    Rect(u32, u32),
    Poly { sides: u8, closed: bool },
}

fn question(parent: Option<Box<Question>>) -> Question {
    Question {
        brief: "b".into(),
        rows: vec![Row {
            label: "x".into(),
            value: 1.5,
            pair: (1, "a".into()),
            host: "192.0.2.1".parse().unwrap(),
            path: "a/b".into(),
        }],
        note: None,
        attachments: vec![],
        tags: vec!["b".into(), "a".into()],
        labels: BTreeSet::from(["l".into()]),
        asked_at: UNIX_EPOCH + Duration::new(1_704_067_200, 5),
        timeout: Duration::from_millis(1500),
        weights: BTreeMap::from([(2, 0.5), (10, 1.0)]),
        shape: Shape::Poly {
            sides: 3,
            closed: true,
        },
        priority: 1,
        parent,
    }
}

#[test]
fn derived_structs() {
    let q = question(None);
    check::<_, Primary>(&q);
    check::<_, Meaning>(&q);
    let mut q = question(Some(Box::new(question(None))));
    q.note = Some("n".into());
    q.attachments = vec!["f".into()];
    q.shape = Shape::Rect(1, 2);
    check::<_, Primary>(&q);
    check::<_, Meaning>(&q);
    for shape in [Shape::Empty, Shape::Circle(0.5)] {
        check::<_, Primary>(&shape);
    }
}

#[test]
fn exported_json_form() {
    let id = <Question as Quiddity>::construct_identity().unwrap();
    assert_eq!(id.domain(), Some("example.question"));
    let doc = to_json(&id);
    let defs = doc["definitions"].as_object().unwrap();
    // One definition per type and identity reached.
    let mut names: Vec<&str> = defs.keys().map(String::as_str).collect();
    names.sort();
    // Field values are under their types' primary identity unless the field
    // says otherwise, as `parent` does.
    assert_eq!(names, ["Question", "Question/meaning", "Row", "Shape"]);
    assert_eq!(doc["root"], serde_json::json!({"ref": "Question"}));
    let fields = &defs["Question"]["object"]["fields"];
    assert_eq!(
        fields["askedAt"]["kind"],
        serde_json::json!({"instant": {}})
    );
    assert_eq!(fields["tags"]["kind"], serde_json::json!({"set": "string"}));
    assert_eq!(
        fields["weights"]["kind"],
        serde_json::json!({"map": {"key": "integer", "value": "number"}})
    );
    assert!(
        defs["Question/meaning"]["object"]["fields"]
            .get("priority")
            .is_none()
    );
}

#[derive(Serialize, Quiddity)]
#[serde(tag = "type")]
#[quiddity(tag = "type")]
enum Internal {
    Empty,
    Rect { w: u32, h: u32 },
}

#[derive(Serialize, Quiddity)]
#[serde(tag = "t", content = "c")]
#[quiddity(tag = "t", content = "c")]
enum Adjacent {
    Empty,
    Circle(f64),
    Rect(u32, u32),
    Poly { sides: u8 },
}

#[derive(Serialize, Quiddity)]
#[serde(untagged)]
#[quiddity(untagged)]
enum Untagged {
    Nothing,
    Id(u64),
    Name(String),
    Point { x: i32, y: i32 },
    Pair(bool, bool),
}

#[test]
fn tagging_styles() {
    let internal = [Internal::Empty, Internal::Rect { w: 1, h: 2 }];
    let adjacent = [
        Adjacent::Empty,
        Adjacent::Circle(1.5),
        Adjacent::Rect(1, 2),
        Adjacent::Poly { sides: 3 },
    ];
    let untagged = [
        Untagged::Nothing,
        Untagged::Id(5),
        Untagged::Name("5".into()),
        Untagged::Point { x: 1, y: -1 },
        Untagged::Pair(true, false),
    ];
    for v in &internal {
        check::<_, Primary>(v);
        assert_eq!(quiddity::serde::digest(v).unwrap(), v.quiddity());
    }
    for v in &adjacent {
        check::<_, Primary>(v);
        assert_eq!(quiddity::serde::digest(v).unwrap(), v.quiddity());
    }
    for v in &untagged {
        check::<_, Primary>(v);
        assert_eq!(quiddity::serde::digest(v).unwrap(), v.quiddity());
    }
    // `5` and `"5"` stay apart.
    assert_ne!(
        Untagged::Id(5).quiddity(),
        Untagged::Name("5".into()).quiddity()
    );
}

/// Objects told apart by their keys (spec 5.7), as in a TypeScript union
/// `{x, y} | {w, h} | {r, label?} | string`.
#[derive(Serialize, Quiddity)]
#[serde(untagged)]
#[quiddity(untagged)]
enum Figure {
    Point { x: i32, y: i32 },
    Rect(Rect),
    Circle { r: f64, label: Option<String> },
    Named(String),
}

#[derive(Serialize, Quiddity)]
struct Rect {
    w: u32,
    h: u32,
}

#[test]
fn objects_by_keys() {
    let figures = [
        Figure::Point { x: 1, y: 2 },
        Figure::Rect(Rect { w: 3, h: 4 }),
        Figure::Circle {
            r: 0.5,
            label: None,
        },
        Figure::Circle {
            r: 0.5,
            label: Some("c".into()),
        },
        Figure::Named("n".into()),
    ];
    for v in &figures {
        check::<_, Primary>(v);
        assert_eq!(quiddity::serde::digest(v).unwrap(), v.quiddity());
    }
}

/// Two objects that one object could fit: `{w, h}` fits both, since `h` is
/// optional in `Square`. The syntax does not show it.
#[derive(Quiddity)]
#[quiddity(untagged)]
#[allow(dead_code)]
enum Overlapping {
    Rect(Rect),
    Square { w: u32, h: Option<u32> },
}

/// Variants whose values coincide merge in the exported union, as they
/// already share digests: `Small(5)` and `Large(5)` are both the integer 5.
#[derive(Serialize, Quiddity)]
#[serde(untagged)]
#[quiddity(untagged)]
enum Widths {
    Small(u8),
    Large(u64),
}

#[derive(Quiddity)]
struct Custom {
    #[quiddity(with = write_raw)]
    raw: [u8; 2],
}

fn write_raw(v: &[u8; 2], e: &mut quiddity::Encoder) {
    e.bytes(v);
}

#[derive(Quiddity)]
#[quiddity(encode_as = display)]
struct Shown(u8);

impl std::fmt::Display for Shown {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        self.0.fmt(f)
    }
}

#[derive(Quiddity)]
struct Keyed {
    by_row: BTreeMap<Vec<u8>, u8>,
}

#[derive(Quiddity)]
struct Outer {
    name: String,
    items: Vec<Custom>,
}

#[derive(Quiddity)]
#[allow(dead_code)]
enum Choice {
    Plain(u8),
    Fancy { inner: Outer },
}

#[derive(Quiddity)]
struct Pair(u8, Result<u8, std::convert::Infallible>);

/// Export errors name where the problem is: the exported type, then the
/// fields and variants leading to it.
#[test]
fn export_error_paths() {
    let e = <Custom as Quiddity>::construct_identity().unwrap_err();
    assert_eq!(e.path, "Custom.raw");
    let e = <Outer as Quiddity>::construct_identity().unwrap_err();
    assert_eq!(e.path, "Outer.items.raw");
    assert!(
        e.to_string()
            .starts_with("cannot export an identity: at Outer.items.raw: "),
        "{e}"
    );
    let e = <Choice as Quiddity>::construct_identity().unwrap_err();
    assert_eq!(e.path, "Choice.Fancy.inner.items.raw");
    let e = <Pair as Quiddity>::construct_identity().unwrap_err();
    assert_eq!(e.path, "Pair.1");
    let e = <Shown as Quiddity>::construct_identity().unwrap_err();
    assert_eq!(e.path, "Shown");
    // A problem with the identity as a whole has no path.
    let e = <Overlapping as Quiddity>::construct_identity().unwrap_err();
    assert_eq!(e.path, "");
}

#[test]
fn export_errors() {
    let err = |r: Result<Identity, quiddity::identity::ExportError>| r.unwrap_err().message;
    assert!(err(<Custom as Quiddity>::construct_identity()).contains("`with`"));
    assert!(err(<Shown as Quiddity>::construct_identity()).contains("encode_as = display"));
    assert!(err(<Overlapping as Quiddity>::construct_identity()).contains("both fit"));
    check::<_, Primary>(&Widths::Small(5));
    check::<_, Primary>(&Widths::Large(500));
    assert_eq!(Widths::Small(5).quiddity(), Widths::Large(5).quiddity());
    assert!(err(<Keyed as Quiddity>::construct_identity()).contains("key"));
    let infallible = err(<std::convert::Infallible as Quiddity>::construct_identity());
    assert!(
        infallible.contains("cannot be described by an identity"),
        "{infallible}"
    );
}

#[derive(Serialize, Quiddity)]
struct Reading {
    #[quiddity(quantize = 100)]
    count: i64,
    #[quiddity(decimals = 2)]
    price: f64,
    #[quiddity(decimals = -3)]
    big: f64,
    #[quiddity(quantize = 1_000_000_000)]
    at: SystemTime,
    #[quiddity(quantize = 60_000_000_000)]
    wait: Duration,
    #[serde(skip_serializing_if = "Option::is_none")]
    #[quiddity(quantize = 10, omit_none)]
    maybe: Option<u32>,
}

/// Quantized fields export as quantized fields, and digest the same.
#[test]
fn quantized_fields() {
    for (count, price, big, ms, maybe) in [
        (149, 12.989, 123_456.7, 1_999, Some(19)),
        (-1, -0.001, -0.5, 61_000, None),
        (100, 2.675, 1e300, 0, Some(10)),
    ] {
        check::<_, Primary>(&Reading {
            count,
            price,
            big,
            at: UNIX_EPOCH + Duration::from_millis(1_704_067_200_000 + ms),
            wait: Duration::from_millis(ms),
            maybe,
        });
    }
    let doc = to_json(&<Reading as Quiddity>::construct_identity().unwrap());
    let fields = &doc["definitions"]["Reading"]["object"]["fields"];
    assert_eq!(fields["count"]["quantize"], serde_json::json!(100));
    assert_eq!(fields["big"]["decimals"], serde_json::json!(-3));
}

#[derive(Quiddity)]
struct Pair2(#[quiddity(quantize = 10)] u8, u8);

#[test]
fn quantized_unnamed_fields_do_not_export() {
    let e = <Pair2 as Quiddity>::construct_identity().unwrap_err();
    assert!(e.message.contains("quantize"), "{e}");
}

#[test]
fn std_types() {
    check::<_, Primary>(&(1u8, "a", Some(2.5f64), None::<bool>));
    check::<_, Primary>(&HashSet::from([1u16, 2, 3]));
    check::<_, Primary>(&Ok::<u8, String>(1));
    check::<_, Primary>(&Err::<u8, String>("e".into()));
    check::<_, Primary>(&std::ops::Bound::Included(3u8));
    check::<_, Primary>(&std::ops::Bound::<u8>::Unbounded);
    check::<_, Primary>(&(2u8..5));
    check::<_, Primary>(&(2u8..=5));
    check::<_, Primary>(&std::ffi::CString::new("c").unwrap());
    check::<_, Primary>(&std::ffi::OsString::from("os"));
    check::<_, Primary>(&'x');
    check::<_, Primary>(&std::num::NonZero::new(7u32).unwrap());
    #[cfg(feature = "serde_json")]
    check::<_, Primary>(&serde_json::json!({"any": [1, "two", null]}));
}

/// The identity of identities, exported from the `Identity` type, gives
/// every identity's own digest when applied to it.
#[test]
fn identity_exports_itself() {
    let meta = <Identity as Quiddity>::construct_identity().unwrap();
    assert_eq!(meta.domain(), Some("quiddity.identity"));
    for id in [
        meta.clone(),
        <Question as Quiddity<Meaning>>::construct_identity().unwrap(),
        <Untagged as Quiddity>::construct_identity().unwrap(),
    ] {
        assert_eq!(meta.digest(&id).unwrap(), id.quiddity());
    }
}

/// A type named like one of the definitions of the identity of identities
/// keeps them apart.
#[test]
fn identity_fields_export() {
    #[derive(Serialize, Quiddity)]
    struct Kind {
        name: String,
        identity: Identity,
    }
    let id = <Kind as Quiddity>::construct_identity().unwrap();
    let doc = to_json(&id);
    let defs = doc["definitions"].as_object().unwrap();
    assert!(defs.contains_key("Identity") && defs.contains_key("Kind"));
    let value = Kind {
        name: "k".into(),
        identity: Identity::new(quiddity::identity::Kind::String).unwrap(),
    };
    assert_eq!(
        id.digest(&serde_json::to_value(&value).unwrap()).unwrap(),
        value.quiddity()
    );
}

#[cfg(feature = "chrono")]
#[test]
fn chrono_kinds() {
    #[derive(Quiddity)]
    struct Shift {
        starts: chrono::NaiveDateTime,
        ends: chrono::DateTime<chrono::Utc>,
        opens: chrono::NaiveTime,
        length: chrono::TimeDelta,
    }

    let id = <Shift as Quiddity>::construct_identity().unwrap();
    let doc = to_json(&id);
    let fields = &doc["definitions"]["Shift"]["object"]["fields"];
    let instant = serde_json::json!({"instant": {}});
    let duration = serde_json::json!({"duration": {}});
    assert_eq!(fields["starts"]["kind"], instant);
    assert_eq!(fields["ends"]["kind"], instant);
    assert_eq!(fields["opens"]["kind"], duration);
    assert_eq!(fields["length"]["kind"], duration);
}

/// An optional dynamic value exports as `any` left out when null, not as a
/// union of null and `any`, which would be invalid (spec 5.7).
#[cfg(feature = "serde_json")]
#[test]
fn optional_dynamic_value() {
    #[derive(Quiddity, Serialize)]
    struct Note {
        title: String,
        #[serde(skip_serializing_if = "Option::is_none")]
        #[quiddity(omit_none)]
        extra: Option<serde_json::Value>,
    }
    check::<_, Primary>(&Note {
        title: "t".into(),
        extra: None,
    });
    check::<_, Primary>(&Note {
        title: "t".into(),
        extra: Some(serde_json::json!({"a": [1]})),
    });
}

/// A newtype that holds itself keeps a definition, which it refers to; one
/// that does not is its field's kind (spec 5.11).
#[derive(Serialize, Quiddity)]
struct Thread(Vec<Thread>);

#[derive(Serialize, Quiddity)]
struct Isbn(String);

#[derive(Serialize, Quiddity)]
struct Shelved {
    isbn: Isbn,
    replies: Thread,
}

#[test]
fn newtypes_export_as_their_fields_kind_unless_recursive() {
    let value = Shelved {
        isbn: Isbn("9780441172719".into()),
        replies: Thread(vec![Thread(vec![])]),
    };
    check::<Shelved, Primary>(&value);
    let id = <Shelved as Quiddity>::construct_identity().unwrap();
    assert_eq!(
        to_json(&id),
        serde_json::json!({
            "root": {"ref": "Shelved"},
            "definitions": {
                "Shelved": {"object": {"fields": {
                    "isbn": {"kind": "string"},
                    "replies": {"kind": {"ref": "Thread"}},
                }}},
                "Thread": {"list": {"ref": "Thread"}},
            },
        })
    );
}
