//! `IsEmpty` and `Nullable`, used by the derive's `omit_empty` and
//! `omit_none`: whether a value can be an empty string, list, set or map,
//! and whether it is null (spec 5.11).

/// The types that can be empty: those that encode as a string, list, set or
/// map, and derived types, so that `omit_empty` on any other type (an
/// integer, a bool) fails to compile. Whether a value is empty is decided by
/// its encoding (spec 5.6), as the derive writes it: an `Option` is empty
/// when it is `Some` of an empty value, and a derived struct when all its
/// fields were omitted.
#[diagnostic::on_unimplemented(
    message = "`omit_empty` applies only to strings, sequences, sets and maps, not `{Self}`",
    label = "cannot be empty"
)]
pub trait IsEmpty {
    /// The derive's check that a field with `omit_empty` can be empty: always
    /// true, called so that a type that cannot be empty fails to compile.
    #[inline(always)]
    fn may_be_empty(&self) -> bool {
        true
    }
}

macro_rules! can_be_empty {
    ($($(#[$cfg:meta])* [$($g:tt)*] $ty:ty;)*) => {$(
        $(#[$cfg])*
        impl<$($g)*> IsEmpty for $ty {}
    )*};
}

can_be_empty! {
    [] str;
    [T] [T];
    [T, const N: usize] [T; N];
    [] core::ffi::CStr;
    #[cfg(feature = "alloc")]
    [] alloc::string::String;
    #[cfg(feature = "alloc")]
    [] alloc::ffi::CString;
    #[cfg(feature = "alloc")]
    [T] alloc::vec::Vec<T>;
    #[cfg(feature = "alloc")]
    [T] alloc::collections::VecDeque<T>;
    #[cfg(feature = "alloc")]
    [T] alloc::collections::LinkedList<T>;
    #[cfg(feature = "alloc")]
    [T] alloc::collections::BTreeSet<T>;
    #[cfg(feature = "alloc")]
    [K, V] alloc::collections::BTreeMap<K, V>;
    #[cfg(feature = "std")]
    [T, S] std::collections::HashSet<T, S>;
    #[cfg(feature = "std")]
    [K, V, S] std::collections::HashMap<K, V, S>;
    #[cfg(feature = "std")]
    [] std::ffi::OsStr;
    #[cfg(feature = "std")]
    [] std::ffi::OsString;
    #[cfg(feature = "std")]
    [] std::path::Path;
    #[cfg(feature = "std")]
    [] std::path::PathBuf;
    #[cfg(feature = "serde_json")]
    [] serde_json::Value;
    #[cfg(feature = "serde_json")]
    [] serde_json::Map<alloc::string::String, serde_json::Value>;
    #[cfg(feature = "indexmap")]
    [K, V, S] indexmap::IndexMap<K, V, S>;
    #[cfg(feature = "indexmap")]
    [T, S] indexmap::IndexSet<T, S>;
    #[cfg(feature = "bytes")]
    [] bytes::Bytes;
    #[cfg(feature = "bytes")]
    [] bytes::BytesMut;
    // `Some(x)` is empty when `x` is; `None` is null, which is not empty
    // (use `omit_none` to omit it too).
    [T: IsEmpty] Option<T>;
    // Pointers are empty when what they point to is.
    [T: IsEmpty + ?Sized] &T;
    [T: IsEmpty + ?Sized] &mut T;
    #[cfg(feature = "alloc")]
    [T: IsEmpty + ?Sized] alloc::boxed::Box<T>;
    #[cfg(feature = "alloc")]
    [T: IsEmpty + ?Sized] alloc::rc::Rc<T>;
    #[cfg(all(feature = "alloc", target_has_atomic = "ptr"))]
    [T: IsEmpty + ?Sized] alloc::sync::Arc<T>;
    #[cfg(feature = "alloc")]
    [T: IsEmpty + alloc::borrow::ToOwned + ?Sized] alloc::borrow::Cow<'_, T>;
}

/// The types that can be null, so that `omit_none` on any other type fails
/// to compile. `is_null` lets the derive skip a value such as `None` without
/// encoding it; whether any other value is null is decided by its encoding,
/// as the derive writes it.
#[diagnostic::on_unimplemented(
    message = "`omit_none` applies only to types that can be null \
               (`Option`, `()`, `serde_json::Value`, …), not `{Self}`",
    label = "cannot be null"
)]
pub trait Nullable {
    /// Whether the value is null.
    fn is_null(&self) -> bool;
}

/// `None`. Whether a `Some(x)` is null, as `Some(None)` is, depends on `x`:
/// the derive finds it from the value's encoding.
impl<T> Nullable for Option<T> {
    fn is_null(&self) -> bool {
        self.is_none()
    }
}

impl Nullable for () {
    fn is_null(&self) -> bool {
        true
    }
}

#[cfg(feature = "serde_json")]
impl Nullable for serde_json::Value {
    fn is_null(&self) -> bool {
        serde_json::Value::is_null(self)
    }
}

/// Pointers are null when what they point to is.
macro_rules! nullable_pointers {
    ($($(#[$cfg:meta])* $ty:ty;)*) => {$(
        $(#[$cfg])*
        impl<T: Nullable + ?Sized> Nullable for $ty {
            fn is_null(&self) -> bool {
                T::is_null(self)
            }
        }
    )*};
}

nullable_pointers! {
    &T;
    &mut T;
    #[cfg(feature = "alloc")]
    alloc::boxed::Box<T>;
    #[cfg(feature = "alloc")]
    alloc::rc::Rc<T>;
    #[cfg(all(feature = "alloc", target_has_atomic = "ptr"))]
    alloc::sync::Arc<T>;
}

#[cfg(feature = "alloc")]
impl<T: Nullable + alloc::borrow::ToOwned + ?Sized> Nullable for alloc::borrow::Cow<'_, T> {
    fn is_null(&self) -> bool {
        T::is_null(self)
    }
}
