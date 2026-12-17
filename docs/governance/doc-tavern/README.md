# Fermix Doc Tavern — Repo-Local Redirect Kit (v2)

> **Organization-wide SSOT / 组织级单一事实来源**
> The canonical multi-repo Doc Tavern kit (all 5 `fermix-lang` repositories, dual-layer `human:architecture` vs 4-lane Trae execution protocol, and repo domain plugins) lives in [`fermix-lang/.github`](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/README.md), with the domain plugin matrix in [DOMAIN_PLUGINS.md](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/DOMAIN_PLUGINS.md). If anything here diverges from the organization-level SSOT, the organization-level SSOT wins.
> 跨 5 仓的组织级 Doc Tavern 规范、双层协作协议（`human:architecture` 决策层 vs `lane:agent-1..4` 执行层）与各仓领域插件矩阵以 [`fermix-lang/.github/governance/doc-tavern/README.md`](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/README.md) 及 [`DOMAIN_PLUGINS.md`](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/DOMAIN_PLUGINS.md) 为准；本目录为仓库本地镜像，若存在分歧以组织级 SSOT 为准。

## 简体中文

**文档酒馆（Doc Tavern）**是 `fermix-lang` 生态的提示词工程治理与对抗评审体系，与确定性工程 CI 门禁实行**双轨分治**：

- **确定性 CI 门禁**：守住代码正确性、ABI 契约、编译与示例可运行性（零 LLM 介入，零随机抖动）。
- **文档酒馆对抗评审**：守住文档的可读性（小白能看懂）、硬核公信力（老炮信服）、文档工程学结构（Diátaxis 四象限）、`Issue ↔ Discussion ↔ Docs` 三端治理联动，以及 **CI/CD 减负与测试用例熵减**（对抗 AI 协作中「只加不减」的熵增病）。

### 双层协作与 4-Lane 认领协议

- **决策与架构层（`human:architecture`）**：语言语义、ABI 契约、跨仓边界、治理红线与路线图取舍由维护者与圆桌裁决；执行 Agent 不得越权修改或绕过。
- **规格锁定执行层（`agent:ready` + `lane:agent-1` ~ `lane:agent-4`）**：2 个账号 × 2 个并发 Agent 组成 4 条执行泳道；认领前确认 `agent:ready` 且无其他泳道占用，认领时挂上对应 `lane:agent-N` 与 `status:in-progress` 锁标签，优先执行 `track:no-seed` 任务；遇上游依赖或门禁阻塞改挂 `status:blocked` 并写明原因，严禁绕过门禁。每个 PR 的 Floor 0 自动化证据链由 `pr-abi-summary.yml` 与零检出 `pr-abi-comment.yml` 生成（含折叠简体中文摘要与 `review:*`/`impact:*` 自动打标）。

### 双模式运行机制

- **动态路由模式（Dynamic Routing，默认）**：由前置路由专家（`00_dispatch_router`）先评估改动范围与象限，在 0 楼输出《派单清单》，采用 **1 套组织级 Doc Tavern 底座 + 1–2 位仓库专属领域插件刺头（`fermix` 为 C23/Rust ABI Boundary Veteran 与 LL(2)/MVS Semantics Gatekeeper）**，单次聚焦评审封顶 **3–4 个声部** + 必选事实核查官，控成本、去噪音、精准开火。
- **全量模式（Full-House，仅维护者显式触发）**：仅在重大版本发布前或跨仓架构变更时由仓库维护者显式拉响，跳过筛选，全员盲审刺头并行上场，并由组织级 [DOMAIN_PLUGINS.md](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/DOMAIN_PLUGINS.md) 挂载对应领域插件。

### 核心资产清单（9 角色）

- [SOP.md](SOP.md)：双模式调度、四阶段对抗评审协议与 GitHub Discussions 锁定楼层（公开思维链）模板。
- [RUBRIC.md](RUBRIC.md)：5+1 维 0–5 分量化放行门禁与一票否决红线。
- [personas/00_dispatch_router.md](personas/00_dispatch_router.md)：前置路由专家（动态派单与双模式开关）。
- [personas/01_tavern_keeper.md](personas/01_tavern_keeper.md)：酒馆老板（首席文档架构师 & 主持人）。
- [personas/02_novice_reader.md](personas/02_novice_reader.md)：大二小白（人话压力测试员）。
- [personas/03_systems_veteran.md](personas/03_systems_veteran.md)：15 年 C/C++ 与内核老炮（硬核怀疑论者）。
- [personas/04_rust_integrator.md](personas/04_rust_integrator.md)：现代 Rust / Cargo 工程师（生态集成挑刺员）。
- [personas/05_hn_red_team.md](personas/05_hn_red_team.md)：毒舌 Hacker News 评论员（对抗性红队）。
- [personas/06_meta_governance_critic.md](personas/06_meta_governance_critic.md)：元治理刺头（Issue / Discussion / Docs 联动审计员）。
- [personas/07_fact_checker.md](personas/07_fact_checker.md)：事实核查官（零幻觉证据防线，全模式必选）。
- [personas/08_cicd_test_entropy_critic.md](personas/08_cicd_test_entropy_critic.md)：CI/CD 减负与测试熵减治理官（专治「只加不减」，强制输出删/并/收口清单）。

### Diátaxis 文档四象限映射

- **入口门面（Landing）**：`README.md`、`README.zh-CN.md` — 30 秒看懂定位、选型边界与 3 行命令上手，禁止首屏堆砌内部工程代号（如 `Wave XX`、`Track A`）或未解释缩写墙。
- **新手教程（Tutorials）**：[`docs/getting-started/quickstart.md`](../../getting-started/quickstart.md) — 面向初学者，5 分钟从零跑通首个程序与静态契约。
- **实战指南（How-to Guides）**：[`docs/guides/c-rust-interop.md`](../../guides/c-rust-interop.md) — 面向工程集成者，提供 C23/C89 静态库、Cargo `build.rs` 与弹性 ABI 热升级实操配方。
- **权威参考（Reference）**：`SPEC.md`、`docs/abi.md`、`docs/CORE_IR.md` — 允许高精度术语与规范定义，需保持与代码实测同步。
- **内部治理与工程基建（Internal ADRs & CI/Tests）**：`docs/DECISIONS*.md`、`docs/STAGE0_FREEZE*.md`、`docs/BINARY_SIZE_BUDGET.md`、`AGENTS.md`、`.github/workflows/`、`scripts/`、`tests/` — 服务贡献者与审计者，由元治理刺头与 CI/CD 熵减治理官重点看护。

---

## English Overview

**Doc Tavern (v2)** is the prompt-engineered documentation and repository-governance review framework for `fermix-lang`. It complements deterministic engineering CI without polluting it:

- **Deterministic CI** guarantees code correctness, ABI contracts, and runnable examples.
- **Doc Tavern** guarantees newcomer clarity, systems-veteran credibility, Diátaxis structural purity, `Issue ↔ Discussion ↔ Docs` alignment, and **CI/CD lean & test-suite entropy reduction** (countering AI's append-only bloat bias).
- **Dual-Layer Collaboration**: architecture decisions are locked under `human:architecture` by the maintainer and roundtable; spec-locked execution runs on 4 Trae lanes (`lane:agent-1`..`lane:agent-4`) claiming `agent:ready` issues with `status:in-progress`, preferring `track:no-seed`, and moving to `status:blocked` with an explicit reason instead of bypassing gates. Automated Floor 0 PR evidence is produced by the two-stage zero-checkout `pr-abi-summary.yml` / `pr-abi-comment.yml` workflows (with collapsible Chinese summary and `review:*`/`impact:*` auto-labels).
- **Dual Modes**: **Dynamic Routing Mode (default)** pairs the org-wide base kit with 1–2 repo domain plugins from [DOMAIN_PLUGINS.md](https://github.com/fermix-lang/.github/blob/main/governance/doc-tavern/DOMAIN_PLUGINS.md) via Persona `00_dispatch_router`, capping focused reviews at 3–4 voices plus the mandatory Fact-Checker; **Full-House Mode** is explicitly reserved for the repository owner to trigger full parallel audits at major milestones.

Debates are archived in a dedicated **Announcement-format** GitHub Discussions category (`Doc Tavern (文档酒馆)`) whose threads are **locked immediately after creation**, making the full adversarial chain-of-thought publicly read-only while restricting posting strictly to maintainers and authorized assistant accounts.
