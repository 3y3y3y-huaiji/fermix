//! `ValueWitnessTable` metadata descriptors for `resilient struct` ABI stability.
//!
//! A `resilient struct` hides its concrete size, alignment, and field offsets behind
//! a runtime `ValueWitnessTable` exported by the defining dynamic library (`.so`).
//! Adding, removing, or reordering private fields in a newer library version updates
//! the `.so`'s `ValueWitnessTable` and accessor functions without breaking pre-compiled
//! client binaries.

use crate::layout::{FrozenStructLayout, LayoutError, compute_fields_layout};
use crate::mangle::{AbiVersion, SymbolKey, SymbolKind, mangle_symbol};
use crate::types::{AbiType, FieldVisibility, StructDef, StructResilience, TargetAbi};

/// ASCII magic `"FMX1"` (`0x464D_5831`) embedded in every `ValueWitnessTable`.
pub const FERMIX_VWT_MAGIC: u32 = 0x464D_5831;

/// Bitflags describing runtime value semantics for a `resilient struct`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct ValueWitnessFlags(pub u32);

impl ValueWitnessFlags {
    pub const RESILIENT: u32 = 1 << 0;
    pub const TRIVIALLY_COPYABLE: u32 = 1 << 1;
    pub const HAS_DESTRUCTOR: u32 = 1 << 2;

    pub const fn new(bits: u32) -> Self {
        Self(bits)
    }

    pub const fn contains(self, flag: u32) -> bool {
        (self.0 & flag) == flag
    }
}

/// Stable ABI descriptor for a single public field exposed by a `resilient struct`.
///
/// Notice that `concrete_offset` is known to the defining library when emitting
/// the `.so`, while external callers access the field strictly via `getter_symbol`
/// and `setter_symbol` (or runtime witness lookup), never hardcoding `concrete_offset`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ResilientFieldDescriptor {
    pub name: String,
    pub ty: AbiType,
    /// Library-private concrete byte offset in this build of the library.
    pub concrete_offset: usize,
    /// Stable mangled getter symbol exported by the library.
    pub getter_symbol: String,
    /// Stable mangled setter symbol exported by the library.
    pub setter_symbol: String,
}

/// Complete metadata descriptor for a `resilient struct`'s `ValueWitnessTable`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ValueWitnessTable {
    pub magic: u32,
    pub abi_version: AbiVersion,
    pub module: String,
    pub name: String,
    /// Exported symbol returning `const FermixValueWitnessTable*`.
    pub vwt_symbol: String,
    /// Concrete runtime size in bytes for this library version (at least 1 for C23 storage).
    pub size: usize,
    /// Concrete runtime array stride in bytes.
    pub stride: usize,
    /// Concrete runtime alignment in bytes.
    pub align: usize,
    pub flags: ValueWitnessFlags,
    /// Exported witness lifecycle symbols.
    pub init_default_symbol: String,
    pub init_with_copy_symbol: String,
    pub assign_with_copy_symbol: String,
    pub destroy_symbol: String,
    /// Public fields exposed across the ABI boundary.
    pub public_fields: Vec<ResilientFieldDescriptor>,
    /// Full concrete layout (used only inside the defining library).
    pub concrete_layout: FrozenStructLayout,
}

/// Builds a `ValueWitnessTable` metadata descriptor for a `resilient struct`.
///
/// Uses major-epoch symbol mangling (`pin_minor_version = false`) so minor
/// ABI-compatible releases (e.g. v1.0 -> v1.1 with added private fields) export
/// identical symbol names while updating runtime `size`, `align`, and field offsets.
pub fn build_value_witness_table(
    def: &StructDef,
    abi_version: AbiVersion,
    target: &TargetAbi,
) -> Result<ValueWitnessTable, LayoutError> {
    build_value_witness_table_with_destructor(def, abi_version, target, false)
}

/// Builds a `ValueWitnessTable` metadata descriptor for a `resilient struct`,
/// optionally marking `ValueWitnessFlags::HAS_DESTRUCTOR` when the type
/// implements `Drop` (ADR-01).
pub fn build_value_witness_table_with_destructor(
    def: &StructDef,
    abi_version: AbiVersion,
    target: &TargetAbi,
    has_destructor: bool,
) -> Result<ValueWitnessTable, LayoutError> {
    if def.resilience != StructResilience::Resilient {
        return Err(LayoutError::ResilientTypeNotInlineable {
            struct_name: def.name.clone(),
            detail: "struct is marked `frozen`; ValueWitnessTable is only for `resilient` structs"
                .to_string(),
        });
    }

    let concrete_layout = compute_fields_layout(&def.module, &def.name, &def.fields, target)?;
    let module_segments: Vec<String> = def
        .module
        .split("::")
        .filter(|s| !s.is_empty())
        .map(ToString::to_string)
        .collect();

    let make_key = |sym_name: String, sig: String, kind: SymbolKind| SymbolKey {
        module_path: module_segments.clone(),
        name: sym_name,
        abi_version,
        pin_minor_version: false,
        signature: sig,
        kind,
    };

    let vwt_symbol = mangle_symbol(&make_key(
        format!("{}_vwt", def.name),
        format!("()->ptr<vwt:{}>", def.name),
        SymbolKind::ValueWitnessTable,
    ));
    let init_default_symbol = mangle_symbol(&make_key(
        format!("{}_init_default", def.name),
        format!("(ptr<{}>)->unit", def.name),
        SymbolKind::ResilientInit,
    ));
    let init_with_copy_symbol = mangle_symbol(&make_key(
        format!("{}_init_with_copy", def.name),
        format!("(ptr<{}>,ptr<{}>)->unit", def.name, def.name),
        SymbolKind::ResilientCopy,
    ));
    let assign_with_copy_symbol = mangle_symbol(&make_key(
        format!("{}_assign_with_copy", def.name),
        format!("(ptr<{}>,ptr<{}>)->unit", def.name, def.name),
        SymbolKind::ResilientAssign,
    ));
    let destroy_symbol = mangle_symbol(&make_key(
        format!("{}_destroy", def.name),
        format!("(ptr<{}>)->unit", def.name),
        SymbolKind::ResilientDestroy,
    ));

    let mut public_fields = Vec::new();
    for field in &concrete_layout.fields {
        if field.visibility != FieldVisibility::Public {
            continue;
        }
        let ty_fp = field.ty.fingerprint();
        let getter_symbol = mangle_symbol(&make_key(
            format!("{}_get_{}", def.name, field.name),
            format!("(ptr<{}>)->{ty_fp}", def.name),
            SymbolKind::ResilientFieldGetter,
        ));
        let setter_symbol = mangle_symbol(&make_key(
            format!("{}_set_{}", def.name, field.name),
            format!("(ptr<{}>,{ty_fp})->unit", def.name),
            SymbolKind::ResilientFieldSetter,
        ));
        public_fields.push(ResilientFieldDescriptor {
            name: field.name.clone(),
            ty: field.ty.clone(),
            concrete_offset: field.offset,
            getter_symbol,
            setter_symbol,
        });
    }

    let runtime_size = concrete_layout.c_storage_size();
    let runtime_stride = crate::layout::align_up(runtime_size, concrete_layout.align);

    Ok(ValueWitnessTable {
        magic: FERMIX_VWT_MAGIC,
        abi_version,
        module: def.module.clone(),
        name: def.name.clone(),
        vwt_symbol,
        size: runtime_size,
        stride: runtime_stride,
        align: concrete_layout.align,
        flags: ValueWitnessFlags::new(if has_destructor {
            ValueWitnessFlags::RESILIENT | ValueWitnessFlags::HAS_DESTRUCTOR
        } else {
            ValueWitnessFlags::RESILIENT | ValueWitnessFlags::TRIVIALLY_COPYABLE
        }),
        init_default_symbol,
        init_with_copy_symbol,
        assign_with_copy_symbol,
        destroy_symbol,
        public_fields,
        concrete_layout,
    })
}
