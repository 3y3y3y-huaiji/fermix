**When to read**: Read before modifying `crates/`, updating the Stage-1 self-hosting compiler under `bootstrap/stage1/`, or refreshing the zero-Rust C23 bootstrap seed.
**Single source of truth**: Architecture rationale lives in [ADR-10](DECISIONS.en.md#adr-10); language grammar and diagnostics live in [SPEC.md](../SPEC.md); operational red lines live in [AGENTS.md](../AGENTS.md).
**Maintenance boundary**: Keep this document synchronized with `scripts/verify-bootstrap.py` and `scripts/verify-governance.py` whenever the Stage-1 bootstrap chain or seed refresh procedure changes.

[简体中文](STAGE0_FREEZE.zh-CN.md) | English

# Stage-0 (Rust) Freeze & Zero-Rust Self-Hosting Guide

## 1. Formal Freeze Declaration (Per ADR-10)

In accordance with [ADR-10](DECISIONS.en.md#adr-10), the Rust Stage-0 compiler workspace under `crates/` is formally **frozen in maintenance-only mode**.

- **Frozen Scope (`crates/`)**: All 11 Rust crates in `crates/` now serve strictly as a read-only reference implementation and historical baseline. Only **security fixes**, **CI/toolchain compatibility fixes**, and **critical bug fixes** in the shared C23 runtime (`crates/fermix-std/runtime/fermix_std.c`) are permitted.
- **Active Development (`bootstrap/stage1/`)**: All new language features, semantic checks, lowering passes, optimizations, and compiler architecture work happen directly in pure Fermix under `bootstrap/stage1/`.
- **Non-Negotiable Invariants**:
  - Zero external Rust crate dependencies remain enforced across `crates/*` ([ADR-05](DECISIONS.en.md#adr-05)).
  - Opaque precompiled binary bootstrap blobs (such as `.wasm` or native binaries) remain strictly forbidden; the repository ships only the auditable plain-text ISO C23 seed `bootstrap/seed/fermix1.c` ([ADR-10](DECISIONS.en.md#adr-10)).
  - Rust Stage-0 (`crates/`) will not be deleted while it continues to serve as a cross-check reference against `SPEC.md`.

## 2. Zero-Rust Bootstrap Recipe

Building and verifying the self-hosted Fermix Stage-1 compiler requires **zero Rust toolchain** — only a host ISO C23 compiler (`gcc`, `clang`, or `CC`) and Python 3 for the automated verification script.

### Direct C23 Seed Compilation

Compile the checked-in plain-text C23 seed directly with the Fermix C23 runtime:

```bash
gcc -std=c23 -O2 -Wall -Wextra -Werror \
  -Icrates/fermix-std/runtime \
  bootstrap/seed/fermix1.c \
  crates/fermix-std/runtime/fermix_std.c \
  -o fermix1
```

### Automated One-Command Verification

Run the end-to-end zero-Rust bootstrap gate:

```bash
python3 scripts/verify-bootstrap.py --from-seed
```

This single command:
1. Compiles `bootstrap/seed/fermix1.c` + `crates/fermix-std/runtime/fermix_std.c` into `stage1_seed` with `-std=c23 -O2 -Wall -Wextra -Werror`.
2. Runs `stage1_seed` on `bootstrap/stage1/fermix1.fmx` to emit `stage2.c`.
3. Asserts **byte-for-byte SHA-256 parity** between `bootstrap/seed/fermix1.c` and `stage2.c`.
4. Self-compiles and executes all Stage-1 feature modules (`types_emit.fmx`, `lowering.fmx`, and `checker.fmx`), verifying both clean self-checks and expected negative diagnostics (`E1010`, `E2006`, `E2007`, `E2004`, `E1008`, `E1002`) on `bootstrap/stage1/tests/test_checker.fmx`.

## 3. Reproducibly Refreshing `bootstrap/seed/fermix1.c`

Whenever changes to `bootstrap/stage1/fermix1.fmx` alter the emitted C23 output, refresh `bootstrap/seed/fermix1.c` deterministically and prove fixed-point convergence before opening a PR:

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

# 6. Run both the zero-Rust bootstrap gate and repository governance gate
python3 scripts/verify-bootstrap.py --from-seed
python3 scripts/verify-governance.py
```

If `stage2.c` and `stage3.c` differ on the first pass (for example, when introducing a new emission format), iterate once more (`stage3` -> `stage4.c`) until `sha256sum` reaches an exact byte-for-byte fixed point before copying into `bootstrap/seed/fermix1.c`.

## 4. Self-Hosted Stage-1 Architecture Summary

Stage-1 is written in pure Fermix on top of a compact, flat integer-handle HIR and arena representation (`fmx_ast_*` node pools and `fmx_str_*` string buffers provided by `crates/fermix-std/runtime/fermix_std.c`):

| Component | Path | Responsibility |
| --- | --- | --- |
| **Flat Integer-Handle HIR** | `fmx_ast_*` / `fmx_str_*` | Unified flat arena (`tag`, `a`, `b`, `c` integer slots) decoupling lexing/parsing from semantic analysis, lowering, and C23 emission without pointer graphs or `'a` lifetimes. |
| **Core Driver & C23 Emitter** | `bootstrap/stage1/fermix1.fmx` | Pure-Fermix lexer and two-pass ISO C23 emitter (declarations/prototypes pass + function definitions pass) that compiles itself to a byte-for-byte fixed point. |
| **Aggregate & `inout` Emitter** | `bootstrap/stage1/types_emit.fmx` | Cursor-threaded zero-warning ISO C23 emission for `struct`, `enum`, `match`, and exclusive `inout` value projections. |
| **Semantic Checker** | `bootstrap/stage1/checker.fmx` | Pure-Fermix static analyzer enforcing loop control (`E1010`), capability-scoped `raw(Cap)` ([ADR-09](DECISIONS.en.md#adr-09) / [ADR-11](DECISIONS.en.md#adr-11), `E2006`/`E2007`), `using(FFI)` propagation (`E2004`), immutable `let` protection (`E1008`), and exclusive `inout` non-aliasing (`E1002`). |
| **Lowering Subsystems** | `bootstrap/stage1/lowering.fmx` | Lowers `defer` & deterministic LIFO `Drop` scopes, scoped `raw(Mem\|Asm\|FFI)` blocks, dual-track `where requires` / `static requires` contracts (constant folding, `E3004`/`E3007`, runtime `fermix_trap`), and `emit_generic_fn_instance` monomorphization. |
| **Zero-Rust C23 Seed** | `bootstrap/seed/fermix1.c` | Deterministically generated, human-auditable ISO C23 source seed enabling zero-Rust bootstrap verification with any standard C23 compiler. |
