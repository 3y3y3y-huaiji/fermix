# Fermix Core IR (`F-Core`) Design

**Single Source of Truth**: Implementation lives in `bootstrap/stage1/src/core_ir.fmx` (flat integer-handle arenas, ADR-10) and `bootstrap/stage1/src/lower_core.fmx` (surface desugaring, constant-folding & tautological `CORE_ASSERT` elimination pass, deterministic `core_ir_dump`, and `fermix emit-core` CLI).

## 1. Design Goals

`F-Core` is a minimal, orthogonal intermediate representation for the Stage-1 self-hosting Fermix compiler designed to serve as the **shared Semantic Single Source of Truth (SSOT)** for both the ISO C23 backend (`emit_c23`) and the Lean 4 formal verification backend (`emit_lean`):

- **Zero Breaking Change**: Coexists cleanly alongside existing Stage-1 passes and ABI v1.0.0-beta.1 (`"FMX1"`) snapshots without modifying the frozen Rust Stage-0 (`crates/`, `Cargo.toml`, `Cargo.lock`).
- **ADR-10 Flat Integer-Handle Arenas**: Stored entirely in append-only `fmx_ast_*` 4-word integer arenas (`nodes`, `extras`, `links`, `fns`), eliminating heap pointer graphs and lifetime annotations.
- **<= 10 Orthogonal Primitives**: Normalizes Fermix's rich surface syntax into **10** orthogonal node kinds, where **9 are 100% pure** and **1 explicitly bounds the Trusted Computing Base (TCB)**.
- **Optimization IS Proof**: Constant folding and tautological `CORE_ASSERT` elimination run once on `F-Core`, so a statically discharged assertion simultaneously eliminates the runtime trap in C23 and the redundant proof obligation in Lean 4.

## 2. The 10 Orthogonal Primitives

| # | Node Kind | Category | Semantics & Surface Sources | Pure? |
| --- | --- | --- | --- | --- |
| 1 | `CORE_LET` | Control Flow | Local binding (`let` immutable, `var` mutable, `sink` move) | Yes |
| 2 | `CORE_BRANCH` | Control Flow | Flattened binary conditional `(cond, then_head, else_head)` (`if`/`else`, `match` tag tests, `catch =>` error tests) | Yes |
| 3 | `CORE_BOUNDED_LOOP` | Control Flow | Loop with explicit iteration upper bound + optional invariant (`loop(max = N)`); plain `while` is the `max = unbounded` (`-1`) special case | Yes |
| 4 | `CORE_VALUE` | Memory & Resources | Pure value, identifier, expression span, or folded constant (`const_i64` / `const_bool`) | Yes |
| 5 | `CORE_INOUT` | Memory & Resources | Exclusive mutable borrow (`inout x`) or in-place mutation (`x = rhs`, `x += rhs`) | Yes |
| 6 | `CORE_DROP` | Memory & Resources | Explicit deterministic destruction point (desugared `defer` and automatic `Drop` unwound in strict LIFO order) | Yes |
| 7 | `CORE_ASSERT` | Errors & Contracts | Unified safety/contract assertion carrying `trap_code` (`contract`, `bounds`, `overflow`, `audit`) and proof status (`unknown`, `proven`, `violated`) | Yes |
| 8 | `CORE_TAGGED_RET` | Errors & Contracts | Tagged return value (`plain`, `ok`, `err`) receiving `! ErrorType` fallible returns and `fail` | Yes |
| 9 | `CORE_EFFECT_CALL` | Effects & TCB | Explicit TCB/effect boundary (`raw(Mem|Asm|FFI)`, `@asm`, `@print`, `parallel`, capability calls) carrying an effect bitmask | **TCB** |
| 10 | `CORE_BIND` | Control Flow | Explicit payload / error binder (`CORE_BIND[payload]`, `CORE_BIND[err]`) lowered from `match` arms and `catch =>` handlers | Yes |

## 3. Surface-to-Core Desugaring Rules

1. **Conditionals & Pattern Matching**:
   - `if cond { A } else { B }` -> `CORE_BRANCH(cond, A, B)`.
   - `match s { P1(v) => B1, P2 => B2 }` -> nested `CORE_BRANCH(tag_eq(s, P1), [CORE_BIND[payload] v = s; B1], CORE_BRANCH(tag_eq(s, P2), B2, -1))`.
2. **Loops**:
   - `loop(max = N) [invariant(I)] { B }` -> `CORE_BOUNDED_LOOP[max=N, inv=I](B)`.
   - `while C [invariant(I)] { B }` -> `CORE_BOUNDED_LOOP[max=unbounded, cond=C, inv=I](B)`.
3. **Deterministic Resource Cleanup (LIFO)**:
   - `defer stmt;` pushes a `CORE_DROP[defer]` entry onto the lexical cleanup stack; non-primitive owned locals register `CORE_DROP[auto]`.
   - At block exit and before every `return` / `fail`, active entries unwind in strict LIFO order as explicit `CORE_DROP` nodes.
4. **Contracts, Bounds & Overflow Assertions**:
   - Function `where [static] requires C` clauses lower to leading `CORE_ASSERT[contract]` nodes at function entry.
   - Indexing `arr[i]` lowers a guarding `CORE_ASSERT[bounds]` node prior to evaluation.
   - Checked arithmetic (`checked_add`, `checked_sub`, `checked_mul`) lowers a guarding `CORE_ASSERT[overflow]` node.
5. **Fallible Errors (`! ErrorType` + `catch =>`)**:
   - `fail e;` / `return err(e);` -> LIFO `CORE_DROP` + `CORE_TAGGED_RET[err](e)`.
   - `return v;` in a fallible function -> LIFO `CORE_DROP` + `CORE_TAGGED_RET[ok](v)`.
   - `let x = fallible() catch e => H;` -> `CORE_LET x = fallible()` followed by `CORE_BRANCH(is_err(x), [CORE_BIND[err] e = x; H], -1)`.
6. **Effect & TCB Boundary Isolation**:
   - `raw(Mem|Asm|FFI) { B }`, `@asm(...)`, `@print(...)`, and `parallel { B }` lower strictly into `CORE_EFFECT_CALL[mask]`.
   - All remaining 8 primitives are guaranteed side-effect free (`core_node_is_pure(tag) == true`).

## 4. Constant Folding & Tautological `CORE_ASSERT` Elimination

`core_optimize_module(raw_mod, toks, src)` runs a functional IR-to-IR pass over immutable `fmx_ast_*` arenas:

- **Lexical Constant Propagation & Folding**: Evaluates integer (`+`, `-`, `*`, `/`, `%`, unary `-`, parens) and boolean/comparison (`<`, `<=`, `>`, `>=`, `==`, `!=`, `&&`, `||`, `!`) expressions using immutable `CORE_LET` bindings, rewriting `CORE_VALUE[expr]` into `CORE_VALUE[const_i64]` / `CORE_VALUE[const_bool]` and incrementing `folded_consts`.
- **Tautological `CORE_ASSERT` Elimination**: Evaluates each `CORE_ASSERT` condition in the current constant environment. If statically proven `true` (`CORE_PROOF_PROVEN`), the `CORE_ASSERT` node is **erased** from the optimized function body and `eliminated_asserts` is incremented.
- **Constant Branch Simplification**: Constant `CORE_BRANCH` conditions (`true` / `false`) collapse to the taken branch.
- **Strict TCB Preservation**: `CORE_EFFECT_CALL` boundaries are never removed, reordered, or hoisted across pure nodes.

## 5. Reserved Module-Level `abi_mode` Compatibility Slot

`CoreModule` reserves an explicit `abi_mode: i64` field (`CORE_ABI_STATIC = 0`, `CORE_ABI_RESILIENT = 1`, emitted as `abi_mode=static|resilient` in `core_ir_dump`):

- **`CORE_ABI_STATIC` (default)**: Standard `module foo;` compilation — static fixed layout and zero-cost monomorphization, where only explicit `resilient struct` declarations use `"FMX1"` Value Witness Tables (VWT).
- **`CORE_ABI_RESILIENT` (reserved)**: Forward-compatible slot for upcoming explicit resilient module headers (`export module pkg.path abi("1.0") resilient;`), where exported structs default to `"FMX1"` resilient ABI and only explicit `frozen struct` declarations lock layout.

## 6. Deterministic Dump & CLI Usage

```sh
# Emit optimized F-Core IR (with constant folding & tautological CORE_ASSERT elimination)
fermix emit-core path/to/input.fmx path/to/output.fcore

# Emit raw pre-optimization F-Core IR for pass diffing / golden comparison
fermix emit-core --no-opt path/to/input.fmx path/to/output.fcore
```

## 7. Progressive Migration Roadmap (C23 & Lean 4 Semantic SSOT)

1. **Phase 1 (Current PR — 0 Breaking Change)**: Land `core_ir.fmx`, `lower_core.fmx`, constant-folding + tautological `CORE_ASSERT` elimination, deterministic `core_ir_dump`, `emit-core` CLI, and unit/integration test suite without altering existing `emit_c23` / `emit_lean` output.
2. **Phase 2 (Shared Proof & Optimization Passes)**: Extend `lower_core.fmx` with interval/windowed BCE and MVS exclusivity checks operating directly on `CoreModule`, recording discharged `CORE_ASSERT` proofs once for both backends.
3. **Phase 3 (Dual Backend Cutover)**: Progressively route `emit_lean` proof-obligation generation and `emit_c23` statement lowering through `CoreModule`, achieving a single verified semantic lowering pipeline while keeping ABI v1.0.0-beta.1 (`"FMX1"`) snapshots byte-identical.
