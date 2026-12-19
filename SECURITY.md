# Security Policy · 安全政策

## Reporting a Vulnerability / 漏洞上报

请**勿**在公开的 GitHub Issues、Discussions 或 Pull Requests 中披露尚未修复的安全漏洞（例如编译器内存安全检查绕过、ABI 布局校验失效、FFI 边界越界或代码生成 UB）。

- **联系邮箱 / Contact**: <sumingkai1@outlook.com>
- **建议提供信息 / What to include**: 最小复现 `.fmx` 源码、触发的 CLI 子命令与后端（`c23` / `x86_64`）、预期安全保证与实际行为。

Please **do not** disclose unpatched security vulnerabilities in public GitHub Issues, Discussions, or Pull Requests. Send a private report to <sumingkai1@outlook.com> with a minimal `.fmx` reproducer and impact details.

## Response SLA / 响应周期

- **确认收到 / Acknowledgement**: 72 小时内确认邮件并建立沟通。
- **评估与修复 / Triage & Fix**: 14 天内完成严重性评估并给出修复计划；高危健全性（soundness）漏洞优先修复。

## Supported Scope / 受支持范围

| Scope / 范围 | Status / 状态 | Notes / 说明 |
| --- | --- | --- |
| `main` 分支 Stage-1 自举编译器（`bootstrap/stage1/`）、纯 C23 运行时（`runtime/`）、标准库（`std/`）、跨平台 `c23` 后端 | Supported / 受支持 | 持续接收健全性与安全修复 |
| 历史 Stage-0 Rust 归档仓（`fermix-lang/fermix-stage0-archive`） | Unsupported / 不支持 | 仅作只读参考，不再接收补丁 |
| 历史旧归档快照 | Unsupported / 不支持 | 请升级至最新 `main` |
