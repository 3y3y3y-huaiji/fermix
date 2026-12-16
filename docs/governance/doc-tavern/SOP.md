# Doc Tavern Adversarial Review SOP

## 简体中文

### 一、GitHub Discussions 公开思维链通道规范

1. 在仓库 Discussions 中使用专用 **Announcement** 格式分类（`Doc Tavern`，仅维护者可新建主题）。
2. 开题发布主楼后，**立即锁定（Lock）该 Discussion**。锁定后外部访客完全公开只读，仅具备 `Write` / `Maintain` / `Admin` 权限的维护者与 AI 助理账号可继续追加辩论楼层。
3. 每次只审计 1 份目标文档（或 1 组中英文配对文档），正文保持干净克制，仅在页尾附一条指向对应酒馆 Discussion 的审计溯源链接。

### 二、单帖 8 楼标准结构

- **主楼（酒馆老板开题）**：目标文档路径、基线 commit SHA、所属 Diátaxis 象限、摘录的对外核心宣称清单。
- **1 楼（`### [大二小白 · 盲审]`）**：独立盲审，至少 3 条具体到段落的术语/上手障碍。
- **2 楼（`### [C/C++ 老炮 · 盲审]`）**：独立盲审，至少 3 条具体到段落的底层代价、ABI 边界或选型拷问。
- **3 楼（`### [Rust 工程师 · 盲审]`）**：独立盲审，至少 3 条具体到段落的 Cargo/FFI/`#![no_std]` 集成摩擦。
- **4 楼（`### [HN 红队 · 盲审]`）**：独立盲审，至少 3 条夸大宣传、绝对化措辞或缺失前提的攻击点。
- **5 楼（`### [元治理刺头 · 联动审计]`）**：独立审计 `Issue ↔ Discussion ↔ Docs` 断层、边界与承诺混淆、形式主义规则。
- **6 楼（`### [事实核查官 · 证据裁定]`）**：逐条对照源码、CLI 实测、Open/Closed Issue，对前 5 楼争议打标签：`[已验证事实]` / `[未落地承诺]` / `[文档漂移]` / `[过度宣传]`。
- **7 楼（`### [酒馆老板 · 圆桌裁决与边界账本]`）**：输出三份硬产出——逐段改写指令、**“当前已证明边界 vs 未来规划承诺”账本**、以及需要新开的元治理/工程 Issue 清单。
- **8 楼（`### [终审放行单]`）**：关联文档改写 PR 链接、各角色 5 维复审打分（全员 `>= 4` 分）及事实核查官签字确认，帖子保持锁定永久归档。

---

## English Protocol

1. Open one thread per target document (or bilingual pair) in the `Doc Tavern` Announcement category and **lock it immediately** so external readers have transparent read-only access while maintainers and assistant accounts post structured debate floors.
2. Execute four phases strictly in order:
   - **Phase 1 — Blind Critique (Floors 1–5)**: Five personas critique independently with zero generic praise and at least 3 paragraph-anchored defects each.
   - **Phase 2 — Evidence Tagging (Floor 6)**: Fact-Checker verifies every contested claim against live repo state and labels each as `[Verified Fact]`, `[Unshipped Promise]`, `[Doc Drift]`, or `[Overclaim]`.
   - **Phase 3 — Roundtable Verdict & Boundary Ledger (Floor 7)**: Tavern Keeper resolves conflicts via progressive disclosure, splits proven boundaries from roadmap promises, and lists follow-up governance issues.
   - **Phase 4 — Grounded Rewrite & Rubric Gate (Floor 8)**: Apply idiomatic bilingual rewrites, pass `RUBRIC.md`, link the PR, and leave the thread locked as a permanent audit record.
