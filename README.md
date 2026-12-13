<h3>English | <a href="README.zh-CN.md">简体中文</a></h3>

# Fermix (v0.2 Stage-0 Compiler)

[![CI](https://github.com/3y3y3y-huaiji/fermix/actions/workflows/ci.yml/badge.svg)](https://github.com/3y3y3y-huaiji/fermix/actions/workflows/ci.yml)
[![License: Apache-2.0 OR MulanPSL-2.0](https://img.shields.io/badge/License-Apache--2.0%20OR%20MulanPSL--2.0-blue.svg)](LICENSE)

**Fermix** (named after *Fermions* and the Pauli exclusion principle — mirroring its core Mutable Value Semantics guarantee that no two exclusive `inout` references may overlap) is a clean-slate systems programming language designed for both humans and AI: zero-UB defaults, `'a`-free local Mutable Value Semantics (`let` / `inout` / `sink`), deterministic automatic `Drop` + `defer` + `@must_use`, non-escaping `subscript`/`yield` borrowed projections, definition-site generic checking, explicit capabilities (`using`), register-carried errors (`! E`), dual-track `where` contracts (`requires` vs `static requires`), fuel-bounded `comptime` metaprogramming, dual-track `frozen` / `resilient` stable ABI, and bidirectional C23 & Rust FFI.

- **Language Specification**: [SPEC.md](SPEC.md)
- **Architecture Decisions (ADR)**: [docs/DECISIONS.en.md](docs/DECISIONS.en.md) ([简体中文](docs/DECISIONS.md))
- **Stage-0 Freeze & Zero-Rust Self-Hosting**: [docs/STAGE0_FREEZE.md](docs/STAGE0_FREEZE.md) ([简体中文](docs/STAGE0_FREEZE.zh-CN.md))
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
- `bootstrap/` — Stage-1 self-hosting prototype (lexer, parser, bytecode compiler, and stack VM written in pure Fermix).
- `examples/` — Runnable `.fmx` examples (`enum_match`, `error_handling`, `interface_dispatch`, `drop_raii`, `subscript_yield`, `static_contracts`, `generic_bounds`, `resilient_export`, `c_ffi_math`).

## Self-Hosting & Zero-Rust Bootstrap

Per [ADR-10](docs/DECISIONS.en.md#adr-10), Rust Stage-0 (`crates/`) is frozen in maintenance-only mode and all new compiler work proceeds in pure Fermix under `bootstrap/stage1/`. You can verify the entire self-hosting fixed-point chain with **zero Rust installed** (only a C23 compiler and Python 3):

```bash
# One-command zero-Rust bootstrap & fixed-point verification
python3 scripts/verify-bootstrap.py --from-seed
```

### Stage-1 CLI Usage (`emit` / `check` / `build`)

```bash
# Bootstrap the Stage-1 compiler binary from the plain-text C23 seed
gcc -std=c23 -O2 -Wall -Wextra -Werror \
  -Icrates/fermix-std/runtime \
  bootstrap/seed/fermix1.c crates/fermix-std/runtime/fermix_std.c -o fermix1

# emit: compile a Fermix source file to ISO C23
./fermix1 bootstrap/stage1/checker.fmx /tmp/checker.c

# build: link emitted C23 with the Fermix C23 runtime into a native binary
gcc -std=c23 -O2 -Wall -Wextra -Werror \
  -Icrates/fermix-std/runtime \
  /tmp/checker.c crates/fermix-std/runtime/fermix_std.c -o /tmp/checker

# check: run the self-hosted Stage-1 semantic checker on a .fmx file
/tmp/checker bootstrap/stage1/fermix1.fmx /tmp/fermix1.diag.txt
```

See [docs/STAGE0_FREEZE.md](docs/STAGE0_FREEZE.md) ([简体中文](docs/STAGE0_FREEZE.zh-CN.md)) for the formal freeze policy, seed refresh steps, and Stage-1 architecture summary.

## Quick Start

Requires Rust (Edition 2024) and a C23-capable compiler (`gcc`, `clang`, or `zig cc`) on `PATH` (or `CC`).

```bash
# Run formatting, clippy, workspace tests, and governance gates
cargo fmt --all -- --check
cargo clippy --workspace --all-targets -- -D warnings
RUSTFLAGS="-D warnings" cargo test --workspace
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
