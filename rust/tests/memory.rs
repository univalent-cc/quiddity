//! Digesting holds nothing of the value: a container keeps only its
//! children's contributions (spec 3.6), at most 33 bytes each. Copying the
//! input is not a conformance failure, but it is a performance bug, so these
//! measure the memory allocated while digesting a few megabytes and require
//! it to be a small fraction of them.
//!
//! This file is its own test binary, with an allocator that counts bytes,
//! and has one test, so that no other test allocates while it measures.

#![cfg(feature = "identity")]

use std::alloc::{GlobalAlloc, Layout, System};
use std::sync::atomic::{AtomicUsize, Ordering::SeqCst};

use quiddity::identity::{Field, Identity, Kind};
use serde_json::{Value, json};

struct Counting;

static NOW: AtomicUsize = AtomicUsize::new(0);
static PEAK: AtomicUsize = AtomicUsize::new(0);

// SAFETY: forwards to `System`, only counting.
unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let now = NOW.fetch_add(layout.size(), SeqCst) + layout.size();
        PEAK.fetch_max(now, SeqCst);
        // SAFETY: as the caller promised.
        unsafe { System.alloc(layout) }
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        NOW.fetch_sub(layout.size(), SeqCst);
        // SAFETY: as the caller promised.
        unsafe { System.dealloc(ptr, layout) }
    }
}

#[global_allocator]
static ALLOCATOR: Counting = Counting;

/// The most bytes allocated at once while `f` runs, beyond those already
/// allocated when it starts.
fn peak<R>(f: impl FnOnce() -> R) -> usize {
    let base = NOW.load(SeqCst);
    PEAK.store(base, SeqCst);
    let r = f();
    let peak = PEAK.load(SeqCst) - base;
    drop(r);
    peak
}

/// JSON text, streamed by serde_json's deserializer into a serializer.
struct Text<'a>(&'a str);

impl serde::Serialize for Text<'_> {
    fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        let mut de = serde_json::Deserializer::from_str(self.0);
        serde_transcode::transcode(&mut de, s)
    }
}

/// A generous bound: far above what digesting needs (a few kilobytes), and
/// far below the size of the data, so that it fails only if the value, or a
/// large part of it, is copied.
const BOUND: usize = 256 * 1024;

#[test]
fn digesting_holds_nothing_of_the_value() {
    // Under a map, whose entries are sorted: the records must not be held
    // to sort them.
    let records: Value = (0..40)
        .map(|i| {
            json!({
                "id": i,
                "body": "x".repeat(100_000),
                "tags": ["a", "b".repeat(40)],
                "nested": {"k": ["y".repeat(1000), "z".repeat(1000)]},
                "ignored": "w".repeat(10_000),
            })
        })
        .collect();
    let data = json!({ "records": records });
    let text = serde_json::to_string(&data).unwrap();
    assert!(text.len() > 4_000_000);

    let record = Kind::object([
        ("id", Field::new(Kind::Integer)),
        ("body", Field::new(Kind::String)),
        ("tags", Field::new(Kind::set(Kind::String))),
        (
            "nested",
            Field::new(Kind::map(Kind::String, Kind::list(Kind::String)).unwrap()),
        ),
    ])
    .unwrap();
    let catalogue =
        Identity::new(Kind::object([("records", Field::new(Kind::list(record)))]).unwrap())
            .unwrap();
    let any = Identity::new(Kind::Any).unwrap();

    let measured = [
        (
            "an identity, from a Value",
            peak(|| catalogue.digest(&data)),
        ),
        (
            "an identity, from streamed text",
            peak(|| catalogue.digest(&Text(&text))),
        ),
        ("`any`, from a Value", peak(|| any.digest(&data))),
        (
            "`any`, from streamed text",
            peak(|| any.digest(&Text(&text))),
        ),
        (
            "quiddity::serde, from a Value",
            peak(|| quiddity::serde::digest(&data)),
        ),
        (
            "quiddity::serde, from streamed text",
            peak(|| quiddity::serde::digest(&Text(&text))),
        ),
        #[cfg(feature = "serde_json")]
        (
            "a Value's Quiddity impl",
            peak(|| quiddity::QuiddityExt::quiddity(&data)),
        ),
    ];
    for (what, bytes) in measured {
        assert!(
            bytes < BOUND,
            "{what}: {bytes} bytes allocated while digesting {} bytes",
            text.len()
        );
    }
}
