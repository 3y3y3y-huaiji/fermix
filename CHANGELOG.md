# Changelog

All notable changes to **Fermix** (`fermix-lang/fermix`) are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html) for formal `v*.*.*` releases.

## [Unreleased]

### Added
- **Fermix ABI 1.0.0-beta.2 Specification — Frozen (`docs/abi.md`, wire-compatible `"FMX1"` header, anchored by `fermix-formal` `v1.0.0-beta.2`)**: Formally froze the `1.0.0-beta.2` ABI contract atop the wire-compatible 40-byte `"FMX1"` VWT/PWT header (compiler `v1.0.0-beta.2` release remains upcoming on `main`):
  - **Dynamic Polymorphism, Escaping Closures, Async Non-Binding & SIMD Boundary (`#98`, `#197`, `#203`, `#206`)**: `dyn Interface` 2-word fat pointers anchored to `FmxPwtHeader` with contravariant `using(...)` checks (`E1011`), `sink fn` escaping owned closures with LIFO `drop` vtables (`E1002`/`E5001`), module-internal zero-hidden-alloc `async fn`/`.await` state machines (`E5003`–`E5005`, intentionally non-binding to `export "C"`), and `Simd[T, N]` by-value boundary prohibition (`E6002`).
  - **Library Profile & Zero-`stdio` Freestanding Trap Contract (`#200`, `#208`, `#199`)**: `--profile=library` and `--trap=hook` (`fermix_trap_code` C ABI) zero-`stdio`/zero-`abort` host callback contract, plus Android API < 29 `timespec_get` runtime compatibility.
  - **Provenance, Drift Detection & Bidirectional C/Rust Interop (`#201`, `#202`, `#205`, `#84`, `#210`)**: `--with-provenance` opt-in header identity, zero-dependency `scripts/abi_diff.py` text diff tool, machine-readable `capabilities` / `--explain-abi` + JSON `fix_id`, and Stage-1 `import-h`.
  - **`FMXPKG1` `.fmxlib` Container, Crypto-Agile Inline Signing Envelope & L1–L5 Capability Attenuation (`#84`, `#198`, `#209`, `#211`, `#252`)**: Deterministic 40B `FMXPKG1` container, 16B inline signing header (`SHA-256`/`SM3`, Core Mandatory PQ/Hybrid `0x0002`–`0x0009` including NIST Level-5 `ML-DSA-87`, `ECDSA-P384 + ML-DSA-87`, and `Ed448 + ML-DSA-87`, Ring 3-B capped legacy classical interop `0x0101`–`0x0103` with `0x0101` `ECDSA-P256-Raw` deprecated and fail-closed by default unless explicitly opted in via `allow_deprecated_legacy = true`), `fermix.toml` `allow_caps`, and O(1) zero-heap `attenuate(p, ev, r)` lattice anchored in `fermix-formal` `v1.0.0-beta.2` (`FermixFormal/CapAttenuation.lean`).

### Removed
- **Global `--relaxed` capability bypass (`#210`)**: Removed; strict `using(...)` capability checking applies universally across all compilation, export, and packaging modes.

## [1.0.0-beta.1]

### Added
- **Stage-1 Zero-Rust Self-Hosting Bootstrap**: Complete pure-Fermix Stage-1 compiler (`bootstrap/stage1/fermix1.fmx`) with deterministic fixed-point C23 seed (`bootstrap/seed/fermix1.c`) verified via `scripts/verify-bootstrap.py --from-seed`.
- **Minimal Orthogonal F-Core IR**: Desugaring and lowering pipeline (`fermix emit-core`) normalizing high-level constructs into a compact core representation before codegen and formal extraction.
- **Resilient ABI v1.0.0-beta.1 (`1.0.0-beta.1`)**: Hardened `"FMX1"` opaque value-witness table (VWT) layout, fallible `! E` ABI contracts, freestanding `fermix_trap_code` C ABI, LP64/ILP32 layout probes, and golden snapshot gate (`scripts/verify-abi-v1-rc.py`).
- **Bare-Metal OS Primitives**: Native `@asm` under `raw(Asm)` with immediate constraints and multiline assembly literals, `@global_asm`, `@naked`, `@section`, `@align`, `@interrupt`, `static var`, `@packed`, `@offset_of`, `@alignof`, and explicit atomic memory orderings.
- **Native Generic Containers & Closures**: Stage-1 standard library generic containers (`Vec[T]`, `HashMap[K, V]`, `RingBuf[T]` in `bootstrap/stage1/stdlib_generic.fmx`), non-escaping stack closures (including nested closures), capability aliases, and type aliases.
- **Formal Verification & Lean 4.36 Triple-Check**: Upgraded `fermix emit-lean` (`fmx-lean-v2`) backend with `BitVec`/`bv_decide` extraction, loop invariants, TCB boundaries, and CI triple-check gate (`scripts/verify-lean-triple-check.py`).
- **Bounds-Check Elimination & Diagnostics UX**: Windowed, fixed-window offset, and relaxed bitmask BCE, early-exit slice-length guard propagation, comptime fuel budgets, structured `--format=json` diagnostics, and VS Code extension hints.
- **Resilient ABI Evolution & Adversarial Gates**: Monotonic-prefix Protocol Witness Tables (PWT), explicit `@export` resilient generics via `"FMX1"` VWT dictionaries, generic/bidirectional `.so` hot-upgrade coverage, and the C/C++/Rust adversarial ABI gate (`scripts/verify-abi-adversarial.py`).
- **Release & Quality Automation**: Automated nightly and SemVer `v*.*.*` GitHub Release workflow (`.github/workflows/release.yml`) and scheduled ASan/UBSan parser fuzzing & performance regression workflow (`.github/workflows/fuzz-perf.yml`, `scripts/run_fuzz_perf.py`).

### Changed
- **Stage-0 Mechanical Freeze (ADR-10)**: Rust Stage-0 (`Cargo.toml`, `Cargo.lock`, and `crates/` excluding `crates/fermix-std/runtime/`) is mechanically enforced in CI via `scripts/verify-governance.py` (`check_zero_external_deps`) and `.github/workflows/pr-governance.yml`; all new compiler and language work targets self-hosted Stage-1.

[Unreleased]: https://github.com/fermix-lang/fermix/compare/nightly...HEAD
[1.0.0-beta.1]: https://github.com/fermix-lang/fermix/releases/tag/v1.0.0-beta.1
