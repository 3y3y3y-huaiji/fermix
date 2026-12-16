# Fermix ABI v1.0.0-beta.1 Specification (`FMX1`, Core B1–B26)

This document specifies the canonical **Fermix ABI v1.0.0-beta.1** (`FMX1`) C/FFI contract implemented by the zero-Rust Stage-1 self-hosting compiler (`fermix`, `AbiModule` SSOT) and enforced by `scripts/verify-abi-v1-rc.py`.

## Platform & Representation Guarantees (B3, B9–B10, B15, B20–B21)

- **Byte Order & Integer Arithmetic (B20)**: Little-Endian, Two's Complement signed integers (`int8_t`..`int64_t`, `uint8_t`..`uint64_t`, `ptrdiff_t`, `size_t`).
- **Boolean Representation (B10)**: 1-byte `bool` restricted to `{0, 1}` (`_Static_assert(sizeof(bool) == 1)`).
- **Fixed Enum Width (B3)**: All public unit enums use explicit `typedef uint32_t <Name>;` with an accompanying anonymous `enum { ... };` (and `#[repr(u32)]` in Rust bindings) to eliminate compiler-dependent `enum` widths (`-fshort-enums` safe).
- **Strings (`fmx_str_t` vs `CStr`, B9, B20)**:
  - `fmx_str_t`: `typedef struct fmx_str_t { const uint8_t *ptr; size_t len; } fmx_str_t;` — non-NUL-terminated UTF-8 byte slice view.
  - `CStr`: `const char *` — NUL-terminated C string pointer for legacy libc/POSIX interop.
- **Closures (B15)**: `FmxClosure` is a 16-byte (LP64) / 8-byte (ILP32) fat pair `{ FmxClosureFn fn; void *env; }`.
- **No-Unwind Contract (B21)**: Fermix never unwinds stacks across FFI boundaries (no C++ exceptions, no DWARF unwinding). Recoverable errors return 16-byte dual-register `T ! E` structs; unrecoverable faults call `FMX_NORETURN void fermix_trap_code(uint32_t trap_code);`.

## Calling Convention, Parameters & Tagged Types (B1–B2, B5, B7–B8, B19, B22)

- **Fallible Return `T ! E` (B1)**: Lowered to a compact union struct suitable for 16-byte dual-register SysV AMD64 / AAPCS64 returns:
  ```c
  typedef struct __fmx_res_T_E {
      uint8_t is_ok;
      union {
          C_T ok;      /* uint8_t _unit; when T is () or void */
          C_E err;
      } u;
  } __fmx_res_T_E;
  ```
- **Read-Only Borrows `in T` (B2)**: Lowered to `const C_T * FMX_RESTRICT` in C headers and `*const T` / `&T` in Rust bindings. Mutable borrows `inout T` lower to `C_T * FMX_RESTRICT`.
- **Tagged `frozen enum` (B8)**: Deterministic C layout with explicit 32-bit tag and `payload` union (no implicit Extra Inhabitants):
  ```c
  typedef struct MyEnum {
      uint32_t tag;
      union { ... } payload;
  } MyEnum;
  ```
- **ZST & Capability Erasure (B19)**: Zero-sized types (`()`, `void`, empty unit structs) and stateless capability tokens (`FsCap`, `NetCap`, `Alloc`) are erased completely from exported C ABI parameter lists.
- **Entry Point Capability (B5)**: `fn main()` implicitly holds `using (FFI)` while still requiring explicit `using (Mem)` / `using (Asm)` / `using (Spawn)` for unsafe memory, inline assembly, or concurrency.
- **Symbol Visibility & Generics (B22)**: Exported C ABI symbols carry `FMX_EXPORT` (`__attribute__((visibility("default")))` / `__declspec(dllexport)`), while non-exported internal functions and generic monomorphs remain `static` / `FMX_HIDDEN` and are never exported as stable ABI symbols.

## Header Hygiene & Profiles (B6–B7, B16, B20)

- **Unique C89-Safe Header Guards (B6)**: Every generated header emits `#ifndef FERMIX_ABI_<MODULE_UPPER>_H` / `#define FERMIX_ABI_<MODULE_UPPER>_H` (plus `#pragma once` on C99/C23) and compiles cleanly under `gcc -std=c89 -pedantic -ffreestanding`.
- **Lock-Free Atomics Guard (B16)**: `<stdatomic.h>` and `_Static_assert(ATOMIC_POINTER_LOCK_FREE == 2, ...)` are guarded by `#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L && !defined(__STDC_NO_ATOMICS__)` so C89/C99 consumers never fail.
- **Noreturn Trap Contract (B7)**: `fermix_trap_code(uint32_t trap_code)` is annotated with `FMX_NORETURN` (`[[noreturn]]` in C23, `_Noreturn` in C11, `__attribute__((noreturn))` on GCC/Clang, empty in portable C89).
- **Kernel Profile (`--profile=kernel` / `--profile=fmx-kernel`, B20)**: Enables freestanding codegen with zero hosted libc dependencies and documents the required x86_64 kernel C flags (`-ffreestanding -fno-builtin -mno-red-zone -mno-sse -mno-avx`).

## Resilient ABI & Value Witness Table `"FMX1"` (B4, B13–B14, B17–B18, B24)

- **Canonical `"FMX1"` VWT (B4, B13–B14, B17–B18)**:
  - Stored in `.rodata` via the module-namespaced symbol `FMX_EXPORT extern const fermix_vwt_t fmx_vwt_<module>_<Type>;` (auto-emitted by Stage-1 C23 codegen along with 6 static lifecycle witness trampolines) with zero hidden global or TLS state.
  - Fields (zero implicit padding between `flags` and `size`): `uint32_t magic` (`0x464D5831`, offset 0), `uint32_t vwt_size` (offset 4), `uint32_t flags` (offset 8), `uint16_t abi_minor` (offset 12, `0` for `1.0`), `uint16_t proof_alg` (offset 14, `FERMIX_PROOF_ALG_NONE = 0U`, `FERMIX_PROOF_ALG_SHA256 = 1U`, `FERMIX_PROOF_ALG_BLAKE3 = 2U`), `uint64_t size` (offset 16), `uint64_t align`, `uint64_t stride` (`align_up(size, align)`), `uint8_t proof_hash[32]` (algorithm-agnostic), six lifecycle function pointers (`init_default`, `init_with_copy`, `assign_with_copy`, `destroy`, `init_with_take`, `assign_with_take`), and `uint64_t reserved[2]`.
  - **`reserved[2]` Contract**: v1.0 producers MUST zero-initialize `reserved[0] = 0; reserved[1] = 0;` and consumers MUST NOT read `reserved[2]` unless the corresponding feature flag is set.
  - Feature flags: low 16-bit `FERMIX_VWT_FLAG_COMPAT_MASK` (`0x0000FFFF`, including `FERMIX_VWT_FLAG_TRIVIAL = 1u << 0` and `FERMIX_VWT_FLAG_BITWISE_TAKABLE = 1u << 1`), high 16-bit `FERMIX_VWT_FLAG_INCOMPAT_MASK` (`0xFFFF0000`).
- **"Born Frozen" Compatibility Rule (B24)**: Switching an existing public type between `frozen` (transparent layout) and `resilient` (opaque handle + VWT) is a breaking ABI change and is rejected by `verify_born_frozen_compat()` in `scripts/verify-abi-v1-rc.py`.
- **Stable Plain-Text Module Interface `.fmxi` (B26)**:
  - Emitted deterministically from the canonical `AbiModule` SSOT via `fermix emit-fmxi <input.fmx> [out.fmxi | -o <out.fmxi>]`.
  - Contains the header `// fermix-module-interface v1.0`, `abi_version = "FMX1";`, `endian = "little";`, public `enum`, `@frozen`, and opaque `@resilient` type declarations, `@export("C") pub fn` signatures preserving `in`/`inout`/`sink` parameter modes and `T ! E` fallible returns (with ZST/capability erasure), and a `vwt fmx_vwt_<module>_<Type>` contract summary for resilient types.
  - Strictly excludes private implementation bodies, private resilient fields, and generic monomorphizations, and is golden-snapshot verified by `scripts/verify-abi-v1-rc.py`.
## Monotonic-Prefix Protocol Witness Table (`FmxPwtHeader` / `fermix_pwt_t`, `"FMX1"`, `v1.0.0-beta.2` / `#138`)

For dynamically dispatched resilient interfaces across shared-library boundaries, Fermix defines a static, immutable **Monotonic-Prefix Protocol Witness Table (PWT)** stored in `.rodata` with zero heap allocation, zero global metadata cache, and full `--profile=freestanding` / `--profile=kernel` compatibility. Intra-module, static, and `@flatten` calls remain 100% monomorphized with zero PWT indirection.

- **Canonical C23/C99/C89-Compatible `FmxPwtHeader` (`fermix_pwt_t`) Layout (40 bytes, 0 bytes implicit padding on `LP64` & `ILP32`)**:
  ```c
  #ifndef FERMIX_PWT_T_DEFINED
  #define FERMIX_PWT_T_DEFINED
  #define FERMIX_PWT_MAGIC        UINT32_C(0x464D5831) /* "FMX1" */
  #define FERMIX_PWT_ABI_MAJOR    1U
  #define FERMIX_PWT_HEADER_BYTES 40U

  typedef struct FmxPwtHeader {
      uint32_t abi_magic;       /* offset  0..4  ( 4 B): 0x464D5831 ("FMX1") */
      uint16_t abi_major;       /* offset  4..6  ( 2 B): 1U for ABI v1.x */
      uint16_t abi_minor;       /* offset  6..8  ( 2 B): 0U for v1.0, monotonic minor revision */
      uint32_t table_bytes;     /* offset  8..12 ( 4 B): 40 + slot_count * sizeof(void (*)(void)) */
      uint32_t slot_count;      /* offset 12..16 ( 4 B): populated trailing method witness slots */
      uint64_t interface_hash;  /* offset 16..24 ( 8 B): 64-bit truncated SHA-256 of canonical interface ID */
      uint64_t reserved[2];     /* offset 24..40 (16 B): MUST be zero-initialized by producers */
  } FmxPwtHeader;
  typedef FmxPwtHeader fermix_pwt_t;
  #endif
  ```
  - **Zero Implicit Padding Guarantee**: Every field sits at its natural alignment boundary (`0, 4, 6, 8, 12, 16, 24`) and `sizeof(FmxPwtHeader) == 40` (`40 % 8 == 0` and `40 % 4 == 0`), guaranteeing zero internal or tail padding on both `LP64` and `ILP32` and natural pointer alignment (`8` B on `LP64`, `4` B on `ILP32`) for the immediately following function-pointer slot table at offset `40`.
  - **`reserved[2]` Zero-Initialization Contract**: Producers MUST zero-initialize `reserved[0] = 0; reserved[1] = 0;`; consumers MUST NOT read `reserved[2]` unless a future compatible feature contract explicitly enables it.
  - **Concrete Table & Namespaced `.rodata` Symbol**: Each resilient interface conformance emits an immutable `.rodata` table `typedef struct FmxPwt_<module>_<Interface> { FmxPwtHeader header; <slot_fn_ptrs...>; } FmxPwt_<module>_<Interface>;` exported under `FMX_EXPORT extern const FmxPwt_<module>_<Interface> fmx_pwt_<module>_<Interface>_for_<Type>;` to prevent ELF global symbol collisions across loaded `.so` libraries.
- **Monotonic-Prefix Evolution Constitution**:
  - **Append-Only Slots**: Minor interface upgrades (`v1.x -> v1.(x+1)`) may ONLY append new method witness slots at the tail (`index >= old_slot_count`), and every appended method MUST provide a static default-implementation fallback thunk so newer callers remain binary-compatible with older providers.
  - **Forbidden Mutations (Hard ABI Break)**: Reordering existing slots, deleting or truncating any existing slot, changing an existing slot's parameter/return ABI signature or calling convention, or changing `interface_hash` / `abi_major` within the same major ABI line is a hard ABI break.
  - **Prefix Subtyping**: Provider table `P_new` is a monotonic-prefix subtype of `P_old` iff `abi_magic == 0x464D5831`, `abi_major` and `interface_hash` match, `P_new.slot_count >= P_old.slot_count`, `P_new.table_bytes == 40 + P_new.slot_count * sizeof(void (*)(void))`, and every prefix slot `i < P_old.slot_count` preserves its exact index and ABI signature.
- **Caller-Side `table_bytes` / `slot_count` Bounds Check & Static Fallback Thunk Dispatch**:
  - Before invoking slot `i` (`0`-indexed) through `const FmxPwtHeader *pwt`, the caller validates `pwt->abi_magic == FERMIX_PWT_MAGIC`, `pwt->abi_major == FERMIX_PWT_ABI_MAJOR`, and `pwt->interface_hash == EXPECTED_HASH`, then checks both slot count and byte length:
    `needed_bytes = FERMIX_PWT_HEADER_BYTES + ((size_t)(i) + 1U) * sizeof(void (*)(void))`.
  - If `i < pwt->slot_count && needed_bytes <= (size_t)pwt->table_bytes` and the slot pointer at byte offset `40 + i * sizeof(void (*)(void))` is non-NULL, the caller invokes the provider's witness slot directly.
  - Otherwise (e.g., a `v1.1` caller invoking a newly appended slot against an un-recompiled `v1.0` provider), the caller invokes its own statically linked default-implementation fallback thunk `fmx_pwt_default_<module>_<Interface>_<method>(...)` — never reading out of bounds, never allocating on the heap, and never consulting a global runtime cache.
- **`.fmxi`, `export-h`, and `bindgen-rust` Emission Rules**:
  - **`.fmxi`**: Emits `pwt fmx_pwt_<module>_<Interface> abi_minor=<N> slots=<K> hash=0x<16-hex>` followed by ordered `slot[i]: <method>(<params>) -> <ret> [default];` entries so mechanical ABI checks verify monotonic-prefix compatibility and reject slot reordering, deletion, or signature drift.
  - **`export-h` (C23/C99/C89)**: Emits the `FERMIX_PWT_T_DEFINED` guard, `FmxPwtHeader` / `fermix_pwt_t`, C11/C23-guarded `_Static_assert(sizeof(FmxPwtHeader) == 40, ...)`, concrete `FmxPwt_<module>_<Interface>` structs, `FMX_EXPORT extern const` witness declarations, and `static FMX_INLINE` caller-side dispatch helpers implementing the `slot_count` + `table_bytes` check and static default fallback thunk.
  - **`bindgen-rust`**: Emits `#[repr(C)] pub struct FmxPwtHeader` (40 bytes, matching field order and types), `#[repr(C)]` concrete PWT structs with `Option<unsafe extern "C" fn(...)>` slot pointers, and safe inline Rust dispatch helpers enforcing the identical `slot_count` + `table_bytes` bounds check and default fallback contract.

## Explicit `@export` Resilient Generics via VWT Dictionaries (`FmxGenericBufHandle`, `"FMX1"`, `v1.0.0-beta.2` / `#138`)

For cross-library generic APIs whose type parameters may be instantiated with `resilient struct` types across shared-library (`.so` / `.dylib` / `.dll`) boundaries, Fermix defines an **explicit opt-in ABI-erased generic calling convention** driven by static `"FMX1"` Value Witness Table (`fermix_vwt_t`) dictionaries — with zero global metadata cache, zero runtime type registry, and full `--profile=freestanding` / `--profile=kernel` compatibility.

- **3-Word Fixed Handle Layout (`FmxGenericBufHandle`, 24 bytes on `LP64`, 0 bytes implicit padding)**:
  ```c
  #ifndef FERMIX_GENERIC_BUF_HANDLE_DEFINED
  #define FERMIX_GENERIC_BUF_HANDLE_DEFINED
  #define FERMIX_GENERIC_BUF_HANDLE_LP64_BYTES 24U

  typedef struct FmxGenericBufHandle {
      void *ptr;        /* offset  0..8  on LP64 (8 B): backing element buffer (NULL when cap == 0) */
      uint64_t len;     /* offset  8..16 on LP64 (8 B): initialized element count (len <= cap) */
      uint64_t cap;     /* offset 16..24 on LP64 (8 B): allocated element capacity */
  } FmxGenericBufHandle;
  #endif
  ```
  - **Layout Invariance Across `ResilientT` Evolution**: `FmxGenericBufHandle` is a fixed 3-word handle (`24` bytes on `LP64`, `alignof(FmxGenericBufHandle) == 8`, offsets `0`, `8`, `16` with zero implicit internal or tail padding). Its size, alignment, and field offsets are **strictly invariant** when an underlying resilient element type `ResilientT` grows or changes alignment across minor ABI upgrades (e.g., `v1.0`: `size = 12, align = 4 -> stride = 12` to `v1.1`: `size = 20, align = 8 -> stride = 24`), so compiled callers and generic container libraries remain binary-compatible without recompilation.
- **Implicit VWT Dictionary Passing**:
  - Every explicit `@export` resilient generic function receives one implicit `const fermix_vwt_t *T_vwt` dictionary parameter per resilient type parameter `T` (in declaration order, paired with any `const FmxPwtHeader *` interface witness pointers for `where T: Interface` bounds).
  - **Stride & Element Addressing**: The callee reads `size = T_vwt->size`, `align = T_vwt->align`, and `stride = T_vwt->stride` (`((size + align - 1) / align) * align`, satisfying `align | stride` and `size <= stride < size + align`). Element `i` (`0 <= i < len <= cap`) resides at byte offset `i * stride` from `(uint8_t *)handle->ptr`, guaranteeing natural `align`-byte alignment (`align | (i * stride)`), pairwise disjoint element slots `[i * stride, i * stride + size)` for `i != j`, and capacity-bounded allocation safety (`i * stride + size <= cap * stride`).
  - **Lifecycle Dispatch (Zero Global Cache, 100% Freestanding)**: Element default-initialization, copy, move/take, and destruction dispatch directly through `T_vwt->init_default`, `T_vwt->init_with_copy`, `T_vwt->assign_with_copy`, `T_vwt->init_with_take`, `T_vwt->assign_with_take`, and `T_vwt->destroy` (or bitwise `memcpy`/`memmove` fast-paths when `FERMIX_VWT_FLAG_TRIVIAL` / `FERMIX_VWT_FLAG_BITWISE_TAKABLE` is set). No global metadata cache, TLS, or hosted libc runtime is required.
- **Dual-Path Compilation & `@flatten` Prohibition (`E6001`)**:
  - **Monomorphized Fast Path (Default)**: All intra-module generic calls, static-link generic calls, and `@flatten` functions remain **100% monomorphized** at compile time with zero indirection, zero `FmxGenericBufHandle` erasure, and zero VWT dictionary lookups.
  - **Compile-Time Prohibition (`E6001`)**: Mixing `@flatten` with cross-boundary ABI-erased resilient generics (annotating an `@export` ABI-erased generic function with `@flatten`, or calling an ABI-erased VWT-dictionary generic from inside a `@flatten` function) is a hard compile-time error (`E6001`), because dynamic VWT function-pointer dispatch violates `@flatten`'s zero-indirect-call and zero-overhead flattening contract.
- **`.fmxi`, `export-h`, and `bindgen-rust` Emission Rules**:
  - **`.fmxi`**: Records explicit `@export` resilient generic declarations with their type parameters and `vwt_dict(T: const fermix_vwt_t *)` contract while continuing to exclude all internal monomorphizations.
  - **`export-h` (C23/C99/C89)**: Emits the `FERMIX_GENERIC_BUF_HANDLE_DEFINED` guard, `FmxGenericBufHandle` struct, C11/C23-guarded LP64 `_Static_assert(sizeof(FmxGenericBufHandle) == 24, ...)` and `offsetof` assertions, and `const fermix_vwt_t *T_vwt` parameters on exported resilient generic prototypes.
  - **`bindgen-rust`**: Emits `#[repr(C)] pub struct FmxGenericBufHandle { pub ptr: *mut core::ffi::c_void, pub len: u64, pub cap: u64 }` and matching `extern "C"` prototypes passing `*const fermix_vwt_t`.
