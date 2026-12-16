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
