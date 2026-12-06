//! With serde_json's `arbitrary_precision` feature, a `Number` keeps its
//! decimal text. Its digest must be the one it would have without the
//! feature (spec 6.6): an integer within `i64` or `u64` is that integer, and
//! anything else is rounded to the nearest `f64`, then normalized.

#[cfg(test)]
mod tests {
    use quiddity::{Digest, QuiddityExt};
    use serde_json::Value;

    fn digest(json: &str) -> Digest {
        serde_json::from_str::<Value>(json).unwrap().quiddity()
    }

    /// The JSON vectors (spec 2.7) give the same digests with the feature.
    /// Cases tagged `multiset` are passed over: a `Value` keeps only the
    /// last member of a repeated name. `json_vectors_streamed` checks them.
    #[test]
    fn json_vectors() {
        let path = concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../../../test-vectors/quiddity-v1.json"
        );
        let text = std::fs::read_to_string(path).unwrap();
        let vectors: Value = serde_json::from_str(&text).unwrap();
        for case in vectors["json"].as_array().unwrap() {
            let multiset = case["tags"]
                .as_array()
                .is_some_and(|tags| tags.iter().any(|t| t == "multiset"));
            if multiset {
                continue;
            }
            let json = case["text"].as_str().unwrap();
            assert_eq!(
                digest(json).to_string(),
                case["digest"].as_str().unwrap(),
                "{json}"
            );
        }
    }

    /// The JSON vectors' texts and digests (spec 2.7).
    fn json_cases() -> Vec<(String, String)> {
        let path = concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../../../test-vectors/quiddity-v1.json"
        );
        let vectors: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
        vectors["json"]
            .as_array()
            .unwrap()
            .iter()
            .map(|case| {
                let field = |name: &str| case[name].as_str().unwrap().to_owned();
                (field("text"), field("digest"))
            })
            .collect()
    }

    /// JSON text, streamed by serde_json's deserializer into a serializer.
    /// With the feature, it gives each number as a map whose one member
    /// holds the number's text.
    struct Text<'a>(&'a str);

    impl serde::Serialize for Text<'_> {
        fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
            let mut de = serde_json::Deserializer::from_str(self.0);
            serde_transcode::transcode(&mut de, s)
        }
    }

    /// Streamed into `quiddity::serde`, and through an identity of kind
    /// `any`, the JSON vectors give their digests: every member of a
    /// repeated name is kept (spec 2.1), and every number is the one spec
    /// 2.7 gives.
    #[test]
    fn json_vectors_streamed() {
        use quiddity::identity::{Identity, Kind};
        let any = Identity::new(Kind::Any).unwrap();
        for (json, digest) in json_cases() {
            let streamed = quiddity::serde::digest(&Text(&json)).unwrap();
            assert_eq!(streamed.to_string(), digest, "{json}");
            assert_eq!(
                any.digest(&Text(&json)).unwrap().to_string(),
                digest,
                "{json}"
            );
        }
    }

    /// `quiddity::serde` reads a `Value`, whose numbers the feature
    /// serializes as structs holding their text, as its `Quiddity` impl does.
    #[test]
    fn serde_digests_of_values() {
        for (json, _) in json_cases() {
            let value: Value = serde_json::from_str(&json).unwrap();
            assert_eq!(
                quiddity::serde::digest(&value).unwrap(),
                value.quiddity(),
                "{json}"
            );
        }
    }

    /// Under an identity, a number read from the feature's text is the
    /// value spec 2.7 gives it, as above, both as it is and as a number.
    #[test]
    fn identities() {
        use quiddity::identity::{Identity, Kind};
        let any = Identity::new(Kind::Any).unwrap();
        let number = Identity::new(Kind::Number).unwrap();
        for json in [
            "1",
            "-1",
            "1.0",
            "1e2",
            "0.1",
            "18446744073709551615",
            "18446744073709551617",
            "-9223372036854775809",
            "1e400",
            "1e-400",
        ] {
            let value: Value = serde_json::from_str(json).unwrap();
            assert_eq!(any.digest(&value).unwrap(), digest(json), "{json}");
            assert_eq!(number.digest(&value).unwrap(), digest(json), "{json}");
        }
        let nested: Value = serde_json::from_str(r#"{"a": [1.5, 18446744073709551617]}"#).unwrap();
        assert_eq!(any.digest(&nested).unwrap(), nested.quiddity());
    }

    #[test]
    fn feature_is_on() {
        // Without the feature, serde_json rejects numbers beyond `f64`.
        assert!(serde_json::from_str::<Value>("1e400").is_ok());
    }

    #[test]
    fn integers() {
        assert_eq!(digest("1"), 1u8.quiddity());
        assert_eq!(digest("-1"), (-1i8).quiddity());
        assert_eq!(digest("9223372036854775807"), i64::MAX.quiddity());
        assert_eq!(digest("-9223372036854775808"), i64::MIN.quiddity());
        assert_eq!(digest("18446744073709551615"), u64::MAX.quiddity());
    }

    #[test]
    fn integral_floats_are_integers() {
        assert_eq!(digest("1.0"), 1u8.quiddity());
        assert_eq!(digest("1e2"), 100u8.quiddity());
        assert_eq!(digest("-0"), 0u8.quiddity());
        assert_eq!(digest("-0.0"), 0u8.quiddity());
    }

    #[test]
    fn beyond_64_bits_rounds_to_f64() {
        let two_64 = 1u128 << 64;
        assert_eq!(digest("18446744073709551616"), two_64.quiddity());
        // 2^64 + 1 is not an `f64`; it rounds to 2^64, as it does without
        // the feature.
        assert_eq!(digest("18446744073709551617"), two_64.quiddity());
        assert_eq!(digest("-9223372036854775809"), (-(1i128 << 63)).quiddity());
    }

    #[test]
    fn decimals_round_to_f64() {
        assert_eq!(digest("1.5"), 1.5f64.quiddity());
        assert_eq!(digest("0.1"), 0.1f64.quiddity());
        assert_eq!(digest("0.10000000000000000001"), 0.1f64.quiddity());
        assert_eq!(digest("1e-400"), 0u8.quiddity());
    }

    #[test]
    fn beyond_f64_is_infinite() {
        assert_eq!(digest("1e400"), f64::INFINITY.quiddity());
        assert_eq!(digest("-1e400"), f64::NEG_INFINITY.quiddity());
    }
}
