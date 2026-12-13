**何时读我**：需要了解 Fermix 当前已验证的能力边界、分阶段演进顺序，或规划真实基建轮子与终极狗粮项目前阅读。
**单一事实来源**：工程红线见 [AGENTS.md](../AGENTS.md)，架构决策见 [docs/DECISIONS.md](DECISIONS.md)，语言契约见 [SPEC.md](../SPEC.md)（按 ADR-06，本仓不在根目录维护 `TODO.md`，具体执行项统一追踪于 GitHub Issues / Discussions）。

简体中文 | [English](ROADMAP.en.md)

# Fermix 演进路线图（Roadmap）

Fermix 坚持 **「以造真实基建检验编译器（Wheel-Driven Dogfooding）」** 的演进路线：每一个阶段的新特性都必须由真实系统级负载反向驱动，并经由 ISO C23（ASan / UBSan / TSan）与零 `unsafe` Rust 双宿主机械门禁验证落地，而非停留在纸面设计或玩具单测。

---

## Current · 已达成基线（v0.2 Stage-1 自举）

- **纯 Fermix Stage-1 自举与零 Rust 引导**：Stage-0（Rust `crates/`）按 [ADR-10](DECISIONS.md#adr-10) 进入冻结维护期；`bootstrap/stage1/` 模块化纯 Fermix 编译器通过 `bootstrap/seed/fermix1.c` 纯文本 ISO C23 引导种子实现逐字节 SHA-256 固定点收敛，零 Rust 依赖即可编译安装 `fermix1`。
- **零 UB 单线程地基（[ADR-12](DECISIONS.md#adr-12)）**：所有 C23 后端默认启用 `-fwrapv` 保证确定性二补码回绕、数组与切片默认插入越界 `fermix_trap` 守卫、抽象解释区间域支持位掩码收窄（`x & c` → `[0, c]`）以在热路径静态消除冗余检查，配合流敏感 `sink` 移动与字段级 `inout` 非别名校验。
- **无 `'static` 零数据竞争并发（[ADR-12](DECISIONS.md#adr-12) / [ADR-13](DECISIONS.md#adr-13)）**：纯值类型自动满足 `Send`、跨线程强制 `sink` 移交、显式 `using(Spawn)` 能力传播、作用域 `parallel { ... }` 结构化并发、零 `raw(FFI)` 的 RAII `std/sync` 与 `std/collections`，并由 ASan + UBSan + TSan 三合一消毒器门禁机械锁定。
- **双轨稳定 ABI 与零 `unsafe` 跨语言互操作**：确定性 `frozen` 布局 + `"FMX1"` `resilient` Value Witness Table（`HAS_DESTRUCTOR` 贯通 `Drop`），支持调用侧零 `unsafe` Rust 绑定（`#![forbid(unsafe_code)]`）与跨版本 `.so` 弹性热升级。
- **7 个系统级 / 协议级实战狗粮轮子**：FIPS 180-4 `SHA-256`、`LZ4` 块压缩编解码、Redis `RESP2` 协议解析器、对抗输入 `HTTP/1.1` 解析器、Protobuf `Varint + ZigZag` 环形缓冲区、`prod_packet_kernel` 报文内核与 `resilient_abi_upgrade` 热升级网关；同时组织级独立轮子仓 [`fermix-lang/fermix-wheels`](https://github.com/fermix-lang/fermix-wheels) 已上线并落地首个零 Rust 跨仓验证轮子 `fmx_crc32`。

---

## Phase 1 · 近期工程夯实（当前主线）

1. **测试纪律与 CI 净度收敛**：
   - 将函数/模块契约级测试纪律写入 [AGENTS.md](../AGENTS.md) 与 [CONTRIBUTING.md](../CONTRIBUTING.md)；
   - 清理孤儿/僵尸测试与预模块化冗余副本，合并重叠运行器并消除 `--from-seed` 重复测试矩阵；
   - 将仓内 5 个实战轮子验证脚本（`SHA-256` / `LZ4` / `RESP` / `HTTP/1.1` / `Varint Ring`）全量接入 GitHub Actions CI。
2. **Stage-1 原生泛型标准库容器**：
   - 在 Stage-1 自举编译器中补齐泛型容器单态化与 `Drop` 析构联动，用纯 Fermix 泛型 `Vec[T]`、`HashMap[K, V]`、`RingBuf[T]` 取代当前标量特化容器（如 `VecI64` / `IntMap`）。
3. **开发体验全面自举**：
   - 将幂等格式化器 `fmt` 与 JSON-RPC `lsp` 迁入纯 Fermix Stage-1 `fermix1`；
   - 增强 `editors/vscode-fermix/` 扩展（接入 `fermix1 lsp` 诊断、跳转定义与补全）。
4. **独立轮子仓持续孵化**：
   - 在 [`fermix-lang/fermix-wheels`](https://github.com/fermix-lang/fermix-wheels) 中持续新增更高密度基础设施轮子（密码学、压缩、协议状态机、存储引擎组件），推动编译器暴露并清零真实工程边界问题。

---

## Phase 2 · 裸机与内核基础能力（支撑自研 OS 狗粮项目）

为了将 Fermix 从用户态系统语言推向真正的裸机/内核级系统编程，本阶段聚焦以下硬核能力：

1. **`--freestanding` 无操作系统运行时模式**：剥离对 `libc`、`malloc`、POSIX 线程与宿主 I/O 的隐式依赖，支持在无 OS 环境下编译链接为裸机 ELF / 二进制镜像。
2. **可插拔 `fermix_trap` 与 Panic 钩子**：允许内核或嵌入式目标自定义越界/契约违例处理函数（如串口日志转储、内核 panic 或硬件停机），而非硬编码 `abort()`。
3. **MMIO `volatile` 与显式内存序原语**：在 `raw(Mem)` 能力作用域下提供确定性的易失读写（MMIO）与显式原子内存序（`Relaxed` / `Acquire` / `Release` / `AcqRel` / `SeqCst`）。
4. **底层段布局与中断协同**：支持 `@section(...)`、`@aligned(...)`、`@interrupt` / 裸函数属性与外部链接脚本（Linker Script）协同，精确控制启动代码、中断描述符表与页表布局。
5. **完善裸机 `raw(Asm)` 逃生舱**：支持受控内联汇编与寄存器约束（用于特权指令、MSR/CR 寄存器、上下文切换与系统调用入口），严格受 `using(Asm)` 能力边界审计。
6. **32 位 ILP32 与 64 位 LP64 交叉编译验证**：在 CI 中补齐跨字长与目标三元组验证，确保 ABI 布局引擎、`usize`/`isize` 与位宽运算在裸机目标上零假设、零 UB。

---

## Ultimate Dogfooding · 终极狗粮里程碑（独立仓库：从零手搓操作系统内核）

> **规划状态**：本里程碑当前仅作为组织级长期目标写入路线图（独立仓库命名与建仓时机待 Phase 2 裸机能力就绪后由维护者最终拍板，现阶段不提前建仓）。

Fermix 的终极狗粮目标，是在 `fermix-lang/` 组织下启动一个**独立仓库项目：用纯 Fermix 从零手搓一个操作系统内核**（在 QEMU 等仿真环境中可引导、可调试、可自动化回归）。

该内核将作为检验 Fermix 全套语言设计承诺的**黄金试金石**：
- **零 UB 与默认越界守卫**：在页表管理、物理帧分配器、调度器与文件系统等最容易出现内存破坏的模块中验证 MVS + 默认越界检查的零开销与可靠性；
- **细粒度 `raw(Mem|Asm)` 可审计逃生舱**：将页表切换、MMIO 寄存器访问、中断汇编入口严格收窄在带 `using(Mem)` / `using(Asm)` 签名的极小可审计边界内，其余内核逻辑保持 100% 安全 Fermix；
- **`--freestanding` + 可插拔 `fermix_trap`**：实测无 `libc` 裸机工具链闭环；
- **`resilient` `"FMX1"` 弹性驱动 ABI**：验证内核模块 / 驱动接口在不重编调用方的前提下保持稳定 ABI 与确定性 `Drop` 资源回收。

---

## Phase 3 · 全栈生态与原生后端

1. **结构化异步与网络 I/O**：建立无着色/低心智负担的结构化异步运行时与跨平台事件循环（TCP / UDP / 定时器 / 异步通道），延展无 `'a` 与零数据竞争保证。
2. **原生调试体验**：为 C23 与原生后端输出完整 DWARF / PDB 调试信息与 GDB / LLDB pretty-printer，支持直接按 Fermix 源码行号与值语义结构单步调试。
3. **独立包分发与供应链安全**：完善 `fermix.toml` 多仓依赖解析、确定性 lockfile、内容寻址缓存（[ADR-08](DECISIONS.md#adr-08)）与可复现签名发布流程。
4. **独立原生代码生成后端**：在 ISO C23 一等跨平台后端之外，推进独立原生后端（`x86_64` / `ARM64` / `WebAssembly`）与更深层次的静态区间/逃逸优化。
