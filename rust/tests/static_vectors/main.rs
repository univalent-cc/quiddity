//! The identity vectors translated into derived types, so that the derive
//! agrees with dynamic identities: the tests are in `generated.rs`, which
//! `test-vectors/rust_static.py` writes from the vectors; this file has the
//! checks they make.

#![cfg(all(
    feature = "derive",
    feature = "identity",
    feature = "serde_json",
    feature = "uuid",
    feature = "bytes",
    feature = "chrono"
))]

mod generated;

/// The generated tests follow the vector file: `python3
/// test-vectors/generate.py` writes both.
#[test]
fn generated_from_the_current_vectors() {
    use sha2::{Digest, Sha256};
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR"));
    let path = root.join("../test-vectors/quiddity-v1.json");
    let bytes = match std::fs::read(&path) {
        Ok(bytes) => bytes,
        // The vectors are not part of the published crate.
        Err(_) if root.join(".cargo_vcs_info.json").exists() => return,
        Err(err) => panic!("cannot read {}: {err}", path.display()),
    };
    let hex: String = Sha256::digest(&bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    assert_eq!(
        hex,
        generated::VECTORS_SHA256,
        "tests/static_vectors/generated.rs is stale: run python3 test-vectors/generate.py"
    );
}

use quiddity::identity::Identity;
use quiddity::{Quiddity, QuiddityExt};
use serde_json::{Map, Value, json};

/// An identity's canonical JSON form, with every `ref` replaced by its
/// definition, except one that leads back into itself, and every field and
/// variant named by its key or label: what the identity means, whatever its
/// definitions are named. Rust's export takes a field's serde name to be its
/// key (spec 6.8), so it writes no `rename`; the vectors' identities read
/// members under names their renames replace. Both are compared by key.
/// And Rust exports `omit_empty` as `{"union": ["null", k]}` omitted when
/// none or empty (6.8), so a field omitted only when empty is compared so.
fn inlined(identity: &Identity) -> Value {
    let doc = serde_json::to_value(identity).unwrap();
    let empty = Map::new();
    let defs = doc
        .get("definitions")
        .and_then(Value::as_object)
        .unwrap_or(&empty);
    let mut out = json!({"root": inline(&doc["root"], defs, &mut Vec::new())});
    if let Some(domain) = doc.get("domain") {
        out["domain"] = domain.clone();
    }
    out
}

fn inline(k: &Value, defs: &Map<String, Value>, path: &mut Vec<String>) -> Value {
    match k {
        Value::Object(m) => {
            if let (1, Some(Value::String(name))) = (m.len(), m.get("ref")) {
                if path.contains(name) {
                    return json!({"ref": "<recursive>"});
                }
                path.push(name.clone());
                let r = inline(&defs[name], defs, path);
                path.pop();
                return r;
            }
            let mut m: Map<String, Value> = m
                .iter()
                .map(|(k, v)| {
                    let mut v = inline(v, defs, path);
                    // A union's alternatives are a set: inlining can change
                    // their canonical order. Other arrays keep theirs.
                    if let ("union", Value::Array(items)) = (k.as_str(), &mut v) {
                        items.sort_by_key(|v| v.to_string());
                    }
                    (k.clone(), v)
                })
                .collect();
            for member in ["fields", "variants"] {
                if let Some(Value::Object(named)) = m.get(member) {
                    let renamed: Map<String, Value> = named
                        .iter()
                        .map(|(name, x)| {
                            let mut x = x.clone();
                            if member == "fields" {
                                omit_empty_as_exported(&mut x);
                            }
                            let key = x
                                .as_object_mut()
                                .and_then(|o| o.remove("rename"))
                                .and_then(|r| r.as_str().map(str::to_owned))
                                .unwrap_or_else(|| name.clone());
                            (key, x)
                        })
                        .collect();
                    if member == "fields" {
                        if let Some(Value::Array(order)) = m.get("order") {
                            let keys: Vec<Value> = order
                                .iter()
                                .map(|n| {
                                    let n = n.as_str().unwrap();
                                    let r = named[n].get("rename").cloned();
                                    r.unwrap_or_else(|| Value::String(n.to_owned()))
                                })
                                .collect();
                            m.insert("order".into(), Value::Array(keys));
                        }
                    }
                    m.insert(member.into(), Value::Object(renamed));
                }
            }
            Value::Object(m)
        }
        Value::Array(a) => Value::Array(a.iter().map(|v| inline(v, defs, path)).collect()),
        v => v.clone(),
    }
}

/// A field omitted when empty, but not when null, as Rust exports it. On a
/// kind that is never empty, omitting it when empty does nothing, and Rust's
/// derive refuses it: it is compared as absent.
fn omit_empty_as_exported(field: &mut Value) {
    let never_empty = match &field["kind"] {
        Value::String(k) => ["null", "bool", "integer", "number", "uuid"].contains(&k.as_str()),
        Value::Object(k) => k.contains_key("instant") || k.contains_key("duration"),
        _ => false,
    };
    if never_empty {
        if let Some(Value::Array(omit)) = field.get_mut("omit") {
            omit.retain(|c| c != "empty");
            if omit.is_empty() {
                field.as_object_mut().unwrap().remove("omit");
            }
        }
    }
    let Some(omit) = field.get("omit").and_then(Value::as_array) else {
        return;
    };
    let empty = omit.iter().any(|c| c == "empty");
    let none = omit.iter().any(|c| c == "none");
    if !empty || none {
        return;
    }
    let kind = field["kind"].clone();
    let nullable = kind == "null"
        || kind
            .get("union")
            .and_then(Value::as_array)
            .is_some_and(|a| a.iter().any(|k| k == "null"));
    if !nullable {
        let mut alts = vec![json!("null"), kind];
        alts.sort_by_key(|v| v.to_string());
        field["kind"] = json!({"union": alts});
    }
    field["omit"] = json!(["none", "empty"]);
}

/// The type's exported identity (spec 6.8) means what the vector's identity
/// means.
pub(crate) fn check_export<T: Quiddity>(vector: &str) {
    let exported = T::construct_identity().unwrap_or_else(|e| panic!("not exported: {e}"));
    let expected = Identity::from_json(&serde_json::from_str(vector).unwrap()).unwrap();
    assert_eq!(
        serde_json::to_string_pretty(&inlined(&exported)).unwrap(),
        serde_json::to_string_pretty(&inlined(&expected)).unwrap(),
        "\nexported (left) and the vector's identity (right), refs inlined"
    );
}

/// The type's exported identity under `I` (spec 5.11) means what the
/// vector's identity means.
pub(crate) fn check_export_under<T: Quiddity<I>, I: quiddity::IdentityMarker>(vector: &str) {
    let exported =
        <T as Quiddity<I>>::construct_identity().unwrap_or_else(|e| panic!("not exported: {e}"));
    let expected = Identity::from_json(&serde_json::from_str(vector).unwrap()).unwrap();
    assert_eq!(
        serde_json::to_string_pretty(&inlined(&exported)).unwrap(),
        serde_json::to_string_pretty(&inlined(&expected)).unwrap(),
        "\nexported (left) and the vector's identity (right), refs inlined"
    );
}

/// The type's identity under `I` cannot be exported (spec 5.11).
pub(crate) fn check_no_export_under<T: Quiddity<I>, I: quiddity::IdentityMarker>() {
    if let Ok(exported) = <T as Quiddity<I>>::construct_identity() {
        panic!(
            "exported, but MUST fail:\n{}",
            serde_json::to_string_pretty(&exported).unwrap()
        );
    }
}

/// Each native value's derived digest is the vector's.
pub(crate) fn check_digest<T: Quiddity>(cases: Vec<(&str, T, &str)>) {
    let failures: Vec<String> = cases
        .iter()
        .filter(|(_, v, d)| v.quiddity().to_string() != *d)
        .map(|(src, v, d)| format!("{src}\n    derived  {}\n    expected {d}", v.quiddity()))
        .collect();
    assert!(
        failures.is_empty(),
        "{} of {} differ:\n{}",
        failures.len(),
        cases.len(),
        failures.join("\n")
    );
}
