# Doc Tavern Adversarial Review SOP (v2)

## 简体中文

### 一、GitHub Discussions 公开思维链通道规范

1. 在仓库 Discussions 中使用专用 **Announcement** 格式分类（`Doc Tavern (文档酒馆)`，仅维护者可新建主题）。
2. 开题发布主楼后，**立即锁定（Lock）该 Discussion**。锁定后外部访客完全公开只读，仅具备 `Write` / `Maintain` / `Admin` 权限的维护者与 AI 助理账号可继续追加辩论楼层。
3. 每次聚焦 1 个明确审计目标（1 份/组中英文配对文档，或 1 项专项治理主题如 CI/CD 与测试熵减），正文保持干净克制，仅在页尾附一条指向对应酒馆 Discussion 的审计溯源链接。

### 二、双模式调度协议

- **动态路由模式（Dynamic Routing，默认）**：
  - 由 **`00_dispatch_router`（前置路由专家）** 在主楼（Floor 0）先扫描目标范围、改动文件与 Diátaxis 象限，输出《派单清单》（明确写清激活的 2–4 位盲审角色、轮休角色与理由）。
  - 仅启动被激活的盲审子代理并行独立盲审；`07_fact_checker` 与 `01_tavern_keeper` 永远必选，不可轮休。
- **全量模式（Full-House，仅维护者显式触发）**：
  - 仅在仓库维护者明确下令开启全量模式时启用（适用于大版本发布前、核心入口文档重写或季度全仓体检）。
  - 跳过路由裁切，强制并行激活全部 6 位盲审角色（`02`–`06` + `08`）。

### 三、标准楼层结构

- **主楼（Floor 0 · 开题与路由派单）**：审计目标、基线 commit SHA、执行模式（`Dynamic Routing` 或 `Full-House`）、Diátaxis 象限/审计范围、前置路由专家《派单清单》（激活角色 vs 轮休角色及理由）。
- **盲审楼层（并行独立盲审，按本次激活名单依序上楼）**：
  - `02` 大二小白（人话与 3 分钟上手障碍）
  - `03` C/C++ 老炮（底层代价、ABI 边界与竞品取舍）
  - `04` Rust 工程师（Cargo / FFI / `#![no_std]` 集成摩擦）
  - `05` HN 红队（夸大宣传、绝对化措辞与缺失前提）
  - `06` 元治理刺头（`Issue ↔ Discussion ↔ Docs` 断层、边界与承诺混淆、形式主义门禁）
  - `08` CI/CD 减负与测试熵减治理官（冗余 workflow、按单号膨胀的碎片测试，强制输出删/并/收口清单）
- **事实核查楼（`07_fact_checker · 证据裁定`）**：逐条对照源码、CI 配置、CLI 实测与 Open/Closed Issue，对所有争议打标签：`[已验证事实]` / `[未落地承诺]` / `[文档漂移]` / `[过度宣传]` / `[已实证熵增]`。
- **圆桌裁决楼（`01_tavern_keeper · 圆桌裁决与边界账本`）**：输出硬产出——逐段改写指令、**「当前已证明边界 vs 未来规划承诺」账本**、**Delete / Merge / Fold 熵减清单**（当 `08` 激活时），以及需要新开的公开追踪 Issue 清单。
- **终审放行楼（`Final Sign-Off`）**：关联公开追踪 Issue 与修复 PR 链接、量化复审打分（全项 `>= 4` 分）及事实核查官零否决签字确认，帖子保持锁定永久归档。

---

## English Protocol (v2)

1. Open one thread per audit target in the `Doc Tavern (文档酒馆)` Announcement category and **lock it immediately** so external readers have transparent read-only access while maintainers and authorized assistant accounts post structured debate floors.
2. Select execution mode in Floor 0:
   - **Dynamic Routing Mode (Default)**: `00_dispatch_router` inspects the target scope/diff and publishes a Dispatch Manifest activating **2–4** relevant blind critics (`02`–`06`, `08`) while benching irrelevant ones; `07_fact_checker` and `01_tavern_keeper` are always mandatory.
   - **Full-House Mode (Owner-Triggered Only)**: Activated solely on explicit owner command (major releases, core `README`/`SPEC` overhauls, or quarterly audits), running all 6 blind critics (`02`–`06` + `08`) concurrently.
3. Execute four phases strictly in order:
   - **Phase 1 — Blind Critique**: Activated critics review independently with zero generic praise and at least 3 concrete, path/line-anchored defects each.
   - **Phase 2 — Evidence Tagging**: `07_fact_checker` verifies every contested claim against live repo files, CI configs, CLI output, and Issue state (`[Verified Fact]`, `[Unshipped Promise]`, `[Doc Drift]`, `[Overclaim]`, `[Verified Bloat]`).
   - **Phase 3 — Roundtable Verdict & Ledgers**: `01_tavern_keeper` issues rewrite directives, the Proven Boundary vs. Planned Roadmap ledger, a Delete / Merge / Fold ledger (whenever Persona `08` is active), and follow-up tracking Issues.
   - **Phase 4 — Grounded Execution & Rubric Gate**: Link the tracking Issue and fix PR, pass `RUBRIC.md` (`>= 4/5` on all applicable dimensions, zero Fact-Checker vetoes), and leave the thread locked as a permanent audit record.
