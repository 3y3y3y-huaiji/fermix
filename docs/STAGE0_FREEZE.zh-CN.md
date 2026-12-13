**何时读我**：准备改动 `crates/`、演进 `bootstrap/stage1/` 下的自举编译器，或刷新零 Rust 依赖的 C23 引导种子前阅读。
**单一事实来源**：架构决策背景见 [ADR-10](DECISIONS.md#adr-10)，语言文法与诊断码见 [SPEC.md](../SPEC.md)，工程红线见 [AGENTS.md](../AGENTS.md)。
**维护边界**：当 Stage-1 自举链路、质量门禁或种子刷新流程发生变化时，需与 `scripts/verify-bootstrap.py`、`scripts/verify-quality.py` 和 `scripts/verify-governance.py` 同步更新本文档。

简体中文 | [English](STAGE0_FREEZE.md)

# Stage-0（Rust）冻结声明与零 Rust 自举指南

## 1. 正式冻结声明（依据 ADR-10）

依据 [ADR-10](DECISIONS.md#adr-10)，仓库内 `crates/` 下的 Rust Stage-0 编译器工作区现正式进入**仅维护（maintenance-only）冻结状态**。

- **冻结范围（`crates/`）**：`crates/` 中的 11 个 Rust crate 仅作为只读参考实现与历史基线保留。仅允许合入**安全补丁**、**CI/工具链兼容性修复**，以及共享 C23 运行时（`crates/fermix-std/runtime/fermix_std.c`）的关键缺陷修复。
- **活跃开发目录（`bootstrap/stage1/`）**：所有新语言特性、语义检查、降级（lowering）管线、优化与编译器架构演进均直接在 `bootstrap/stage1/` 下使用纯 Fermix 编写（包括 `bootstrap/stage1/src/` 下的模块化编译器源码，以及纯 Fermix、零 C 运行时标准库 `bootstrap/stage1/stdlib_core.fmx`）。
- **不可回退的治理红线**：
  - `crates/*` 保持零外部 Rust crate 依赖基线不变（[ADR-05](DECISIONS.md#adr-05)）。
  - 严禁往仓库提交不可审计的预编译二进制自举种子（如 `.wasm` 或原生二进制）；仓库仅维护可读的纯文本 ISO C23 种子 `bootstrap/seed/fermix1.c`（[ADR-10](DECISIONS.md#adr-10)）。
  - 在 Rust Stage-0 仍作为 `SPEC.md` 交叉校验参考期间，不删除 `crates/` 目录。

## 2. 零 Rust 自举构建配方

构建并校验 Fermix Stage-1 自举编译器**无需安装 Rust 工具链**——只需宿主机具备支持 ISO C23 的编译器（`gcc`、`clang` 或 `CC`）以及用于执行自动化校验脚本的 Python 3。

### 直接编译 C23 引导种子

使用宿主机 C23 编译器直接编译仓库内的纯文本种子与 Fermix C23 运行时：

```bash
gcc -std=c23 -O2 -Wall -Wextra -Werror \
  -Icrates/fermix-std/runtime \
  bootstrap/seed/fermix1.c \
  crates/fermix-std/runtime/fermix_std.c \
  -o fermix1
```

### 一键自动化校验

运行端到端零 Rust 自举门禁：

```bash
python3 scripts/verify-bootstrap.py --from-seed
```

该命令将自动完成以下校验：
1. 以 `-std=c23 -O2 -Wall -Wextra -Werror` 将 `bootstrap/seed/fermix1.c` 与 `crates/fermix-std/runtime/fermix_std.c` 编译为 `stage1_seed`。
2. 使用 `stage1_seed` 编译薄编排入口 `bootstrap/stage1/fermix1.fmx`（导入 `bootstrap/stage1/src/` 下的内聚编译器模块），生成 `stage2.c`。
3. 断言 `bootstrap/seed/fermix1.c` 与 `stage2.c` 的 **SHA-256 逐字节完全一致**。
4. 使用 `stage1_seed` 自编译并执行全部 Stage-1 功能模块（`types_emit.fmx`、`lowering.fmx`、`checker.fmx` 均复用模块化词法分析器，消除重复词法实现），同时校验正向自检、反例夹具 `bootstrap/stage1/tests/test_checker.fmx` 的诊断码（`E1010`、`E2006`、`E2007`、`E2004`、`E1008`、`E1002`），以及通过 `bootstrap/stage1/tests/test_stdlib_core.fmx` 对零 C 运行时标准库 `bootstrap/stage1/stdlib_core.fmx` 进行端到端验证。

### 定量质量门禁（已接入 CI）

运行 CI 强制执行的定量质量门禁：

```bash
python3 scripts/verify-quality.py
```

该门禁包含以下三项检查：
1. **ASan + UBSan 运行时验证**：在 AddressSanitizer 与 UndefinedBehaviorSanitizer 保护下编译并运行示例、测试与内核目标。
2. **剥离后二进制体积上限**：强制校验剥离符号后的二进制体积不超过预算上限：`hello`（`<= 24 KiB`）与 `fermix1`（`<= 200 KiB`）。
3. **严格 C23 洁净度校验**：使用 `-std=c23 -O2 -Wall -Wextra -Werror` 编译生成的 ISO C23 代码，确保零告警与严格标准合规。

## 3. 可复现刷新 `bootstrap/seed/fermix1.c` 与固定点验证

当对 `bootstrap/stage1/fermix1.fmx` 或 `bootstrap/stage1/src/` 下任意模块的改动影响了生成的 C23 代码时，提交 PR 前须按以下步骤确定性地刷新 `bootstrap/seed/fermix1.c` 并验证逐字节固定点一致性：

```bash
# 1. 基于当前 C23 种子构建上一代自举编译器（零 Rust 依赖）
gcc -std=c23 -O2 -Wall -Wextra -Werror \
  -Icrates/fermix-std/runtime \
  bootstrap/seed/fermix1.c \
  crates/fermix-std/runtime/fermix_std.c \
  -o /tmp/fermix1_prev

# 2. 用上一代编译器编译改动后的 Stage-1 源码，生成 stage2.c
/tmp/fermix1_prev bootstrap/stage1/fermix1.fmx /tmp/stage2.c

# 3. 编译 stage2.c 为 stage2 编译器，并再次自编译生成 stage3.c
gcc -std=c23 -O2 -Wall -Wextra -Werror \
  -Icrates/fermix-std/runtime \
  /tmp/stage2.c \
  crates/fermix-std/runtime/fermix_std.c \
  -o /tmp/fermix1_stage2
/tmp/fermix1_stage2 bootstrap/stage1/fermix1.fmx /tmp/stage3.c

# 4. 验证逐字节固定点一致性（两者 SHA-256 必须完全相等）
sha256sum /tmp/stage2.c /tmp/stage3.c
cmp -s /tmp/stage2.c /tmp/stage3.c

# 5. 将已收敛的固定点产物更新为新的纯文本引导种子
cp /tmp/stage3.c bootstrap/seed/fermix1.c

# 6. 运行零 Rust 自举门禁、定量质量门禁与仓库治理门禁
python3 scripts/verify-bootstrap.py --from-seed
python3 scripts/verify-quality.py
python3 scripts/verify-governance.py
```

若本次修改引入了新的代码发射格式导致 `stage2.c` 与 `stage3.c` 首次尚未收敛，可再迭代一轮（`stage3` -> `stage4.c`），直至 `sha256sum` 达成逐字节固定点后再覆盖 `bootstrap/seed/fermix1.c`。

## 4. 自举 Stage-1 架构概览

Stage-1 完全使用纯 Fermix 编写，建立在精简的**扁平整数句柄 HIR** 与节点池（由 `crates/fermix-std/runtime/fermix_std.c` 提供 `fmx_ast_*` 节点池与 `fmx_str_*` 字符串句柄）之上：

| 组件 | 路径 | 职责说明 |
| --- | --- | --- |
| **扁平整数句柄 HIR** | `fmx_ast_*` / `fmx_str_*` | 基于统一扁平节点池（`tag`、`a`、`b`、`c` 整数槽位），在无需指针图与 `'a` 生命周期标注的前提下解耦词法/语法分析、语义检查、降级与 C23 代码发射。 |
| **Stage-1 薄编排入口** | `bootstrap/stage1/fermix1.fmx` | 精简的纯 Fermix 顶层入口，导入并编排 `bootstrap/stage1/src/` 下的内聚编译器模块，可自我编译并在 `bootstrap/seed/fermix1.c` 中收敛至 SHA-256 逐字节固定点。 |
| **模块化编译器源码** | `bootstrap/stage1/src/` | 内聚的纯 Fermix 编译器模块（共享词法分析器、语法/HIR 辅助模块与双遍 ISO C23 发射器），由 `fermix1.fmx` 导入并供各子系统复用，消除了 `types_emit.fmx`、`lowering.fmx` 与 `checker.fmx` 中的重复词法分析器。 |
| **复合类型与 `inout` 发射模块** | `bootstrap/stage1/types_emit.fmx` | 游标传递式零警告 ISO C23 发射模块，覆盖 `struct`、`enum`、`match` 与独占 `inout` 值投影（复用 `bootstrap/stage1/src/` 下的共享词法分析器）。 |
| **语义检查器** | `bootstrap/stage1/checker.fmx` | 纯 Fermix 静态分析器（复用 `bootstrap/stage1/src/` 下的共享词法分析器），校验循环控制流（`E1010`）、按能力隔离的 `raw(Cap)`（[ADR-09](DECISIONS.md#adr-09) / [ADR-11](DECISIONS.md#adr-11)，`E2006`/`E2007`）、`using(FFI)` 传播（`E2004`）、不可变 `let` 保护（`E1008`）以及独占 `inout` 别名冲突（`E1002`）。 |
| **降级（Lowering）子系统** | `bootstrap/stage1/lowering.fmx` | 负责 `defer` 与确定性 LIFO `Drop` 作用域栈、带能力作用域的 `raw(Mem\|Asm\|FFI)` 代码块、双轨 `where requires` / `static requires` 契约常量折叠与运行时 `fermix_trap` 守卫（`E3004`/`E3007`），以及 `emit_generic_fn_instance` 泛型单态化（复用 `bootstrap/stage1/src/` 下的共享词法分析器）。 |
| **零 C 运行时核心标准库** | `bootstrap/stage1/stdlib_core.fmx` | 纯 Fermix、零 C 运行时标准库，提供 `StrView`、`RingBuf`（支持 `subscript`/`yield inout`）、`IntVec` 与开放寻址 `IntMap`，由 `bootstrap/stage1/tests/test_stdlib_core.fmx` 提供端到端测试覆盖。 |
| **零 Rust C23 引导种子** | `bootstrap/seed/fermix1.c` | 确定性生成、可读可审计的纯文本 ISO C23 引导种子，仅需标准 C23 编译器即可完成零 Rust 自举验证。 |
| **定量质量门禁** | `scripts/verify-quality.py` | 已接入 CI 的定量校验门禁，强制执行 ASan + UBSan 运行时检查（示例、测试与内核）、剥离后二进制体积上限（`hello <= 24 KiB`、`fermix1 <= 200 KiB`）以及严格 `-std=c23 -O2 -Wall -Wextra -Werror` C23 洁净度检查。 |
