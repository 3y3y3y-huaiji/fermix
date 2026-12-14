# AGENTS.md · Fermix 编译器与语言仓库执行手册

本手册定义 Fermix 编程语言与编译器仓库的独立工程治理规范；重大架构决策见 [docs/DECISIONS.md](docs/DECISIONS.md)，语言规范见 [SPEC.md](SPEC.md)，贡献流程见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 1. 八条绝对红线

1. **零外部 Rust 依赖**：`crates/*` 保持 Rust 标准库 + workspace 内部 crate 零外部依赖基线（新增外部依赖前必须先在 `docs/DECISIONS.md` 留下 ADR 并获维护者批准）。
2. **规范与实现单一事实来源**：凡新增或修改语言语法、诊断码、ABI 规则或 CLI 契约，必须**同批**更新 [SPEC.md](SPEC.md) 与对应单测，禁止“代码漂移、文档滞后”或残留 Rust 术语（如 `let mut`）。
3. **跨平台工具链中性**：严禁在源码、测试或脚本中硬编码宿主机绝对路径（如 `/tmp/tools/gcc15`、`/usr/bin/as`）；C23 后端必须通过环境变量与 `PATH` 跨平台探测 `CC` / `gcc` / `clang` / `zig cc`。
4. **编译管线语义顺序**：必须坚持**定义点泛型检查在单态化之前**（ADR-02）；禁止退回“先单态化再做类型检查”的 C++ 模板式延迟报错路径。
5. **进度与基线治理**：禁止根目录 `TODO.md`（进度统一维护在 GitHub Issue / Discussion）；保持 `.gitattributes` 统一 `eol=lf`；PowerShell 写 UTF-8 禁用 `>` 重定向。
6. **门禁与安全底线**：GitHub Actions 第三方 Action 必须锁定 40 位（SHA-1）或 64 位（SHA-256）完整 Commit SHA，最小权限 `permissions: contents: read`；禁止静默吞错或用 `#[ignore]` / 宽泛放宽掩盖失败测试。
7. **分支与范围**：自动化与 AI Agent 仅可在独立分支（`agent/*`、`feat/*`、`exp/*`）工作，严禁直推或擅自合并 `main`；PR 必须使用英文 Conventional Commits 标题并在顶部（`## Summary` 之前）使用原生 `## 简体中文` 章节（禁止套 `<details>` 折叠标签，避免 GitHub Mobile 强制折叠）。
8. **双语文档与双协议**：面向用户的顶层文档（`README`、`CONTRIBUTING`、`docs/DECISIONS`）保持中英文双语成对互链；仓库严格保留 `LICENSE`（Apache-2.0）与 `LICENSE-MULAN`（MulanPSL-2.0）。

## 2. SSOT 索引

| 单一事实来源 | 联动消费者 |
| --- | --- |
| [SPEC.md](SPEC.md) | `crates/fermix-syntax`、`crates/fermix-check`、`crates/fermix-abi`、`crates/fermix-cli`、`examples/` |
| [docs/DECISIONS.md](docs/DECISIONS.md) | [docs/DECISIONS.en.md](docs/DECISIONS.en.md)、全仓编译器架构与后端策略 |
| `crates/fermix-abi/src/resilient.rs` | `crates/fermix-codegen/src/c23.rs`、`crates/fermix-ffi-c`、`crates/fermix-ffi-rust` |
| `crates/fermix-codegen/src/c23.rs` | `crates/fermix-std/src/lib.rs`、`crates/fermix-cli/src/main.rs`（跨平台 C23 编译器探测） |
| `scripts/verify-governance.py` | `.github/workflows/ci.yml`、`.github/workflows/pr-governance.yml` |

## 3. 子系统按需 SOP

1. **前端语法与诊断（`crates/fermix-syntax`）**：保持严格上下文无关文法（LL(k) + Pratt）；新增关键字、AST 节点或属性必须同步补齐 `crates/fermix-syntax/tests/syntax_tests.rs` 与 `SPEC.md`。
2. **静态检查与泛型/所有权（`crates/fermix-check`、`crates/fermix-comptime`）**：
   - `fermix-check` 负责：定义点泛型接口约束检查、`Drop`/`@must_use` 确定性析构分析、`subscript`/`yield` 非逃逸借用投影、MVS 独占借用、能力传播与双轨 `where` 契约（`requires` vs `static requires`）。
   - 所有新增诊断码必须在 `DiagnosticCode` 与 `SPEC.md` 登记，并提供人类可读 + JSON 双轨测试。
3. **ABI 与后端（`crates/fermix-abi`、`crates/fermix-codegen`、`crates/fermix-codegen-x86`、`crates/fermix-std`）**：
   - C23 后端为一等跨平台后端；`fermix-codegen-x86` 明确标注为实验性 `x86_64-linux-sysv` 后端，非 Linux/x86_64 宿主须给出明确平台提示而非崩溃。
   - `resilient struct` 存在 `impl Drop` 时，必须置位 `ValueWitnessFlags::HAS_DESTRUCTOR` 并接入 `destroy_symbol`；VWT 魔数为 `"FMX1"`（`0x464D_5831`）。
4. **治理、文档与 CI（`.github/`、`docs/`、`scripts/`）**：改动 CI 或门禁脚本后必须本地运行 `python scripts/verify-governance.py` 验证零告警通过。

## 4. 验证等价性铁律

- **本地必跑门禁**：
  ```sh
  cargo fmt --all -- --check
  cargo clippy --workspace --all-targets -- -D warnings
  RUSTFLAGS="-D warnings" cargo test --workspace
  python scripts/verify-governance.py
  ```
- **Feature-with-Gate**：新增语言特性或修复缺陷必须在**同批变更**补齐对应单元测试与 `.fmx` 端到端用例。
- **函数/模块契约级测试组织纪律**：按模块、函数或语言契约能力边界组织测试，禁止按补丁、PR 或 ADR 叙事不断新增独立文件或向文件末尾追加回归用例；未扩展公共 API 或语言表面时，必须就地更新或合并对应能力测试；测试文件名与用例名只描述契约行为（禁止使用 `adr12`、`edge_cases`、`修复…`、Issue/PR 编号等历史叙事）；跨模块端到端场景测试单独精简，避免重复执行同一条测试矩阵。
- **以造真实基建检验编译器（Wheel-Driven Stress Testing）**：不满足于玩具单测，定期用纯 Fermix 编写高密度真实系统轮子（如加密散列、压缩编解码器、二进制/文本协议状态机、弹性 ABI 网关模块）并经由 C23（ASan+UBSan）与 `#![forbid(unsafe_code)]` Rust 双宿主端到端压测；造轮子过程中暴露出的任何编译器前端、类型/区间证明、代码生成或 FFI 缺陷，**严禁静默绕过或降级语义掩盖**，必须记录最小复现并在同批或追踪 PR 彻底修复。
- **诚实交付**：若本地宿主缺少 C23 编译器导致端到端原生编译测试被阻塞，须如实列出实跑通过项与环境阻塞项，严禁编造通过结果。
