<h3>English | <a href="README.zh-CN.md">简体中文</a></h3>

# Fermix (`1.0.0-beta.1`)

[![CI](https://github.com/fermix-lang/fermix/actions/workflows/ci.yml/badge.svg)](https://github.com/fermix-lang/fermix/actions/workflows/ci.yml)
[![License: Apache-2.0 OR MulanPSL-2.0](https://img.shields.io/badge/License-Apache--2.0%20OR%20MulanPSL--2.0-blue.svg)](LICENSE)

**Fermix** is a systems programming language for kernels, embedded firmware, and cross-language core libraries that want memory safety without garbage collection or `'a` lifetime annotations. It compiles to readable ISO C23/C99/C89 with a zero-Rust self-hosted compiler (`fermix`), and drops cleanly into existing C/C++ and Rust/Cargo codebases with explicit C headers and safe Rust bindings.

```fermix
module packet;

enum ParseErr { TooShort }

fn sum_payload(buf: [u8], inout checksum: u64) -> usize ! ParseErr
    where requires buf.len <= 65536
{
    if buf.len < 2 { fail ParseErr.TooShort; }
    var i: usize = 0;
    while i < buf.len {
        checksum += buf[i] as u64;
        i += 1;
    }
    return buf.len;
}

fn main() -> i32 {
    let frame: [u8; 4] = [10, 20, 30, 40];
    var sum: u64 = 0;
    let n: usize = sum_payload(frame, inout sum) catch e => 0;
    @print("bytes", n);
    @print("checksum", sum);
    return 0;
}
```

- **User Docs**: [Quickstart](docs/getting-started/quickstart.md) · [C & Rust Interop Guide](docs/guides/c-rust-interop.md) · [Language Spec (`SPEC.md`)](SPEC.md) · [ABI v1.0.0-beta.1 (`docs/abi.md`)](docs/abi.md) · [FPGA & Freestanding HLS](docs/FPGA_HLS.md) ([简体中文](docs/FPGA_HLS.zh-CN.md))
- **Roadmap & Benchmarks**: [Discussion #33 — Roadmap](https://github.com/fermix-lang/fermix/discussions/33) · [Discussion #63 — Performance Hub](https://github.com/fermix-lang/fermix/discussions/63)
- **Ecosystem**: [`fermix-formal`](https://github.com/fermix-lang/fermix-formal) (Lean 4 proofs) · [`fermix-wheels`](https://github.com/fermix-lang/fermix-wheels) (<!-- SSOT:fermix_wheels_count -->45<!-- /SSOT --> pure-Fermix systems libraries) · [`fermix-os`](https://github.com/fermix-lang/fermix-os) (bare-metal `x86_64` kernel) · [`.github`](https://github.com/fermix-lang/.github) (org control plane)
- **Contributor & Governance**: [CONTRIBUTING.en.md](CONTRIBUTING.en.md) · [Architecture Decisions (ADR)](docs/DECISIONS.en.md) · [Stage-0 Freeze & Bootstrap](docs/STAGE0_FREEZE.md) · [Doc Tavern Audit (#149)](https://github.com/fermix-lang/fermix/discussions/149) · [SECURITY.md](SECURITY.md)

## Quick Start (3 Minutes, Zero Rust)

You only need a C23-capable host compiler (`gcc`, `clang`, or `zig cc`). No Rust toolchain is required.

1. **Install `fermix`** from the auditable plain-text C23 seed (inspect `install.sh` before running, or clone and install locally):

```bash
# Inspect before running, or install from a local git clone:
git clone https://github.com/fermix-lang/fermix.git && cd fermix
sh install.sh --from-local

# Or remote one-liner (builds from the plain-text C23 seed):
curl -fsSL https://raw.githubusercontent.com/fermix-lang/fermix/main/install.sh | sh
```

2. **Create `hello.fmx`**:

```fermix
module hello;

fn main() -> i32 {
    @print("hello_fermix", 42);
    return 0;
}
```

3. **Run it**:

```bash
fermix run hello.fmx
# hello_fermix = 42
```

## Why Fermix — and the Honest Tradeoffs

Fermix uses **local Mutable Value Semantics (MVS)**: values have a single owner, functions borrow mutably only via non-escaping `inout` parameters (checked against aliasing at compile time), and resources clean up deterministically via `Drop` and `defer`. You never write lifetime parameters (`'a`).

| Dimension | Fermix (`1.0.0-beta.1`) | C23 | Rust | Zig |
| --- | --- | --- | --- | --- |
| **Memory safety** | Default bounds checks + local MVS (`inout` non-aliasing, `sink` moves); no `'a` | Manual | Borrow checker + `'a` lifetimes | Manual + runtime safety checks in Debug/ReleaseSafe |
| **Error handling** | Value-returned `T ! E` (`fail` / `?` / `catch`), no unwinding | Return codes / `errno` | `Result<T, E>` | Error unions (`!T`) |
| **Backend & portability** | First-class ISO C23/C99/C89 transpiler; zero LLVM dependency | Native C compilers | LLVM / Cranelift | Self-hosted / LLVM |
| **Main tradeoff** | Graph/cyclic structures require explicit indices or generational arenas; codegen relies on the host C compiler's optimizer | Undefined behavior by default | Steeper lifetime/borrow-checker learning curve | No compile-time aliasing or lifetime enforcement |

### C & Rust Integration (`export-h`, `bindgen-rust`, Freestanding)

Fermix modules export clean C headers and Cargo-ready Rust bindings from a single `AbiModule` source of truth (see [docs/abi.md](docs/abi.md)):

```fermix
module calc;

pub enum CalcErr { DivZero }

frozen struct Ratio {
    pub num: i64,
    pub den: i64,
}

export "C" fn safe_div(r: Ratio) -> i64 ! CalcErr {
    if r.den == 0 { fail CalcErr.DivZero; }
    return r.num / r.den;
}
```

```bash
# Generate freestanding ISO C source + C header, standalone header, and Cargo-ready Rust bindings
fermix emit --lib --profile=freestanding calc.fmx /tmp/calc
fermix export-h calc.fmx -o /tmp/calc.h
fermix bindgen-rust calc.fmx -o /tmp/calc.rs
```

- **Rust bindings (`bindgen-rust`)**: Uses `core::ffi` (`#![no_std]` compatible), emits no top-level `#![allow(...)]` so it works directly with `include!(concat!(env!("OUT_DIR"), "/calc.rs"))`, maps `T ! E` to `core::result::Result<T, E>`, preserves `#[repr(C, align(N))]`, and marks functions taking raw pointers as `pub unsafe fn`.
- **Escape hatches & bare-metal traps**: Low-level code opts into explicit `raw(Mem)` / `raw(Asm)` blocks (`@asm`, `@mmio`, `@naked`, `@section`, `@packed`, `@align(N)`). Under `--profile=freestanding`, unrecoverable traps call the pluggable C ABI symbol `void fermix_trap_code(uint32_t trap_code)` (overridable via `FMX_TRAP(code)`), avoiding symbol clashes with hosted `fermix_std.h`.
- **Resilient `.so` hot-upgrade**: `resilient struct` exports opaque handles backed by `.rodata` `"FMX1"` Value Witness Tables (`fmx_vwt_<module>_<Type>`). Inside a repo clone, run `python3 examples/resilient_abi_upgrade/verify_hot_upgrade.py` to test swapping a `.so` under an unchanged Rust caller.

## Stage-1 CLI Reference

`fermix` ships as a standalone zero-Rust binary with content-addressed caching:

```bash
# Build, run, test, and static-check
fermix build <file.fmx> -o <out>
fermix run <file.fmx>
fermix test <file.fmx|dir>
fermix check [--comptime-fuel=N] [--format=json] <file.fmx>

# C/Rust interop, C emission (hosted | freestanding | audit | verify), and formal extraction
fermix emit [--lib] [--profile=hosted|freestanding|audit|verify] [--c-std=c23|c99|c89] <file.fmx> <out_prefix>
fermix export-h <file.fmx> -o <out.h>
fermix bindgen-rust <file.fmx> -o <out.rs>
fermix emit-fmxi <file.fmx> <out.fmxi>
fermix emit-lean <file.fmx> <out.lean>     # Lean 4 schema: fmx-lean-v2
fermix emit-core <file.fmx> <out.fcore>    # F-Core IR
fermix emit-fcore-v2 <file.fmx> <out.fcore2>  # F-Core v2 IR (4 tables + Expr/Load/Store)
fermix emit-tv <file.fmx> <out.json>       # Translation-validation witness: fmx-tv-v3

# Cache, version, and help
fermix cache status|gc|clean [--format=json]
fermix version [--format=json]             # or: fermix --version
fermix help                                # or: fermix --help | fermix -h
```

## Current Proven Boundary vs. Open Roadmap

### Proven in CI (`1.0.0-beta.1`)
- **Zero-Rust 3-stage self-hosted compiler**: `bootstrap/stage1/` (`fermix1.fmx`, `stdlib_core.fmx`, `stdlib_generic.fmx`, `src/`, `tests/`) compiles itself to a byte-for-byte SHA-256 fixed point in `bootstrap/seed/fermix1.c` (stripped binary within the `768 KiB` budget; verify locally with `python3 scripts/verify-bootstrap.py`).
- **ABI v1.0.0-beta.1 (`1.0.0-beta.1`) golden gate**: C89/C99/C23 freestanding headers, Rust bindings, `.fmxi` interfaces, and `"FMX1"` VWT outputs are verified byte-for-byte across `LP64` and `ILP32` (`python3 scripts/verify-abi-v1-rc.py`), including `E4001` rejection of non-`frozen` structs on `export "C"`.
- **Memory safety, BCE, and formal extraction**: Bounds checks on arrays and slices by default, bitmask / fixed-array / multi-slice `min(len)` / fixed-window offset BCE, `@flatten` assembly audit, and Lean 4.36 extraction (`fmx-lean-v2`) + translation validation (`fmx-tv-v3`).
- **Resilient ABI evolution & adversarial gates**: Monotonic-prefix Protocol Witness Tables (PWT), explicit `@export` resilient generics via `"FMX1"` VWT dictionaries, generic/bidirectional `.so` hot-upgrade demos, and the C/C++/Rust adversarial ABI gate (`scripts/verify-abi-adversarial.py`).
- **Editor syntax highlighting**: Minimal VS Code `.fmx` TextMate grammar in `editors/vscode-fermix/`.

### Open Roadmap & Known Limitations (Not Yet Shipped in Stage-1)
- **Formatter & LSP (`#31`)**: `fmt` and JSON-RPC `lsp` are not yet ported to self-hosted Stage-1 (they exist only in the frozen Stage-0 reference).
- **C header import (`#84`)**: Stage-1 currently supports unidirectional `export-h`; `import-h` / `.fmxlib` is still in progress.
- **ABI `v1.0.0-beta.2` & GA (`#144`)**: `"FMX1"` VWT/PWT hardening continues toward GA; monotonic-prefix PWT and explicit `@export` resilient generics are already implemented and covered by golden/adversarial gates.
- **Syntax ergonomics (`#139`)**: Local type/generic argument inference and UFCS remain tracked for an upcoming beta wave.
- **Long-term backends & features (`#121`, `#98`, `#97`)**: Native machine-code backend, interface polymorphism / escaping closures / async / SIMD, and direct FPGA `emit-verilog` RTL output.

## Repository Internals & Contributing

Looking to contribute, inspect the frozen Rust Stage-0 reference (`crates/`), or run the full governance and sanitizer gates? Start with [CONTRIBUTING.en.md](CONTRIBUTING.en.md), [docs/STAGE0_FREEZE.md](docs/STAGE0_FREEZE.md), and [AGENTS.md](AGENTS.md). Documentation quality and boundary claims are publicly audited via the org-wide [Doc Tavern SSOT](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/README.md) and [DOMAIN_PLUGINS.md](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/DOMAIN_PLUGINS.md) (repo-local kit: [docs/governance/doc-tavern/README.md](docs/governance/doc-tavern/README.md); [Session #1 — Discussion #149](https://github.com/fermix-lang/fermix/discussions/149)).

## License

Dual-licensed under either of:

- Apache License, Version 2.0 ([LICENSE](LICENSE))
- Mulan Permissive Software License, Version 2 ([LICENSE-MULAN](LICENSE-MULAN))

at your option.
