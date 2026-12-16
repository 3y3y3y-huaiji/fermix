<h3><a href="README.md">English</a> | 简体中文</h3>

# Fermix 编程语言（`1.0.0-beta.1`）

[![CI](https://github.com/fermix-lang/fermix/actions/workflows/ci.yml/badge.svg)](https://github.com/fermix-lang/fermix/actions/workflows/ci.yml)
[![License: Apache-2.0 OR MulanPSL-2.0](https://img.shields.io/badge/License-Apache--2.0%20OR%20MulanPSL--2.0-blue.svg)](LICENSE-MULAN)

**Fermix** 是一门面向操作系统内核、嵌入式固件与跨语言核心模块的系统编程语言：无垃圾回收（GC）、无需 `'a` 生命周期标注，通过局部可变值语义提供默认内存安全。它的零 Rust 自举编译器（`fermix`）直接生成可读的 ISO C23/C99/C89 源码，并输出标准 C 头文件与安全的 Rust/Cargo 绑定，方便渐进式嵌入现有工程。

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

- **用户文档**：[新手快速上手](docs/getting-started/quickstart.md) · [C / Rust 互操作指南](docs/guides/c-rust-interop.md) · [语言规范（`SPEC.md`）](SPEC.md) · [ABI v1.0.0-beta.1 契约（`docs/abi.md`）](docs/abi.md) · [FPGA 与裸机 HLS 指南](docs/FPGA_HLS.zh-CN.md)（[English](docs/FPGA_HLS.md)）
- **路线图与性能基准**：[Discussion #33 — 路线图](https://github.com/fermix-lang/fermix/discussions/33) · [Discussion #63 — 性能基准中心](https://github.com/fermix-lang/fermix/discussions/63)
- **生态仓库**：[`fermix-formal`](https://github.com/fermix-lang/fermix-formal)（Lean 4 形式化验证） · [`fermix-wheels`](https://github.com/fermix-lang/fermix-wheels)（<!-- SSOT:fermix_wheels_count -->42<!-- /SSOT --> 个纯 Fermix 系统库） · [`fermix-os`](https://github.com/fermix-lang/fermix-os)（裸机 `x86_64` 内核） · [`.github`](https://github.com/fermix-lang/.github)（组织治理控制面）
- **贡献与治理**：[CONTRIBUTING.md](CONTRIBUTING.md) · [架构决策记录（ADR）](docs/DECISIONS.md) · [Stage-0 冻结与自举指南](docs/STAGE0_FREEZE.zh-CN.md) · [文档酒馆审查记录（#149）](https://github.com/fermix-lang/fermix/discussions/149) · [SECURITY.md](SECURITY.md)

## 3 分钟快速上手（零 Rust 依赖）

仅需一台装有支持 C23 的编译器（`gcc`、`clang` 或 `zig cc`）的机器，无需安装 Rust 工具链。

1. **安装 `fermix`**（直接从可审计的纯文本 C23 引导种子构建；建议先审阅 `install.sh` 或本地克隆后安装）：

```bash
# 推荐：克隆仓库审阅后本地安装
git clone https://github.com/fermix-lang/fermix.git && cd fermix
sh install.sh --from-local

# 或远程一行安装（从纯文本 C23 种子本地编译）
curl -fsSL https://raw.githubusercontent.com/fermix-lang/fermix/main/install.sh | sh
```

2. **新建 `hello.fmx`**：

```fermix
module hello;

fn main() -> i32 {
    @print("hello_fermix", 42);
    return 0;
}
```

3. **直接运行**：

```bash
fermix run hello.fmx
# hello_fermix = 42
```

## 为什么选择 Fermix，以及真实代价

Fermix 采用**局部可变值语义（MVS）**：值保持单一所有权，函数仅通过不可逃逸的 `inout` 参数进行独占可变借用（编译期静态检查非别名），资源通过 `Drop` 与 `defer` 确定性释放，全程不引入 `'a` 生命周期标注。

| 维度 | Fermix（`1.0.0-beta.1`） | C23 | Rust | Zig |
| --- | --- | --- | --- | --- |
| **内存安全** | 默认越界检查 + 局部 MVS（`inout` 非别名、`sink` 移动），无 `'a` | 手动管理 | 借用检查器 + `'a` 生命周期 | 手动管理 + Debug/ReleaseSafe 运行时检查 |
| **错误处理** | 值返回 `T ! E`（`fail` / `?` / `catch`），无栈展开 | 返回码 / `errno` | `Result<T, E>` | 错误联合体（`!T`） |
| **后端与可移植性** | 一等 ISO C23/C99/C89 转译后端，零 LLVM 依赖 | 原生 C 编译器 | LLVM / Cranelift | 自研后端 / LLVM |
| **主要取舍** | 图或循环引用结构需用索引句柄或代际 Arena；代码优化依赖宿主机 C 编译器 | 默认存在未定义行为（UB） | 生命周期与借用检查上手门槛较高 | 无编译期别名与生命周期静态检查 |

### 嵌入 C / Rust 项目（`export-h`、`bindgen-rust` 与裸机模式）

Fermix 从单一 `AbiModule` 事实源同时生成标准 C 头文件与可直接接入 Cargo 的 Rust 绑定（完整契约见 [docs/abi.md](docs/abi.md)）：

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
# 生成裸机 ISO C 库源码与头文件、独立 C 头文件及 Cargo 就绪的 Rust 绑定
fermix emit --lib --profile=freestanding calc.fmx /tmp/calc
fermix export-h calc.fmx -o /tmp/calc.h
fermix bindgen-rust calc.fmx -o /tmp/calc.rs
```

- **Rust 绑定（`bindgen-rust`）**：使用 `core::ffi`（原生支持 `#![no_std]`），不输出顶层 `#![allow(...)]` 以便直接通过 `include!(concat!(env!("OUT_DIR"), "/calc.rs"))` 接入 `build.rs`，将 `T ! E` 自动映射为 `core::result::Result<T, E>`，保留 `#[repr(C, align(N))]`，并自动将含裸指针参数的函数标记为 `pub unsafe fn`。
- **底层逃生舱与裸机陷阱**：底层硬件操作需显式进入 `raw(Mem)` / `raw(Asm)` 块（支持 `@asm`、`@mmio`、`@naked`、`@section`、`@packed`、`@align(N)`）。在 `--profile=freestanding` 模式下，不可恢复错误统一调用可插拔 C ABI 符号 `void fermix_trap_code(uint32_t trap_code)`（支持编译期覆盖 `FMX_TRAP(code)`），与宿主运行时 `fermix_std.h` 零符号冲突。
- **弹性 `.so` 热升级**：`resilient struct` 导出不透明句柄，底层由 `.rodata` 中的 `"FMX1"` Value Witness Table（`fmx_vwt_<module>_<Type>`）驱动。在仓库内运行 `python3 examples/resilient_abi_upgrade/verify_hot_upgrade.py`，即可实测在不重编 Rust 调用方的前提下热替换 `.so`。

## Stage-1 命令行速查

`fermix` 是内置内容寻址构建缓存的独立零 Rust 二进制：

```bash
# 编译、运行、测试与静态检查
fermix build <file.fmx> -o <out>
fermix run <file.fmx>
fermix test <file.fmx|dir>
fermix check [--comptime-fuel=N] [--format=json] <file.fmx>

# C/Rust 互操作、C 代码生成（hosted | freestanding | audit | verify）与形式化导出
fermix emit [--lib] [--profile=hosted|freestanding|audit|verify] [--c-std=c23|c99|c89] <file.fmx> <out_prefix>
fermix export-h <file.fmx> -o <out.h>
fermix bindgen-rust <file.fmx> -o <out.rs>
fermix emit-fmxi <file.fmx> <out.fmxi>
fermix emit-lean <file.fmx> <out.lean>     # 导出 Lean 4 形式化证明目标（fmx-lean-v2）
fermix emit-core <file.fmx> <out.fcore>    # 导出 F-Core 中间表示
fermix emit-fcore-v2 <file.fmx> <out.fcore2>  # 导出 F-Core v2 中间表示（四表 + Expr/Load/Store）
fermix emit-tv <file.fmx> <out.json>       # 导出翻译验证见证（fmx-tv-v3）

# 缓存、版本与帮助
fermix cache status|gc|clean [--format=json]
fermix version [--format=json]             # 或 fermix --version
fermix help                                # 或 fermix --help | fermix -h
```

## 当前已证明边界 vs 规划路线图

### 已在 CI 中验证落地（`1.0.0-beta.1`）
- **零 Rust 三阶段自举编译器**：`bootstrap/stage1/`（`fermix1.fmx`、`stdlib_core.fmx`、`stdlib_generic.fmx`、`src/`、`tests/`）自我编译并在 `bootstrap/seed/fermix1.c` 达成 SHA-256 逐字节固定点（strip 后体积在 `768 KiB` 预算内；本地可用 `python3 scripts/verify-bootstrap.py` 复现）。
- **ABI v1.0.0-beta.1（`1.0.0-beta.1`）黄金快照门禁**：C89/C99/C23 裸机头文件、Rust 绑定、`.fmxi` 接口文件与 `"FMX1"` VWT 产物在 `LP64` 与 `ILP32` 下逐字节锁定（`python3 scripts/verify-abi-v1-rc.py`），并在 `export "C"` 边界以 `E4001` 拦截非 `frozen` 结构体。
- **内存安全、越界检查消除（BCE）与形式化验证**：数组与切片默认越界检查，支持位掩码、定长数组、多切片 `min(len)` 与固定窗口偏移 BCE、`@flatten` 汇编审计，以及 Lean 4.36 形式化导出（`fmx-lean-v2`）与翻译验证（`fmx-tv-v3`）。
- **弹性 ABI 演进与对抗门禁**：单调前缀协议见证表（PWT）、基于 `"FMX1"` VWT 字典的显式 `@export` 弹性泛型、泛型/双向 `.so` 热升级演示，以及 C/C++/Rust 对抗 ABI 门禁（`scripts/verify-abi-adversarial.py`）。
- **编辑器语法高亮**：`editors/vscode-fermix/` 提供轻量级 VS Code `.fmx` 语法高亮扩展。

### 仍在演进的路线图与已知限制（Stage-1 尚未支持）
- **格式化器与语言服务器（`#31`）**：`fmt` 与 JSON-RPC `lsp` 尚未迁入自举 Stage-1（目前仅保留于已冻结的 Stage-0 参考实现中）。
- **C 头文件导入（`#84`）**：Stage-1 当前仅支持单向 `export-h`；`import-h` 与 `.fmxlib` 仍在开发中。
- **ABI `v1.0.0-beta.2` 与 GA 加固（`#144`）**：`"FMX1"` VWT/PWT 仍处 GA 前加固期；单调前缀 PWT 与显式 `@export` 弹性泛型已落地并纳入黄金快照与对抗门禁。
- **语法易用性（`#139`）**：局部类型/泛型实参推导与 UFCS 计划在后续 beta 波次落地。
- **中长期后端与语言特性（`#121`、`#98`、`#97`）**：原生机器码后端、接口多态/逃逸闭包/async/SIMD，以及 FPGA `emit-verilog` RTL 直出。

## 内部架构与参与贡献

如需参与开发、查阅已冻结的 Rust Stage-0 参考实现（`crates/`）或运行完整治理与消毒器门禁，请参阅 [CONTRIBUTING.md](CONTRIBUTING.md)、[docs/STAGE0_FREEZE.zh-CN.md](docs/STAGE0_FREEZE.zh-CN.md) 与 [AGENTS.md](AGENTS.md)。核心文档的清晰度与真实边界通过组织级 [文档酒馆（Doc Tavern）SSOT](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/README.md) 与 [DOMAIN_PLUGINS.md](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/DOMAIN_PLUGINS.md) 公开审计（仓库本地镜像：[docs/governance/doc-tavern/README.md](docs/governance/doc-tavern/README.md)；[第一期审查记录 — Discussion #149](https://github.com/fermix-lang/fermix/discussions/149)）。

## 开源协议

本项目采用双协议发布，使用者可任选其一遵守：

- Apache License, Version 2.0（[LICENSE](LICENSE)）
- 木兰宽松许可证第 2 版（[LICENSE-MULAN](LICENSE-MULAN)）
