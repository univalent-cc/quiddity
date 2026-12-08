//! The derive's compile errors (spec 6.3–6.5).
//!
//! The expected messages are those of the default build: `std` and
//! `derive`, and no optional feature. Other features change them: without
//! `std` the compiler's lists of suggestions lack `HashSet` and `HashMap`,
//! `serde` turns one of the errors into a success, and the features that add
//! impls (`serde_json`, `indexmap`, `uuid`, `bytes`, `url`, `chrono`) add to
//! those lists. So the test runs in that build only. In a workspace build,
//! the `arbitrary-precision` test crate turns on `serde_json`, so run
//! `cargo test` in this package to check them.

#![cfg(all(
    feature = "std",
    feature = "derive",
    not(feature = "serde"),
    not(feature = "serde_json"),
    not(feature = "indexmap"),
    not(feature = "uuid"),
    not(feature = "bytes"),
    not(feature = "url"),
    not(feature = "chrono")
))]

#[test]
fn compile_fail() {
    trybuild::TestCases::new().compile_fail("tests/ui/*.rs");
}
