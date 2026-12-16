# Changelog

All notable changes to **Fermix** (`fermix-lang/fermix`) are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html) for formal `v*.*.*` releases.

## [Unreleased]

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
- **Stage-0 Mechanical Freeze (ADR-10)**: Rust Stage-0 (`Cargo.toml`, `Cargo.lock`, and `crates/` excluding `crates/fermix-std/runtime/`) is mechanically frozen in CI via `scripts/check_stage0_freeze.py` (`.github/workflows/pr-governance.yml`); all new compiler and language work targets self-hosted Stage-1.

[Unreleased]: https://github.com/fermix-lang/fermix/compare/nightly...HEAD
