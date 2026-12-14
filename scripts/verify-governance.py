#!/usr/bin/env python3
"""Mechanical repository governance gate for the Fermix programming language."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_FILES: tuple[str, ...] = (
    "LICENSE",
    "LICENSE-MULAN",
    "AGENTS.md",
    "SPEC.md",
    "SECURITY.md",
    "README.md",
    "README.zh-CN.md",
    "CONTRIBUTING.md",
    "CONTRIBUTING.en.md",
    "docs/DECISIONS.md",
    "docs/DECISIONS.en.md",
    "docs/STAGE0_FREEZE.md",
    "docs/STAGE0_FREEZE.zh-CN.md",
    ".gitattributes",
    ".github/PULL_REQUEST_TEMPLATE.md",
    ".github/workflows/ci.yml",
    ".github/workflows/pr-governance.yml",
)

STAGE0_FREEZE_NON_EMPTY_FILES: tuple[str, ...] = (
    "bootstrap/seed/fermix1.c",
    "docs/STAGE0_FREEZE.md",
    "docs/STAGE0_FREEZE.zh-CN.md",
)

FORBIDDEN_HARDCODED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("hardcoded sandbox gcc15 path", re.compile(r"/tmp/tools/gcc15")),
    ("hardcoded /usr/bin/as path", re.compile(r'"/usr/bin/as"')),
    ("hardcoded /usr/bin/gcc path", re.compile(r'"/usr/bin/gcc"')),
    ("hardcoded /usr/bin/g++ path", re.compile(r'"/usr/bin/g\+\+"')),
    ("hardcoded /usr/bin/readelf path", re.compile(r'"/usr/bin/readelf"')),
    ("Rust diagnostic leak `let mut`", re.compile(r"`let mut`")),
)

USES_RE = re.compile(r"^\s*-?\s*uses:\s*([^\s#]+)")
SHA_PIN_RE = re.compile(r"^[^@]+@(?:[0-9a-f]{40}|[0-9a-f]{64})$")
CONVENTIONAL_TITLE_RE = re.compile(
    r"^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([a-z0-9._/-]+\))?!?: .+"
)
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
STAGE1_CMD_RE = re.compile(r'cstr_eq\(cmd,\s*"([a-z0-9-]+)"\)')
STALE_SHA40_EN_RE = re.compile(r"40-char(?![^\n]*64-char)", re.IGNORECASE)
STALE_SHA40_ZH_RE = re.compile(r"40\s*位(?![^\n]*64\s*位)")
STALE_STAGE0_TITLE_RE = re.compile(
    r"(?m)^#\s+Fermix\b[^\n]*Stage-0\s*(?:Compiler|编译器)"
)
SPEC_ABI_VERSION_RE = re.compile(
    r"(?m)^###\s+\d+\.\d+\s+(ABI v[0-9.]+(?:\s+RC)?)\s+\(`([^`]+)`\)"
)


def check_required_and_forbidden_files() -> list[str]:
    errors: list[str] = []
    for rel in REQUIRED_FILES:
        if not (ROOT / rel).is_file():
            errors.append(f"Missing required governance file: {rel}")
    if (ROOT / "TODO.md").exists():
        errors.append("Root TODO.md is forbidden by Fermix repository governance (use GitHub Issues/Discussions).")
    return errors


def check_stage0_freeze_artifacts() -> list[str]:
    errors: list[str] = []
    for rel in STAGE0_FREEZE_NON_EMPTY_FILES:
        path = ROOT / rel
        if not path.is_file():
            errors.append(f"Missing required Stage-0 freeze artifact: {rel}")
            continue
        if path.stat().st_size == 0 or not path.read_text(encoding="utf-8").strip():
            errors.append(f"Stage-0 freeze artifact must be non-empty: {rel}")
    return errors


def check_zero_external_deps() -> list[str]:
    errors: list[str] = []
    crates_dir = ROOT / "crates"
    if not crates_dir.is_dir():
        return ["Missing crates/ directory."]

    for cargo_toml in sorted(crates_dir.glob("*/Cargo.toml")):
        in_deps = False
        for lineno, raw in enumerate(cargo_toml.read_text(encoding="utf-8").splitlines(), start=1):
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            if line.startswith("["):
                in_deps = line in ("[dependencies]", "[dev-dependencies]", "[build-dependencies]")
                continue
            if in_deps and "=" in line:
                dep_name, rhs = [part.strip() for part in line.split("=", 1)]
                if "path" not in rhs or "../" not in rhs:
                    rel = cargo_toml.relative_to(ROOT).as_posix()
                    errors.append(
                        f"{rel}:{lineno}: external dependency `{dep_name}` violates ADR-05 zero-external-dep rule"
                    )
    return errors


def check_crates_hygiene() -> list[str]:
    errors: list[str] = []
    crates_dir = ROOT / "crates"
    for rs_file in sorted(crates_dir.rglob("*.rs")):
        text = rs_file.read_text(encoding="utf-8")
        rel = rs_file.relative_to(ROOT).as_posix()
        for label, pattern in FORBIDDEN_HARDCODED_PATTERNS:
            for match in pattern.finditer(text):
                lineno = text.count("\n", 0, match.start()) + 1
                errors.append(f"{rel}:{lineno}: forbidden {label}")
    return errors


def check_actions_sha_pinning(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    wf_dir = root / ".github" / "workflows"
    if not wf_dir.is_dir():
        return ["Missing .github/workflows/ directory."]

    for yml in sorted(wf_dir.glob("*.yml")):
        rel = yml.relative_to(root).as_posix()
        text = yml.read_text(encoding="utf-8")
        if "permissions:" not in text:
            errors.append(f"{rel}: missing explicit top-level `permissions:` block")
        for lineno, line in enumerate(text.splitlines(), start=1):
            m = USES_RE.match(line)
            if not m:
                continue
            target = m.group(1)
            if target.startswith("./"):
                continue
            if not SHA_PIN_RE.match(target):
                errors.append(
                    f"{rel}:{lineno}: GitHub Action `{target}` must be pinned to a "
                    "40-char (SHA-1) or 64-char (SHA-256) commit SHA"
                )
    return errors


def check_spec_diagnostic_codes() -> list[str]:
    errors: list[str] = []
    diag_rs = ROOT / "crates" / "fermix-check" / "src" / "diag.rs"
    spec_md = ROOT / "SPEC.md"
    if not diag_rs.is_file() or not spec_md.is_file():
        return ["Missing diag.rs or SPEC.md for diagnostic sync audit."]

    diag_text = diag_rs.read_text(encoding="utf-8")
    spec_text = spec_md.read_text(encoding="utf-8")
    codes = sorted(set(re.findall(r'"(E\d{4})"', diag_text)))
    for code in codes:
        if code not in spec_text:
            errors.append(f"Diagnostic code {code} exists in fermix-check/src/diag.rs but is undocumented in SPEC.md")
    return errors



def check_doc_ssot_invariants(root: Path = ROOT) -> list[str]:
    """Verify doc links, Stage-1 CLI subcommand inventory, README titles, and SHA wording."""
    errors: list[str] = []

    # 1. Stage-1 CLI subcommand inventory (bootstrap/stage1/fermix1.fmx <-> README*.md)
    fermix1 = root / "bootstrap" / "stage1" / "fermix1.fmx"
    if fermix1.is_file():
        subcmds = sorted(set(STAGE1_CMD_RE.findall(fermix1.read_text(encoding="utf-8"))))
        for rel in ("README.md", "README.zh-CN.md"):
            doc = root / rel
            if not doc.is_file():
                continue
            text = doc.read_text(encoding="utf-8")
            if STALE_STAGE0_TITLE_RE.search(text):
                errors.append(
                    f"{rel}: stale Stage-0 compiler H1 title (Stage-0 is frozen per ADR-10)"
                )
            for cmd in subcmds:
                if f"fermix1 {cmd}" not in text and f"|{cmd}" not in text and f"{cmd}|" not in text:
                    errors.append(
                        f"{rel}: Stage-1 CLI subcommand `{cmd}` from bootstrap/stage1/fermix1.fmx "
                        "is undocumented"
                    )

    # 1a. Stage-1 stdlib module inventory (bootstrap/stage1/stdlib_*.fmx <-> README*.md)
    stage1_dir = root / "bootstrap" / "stage1"
    if stage1_dir.is_dir():
        stdlib_files = sorted(p.name for p in stage1_dir.glob("stdlib_*.fmx"))
        for rel in ("README.md", "README.zh-CN.md"):
            doc = root / rel
            if not doc.is_file():
                continue
            text = doc.read_text(encoding="utf-8")
            for mod in stdlib_files:
                if mod not in text:
                    errors.append(
                        f"{rel}: Stage-1 stdlib module `{mod}` from bootstrap/stage1/ "
                        "is undocumented"
                    )

    # 1b. SPEC.md ABI version <-> README*.md SSOT sync
    spec_md = root / "SPEC.md"
    if spec_md.is_file():
        spec_match = SPEC_ABI_VERSION_RE.search(spec_md.read_text(encoding="utf-8"))
        if spec_match:
            abi_label, abi_semver = spec_match.group(1), spec_match.group(2)
            for rel in ("README.md", "README.zh-CN.md"):
                doc = root / rel
                if not doc.is_file():
                    continue
                text = doc.read_text(encoding="utf-8")
                if abi_label not in text or abi_semver not in text:
                    errors.append(
                        f"{rel}: ABI version drifted from SPEC.md "
                        f"(expected `{abi_label}` / `{abi_semver}`)"
                    )

    # 2. No stale 40-char-only SHA pinning wording in governance docs
    sha_docs = (
        "AGENTS.md",
        "README.md",
        "README.zh-CN.md",
        "docs/DECISIONS.md",
        "docs/DECISIONS.en.md",
        "docs/STAGE0_FREEZE.md",
        "docs/STAGE0_FREEZE.zh-CN.md",
    )
    for rel in sha_docs:
        doc = root / rel
        if not doc.is_file():
            continue
        for lineno, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), start=1):
            if STALE_SHA40_EN_RE.search(line) or STALE_SHA40_ZH_RE.search(line):
                errors.append(
                    f"{rel}:{lineno}: stale 40-char-only SHA wording "
                    "(must document both 40-char SHA-1 and 64-char SHA-256)"
                )

    # 3. Relative local markdown links resolve
    link_docs: list[Path] = []
    for rel in (
        "README.md",
        "README.zh-CN.md",
        "AGENTS.md",
        "CONTRIBUTING.md",
        "CONTRIBUTING.en.md",
        "SPEC.md",
    ):
        p = root / rel
        if p.is_file():
            link_docs.append(p)
    docs_dir = root / "docs"
    if docs_dir.is_dir():
        link_docs.extend(sorted(docs_dir.glob("*.md")))

    for doc in link_docs:
        rel = doc.relative_to(root).as_posix()
        stripped = INLINE_CODE_RE.sub("", FENCED_CODE_RE.sub("", doc.read_text(encoding="utf-8")))
        for raw_target in LINK_RE.findall(stripped):
            target = raw_target.strip().strip("<>").split()[0] if raw_target.strip() else ""
            target = target.split("#", 1)[0]
            if not target or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target):
                continue
            if "/" not in target and "." not in target:
                continue
            candidate = Path(target.lstrip("/"))
            if not (root / candidate).exists() and not (doc.parent / candidate).exists():
                errors.append(f"{rel}: broken local markdown link `{target}`")

    return errors


def check_pr_metadata() -> list[str]:
    errors: list[str] = []
    pr_title = os.environ.get("PR_TITLE", "").strip()
    pr_body = os.environ.get("PR_BODY", "")
    if pr_title and not CONVENTIONAL_TITLE_RE.match(pr_title):
        errors.append(
            f"PR title `{pr_title}` must follow English Conventional Commits (e.g. `feat(check): ...`)."
        )
    if pr_body:
        has_zh_heading = bool(re.search(r"(?m)^##\s+简体中文\s*$", pr_body))
        has_collapsed_zh = bool(re.search(r"(?m)^\s*<details\b[^>]*>\s*<summary>\s*简体中文\s*</summary>", pr_body))
        if has_collapsed_zh:
            errors.append(
                "PR body must use a plain `## 简体中文` heading instead of `<details><summary>简体中文</summary>` (GitHub Mobile collapses `<details open>`)."
            )
        elif not has_zh_heading:
            errors.append(
                "PR body must include a top-level `## 简体中文` section."
            )
        if "## Summary" not in pr_body:
            errors.append("PR body must include an English `## Summary` section.")
        elif has_zh_heading:
            zh_pos = re.search(r"(?m)^##\s+简体中文\s*$", pr_body).start()
            en_pos = pr_body.index("## Summary")
            if zh_pos > en_pos:
                errors.append(
                    "PR body must place `## 简体中文` before `## Summary`."
                )
        if "## Verification" not in pr_body or "- [" not in pr_body:
            errors.append("PR body must include a `## Verification` checklist with checkboxes.")
    return errors


def main() -> int:
    all_errors: list[str] = []
    all_errors.extend(check_required_and_forbidden_files())
    all_errors.extend(check_stage0_freeze_artifacts())
    all_errors.extend(check_zero_external_deps())
    all_errors.extend(check_crates_hygiene())
    all_errors.extend(check_actions_sha_pinning())
    all_errors.extend(check_spec_diagnostic_codes())
    all_errors.extend(check_doc_ssot_invariants())
    if "--check-pr" in sys.argv[1:]:
        all_errors.extend(check_pr_metadata())

    if all_errors:
        print("Governance check FAILED:", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        "Governance check PASSED: dual licenses, bilingual docs, Stage-0 freeze & C23 seed, "
        "ADR-05 zero-dep, no hardcoded paths, SHA-pinned Actions, SPEC diagnostic sync."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
