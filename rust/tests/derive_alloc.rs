//! The code the derive emits allocates nothing: digesting a derived value
//! makes no heap allocation, whatever attributes it uses, except
//! `encode_as = set`, `flatten` and the serde bridge, which hold a map's or
//! set's entries to sort them (spec 2.5), and field types whose own impls
//! do (maps and sets).
//!
//! This file is its own test binary, with an allocator that counts calls,
//! and has one test, so that no other test allocates while it counts.

#![cfg(all(feature = "std", feature = "derive"))]

use std::alloc::{GlobalAlloc, Layout, System};
use std::fmt;
use std::sync::atomic::{AtomicUsize, Ordering::SeqCst};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use quiddity::{Encoder, IdentityMarker, Quiddity, QuiddityExt};

struct Counting;

static ALLOCATIONS: AtomicUsize = AtomicUsize::new(0);

// SAFETY: forwards to `System`, only counting.
unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        ALLOCATIONS.fetch_add(1, SeqCst);
        // SAFETY: as the caller promised.
        unsafe { System.alloc(layout) }
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        // SAFETY: as the caller promised.
        unsafe { System.dealloc(ptr, layout) }
    }

    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        ALLOCATIONS.fetch_add(1, SeqCst);
        // SAFETY: as the caller promised.
        unsafe { System.realloc(ptr, layout, new_size) }
    }
}

#[global_allocator]
static ALLOCATOR: Counting = Counting;

/// How many allocations `f` makes.
fn allocations<R>(f: impl FnOnce() -> R) -> usize {
    let before = ALLOCATIONS.load(SeqCst);
    let r = f();
    let n = ALLOCATIONS.load(SeqCst) - before;
    drop(r);
    n
}

#[derive(IdentityMarker)]
pub struct Meaning;

struct Isbn(&'static str);

impl fmt::Display for Isbn {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        self.0.split('-').try_for_each(|part| f.write_str(part))
    }
}

fn hyphens(isbn: &&'static str, e: &mut Encoder) {
    let mut s = e.str_stream();
    for part in isbn.split('-') {
        s.push(part);
    }
}

fn is_zero(n: &u32) -> bool {
    *n == 0
}

#[derive(Quiddity)]
#[quiddity(identities(Meaning), domain = "example.edition")]
struct Edition {
    #[quiddity(omit_none)]
    note: Option<&'static str>,
    #[quiddity(skip(Meaning))]
    printing: u16,
}

#[derive(Quiddity)]
#[quiddity(identities(Meaning), rename_all = "camelCase", domain = "example.book")]
struct Book {
    title: &'static str,
    subtitle_text: String,
    #[quiddity(rename = "pages", rename(Meaning) = "length")]
    page_count: u32,
    #[quiddity(skip)]
    last_opened: SystemTime,
    #[quiddity(omit_none)]
    series: Option<&'static str>,
    #[quiddity(omit_empty)]
    tags: Vec<&'static str>,
    #[quiddity(omit_empty, identity(Meaning) = Meaning)]
    edition: Edition,
    #[quiddity(quantize = 1_000_000_000)]
    catalogued: SystemTime,
    #[quiddity(quantize = 1_000)]
    loan: Duration,
    #[quiddity(quantize = 10)]
    copies: i64,
    #[quiddity(decimals = 2)]
    price: f64,
    #[quiddity(decimals = -2)]
    weight: Option<f32>,
    #[quiddity(encode_as = display)]
    isbn: Isbn,
    #[quiddity(with = hyphens)]
    shelf_mark: &'static str,
    #[quiddity(omit_if = is_zero)]
    holds: u32,
    a_field_name_long_enough_to_be_hashed_as_a_key: bool,
    ratings: [u8; 3],
    chapters: Vec<Chapter>,
    shape: Shape,
    cover: Cover,
    origin: Origin,
    kind: Kind,
    code: Code,
    pair: (u8, &'static str),
    boxed: Box<Chapter>,
    wrapped: Wrapped,
    transparent: Transparent,
    unit: Marker,
    position: Position,
}

#[derive(Quiddity)]
struct Chapter {
    number: u8,
    heading: String,
}

#[derive(Quiddity)]
#[quiddity(tag = "type")]
enum Shape {
    Circle {
        radius: f64,
    },
    #[allow(dead_code)]
    Point,
}

#[derive(Quiddity)]
#[quiddity(tag = "t", content = "c")]
enum Cover {
    #[allow(dead_code)]
    Soft,
    Hard(&'static str),
}

#[derive(Quiddity)]
enum Origin {
    #[allow(dead_code)]
    Unknown,
    Printed {
        city: &'static str,
        year: u16,
    },
}

#[derive(Quiddity)]
#[quiddity(untagged)]
enum Kind {
    #[allow(dead_code)]
    Number(u64),
    Text(&'static str),
}

#[derive(Quiddity)]
#[quiddity(encode_as = int)]
#[allow(dead_code)]
enum Code {
    A = 1,
    B = 7,
}

#[derive(Quiddity)]
struct Wrapped(u32);

#[derive(Quiddity)]
#[quiddity(transparent)]
struct Transparent {
    inner: &'static str,
}

#[derive(Quiddity)]
struct Marker;

#[derive(Quiddity)]
#[quiddity(encode_as = list)]
struct Position {
    line: u32,
    column: u32,
}

fn book() -> Book {
    Book {
        title: "Dune",
        subtitle_text: String::from("the first book of a long series"),
        page_count: 412,
        last_opened: SystemTime::now(),
        series: Some("Dune"),
        tags: vec!["sf", "a tag long enough to be written as its digest"],
        edition: Edition {
            note: None,
            printing: 3,
        },
        catalogued: UNIX_EPOCH + Duration::new(1_767_225_600, 750_000_000),
        loan: Duration::from_millis(1_500_250),
        copies: 37,
        price: 12.989,
        weight: Some(1234.5),
        isbn: Isbn("978-0-441-17271-9"),
        shelf_mark: "SF-HER-1",
        holds: 0,
        a_field_name_long_enough_to_be_hashed_as_a_key: true,
        ratings: [5, 4, 5],
        chapters: vec![
            Chapter {
                number: 1,
                heading: String::from("Arrakis"),
            },
            Chapter {
                number: 2,
                heading: String::from("a heading long enough to be hashed"),
            },
        ],
        shape: Shape::Circle { radius: 1.5 },
        cover: Cover::Hard("cloth"),
        origin: Origin::Printed {
            city: "Philadelphia",
            year: 1965,
        },
        kind: Kind::Text("novel"),
        code: Code::B,
        pair: (1, "one"),
        boxed: Box::new(Chapter {
            number: 3,
            heading: String::from("boxed"),
        }),
        wrapped: Wrapped(9),
        transparent: Transparent { inner: "t" },
        unit: Marker,
        position: Position { line: 1, column: 2 },
    }
}

#[test]
fn digesting_a_derived_value_allocates_nothing() {
    let book = book();
    assert_eq!(
        allocations(|| book.quiddity()),
        0,
        "under the primary identity"
    );
    assert_eq!(
        allocations(|| book.quiddity_as::<Meaning>()),
        0,
        "under Meaning"
    );
    assert_eq!(
        allocations(|| book.quiddity().micro()),
        0,
        "a shortened digest"
    );
}
