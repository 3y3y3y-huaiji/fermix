# Fermix Resilient ABI v1.0 -> v1.1 Hot-Upgrade Showcase

Zero-external-dependency demonstration proving that an **un-recompiled, zero-`unsafe` Rust host** (`#![forbid(unsafe_code)]`) and a **C23 ASan+UBSan host** can hot-upgrade a Fermix `pub resilient struct Widget` shared library (`libwidget.so`) in place from **v1.0 (16 bytes)** to **v1.1 (32 bytes, +2 fields)** with zero ABI breakage, zero UB, and zero memory leaks.

## Why This Matters

In C and Rust (`#[repr(C)]`), adding fields to a struct changes `sizeof(T)` and field offsets—any precompiled host binary that allocates or accesses that struct by value immediately suffers silent memory corruption or crashes until recompiled.

Fermix's **Resilient ABI** solves this via runtime Value Witness metadata (`widget_size()`, `widget_align()`) and opaque pointer operations (`widget_init_into`, `widget_get_id`, `widget_get_score`, `widget_add_score`, `widget_destroy_in_place`):

- `widget_v1.fmx` exports `pub resilient struct Widget { id: i64, score: i64 }` (`size = 16`, `align = 8`, `abi = v1.0`).
- `widget_v1_1.fmx` evolves `Widget` by adding `weight: i64` and `flags: i64` (`size = 32`, `align = 8`, `abi = v1.1`) while preserving the exact same exported C ABI symbols and RAII `Drop` semantics.
- `rust_host/fermix_dyn.rs` encapsulates `dlopen`/`dlsym`/`dlclose` and runtime-sized aligned storage (representing a generated `bindgen-rust` layer), while `rust_host/main.rs` enforces `#![forbid(unsafe_code)]`.

## One-Command Verification

```bash
python3 examples/resilient_abi_upgrade/verify_hot_upgrade.py
```

Optional flags:
- `--stage1 <path/to/fermix1>`: reuse an existing Stage-1 compiler binary instead of compiling `bootstrap/seed/fermix1.c`.
- `--cc <compiler>`: override C23 compiler detection (`$CC` -> `gcc` -> `clang` -> `zig cc`).

---

## 简体中文说明

本示例以**零外部依赖**完整验证 Fermix **Resilient ABI（弹性 ABI）** 的核心价值：在不重新编译宿主程序的前提下，将动态库 `libwidget.so` 从 **v1.0（16 字节）** 原地热升级至 **v1.1（32 字节，新增 `weight` 与 `flags` 两个字段）**。

- **零 `unsafe` Rust 宿主**：`rust_host/main.rs` 开启 `#![forbid(unsafe_code)]`，仅通过 `rust_host/fermix_dyn.rs` 安全绑定层在运行时查询 `widget_size()` / `widget_align()` 动态分配不透明对齐内存，升级前后宿主二进制 SHA-256 完全不变。
- **确定性 RAII 析构**：`WidgetHandle` 离开作用域时自动调用 `widget_destroy_in_place`，触发 Fermix `impl Drop for Widget`，并验证 `drops = 1`。
- **C23 ASan + UBSan 零缺陷证明**：`host_c_asan.c` 在 `-fsanitize=address,undefined` 下依次加载 v1.0 与 v1.1 `.so`，证明无未定义行为、无内存泄漏。

一键运行验证：

```bash
python3 examples/resilient_abi_upgrade/verify_hot_upgrade.py
```
