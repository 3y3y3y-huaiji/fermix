# Doc Tavern Scoring Rubric & Release Gate (v2)

## 简体中文

每次经过酒馆评审的改动在落地后，必须按本次激活维度通过量化复审（每项 0–5 分）：

### 核心 5 维（文档类评审必选）

1. **30 秒看懂度（Clarity）**：首次访问者能否在 30 秒内回答「这是什么、解决什么问题、怎么跑起来」？
2. **术语去黑话度（Jargon Hygiene）**：是否彻底清除了内部波次代号（`Wave XX`、`Track A`）与未解释的缩写墙？
3. **老炮信服度（Technical Credibility）**：是否给出了清晰的内存/ABI 边界、逃生舱代价与坦诚的竞品对比，而非空喊口号？
4. **Diátaxis 象限纯净度（Structural Purity）**：是否严格遵守自身文档象限（Landing / Tutorial / How-to / Reference / ADR），不把内部治理堆进入口页？
5. **实证诚实度（Empirical Honesty）**：所有数据是否附带测试前提，是否明确区分了「当前已验证能力」与「未来规划承诺」？

### 附加第 6 维（当 `08_cicd_test_entropy_critic` 激活时必选）

6. **CI/CD 与测试熵减度（CI & Test Entropy Hygiene）**：是否消除或收口了重复 workflow、低价值慢步骤、按 PR/Issue 编号堆砌的碎片测试文件与重复断言，而非只做「只加不减」的加法？

### 放行门槛（Hard Gate）

- 本次激活的所有适用维度均须达到 **>= 4 分**。
- **事实核查官零红牌**：任何不存在的命令、错误符号名、将未合并特性写成已支持，或误删真实安全不变量，直接一票否决。
- **双语地道一致（文档类）**：中英文文档保持事实与命令 100% 同步，各自按母语技术写作习惯润色，拒绝生硬机翻。

---

## English Gate Criteria (v2)

An audited change passes only when every activated rubric dimension scores **>= 4/5** (Core 5 for documentation audits: Clarity, Jargon Hygiene, Technical Credibility, Diátaxis Structural Purity, Empirical Honesty; plus Dimension 6 — **CI & Test Entropy Hygiene** — whenever Persona `08` is activated), the Fact-Checker issues **zero vetoes**, and bilingual documentation stays 100% factually aligned while reading naturally in each language.
