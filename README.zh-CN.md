<h3><a href="README.md">English</a> | 简体中文</h3>

# Fermix 编程语言（v0.2 自举编译器）

[![CI](https://github.com/fermix-lang/fermix/actions/workflows/ci.yml/badge.svg)](https://github.com/fermix-lang/fermix/actions/workflows/ci.yml)
[![License: Apache-2.0 OR MulanPSL-2.0](https://img.shields.io/badge/License-Apache--2.0%20OR%20MulanPSL--2.0-blue.svg)](LICENSE-MULAN)

**Fermix**（源自费米子 *Fermion* 与泡利不相容原理，精准呼应局部可变值语义中独占 `inout` 引用禁止别名重叠的核心保证）是一门面向人类与 AI 协同设计的系统编程语言：零 UB 默认、无 `'a` 生命周期标注的局部可变值语义（`let` / `inout` / `sink`）、确定性自动 `Drop` + `defer` + `@must_use`、非逃逸 `subscript`/`yield` 借用投影、定义点泛型接口检查、显式能力（`using`）、零开销寄存器错误返回（`! E`）、双轨 `where` 静态/运行时契约（`requires` / `static requires`）、带燃料上限的 `comptime` 元编程、双轨 `frozen` / `resilient` 稳定 ABI，以及双向 C23 / Rust FFI。

- **语言规范**：[SPEC.md](SPEC.md)
- **项目路线图与公开待办**：[Discussion #33 — Roadmap & Public TODO](https://github.com/fermix-lang/fermix/discussions/33)
- **架构决策记录（ADR）**：[docs/DECISIONS.md](docs/DECISIONS.md)（[English](docs/DECISIONS.en.md)）
- **Stage-0 冻结与零 Rust 自举**：[docs/STAGE0_FREEZE.zh-CN.md](docs/STAGE0_FREEZE.zh-CN.md)（[English](docs/STAGE0_FREEZE.md)）
- **FPGA SoC 固件与 C99/C23 HLS**：[docs/FPGA_HLS.zh-CN.md](docs/FPGA_HLS.zh-CN.md)（[English](docs/FPGA_HLS.md)）· [`examples/fpga_dsp_axis.fmx`](examples/fpga_dsp_axis.fmx)
- **生态关联仓库**：[`fermix-formal`](https://github.com/fermix-lang/fermix-formal)（Lean 4 形式化证明） · [`fermix-wheels`](https://github.com/fermix-lang/fermix-wheels)（<!-- SSOT:fermix_wheels_count -->42<!-- /SSOT --> 个纯 Fermix 系统轮子） · [`fermix-os`](https://github.com/fermix-lang/fermix-os)（裸机 `x86_64` OS 内核） · [`.github`](https://github.com/fermix-lang/.github)（组织控制面）
- **贡献、Agent 协作与安全政策**：[CONTRIBUTING.md](CONTRIBUTING.md) · [AGENTS.md](AGENTS.md) · [SECURITY.md](SECURITY.md)

## 仓库架构（11 个零外部依赖 Rust Crate）

- `crates/fermix-syntax` — 严格上下文无关 UTF-8 词法分析器、递归下降 + Pratt 解析器（支持 `subscript`/`yield`、`static requires`、`@must_use`）与人类/JSON 双轨诊断。
- `crates/fermix-comptime` — 带燃料上限的 `comptime` 求值器、`SoA` 自动展开、泛型单态化。
- `crates/fermix-check` — 定义点泛型约束检查、局部 MVS 借用/独占检查、确定性 `Drop` 与 `@must_use` 分析、非逃逸 `subscript`/`yield` 投影校验、显式能力（`Alloc`/`IO`/`FFI`）检查、双轨 `where` 区间契约验证、穷尽 `match`（`E3005`）与 `interface`（`E3006`）检查。
- `crates/fermix-abi` — 确定性 `frozen` 布局引擎、带 `HAS_DESTRUCTOR` 析构挂钩的 `resilient` `"FMX1"`（`0x464D_5831`）Value Witness Table、SHA-256 `fermix_v1__` 符号修饰器。
- `crates/fermix-codegen` — 结构化 MIR 与跨平台一等 ISO C23 后端（自动探测 `CC` / `gcc` / `clang` / `zig cc`）。
- `crates/fermix-codegen-x86` — **实验性** `x86_64-linux-sysv` 原生汇编后端（含 DWARF `.debug_line`）。
- `crates/fermix-ffi-c` — 双向 C11/C23 头文件导入与 C23/C++23 头文件导出。
- `crates/fermix-ffi-rust` — 零 `unsafe` 调用侧 Rust 绑定生成器与声明式 `fermix_export!` 宏。
- `crates/fermix-std` — 精简标准库与跨平台 C23 静态运行时（`Vec`、`Str`、`HashMap`、代际 `Arena` + `compact()`、`UninitBuf`）。
- `crates/fermix-pkg` — `fermix.toml` 清单解析、多文件 `import` 拓扑解析、幂等格式化器 `fmt` 与 JSON-RPC LSP。
- `crates/fermix-cli` — 统一 `fermix` 命令行（`check`、`build`、`run`、`test`、`fmt`、`import-c`、`export-h`、`bindgen-rust`、`lsp`）。
- `bootstrap/` — 纯 Fermix 编写的 Stage-1 自举编译器（`bootstrap/stage1/{fermix1.fmx,stdlib_core.fmx,stdlib_generic.fmx,src/,tests/}`（含原生泛型容器 `Vec[T]`、`HashMap[K, V]`、`RingBuf[T]`））与可审计纯文本 ISO C23 引导种子（`bootstrap/seed/fermix1.c`）。
- `examples/` — 可检查/可运行的 `.fmx` 示例（涵盖 `Drop`、`subscript`/`yield`、`static requires`、定义点泛型约束、枚举匹配、错误处理、接口分发、弹性 ABI 与 C FFI），以及跨版本弹性 ABI 热升级演示（`examples/resilient_abi_upgrade/`）。
- `editors/vscode-fermix/` — 轻量级 VS Code `.fmx` 语法高亮扩展。
- `install.sh` — 零 Rust POSIX 安装脚本，直接从 ISO C23 种子构建并安装 `fermix`。

## 自举、ABI v1.0.0-beta.1 锁定与零 Rust 引导

- **ABI v1.0.0-beta.1（`1.0.0-beta.1`）黄金快照门禁**：ABI v1.0.0-beta.1 的 C89/C99/C23 独立（freestanding）头文件、Rust 绑定以及 `"FMX1"` 弹性 ABI 产物已由 CI 黄金快照门禁（`scripts/verify-abi-v1-rc.py`，基线位于 `tests/abi_v1_rc_golden/`）逐字节锁定。
- **Stage-0 CI 机械冻结门禁**：依据 [ADR-10](docs/DECISIONS.md#adr-10)，Rust Stage-0（`Cargo.toml`、`Cargo.lock` 及 `crates/` 下除共享 C23 运行时 `crates/fermix-std/runtime/` 外的全部路径）现已在 **CI 中机械冻结**（`.github/workflows/stage0-freeze.yml`；紧急维护须添加 `stage0-break-glass` 标签并强制通过完整 `python3 scripts/verify-bootstrap.py --with-stage0` 自举等价性校验）。所有后续 `#52`、`#32` 剩余项、`#31`、`#34`、`#35` 特性与工程演进均严格在纯 Fermix 自举 Stage-1（`bootstrap/stage1/`，其中 `#30` 原生泛型容器 `Vec[T]`/`HashMap[K, V]`/`RingBuf[T]` 已落地于 `stdlib_generic.fmx`）中推进。

无需安装 Rust（仅需支持 C23 的编译器），即可一键安装 `fermix` 或验证完整自举固定点链路与 ABI v1.0.0-beta.1 黄金快照：

```bash
# 零 Rust 一键远程安装
curl -fsSL https://raw.githubusercontent.com/fermix-lang/fermix/main/install.sh | sh

# 或从本地仓库直接安装
sh install.sh --from-local

# 一键零 Rust 种子优先固定点校验与 ABI v1.0.0-beta.1 黄金快照校验（需 Python 3）
python3 scripts/verify-bootstrap.py
python3 scripts/verify-abi-v1-rc.py
```

### Stage-1 命令行用法（`fermix build|run|test|check|emit|emit-lean|emit-core|emit-tv|export-h|bindgen-rust|emit-fmxi|cache|version`）

```bash
# 使用 ADR-08 内容寻址构建缓存进行编译、运行、测试与检查
fermix build examples/enum_match.fmx -o /tmp/enum_match
fermix run examples/enum_match.fmx
fermix test bootstrap/stage1/tests/test_stdlib_core.fmx
fermix check bootstrap/stage1/fermix1.fmx

# 导出 C23 头文件、调用侧零 unsafe Rust 绑定与独立 Lean 4（fmx-lean-v1）证明义务
fermix export-h examples/resilient_export.fmx -o /tmp/resilient_export.h
fermix bindgen-rust examples/resilient_export.fmx -o /tmp/resilient_export.rs
fermix emit-fmxi examples/resilient_export.fmx /tmp/resilient_export.fmxi
fermix emit-lean bootstrap/stage1/tests/test_verify_and_audit.fmx /tmp/obligations.lean
fermix emit-core bootstrap/stage1/tests/test_core_ir_lowering.fmx /tmp/core_ir.fcore
fermix emit-tv bootstrap/stage1/tests/test_core_ir_lowering.fmx /tmp/tv_witness.json

# 发射 ISO C23/C99/C89 源码（支持 hosted / --profile=freestanding / --profile=audit / --profile=verify）
fermix emit --lib examples/resilient_export.fmx /tmp/resilient_export
fermix emit --lib --profile=freestanding --c-std=c89 bootstrap/stage1/tests/test_freestanding_c_std.fmx /tmp/fs_c89
fermix emit --lib --profile=audit --c-std=c99 bootstrap/stage1/tests/test_verify_and_audit.fmx /tmp/audit_c99
fermix cache status --format=json   # 同样支持：cache status | cache gc | cache clean
fermix version --format=json        # 同样支持：fermix --version | -V
fermix help                         # 同样支持：fermix --help | -h | fermix <cmd> --help
fermix check --comptime-fuel=1000000 examples/hello.fmx
```

### 跨版本弹性 ABI 热升级演示（零 `unsafe` Rust 调用方）

端到端验证跨版本 `resilient` 动态库（`.so`）热升级——在不重新编译调用方的前提下，将新版 Fermix 动态库直接热替换到调用侧零 `unsafe` 的 Rust 二进制下方：

```bash
python3 examples/resilient_abi_upgrade/verify_hot_upgrade.py
```

### 编辑器支持（VS Code）

仓库在 `editors/vscode-fermix/` 下提供轻量级 `.fmx` 语法高亮扩展。将其复制或软链接至 `~/.vscode/extensions/`（或在 VS Code 扩展开发宿主中打开）即可获得 `.fmx` 语法高亮支持。

完整冻结规则、CI 机械门禁说明、种子刷新流程与 Stage-1 架构概览见 [docs/STAGE0_FREEZE.zh-CN.md](docs/STAGE0_FREEZE.zh-CN.md)（[English](docs/STAGE0_FREEZE.md)）。

## 快速开始

需要 Rust（Edition 2024）以及 `PATH`（或 `CC` 环境变量）下支持 C23 的编译器（`gcc`、`clang` 或 `zig cc`）。

```bash
# 本地完整静态门禁、ABI 快照与治理校验
cargo fmt --all -- --check
cargo clippy --workspace --all-targets -- -D warnings
RUSTFLAGS="-D warnings" cargo test --workspace
python3 scripts/verify-abi-v1-rc.py
python3 scripts/verify-governance.py

# 构建 release 版 fermix CLI
cargo build --release --bin fermix

# 检查与运行示例
./target/release/fermix check examples/drop_raii.fmx
./target/release/fermix check examples/subscript_yield.fmx
./target/release/fermix check examples/static_contracts.fmx
./target/release/fermix check examples/generic_bounds.fmx
./target/release/fermix test examples/enum_match.fmx
./target/release/fermix test bootstrap
```

## 开源协议

本项目采用双协议发布，使用者可任选其一遵守：

- Apache License, Version 2.0（[LICENSE](LICENSE)）
- 木兰宽松许可证第 2 版（[LICENSE-MULAN](LICENSE-MULAN)）
