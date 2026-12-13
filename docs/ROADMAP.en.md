**When to read**: Read to understand Fermix's verified capability boundary today, phased engineering milestones, and how real-world dogfooding workloads drive compiler evolution.
**Single source of truth**: Engineering red lines live in [AGENTS.md](../AGENTS.md), architecture decisions in [docs/DECISIONS.en.md](DECISIONS.en.md), and grammar/diagnostics in [SPEC.md](../SPEC.md) (per ADR-06, no root `TODO.md` is maintained; actionable tasks live in GitHub Issues / Discussions).

[简体中文](ROADMAP.md) | English

# Fermix Roadmap

Fermix evolves through **Wheel-Driven Dogfooding**: every milestone is driven by high-density, real-world systems workloads verified end-to-end under ISO C23 (ASan / UBSan / TSan) and zero-`unsafe` Rust hosts—never by toy unit tests or paper specifications alone.

---

## Current · Verified Baseline (v0.2 Stage-1 Self-Hosted)

- **Pure-Fermix Stage-1 self-hosting & zero-Rust bootstrap**: Rust Stage-0 (`crates/`) is frozen in maintenance-only mode ([ADR-10](DECISIONS.en.md#adr-10)); the modular pure-Fermix compiler under `bootstrap/stage1/` converges byte-for-byte with the auditable ISO C23 seed `bootstrap/seed/fermix1.c` and installs with zero Rust required.
- **Zero-UB single-thread foundation ([ADR-12](DECISIONS.en.md#adr-12))**: `-fwrapv` deterministic two's-complement arithmetic across C23 backends, default bounds-checked array & slice indexing with `fermix_trap`, interval bitmask narrowing (`x & c` → `[0, c]`) to eliminate hot-path bounds checks statically, flow-sensitive `sink` moves, and field-level exclusive `inout` non-aliasing.
- **`'static`-free zero-data-race concurrency ([ADR-12](DECISIONS.en.md#adr-12) / [ADR-13](DECISIONS.en.md#adr-13))**: Automatic `Send` for pure value types, `sink`-only cross-thread transfer, explicit `using(Spawn)` capability propagation, scoped `parallel { ... }` structured concurrency, zero-`raw(FFI)` RAII `std/sync` & `std/collections`, and an automated ASan + UBSan + TSan CI sanitizer triad.
- **Dual-track stable ABI & zero-`unsafe` FFI**: Deterministic `frozen` layouts + `"FMX1"` `resilient` Value Witness Tables (`HAS_DESTRUCTOR` wired to `Drop`), auto-generated `#![forbid(unsafe_code)]` Rust bindings, and live cross-version `.so` hot-upgrades without recompiling callers.
- **7 battle-tested systems & protocol wheels**: FIPS 180-4 `SHA-256`, `LZ4` block codec, Redis `RESP2` parser, adversarial `HTTP/1.1` parser, Protobuf `Varint + ZigZag` ring buffer, `prod_packet_kernel`, and `resilient_abi_upgrade`, alongside the decoupled wheels repository [`fermix-lang/fermix-wheels`](https://github.com/fermix-lang/fermix-wheels) (bootstrapping `fermix1` with zero Rust via `TOOLCHAIN.toml`, starting with `fmx_crc32`).

---

## Phase 1 · Engineering Consolidation (Active Focus)

1. **Test discipline & CI hygiene**:
   - Enforce contract-scoped unit/integration test organization across [AGENTS.md](../AGENTS.md) and [CONTRIBUTING.en.md](../CONTRIBUTING.en.md);
   - Remove orphan/zombie tests and pre-modularization duplicates, unify overlapping Stage-1 runners, and deduplicate `--from-seed` CI execution;
   - Wire all 5 in-tree real-world wheel verifiers (`SHA-256`, `LZ4`, `RESP`, `HTTP/1.1`, `Varint Ring`) into GitHub Actions CI.
2. **Stage-1 generic standard library containers**:
   - Complete generic container monomorphization + `Drop` orchestration in Stage-1 so pure-Fermix `Vec[T]`, `HashMap[K, V]`, and `RingBuf[T]` replace scalar-specialized containers (`VecI64`, `IntMap`).
3. **Self-hosted developer experience**:
   - Migrate the idempotent `fmt` formatter and JSON-RPC `lsp` server into Stage-1 `fermix1`;
   - Upgrade `editors/vscode-fermix/` with live `fermix1 lsp` diagnostics, go-to-definition, and completion.
4. **Continuous wheel incubation**:
   - Grow [`fermix-lang/fermix-wheels`](https://github.com/fermix-lang/fermix-wheels) with denser systems libraries (crypto, codecs, wire protocols, storage primitives) to surface and eliminate real-world compiler gaps.

---

## Phase 2 · Bare-Metal & Kernel Foundations (Enabling the OS Kernel Dogfooding Project)

To push Fermix from user-space systems programming into true bare-metal and OS kernel engineering:

1. **`--freestanding` runtime-free compilation**: Remove implicit dependencies on `libc`, `malloc`, POSIX threads, and host I/O so Fermix emits freestanding ELF / raw kernel images cleanly.
2. **Pluggable `fermix_trap` & panic hooks**: Allow kernel and embedded targets to supply custom bounds/contract trap handlers (e.g., serial dump, kernel panic, CPU halt) instead of hardcoded `abort()`.
3. **MMIO `volatile` & explicit atomic memory orderings**: Provide deterministic volatile register reads/writes under `raw(Mem)` alongside explicit atomic orderings (`Relaxed`, `Acquire`, `Release`, `AcqRel`, `SeqCst`).
4. **Linker sections & interrupt integration**: Support `@section(...)`, `@aligned(...)`, `@interrupt` / naked function attributes, and external linker script coordination for bootloaders, IDT/trap vectors, and page tables.
5. **Bare-metal `raw(Asm)` escape hatch**: Mature constrained inline assembly for privileged instructions, control registers, context switching, and syscall trampolines—strictly audited by `using(Asm)` capability propagation.
6. **ILP32 (32-bit) & LP64 (64-bit) cross-compilation verification**: Validate ABI layouts, `usize`/`isize`, and bit-width invariants across 32-bit and 64-bit targets in CI with zero host assumptions.

---

## Ultimate Dogfooding Milestone · Standalone OS Kernel Written from Scratch in Fermix

> **Planning status**: Tracked in this roadmap as our flagship long-term dogfooding milestone. The dedicated repository under `fermix-lang/` will be named and created by the maintainer once Phase 2 bare-metal primitives are ready (not pre-created prematurely).

Fermix's ultimate dogfooding milestone is a **dedicated repository building an operating system kernel from scratch in pure Fermix** (bootable, debuggable, and automatically regression-tested under QEMU).

Building a real OS kernel from scratch serves as the gold-standard stress test of every core Fermix promise:
- **Zero-UB defaults & bounds safety**: Proving MVS + default bounds checks remain ergonomic and low-overhead inside page-table managers, physical frame allocators, schedulers, and filesystems.
- **Fine-grained `raw(Mem|Asm)` auditability**: Confining MMIO, page-table switches, and interrupt assembly strictly inside explicit `using(Mem)` / `using(Asm)` boundaries while keeping the bulk of kernel logic in 100% safe Fermix.
- **`--freestanding` + pluggable `fermix_trap`**: Validating the complete `libc`-free bare-metal toolchain loop.
- **`resilient` `"FMX1"` driver ABI**: Exercising stable cross-module kernel/driver boundaries with deterministic `Drop` cleanup.

---

## Phase 3 · Full-Stack Ecosystem & Native Backends

1. **Structured async & networking I/O**: Ergonomic structured concurrency and cross-platform event loops (TCP / UDP / timers / async channels) preserving `'a`-free value semantics and zero data races.
2. **First-class debugging**: Full DWARF / PDB debug metadata and GDB / LLDB pretty-printers mapping directly to Fermix source lines and value structures.
3. **Package distribution & supply-chain security**: Multi-repo `fermix.toml` dependency resolution, deterministic lockfiles, content-addressed caching ([ADR-08](DECISIONS.en.md#adr-08)), and reproducible signed toolchain releases.
4. **Independent native codegen backends**: Advance dedicated native backends (`x86_64`, `ARM64`, `WebAssembly`) alongside the ISO C23 first-class backend, plus deeper static interval and escape optimizations.
