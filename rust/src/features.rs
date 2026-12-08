//! `Quiddity` for other crates' types, each behind a feature (spec 6.6).

#[cfg(feature = "serde_json")]
mod serde_json_impls {
    use alloc::string::{String, ToString};

    use serde_json::{Map, Number, Value};

    use crate::impls::alloc_impls::map;
    use crate::{Encoder, IdentityMarker, Quiddity};

    /// JSON semantics: objects are unordered, numbers are compared by value.
    impl<I: IdentityMarker> Quiddity<I> for Value {
        describe!(|cx| Kd::Any);

        fn encode(&self, e: &mut Encoder) {
            match self {
                Value::Null => e.null(),
                Value::Bool(b) => e.bool(*b),
                Value::Number(n) => Quiddity::<I>::encode(n, e),
                Value::String(s) => e.str(s),
                Value::Array(items) => Quiddity::<I>::encode(items, e),
                Value::Object(m) => Quiddity::<I>::encode(m, e),
            }
        }
    }

    impl<I: IdentityMarker> Quiddity<I> for Map<String, Value> {
        describe!(|cx| X::map(Kd::String, Kd::Any));
        flatten!(|this, m| for (k, v) in this {
            m.entry_as::<I, String, Value>(k, v);
        });

        fn encode(&self, e: &mut Encoder) {
            map::<I, String, Value>(e, self);
        }
    }

    /// The value the number would have without serde_json's
    /// `arbitrary_precision` feature (spec 6.6): an integer within `i64` or
    /// `u64`, or else the nearest `f64`.
    impl<I: IdentityMarker> Quiddity<I> for Number {
        describe!(|cx| Kd::Number);

        fn encode(&self, e: &mut Encoder) {
            if let Some(i) = self.as_i64() {
                e.int(i);
            } else if let Some(u) = self.as_u64() {
                e.int(u);
            } else if let Some(f) = self.as_f64() {
                e.float(f);
            } else {
                // Only with `arbitrary_precision`, for text beyond the range
                // of `f64`: rounding gives an infinity.
                e.float(self.to_string().parse().unwrap_or(f64::NAN));
            }
        }
    }
}

#[cfg(feature = "indexmap")]
mod indexmap_impls {
    use indexmap::{IndexMap, IndexSet};

    use crate::impls::alloc_impls::{map, set};
    use crate::{Encoder, IdentityMarker, Quiddity};

    impl<I: IdentityMarker, K: Quiddity<I>, V: Quiddity<I>, S> Quiddity<I> for IndexMap<K, V, S> {
        describe!(|cx| X::map(cx.describe::<K, I>()?, cx.describe::<V, I>()?));
        flatten!(|this, m| for (k, v) in this {
            m.entry_as::<I, K, V>(k, v);
        });

        fn encode(&self, e: &mut Encoder) {
            map::<I, K, V>(e, self);
        }
    }

    impl<T, S> crate::impls::alloc_impls::SetItems for IndexSet<T, S> {
        type Item = T;

        fn set_items(&self) -> impl Iterator<Item = &T> {
            self.iter()
        }
    }

    impl<I: IdentityMarker, T: Quiddity<I>, S> Quiddity<I> for IndexSet<T, S> {
        describe!(|cx| Kd::set(cx.describe::<T, I>()?));

        fn encode(&self, e: &mut Encoder) {
            set::<I, T>(e, self);
        }
    }
}

/// The hyphenated lowercase string, as serde writes it in JSON.
#[cfg(feature = "uuid")]
impl<I: crate::IdentityMarker> crate::Quiddity<I> for uuid::Uuid {
    describe!(|cx| Kd::Uuid);

    fn encode(&self, e: &mut crate::Encoder) {
        e.str(
            self.hyphenated()
                .encode_lower(&mut uuid::Uuid::encode_buffer()),
        );
    }
}

#[cfg(feature = "bytes")]
mod bytes_impls {
    use bytes::{Bytes, BytesMut};

    use crate::{Encoder, IdentityMarker, Quiddity};

    impl<I: IdentityMarker> Quiddity<I> for Bytes {
        describe!(|cx| Kd::Bytes(Default::default()));

        fn encode(&self, e: &mut Encoder) {
            e.bytes(self);
        }
    }

    impl<I: IdentityMarker> Quiddity<I> for BytesMut {
        describe!(|cx| Kd::Bytes(Default::default()));

        fn encode(&self, e: &mut Encoder) {
            e.bytes(self);
        }
    }
}

#[cfg(feature = "url")]
impl<I: crate::IdentityMarker> crate::Quiddity<I> for url::Url {
    describe!(|cx| Kd::String);

    fn encode(&self, e: &mut crate::Encoder) {
        e.str(self.as_str());
    }
}

/// chrono's date and time types as instants and durations (spec 2.6), and
/// its dates as text (spec 2.8).
#[cfg(feature = "chrono")]
mod chrono_impls {
    use chrono::{
        DateTime, Datelike, NaiveDate, NaiveDateTime, NaiveTime, TimeDelta, TimeZone, Timelike,
    };

    use crate::{Encoder, IdentityMarker, Quiddity};

    /// Integer nanoseconds since the Unix epoch. A leap second's nanoseconds
    /// run past 10^9, so it counts as the next minute's first second.
    impl<I: IdentityMarker, Tz: TimeZone> Quiddity<I> for DateTime<Tz> {
        describe!(|cx| Kd::Instant(Default::default()));

        fn encode(&self, e: &mut Encoder) {
            e.int(
                i128::from(self.timestamp()) * 1_000_000_000
                    + i128::from(self.timestamp_subsec_nanos()),
            );
        }
    }

    /// The instant it would be in UTC.
    impl<I: IdentityMarker> Quiddity<I> for NaiveDateTime {
        describe!(|cx| Kd::Instant(Default::default()));

        fn encode(&self, e: &mut Encoder) {
            Quiddity::<I>::encode(&self.and_utc(), e);
        }
    }

    /// The text of the day (spec 2.8): `YYYY-MM-DD` for a year from 0 to
    /// 9999, and otherwise a sign and the year in six digits, as ECMAScript
    /// writes it: `+010000-01-01`.
    impl<I: IdentityMarker> Quiddity<I> for NaiveDate {
        describe!(|cx| Kd::String);

        fn encode(&self, e: &mut Encoder) {
            let mut text = [0u8; 14];
            let year = self.year();
            let mut n = 0;
            if !(0..=9999).contains(&year) {
                // chrono's years are within ±262 143, which six digits hold.
                text[0] = if year < 0 { b'-' } else { b'+' };
                n = 1;
            }
            let width = if n == 0 { 4 } else { 6 };
            n = digits(&mut text, n, year.unsigned_abs(), width);
            text[n] = b'-';
            n = digits(&mut text, n + 1, self.month(), 2);
            text[n] = b'-';
            n = digits(&mut text, n + 1, self.day(), 2);
            e.str(core::str::from_utf8(&text[..n]).expect("ASCII"));
        }
    }

    /// Writes `value` in `width` decimal digits at `at`, and returns the
    /// position after them.
    fn digits(text: &mut [u8], at: usize, value: u32, width: u32) -> usize {
        for i in 0..width {
            text[at + i as usize] = b'0' + (value / 10u32.pow(width - 1 - i) % 10) as u8;
        }
        at + width as usize
    }

    /// Integer nanoseconds since midnight.
    impl<I: IdentityMarker> Quiddity<I> for NaiveTime {
        describe!(|cx| Kd::Duration(Default::default()));

        fn encode(&self, e: &mut Encoder) {
            e.int(
                i128::from(self.num_seconds_from_midnight()) * 1_000_000_000
                    + i128::from(self.nanosecond()),
            );
        }
    }

    /// Integer nanoseconds.
    impl<I: IdentityMarker> Quiddity<I> for TimeDelta {
        describe!(|cx| Kd::Duration(Default::default()));

        fn encode(&self, e: &mut Encoder) {
            e.int(i128::from(self.num_seconds()) * 1_000_000_000 + i128::from(self.subsec_nanos()));
        }
    }
}
