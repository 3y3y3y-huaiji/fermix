**When to read**: Read before modifying `crates/`, updating the Stage-1 self-hosting compiler under `bootstrap/stage1/`, or refreshing the zero-Rust C23 bootstrap seed.
**Single source of truth**: Architecture rationale lives in [ADR-10](DECISIONS.en.md#adr-10); language grammar and diagnostics live in [SPEC.md](../SPEC.md); operational red lines live in [AGENTS.md](../AGENTS.md).
**Maintenance boundary**: Keep this document synchronized with `scripts/verify-bootstrap.py`, `scripts/verify-quality.py`, and `scripts/verify-governance.py` whenever the Stage-1 bootstrap chain, quality gates, or seed refresh procedure changes.

[简体中文](STAGE0_FREEZE.zh-CN.md) | English

# Stage-0 (Rust) Freeze & Zero-Rust Self-Hosting Guide

## 1. Formal Freeze Declaration (Per ADR-10)

In accordance with [ADR-10](DECISIONS.en.md#adr-10), the Rust Stage-0 compiler workspace under `crates/` is formally **frozen in maintenance-only mode**.

- **Frozen Scope (`crates/`)**: All 11 Rust crates in `crates/` now serve strictly as a read-only reference implementation and historical baseline. Only **security fixes**, **CI/toolchain compatibility fixes**, and **critical bug fixes** in the shared C23 runtime (`crates/fermix-std/runtime/fermix_std.c`) are permitted.
- **Active Development (`bootstrap/stage1/`)**: All new language features, semantic checks, lowering passes, optimizations, and compiler architecture work happen directly in pure Fermix under `bootstrap/stage1/`. Following directory consolidation, `bootstrap/stage1/` keeps a clean top-level layout containing only `fermix1.fmx` (orchestrator), `stdlib_core.fmx` (pure-Fermix, zero-C-runtime standard library), `src/` (modular compiler sources), and `tests/` (standalone verification modules and test fixtures, including `tests/{types_emit,lowering,checker}.fmx`).
- **Non-Negotiable Invariants**:
  - Zero external Rust crate dependencies remain enforced across `crates/*` ([ADR-05](DECISIONS.en.md#adr-05)).
  - Opaque precompiled binary bootstrap blobs (such as `.wasm` or native binaries) remain strictly forbidden; the repository ships only the auditable plain-text ISO C23 seed `bootstrap/seed/fermix1.c` ([ADR-10](DECISIONS.en.md#adr-10)).
  - Rust Stage-0 (`crates/`) will not be deleted while it continues to serve as a cross-check reference against `SPEC.md`.

## 2. Zero-Rust Bootstrap Recipe & Standalone Stage-1 CLI

Building, installing, and verifying the self-hosted Fermix Stage-1 compiler requires **zero Rust toolchain** — only a host ISO C23 compiler (`gcc`, `clang`, or `CC`) and Python 3 for the automated verification scripts.

### Zero-Rust One-Line Install

Install `fermix1` directly from the auditable ISO C23 seed without Rust:

```bash
# Remote zero-Rust install
curl -fsSL https://raw.githubusercontent.com/3y3y3y-huaiji/fermix/main/install.sh | sh

# Or install from a local repository checkout
sh install.sh --from-local
```

### Direct C23 Seed Compilation

Alternatively, compile the checked-in plain-text C23 seed directly with the Fermix C23 runtime:

```bash
gcc -std=c23 -O2 -Wall -Wextra -Werror \
  -Icrates/fermix-std/runtime \
  bootstrap/seed/fermix1.c \
  crates/fermix-std/runtime/fermix_std.c \
  -o fermix1
```

### Standalone Stage-1 CLI Parity

`fermix1` provides complete standalone CLI parity without invoking Rust Stage-0:

| Subcommand | Description |
| --- | --- |
| `fermix1 build <file.fmx> [-o <out>]` | Compiles and links a native executable backed by the [ADR-08](DECISIONS.en.md#adr-08) content-addressed build cache. |
| `fermix1 run <file.fmx> [-- args...]` | Builds (via the ADR-08 cache) and executes a Fermix program directly. |
| `fermix1 test <file.fmx\|dir>` | Discovers, compiles, and runs Fermix test targets. |
| `fermix1 check <file.fmx>` | Runs Stage-1 static and semantic verification without emitting a binary. |
| `fermix1 export-h <file.fmx> [-o <out.h>]` | Exports C23/C++23 FFI headers for `frozen` and `resilient` declarations. |
| `fermix1 bindgen-rust <file.fmx> [-o <out.rs>]` | Generates zero-`unsafe` caller-side Rust bindings for Fermix libraries. |
| `fermix1 emit <file.fmx> [out.c]` | Emits strict ISO C23 source code for an executable target. |
| `fermix1 emit --lib <file.fmx> [out.c]` | Emits strict ISO C23 source code for a shared/static library target (no `main` wrapper). |
| `fermix1 cache status\|gc\|clean` | Inspects, LRU-garbage-collects, or clears the [ADR-08](DECISIONS.en.md#adr-08) global content-addressed build cache. |
| `fermix1 version` | Prints the Stage-1 compiler version and build metadata. |

### Automated One-Command Verification

Run the end-to-end zero-Rust bootstrap gate:

```bash
python3 scripts/verify-bootstrap.py --from-seed
```

This single command:
1. Compiles `bootstrap/seed/fermix1.c` + `crates/fermix-std/runtime/fermix_std.c` into `stage1_seed` with `-std=c23 -O2 -Wall -Wextra -Werror`.
2. Runs `stage1_seed` on the thin orchestrator `bootstrap/stage1/fermix1.fmx` (which imports the cohesive compiler modules under `bootstrap/stage1/src/`) to emit `stage2.c`.
3. Asserts **byte-for-byte SHA-256 parity** between `bootstrap/seed/fermix1.c` and `stage2.c`.
4. Self-compiles and executes all consolidated Stage-1 verification modules under `bootstrap/stage1/tests/` (`bootstrap/stage1/tests/{types_emit,lowering,checker}.fmx` — sharing the modularized lexer under `bootstrap/stage1/src/` without duplicating lexer implementations), verifies both clean self-checks and expected negative diagnostics (`E1010`, `E2006`, `E2007`, `E2004`, `E1008`, `E1002`) on `bootstrap/stage1/tests/test_checker.fmx`, and exercises the zero-C-runtime standard library `bootstrap/stage1/stdlib_core.fmx` via `bootstrap/stage1/tests/test_stdlib_core.fmx`.

### Quantitative Quality Gate (Wired into CI)

Run the quantitative quality gate enforced in CI:

```bash
python3 scripts/verify-quality.py
```

This gate enforces four checks (completing the [ADR-12](DECISIONS.en.md#adr-12) ASan + UBSan + TSan three-in-one sanitizer gate):
1. **ASan + UBSan runtime verification**: Compiles and executes examples, tests, and kernel targets under AddressSanitizer and UndefinedBehaviorSanitizer.
2. **Stripped binary size ceilings**: Verifies strict stripped binary size budgets for `hello` (`<= 24 KiB`) and `fermix1` (`<= 200 KiB`).
3. **Strict C23 cleanliness verification**: Compiles emitted ISO C23 code with `-std=c23 -O2 -fwrapv -Wall -Wextra -Werror` (per [ADR-12](DECISIONS.en.md#adr-12)) to guarantee deterministic wrapping arithmetic, zero warnings, and strict standard conformance.
4. **TSan concurrency verification (Check 4, [ADR-12](DECISIONS.en.md#adr-12))**: Compiles and executes concurrent targets (including `examples/concurrency_safe.fmx`) under ThreadSanitizer (`-fsanitize=thread`) to mechanically verify zero data races alongside ASan + UBSan.

## 3. Reproducibly Refreshing `bootstrap/seed/fermix1.c`

Whenever changes to `bootstrap/stage1/fermix1.fmx` or any module under `bootstrap/stage1/src/` alter the emitted C23 output, refresh `bootstrap/seed/fermix1.c` deterministically and prove fixed-point convergence before opening a PR:

```bash
# 1. Build the current bootstrap compiler from the existing C23 seed (no Rust required)
gcc -std=c23 -O2 -Wall -Wextra -Werror \
  -Icrates/fermix-std/runtime \
  bootstrap/seed/fermix1.c \
  crates/fermix-std/runtime/fermix_std.c \
  -o /tmp/fermix1_prev

# 2. Emit Stage-2 C23 from the updated Stage-1 source
/tmp/fermix1_prev bootstrap/stage1/fermix1.fmx /tmp/stage2.c

# 3. Compile Stage-2 and re-emit Stage-3 C23
gcc -std=c23 -O2 -Wall -Wextra -Werror \
  -Icrates/fermix-std/runtime \
  /tmp/stage2.c \
  crates/fermix-std/runtime/fermix_std.c \
  -o /tmp/fermix1_stage2
/tmp/fermix1_stage2 bootstrap/stage1/fermix1.fmx /tmp/stage3.c

# 4. Verify byte-for-byte fixed-point parity (SHA-256 hashes MUST match identically)
sha256sum /tmp/stage2.c /tmp/stage3.c
cmp -s /tmp/stage2.c /tmp/stage3.c

# 5. Promote the converged fixed-point output as the new plain-text seed
cp /tmp/stage3.c bootstrap/seed/fermix1.c

# 6. Run the zero-Rust bootstrap, quantitative quality, and repository governance gates
python3 scripts/verify-bootstrap.py --from-seed
python3 scripts/verify-quality.py
python3 scripts/verify-governance.py
```

If `stage2.c` and `stage3.c` differ on the first pass (for example, when introducing a new emission format), iterate once more (`stage3` -> `stage4.c`) until `sha256sum` reaches an exact byte-for-byte fixed point before copying into `bootstrap/seed/fermix1.c`.

## 4. Self-Hosted Stage-1 Architecture & Ecosystem Summary

Stage-1 is written in pure Fermix on top of a compact, flat integer-handle HIR and arena representation (`fmx_ast_*` node pools and `fmx_str_*` string buffers provided by `crates/fermix-std/runtime/fermix_std.c`), with a consolidated `bootstrap/stage1/` directory containing only `fermix1.fmx`, `stdlib_core.fmx`, `src/`, and `tests/`:

| Component | Path | Responsibility |
| --- | --- | --- |
| **Flat Integer-Handle HIR** | `fmx_ast_*` / `fmx_str_*` | Unified flat arena (`tag`, `a`, `b`, `c` integer slots) decoupling lexing/parsing from semantic analysis, lowering, and C23 emission without pointer graphs or `'a` lifetimes. |
| **Thin Stage-1 Orchestrator** | `bootstrap/stage1/fermix1.fmx` | Thin pure-Fermix entry point implementing the full standalone CLI (`build`, `run`, `test`, `check`, `export-h`, `bindgen-rust`, `emit`, `emit --lib`, `cache status\|gc\|clean`, `version`) and compiling itself to a byte-for-byte SHA-256 fixed point in `bootstrap/seed/fermix1.c`. |
| **Modular Compiler Sources** | `bootstrap/stage1/src/` | Cohesive pure-Fermix compiler modules (shared lexer, parser/HIR helpers, two-pass ISO C23 emitter with `-fwrapv` and default array bounds-check `fermix_trap` guards per [ADR-12](DECISIONS.en.md#adr-12), ADR-08 build cache, and CLI drivers) imported by `fermix1.fmx` and reused across Stage-1 subsystems. |
| **Aggregate & `inout` Emitter Tests** | `bootstrap/stage1/tests/types_emit.fmx` | Standalone verification module for cursor-threaded zero-warning ISO C23 emission of `struct`, `enum`, `match`, and exclusive `inout` value projections (reusing the shared lexer under `bootstrap/stage1/src/`). |
| **Semantic Checker Tests** | `bootstrap/stage1/tests/checker.fmx` | Standalone pure-Fermix static analyzer verification module (reusing the shared lexer under `bootstrap/stage1/src/`) enforcing loop control (`E1010`), capability-scoped `raw(Cap)` ([ADR-09](DECISIONS.en.md#adr-09) / [ADR-11](DECISIONS.en.md#adr-11), `E2006`/`E2007`), `using(FFI)` propagation (`E2004`), immutable `let` protection (`E1008`), flow-sensitive `sink` moves (`E1002`), field-level `inout` non-aliasing (`E1003`), and [ADR-12](DECISIONS.en.md#adr-12) concurrency rules (`E5001`/`E5002`). |
| **Lowering Subsystems Tests** | `bootstrap/stage1/tests/lowering.fmx` | Standalone verification module for `defer` & deterministic LIFO `Drop` scopes, scoped `raw(Mem\|Asm\|FFI)` blocks, default array bounds checks (`fermix_trap`), dual-track `where requires` / `static requires` contracts (constant folding, `E3004`/`E3007`, runtime `fermix_trap`), and `emit_generic_fn_instance` monomorphization. |
| **Zero-C-Runtime Core Stdlib** | `bootstrap/stage1/stdlib_core.fmx` | Pure-Fermix, zero-C-runtime standard library providing `StrView`, `RingBuf` (with `subscript`/`yield inout`), `IntVec`, and open-addressed `IntMap`, with E2E coverage in `bootstrap/stage1/tests/test_stdlib_core.fmx`. |
| **Zero-Rust C23 Seed** | `bootstrap/seed/fermix1.c` | Deterministically generated, human-auditable ISO C23 source seed enabling zero-Rust bootstrap verification with any standard C23 compiler. |
| **Zero-Rust Installer** | `install.sh` | POSIX shell installer building `fermix1` directly from the ISO C23 seed (remote or `--from-local`) without requiring a Rust toolchain. |
| **Resilient ABI Hot-Upgrade Showcase** | `examples/resilient_abi_upgrade/` | End-to-end cross-version `.so` hot-upgrade demonstration pairing Stage-1 `resilient` Value Witness Tables (`emit --lib`, `bindgen-rust`) with a zero-`unsafe` Rust caller binary swapped across library versions without recompiling the caller. |
| **Zero-Data-Race Concurrency Showcase** | `examples/concurrency_safe.fmx` | End-to-end [ADR-12](DECISIONS.en.md#adr-12) concurrency example demonstrating explicit `using(Spawn)`, `sink` ownership transfer across threads, and audited shared-state primitives verified under ThreadSanitizer (TSan Check 4). |
| **VS Code Syntax Extension** | `editors/vscode-fermix/` | Minimal TextMate grammar and language configuration extension providing `.fmx` syntax highlighting and editor integration in VS Code. |
| **Quantitative Quality Gate** | `scripts/verify-quality.py` | CI-wired verification gate enforcing the [ADR-12](DECISIONS.en.md#adr-12) ASan + UBSan + TSan three-in-one sanitizer gate (examples, tests, kernel, and Check 4 TSan on `examples/concurrency_safe.fmx`), stripped binary size ceilings (`hello <= 24 KiB`, `fermix1 <= 200 KiB`), and strict `-std=c23 -O2 -fwrapv -Wall -Wextra -Werror` C23 cleanliness. |
