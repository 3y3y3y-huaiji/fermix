<!-- PR Title: use English Conventional Commits, e.g. feat(check): add deterministic Drop analysis -->

<details>
<summary>简体中文</summary>

<!-- 用简体中文简述改了什么、为什么改、涉及哪些 SPEC/ADR 或编译器子系统，方便维护者快速审阅拍板 -->

</details>

## Summary

<!-- Describe what changed, why it matters, and any language, ABI, or CLI impact in English. -->

## Related Issues / ADRs

<!-- Closes #... / Refs ADR-01 -->

## Verification

<!-- Check `[x]` only for checks you actually ran; leave unrun items as `[ ]`. -->

- [ ] Formatting & lint checks passed (`cargo fmt --all -- --check`, `cargo clippy --workspace --all-targets -- -D warnings`)
- [ ] Workspace tests passed (`RUSTFLAGS="-D warnings" cargo test --workspace`)
- [ ] Repository governance & SPEC gates passed (`python scripts/verify-governance.py`)
- [ ] Tracking Issue & Roadmap Sync: linked `Closes #N` / `Refs #N` and ticked completed sub-items on tracking issues (e.g. `#34`, `#113`)
- [ ] Docs-only / config-only change (verified locally & handed to CI)
