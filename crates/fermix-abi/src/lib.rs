//! Fermix Stable ABI Layout Engine, ValueWitnessTable Descriptors, and Symbol Mangler.
//!
//! This crate has zero external dependencies and provides deterministic ABI
//! calculations for:
//! - `frozen struct` layouts (exact field offsets, alignment, internal and tail padding)
//! - register-friendly `Result<T, E>` and `(ptr, len)` `Slice<T>` ABI layouts
//! - `resilient struct` `ValueWitnessTable` metadata descriptors for binary-compatible
//!   dynamic library evolution
//! - deterministic symbol mangling (`fermix_v1__<module>__<name>__<hash>`) supporting
//!   multi-version coexistence in the same process

pub mod layout;
pub mod mangle;
pub mod resilient;
pub mod types;

pub use layout::{
    FieldLayout, FrozenStructLayout, LayoutError, ResultLayout, SliceLayout, align_up,
    compute_frozen_layout, compute_result_layout, compute_slice_layout, compute_type_layout,
};
pub use mangle::{
    AbiVersion, ParsedSymbol, SymbolKey, SymbolKind, mangle_symbol, parse_mangled_symbol,
    sha256_hex, sha256_hex_16,
};
pub use resilient::{
    FERMIX_VWT_MAGIC, ResilientFieldDescriptor, ValueWitnessFlags, ValueWitnessTable,
    build_value_witness_table, build_value_witness_table_with_destructor,
};
pub use types::{
    AbiType, FieldDef, FieldVisibility, PrimitiveType, StructDef, StructResilience, TargetAbi,
    TypeLayout,
};
