# Fermix1 Binary Size Budget Policy / `fermix1` 二进制体积预算政策

## 简体中文

### 设计初衷
`scripts/verify-bootstrap.py` 中对 strip 后 `fermix1` 可执行文件设置的体积上限（当前为 `8 MiB` / `8,388,608` 字节；全功能合集 `fermix-full` 上限为 `10 MiB` / `10,485,760` 字节），目的是**防回归与防无意膨胀**（例如误引入重型运行时、重复代码表或冗余展开），而不是鼓励用代码压缩技巧硬抠字节。

### 核心原则：可读性与正确性优先
1. **禁止为了省几百字节牺牲代码可读性**：不要为了贴近上限而合并函数、缩写标识符、删减安全检查、做脆弱的手工压缩或扭曲架构。
2. **触及上限直接申请提额**：当新特性（如 `#102` 动态游标 BCE、`#34` G6 Typed HIR + CFG、`#84` `import-h`/`.fmxlib`、`#31` `fmt`/`lsp` 等）合理导致 strip 后体积接近或超过当前 `FERMIX1_SIZE_LIMIT_BYTES` 时，**直接向维护者申请上调预算**即可。
3. **提额申请需附带的信息**：
   - 变更前与变更后的 strip 后体积（字节与 KiB）及增量来源说明；
   - 建议的新预算上限（按阶段留出合理余量，例如 `768 KiB`、`1 MiB`）；
   - 确认无明显异常膨胀（如无意复制大静态表或死代码）。
4. **更新方式**：获维护者同意后，同步更新 `scripts/verify-bootstrap.py`、`scripts/verify-quality.py` 中的 `FERMIX1_SIZE_LIMIT_BYTES`、`tools/fermix-full/build.py` 中的 `CORE_SIZE_LIMIT_BYTES` / `FULL_SIZE_LIMIT_BYTES` 与本文档的「预算变更记录」。

### 零降速 C23 构建标志
为了在不牺牲 `-O2` 自举编译速度、不修改编译器源码的前提下移除未使用的节区与冗余异常展开表，`scripts/verify-bootstrap.py`、`scripts/verify-quality.py` 与 CI/Release 工作流统一使用以下构建标志编译 Stage-1 `fermix1`（保持 `-O2`，不切换至 `-Os`）：
- 编译标志：`-fno-asynchronous-unwind-tables -ffunction-sections -fdata-sections`
- 链接节区回收：Linux/ELF（及 MinGW GNU ld）使用 `-Wl,--gc-sections`，macOS 使用 `-Wl,-dead_strip`
- 实测收益（x86_64 Linux GCC 15.2.0，strip 后）：由 `776,688` bytes（`758.48 KiB`）降至 `706,928` bytes（`690.36 KiB`），净减 `69,760` bytes（`68.12 KiB` / `-8.98%`），预算上限保持 `768 KiB` 不变。

### 预算变更记录
- **v1**：`600 KiB`（`614,400` bytes）— 覆盖 Stage-1 零 Rust 自举、G1–G5 安全检查、`emit-lean`、`emit-tv`（v1/v2）与对抗性压测修复（`6be74c32` 实测 `574.45 KiB`）。
- **v4（当前，2026-12-18 批准）**：核心 `fermix` 二进制上限上调至 `8 MiB`（`8,388,608` bytes），全功能合集 `fermix-full` 上限上调至 `10 MiB`（`10,485,760` bytes），为跨编译器（GCC/Clang `-O2`）差异及后续原生后端与生态演进提供充裕余量。
- **v3（2026-12-17 批准）**：核心 `fermix` 上限 `1 MiB`（`1,048,576` bytes），全功能合集 `fermix-full` 预算 `2 MiB`（`2,097,152` bytes），`fermix-lsp` 与 `fermix-native` 拆分为独立兄弟二进制，为 `#177` 语法工程学、正交性修复与 `#98a` 留足余量。
- **v2（2026-12-15 批准）**：`768 KiB`（`786,432` bytes）— 为 `#34` G6 Stage-1 Typed HIR 词法符号表 + 显式 CFG 基本块工作表数据流检查器（`hir_cfg.fmx`）预留合理余量；G6 落地后实测 strip 体积为 `612,848` bytes（`598.48 KiB`），无冗余膨胀。

## English

### Purpose
The stripped `fermix1` binary size cap enforced by `scripts/verify-bootstrap.py` (currently `8 MiB` / `8,388,608` bytes; all-in-one `fermix-full` bundle cap is `10 MiB` / `10,485,760` bytes) is a **regression guard against accidental bloat** (such as unintended runtime dependencies, duplicated tables, or dead code), not a code-golfing target.

### Core Principle: Readability & Correctness First
1. **Never sacrifice readability to save a few bytes**: Do not obfuscate identifiers, collapse clean abstractions, skip safety checks, or distort architecture just to stay beneath an outdated cap.
2. **Request a budget bump when legitimately needed**: When planned compiler milestones (such as `#102` dynamic cursor BCE, `#34` G6 Typed HIR + CFG, `#84` `import-h`/`.fmxlib`, or `#31` `fmt`/`lsp`) legitimately approach or exceed `FERMIX1_SIZE_LIMIT_BYTES`, **simply request a budget increase from the maintainer**.
3. **What to include in a bump request**:
   - Before/after stripped binary sizes (bytes and KiB) and the primary driver of the delta;
   - Proposed new ceiling with sensible headroom (e.g., `768 KiB` or `1 MiB`);
   - Confirmation that the growth reflects real features rather than accidental bloat.
4. **How to update**: Once approved by the maintainer, update `FERMIX1_SIZE_LIMIT_BYTES` in `scripts/verify-bootstrap.py` and `scripts/verify-quality.py`, `CORE_SIZE_LIMIT_BYTES` / `FULL_SIZE_LIMIT_BYTES` in `tools/fermix-full/build.py`, together with the history log in this document.

### Zero-Speed-Loss C23 Build Flags
To strip redundant asynchronous unwind tables and dead sections without touching compiler source or giving up `-O2` self-hosting throughput, `scripts/verify-bootstrap.py`, `scripts/verify-quality.py`, and the CI/Release workflows compile Stage-1 `fermix1` with `-O2` (never `-Os`) plus:
- Compile flags: `-fno-asynchronous-unwind-tables -ffunction-sections -fdata-sections`
- Linker section GC: `-Wl,--gc-sections` on Linux/ELF (and MinGW GNU ld), `-Wl,-dead_strip` on macOS
- Measured impact (x86_64 Linux GCC 15.2.0, stripped): `776,688` bytes (`758.48 KiB`) -> `706,928` bytes (`690.36 KiB`), saving `69,760` bytes (`68.12 KiB` / `-8.98%`) while keeping the `768 KiB` budget unchanged.

### Budget History
- **v1**: `600 KiB` (`614,400` bytes) — covers zero-Rust Stage-1 bootstrap, G1–G5 safety diagnostics, `emit-lean`, `emit-tv` (v1/v2), and adversarial stress-bug fixes (`574.45 KiB` measured at `6be74c32`).
- **v4 (current, approved 2026-12-18)**: Core `fermix` binary ceiling raised to `8 MiB` (`8,388,608` bytes) and `fermix-full` all-in-one bundle ceiling raised to `10 MiB` (`10,485,760` bytes), giving generous cross-compiler (GCC/Clang `-O2`) headroom and room for upcoming native backend and tooling milestones.
- **v3 (approved 2026-12-17)**: Core `fermix` ceiling raised to `1 MiB` (`1,048,576` bytes), with `fermix-full` budgeted at `2 MiB` (`2,097,152` bytes) and `fermix-lsp`/`fermix-native` shipped as sibling binaries, providing clean headroom for `#177` syntax ergonomics, orthogonality fixes, and `#98a`.
- **v2 (approved 2026-12-15)**: `768 KiB` (`786,432` bytes) — approved headroom for `#34` G6 Stage-1 Typed HIR lexical symbol table + explicit CFG basic-block worklist dataflow checker (`hir_cfg.fmx`); actual stripped size after G6 is `612,848` bytes (`598.48 KiB`), confirming clean feature growth with zero accidental bloat.
