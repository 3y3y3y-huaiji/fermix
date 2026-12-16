# Doc Tavern Scoring Rubric & Release Gate

## 简体中文

每份经过酒馆评审的文档，在改写完成后必须通过 5 维量化复审（每项 0–5 分）：

1. **30 秒看懂度（Clarity）**：首次访问者能否在 30 秒内回答“这是什么、解决什么问题、怎么跑起来”？
2. **术语去黑话度（Jargon Hygiene）**：是否彻底清除了内部波次代号（`Wave XX`、`Track A`）与未解释的缩写墙？
3. **老炮信服度（Technical Credibility）**：是否给出了清晰的内存/ABI 边界、逃生舱代价与坦诚的竞品对比，而非空喊口号？
4. **Diátaxis 象限纯净度（Structural Purity）**：是否严格遵守自身文档象限（Landing / Tutorial / How-to / Reference / ADR），不把内部治理堆进入口页？
5. **实证诚实度（Empirical Honesty）**：所有数据是否附带测试前提，是否明确区分了“当前已验证能力”与“未来规划承诺”？

### 放行门槛（Hard Gate）

- 5 项维度均须达到 **>= 4 分**。
- **事实核查官零红牌**：任何不存在的命令、错误符号名或将未合并特性写成已支持，直接一票否决。
- **中英文各自地道**：双语文档保持事实与命令 100% 同步，但各自按母语技术写作习惯润色，拒绝生硬机翻。

---

## English Gate Criteria

A rewritten document passes only when all 5 dimensions (Clarity, Jargon Hygiene, Technical Credibility, Diátaxis Structural Purity, Empirical Honesty) score **>= 4/5**, the Fact-Checker issues **zero vetoes**, and bilingual pairs stay 100% factually aligned while reading naturally in each language.
