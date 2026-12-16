<h3>English | <a href="README.zh-CN.md">简体中文</a></h3>

# Fermix (v0.2 Self-Hosted Compiler)

[![CI](https://github.com/fermix-lang/fermix/actions/workflows/ci.yml/badge.svg)](https://github.com/fermix-lang/fermix/actions/workflows/ci.yml)
[![License: Apache-2.0 OR MulanPSL-2.0](https://img.shields.io/badge/License-Apache--2.0%20OR%20MulanPSL--2.0-blue.svg)](LICENSE)

**Fermix** (named after *Fermions* and the Pauli exclusion principle — mirroring its core Mutable Value Semantics guarantee that no two exclusive `inout` references may overlap) is a clean-slate systems programming language designed for both humans and AI: zero-UB defaults, `'a`-free local Mutable Value Semantics (`let` / `inout` / `sink`), deterministic automatic `Drop` + `defer` + `@must_use`, non-escaping `subscript`/`yield` borrowed projections, definition-site generic checking, explicit capabilities (`using`), register-carried errors (`! E`), dual-track `where` contracts (`requires` vs `static requires`), fuel-bounded `comptime` metaprogramming, dual-track `frozen` / `resilient` stable ABI, and bidirectional C23 & Rust FFI.

- **Language Specification**: [SPEC.md](SPEC.md)
- **Roadmap & Public TODO**: [Discussion #33 — Roadmap & Public TODO](https://github.com/fermix-lang/fermix/discussions/33)
- **Architecture Decisions (ADR)**: [docs/DECISIONS.en.md](docs/DECISIONS.en.md) ([简体中文](docs/DECISIONS.md))
- **Stage-0 Freeze & Zero-Rust Self-Hosting**: [docs/STAGE0_FREEZE.md](docs/STAGE0_FREEZE.md) ([简体中文](docs/STAGE0_FREEZE.zh-CN.md))
- **FPGA SoC Firmware & C99/C23 HLS**: [docs/FPGA_HLS.md](docs/FPGA_HLS.md) ([简体中文](docs/FPGA_HLS.zh-CN.md)) · [`examples/fpga_dsp_axis.fmx`](examples/fpga_dsp_axis.fmx)
- **Ecosystem Repositories**: [`fermix-formal`](https://github.com/fermix-lang/fermix-formal) (Lean 4 metatheory) · [`fermix-wheels`](https://github.com/fermix-lang/fermix-wheels) (<!-- SSOT:fermix_wheels_count -->42<!-- /SSOT --> pure-Fermix systems wheels) · [`fermix-os`](https://github.com/fermix-lang/fermix-os) (bare-metal `x86_64` OS kernel) · [`.github`](https://github.com/fermix-lang/.github) (org control plane)
- **Contributor & Agent Guides**: [CONTRIBUTING.en.md](CONTRIBUTING.en.md) · [AGENTS.md](AGENTS.md) · [SECURITY.md](SECURITY.md)

## Workspace Layout (11 Zero-External-Dependency Crates)

- `crates/fermix-syntax` — Strict CFG UTF-8 lexer, recursive-descent + Pratt parser (`subscript`/`yield`, `static requires`, `@must_use`), human & JSON diagnostics.
- `crates/fermix-comptime` — Fuel-bounded `comptime` evaluator, `SoA` expansion, generic monomorphization.
- `crates/fermix-check` — Definition-site generic bound checker, local MVS borrow/aliasing checker, deterministic `Drop` & `@must_use` analyzer, non-escaping `subscript`/`yield` projection verifier, capability (`Alloc`/`IO`/`FFI`) checker, dual-track `where` interval contract verifier, exhaustive `match` (`E3005`) & interface (`E3006`) checks.
- `crates/fermix-abi` — Deterministic `frozen` layout engine, `resilient` `"FMX1"` (`0x464D_5831`) Value Witness Tables (with `HAS_DESTRUCTOR` wired to `Drop`), SHA-256 `fermix_v1__` symbol mangler.
- `crates/fermix-codegen` — Structured MIR and cross-platform strict ISO C23 first-class backend (auto-detecting `CC` / `gcc` / `clang` / `zig cc`).
- `crates/fermix-codegen-x86` — **Experimental** `x86_64-linux-sysv` assembly backend with DWARF `.debug_line` directives.
- `crates/fermix-ffi-c` — Bidirectional C11/C23 header importer and C23/C++23 header exporter.
- `crates/fermix-ffi-rust` — Zero-`unsafe` Fermix-to-Rust binding generator and declarative `fermix_export!` macro.
- `crates/fermix-std` — Minimal standard library (`Vec`, `Str`, `HashMap`, generational `Arena` + `compact()`, `UninitBuf`, `IO`/`OS`) with cross-platform C23 static runtime builder.
- `crates/fermix-pkg` — `fermix.toml` manifest parser, multi-file `import` resolver, idempotent `fmt`, and JSON-RPC LSP core.
- `crates/fermix-cli` — Unified `fermix` CLI (`check`, `build`, `run`, `test`, `fmt`, `import-c`, `export-h`, `bindgen-rust`, `lsp`).
- `bootstrap/` — Self-hosting Stage-1 compiler (`bootstrap/stage1/{fermix1.fmx,stdlib_core.fmx,stdlib_generic.fmx,src/,tests/}` (including native generic `Vec[T]`, `HashMap[K, V]`, and `RingBuf[T]`)) and auditable plain-text ISO C23 seed (`bootstrap/seed/fermix1.c`).
- `examples/` — Runnable `.fmx` examples (`enum_match`, `error_handling`, `interface_dispatch`, `drop_raii`, `subscript_yield`, `static_contracts`, `generic_bounds`, `resilient_export`, `c_ffi_math`) plus the cross-version resilient ABI hot-upgrade showcase (`examples/resilient_abi_upgrade/`).
- `editors/vscode-fermix/` — Minimal VS Code `.fmx` syntax highlighting extension.
- `install.sh` — Zero-Rust POSIX installer building `fermix` directly from the ISO C23 seed.

## Self-Hosting, ABI v1.0.0-beta.1 Freeze & Zero-Rust Bootstrap

- **ABI v1.0.0-beta.1 (`1.0.0-beta.1`) Golden Snapshot Gate**: All ABI v1.0.0-beta.1 C89/C99/C23 freestanding headers, Rust bindings, and `"FMX1"` resilient ABI outputs are locked byte-for-byte in CI by `scripts/verify-abi-v1-rc.py` (`tests/abi_v1_rc_golden/`).
- **Stage-0 Mechanical Freeze Gate**: Per [ADR-10](docs/DECISIONS.en.md#adr-10), Rust Stage-0 (`Cargo.toml`, `Cargo.lock`, and `crates/` excluding the shared C23 runtime `crates/fermix-std/runtime/`) is now **mechanically frozen in CI** (`.github/workflows/stage0-freeze.yml`, emergency override via the `stage0-break-glass` label + mandatory full bootstrap parity via `python3 scripts/verify-bootstrap.py --with-stage0`). All subsequent `#52`, `#32` remaining items, `#31`, `#34`, and `#35` work proceeds strictly in self-hosted Stage-1 (`bootstrap/stage1/`, where `#30` native generic containers `Vec[T]`/`HashMap[K, V]`/`RingBuf[T]` now live in `stdlib_generic.fmx`).

You can install `fermix` or verify the entire self-hosting fixed-point chain and ABI v1.0.0-beta.1 golden snapshots with **zero Rust installed** (only a C23 compiler):

```bash
# Zero-Rust one-line install (remote)
curl -fsSL https://raw.githubusercontent.com/fermix-lang/fermix/main/install.sh | sh

# Or install directly from a local checkout
sh install.sh --from-local

# One-command zero-Rust seed-first bootstrap & ABI v1.0.0-beta.1 golden snapshot verification (requires Python 3)
python3 scripts/verify-bootstrap.py
python3 scripts/verify-abi-v1-rc.py
```

### Stage-1 CLI Usage (`fermix build|run|test|check|emit|emit-lean|emit-core|emit-tv|export-h|bindgen-rust|emit-fmxi|cache|version`)

```bash
# Build and run with the ADR-08 content-addressed build cache
fermix build examples/enum_match.fmx -o /tmp/enum_match
fermix run examples/enum_match.fmx
fermix test bootstrap/stage1/tests/test_stdlib_core.fmx
fermix check bootstrap/stage1/fermix1.fmx

# Export C23 headers, zero-unsafe Rust bindings, and standalone Lean 4 (`fmx-lean-v1`) proofs
fermix export-h examples/resilient_export.fmx -o /tmp/resilient_export.h
fermix bindgen-rust examples/resilient_export.fmx -o /tmp/resilient_export.rs
fermix emit-fmxi examples/resilient_export.fmx /tmp/resilient_export.fmxi
fermix emit-lean bootstrap/stage1/tests/test_verify_and_audit.fmx /tmp/obligations.lean
fermix emit-core bootstrap/stage1/tests/test_core_ir_lowering.fmx /tmp/core_ir.fcore
fermix emit-tv bootstrap/stage1/tests/test_core_ir_lowering.fmx /tmp/tv_witness.json

# Emit ISO C23/C99/C89 (`hosted`, bare-metal `--profile=freestanding`, `--profile=audit`, or `--profile=verify`)
fermix emit --lib examples/resilient_export.fmx /tmp/resilient_export
fermix emit --lib --profile=freestanding --c-std=c89 bootstrap/stage1/tests/test_freestanding_c_std.fmx /tmp/fs_c89
fermix emit --lib --profile=audit --c-std=c99 bootstrap/stage1/tests/test_verify_and_audit.fmx /tmp/audit_c99
fermix cache status --format=json   # also: cache status | cache gc | cache clean
fermix version --format=json        # also: fermix --version | -V
fermix help                         # also: fermix --help | -h | fermix <cmd> --help
fermix check --comptime-fuel=1000000 examples/hello.fmx
```

### Resilient ABI Hot-Upgrade Showcase (Zero-`unsafe` Rust Caller)

Verify cross-version `resilient` `.so` hot-upgrading — swapping an updated Fermix shared library underneath an unchanged, zero-`unsafe` Rust caller binary without recompiling the caller:

```bash
python3 examples/resilient_abi_upgrade/verify_hot_upgrade.py
```

### Editor Support (VS Code)

A minimal `.fmx` syntax highlighting extension is available in `editors/vscode-fermix/`. Copy or symlink it into `~/.vscode/extensions/` (or open it in VS Code Extension Development Host) for immediate `.fmx` syntax highlighting.

See [docs/STAGE0_FREEZE.md](docs/STAGE0_FREEZE.md) ([简体中文](docs/STAGE0_FREEZE.zh-CN.md)) for the formal freeze policy, CI enforcement rules, seed refresh steps, and Stage-1 architecture summary.

## Quick Start

Requires Rust (Edition 2024) and a C23-capable compiler (`gcc`, `clang`, or `zig cc`) on `PATH` (or `CC`).

```bash
# Run formatting, clippy, workspace tests, ABI snapshot, and governance gates
cargo fmt --all -- --check
cargo clippy --workspace --all-targets -- -D warnings
RUSTFLAGS="-D warnings" cargo test --workspace
python3 scripts/verify-abi-v1-rc.py
python3 scripts/verify-governance.py

# Build the release `fermix` CLI
cargo build --release --bin fermix

# Check and run examples
./target/release/fermix check examples/drop_raii.fmx
./target/release/fermix check examples/subscript_yield.fmx
./target/release/fermix check examples/static_contracts.fmx
./target/release/fermix check examples/generic_bounds.fmx
./target/release/fermix test examples/enum_match.fmx
./target/release/fermix test bootstrap
```

## License

Dual-licensed under either of:

- Apache License, Version 2.0 ([LICENSE](LICENSE))
- Mulan Permissive Software License, Version 2 ([LICENSE-MULAN](LICENSE-MULAN))

at your option.
