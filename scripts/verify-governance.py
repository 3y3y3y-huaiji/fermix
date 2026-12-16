#!/usr/bin/env python3
"""Mechanical repository governance gate for the Fermix programming language."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Callable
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
    r"(?m)^###\s+\d+\.\d+\s+(ABI v[0-9.]+(?:-[0-9A-Za-z.]+)?(?:\s+RC)?)\s+\(`([^`]+)`\)"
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


ACTION_TAG_COMMENT_RE = re.compile(r"#\s*(v[0-9][0-9A-Za-z.\-_]*)\s*$")
TOP_LEVEL_PERMISSIONS_RE = re.compile(r"(?m)^permissions:[ \t]*(?:\S|$)")
RUNS_ON_RE = re.compile(r"(?m)^[ \t]*runs-on:[ \t]*\S")
TIMEOUT_MINUTES_RE = re.compile(r"(?m)^[ \t]*timeout-minutes:[ \t]*\d+")
PULL_REQUEST_TARGET_RE = re.compile(
    r"(?:^|\n)[ \t]*(?:-[ \t]*)?pull_request_target[ \t]*(?::|$)"
)
CHECKOUT_ACTION_RE = re.compile(r"(?:^|/)checkout@")
PERSIST_CRED_FALSE_RE = re.compile(r"persist-credentials:[ \t]*false")
C_STRING_LITERAL_RE = re.compile(r'"(?:\\.|[^"\\])*"')
DEFINED_FMX_SYM_RE = re.compile(r"\b(fmx_[a-z0-9_]+)\s*\(")

TagMap = tuple[dict[str, str], dict[str, str]]
TagFetcher = Callable[[str], TagMap | None]


def _strip_yaml_comments(text: str) -> str:
    return re.sub(r"(?m)^[ \t]*#.*", "", text)


def _extract_step_block(lines: list[str], start_idx: int) -> str:
    key_col = lines[start_idx].index("uses:")
    out: list[str] = []
    for line in lines[start_idx + 1 :]:
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        if indent < key_col:
            break
        out.append(line)
    return "\n".join(out)


def _fetch_upstream_tags(repo: str) -> TagMap | None:
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
    try:
        proc = subprocess.run(
            ["git", "ls-remote", "--tags", f"https://github.com/{repo}"],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    by_tag: dict[str, str] = {}
    tag_of_sha: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        sha, ref_name = parts
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            continue
        m = re.match(r"^refs/tags/(.+?)(\^\{\})?$", ref_name)
        if not m:
            continue
        tag, is_deref = m.group(1), bool(m.group(2))
        if is_deref or tag not in by_tag:
            by_tag[tag] = sha
            tag_of_sha.setdefault(sha, tag)
    return by_tag, tag_of_sha


def _major_tag(tag: str) -> str:
    m = re.match(r"^(v\d+)", tag)
    return m.group(1) if m else tag


def verify_action_tag_pins(
    tasks: list[tuple[str, int, str, str, str]],
    fetcher: TagFetcher = _fetch_upstream_tags,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    cache: dict[str, TagMap | None] = {}

    for rel, lineno, repo, pin, tag in tasks:
        if repo not in cache:
            cache[repo] = fetcher(repo)
        info = cache[repo]
        if info is None:
            warnings.append(
                f"{rel}:{lineno}: skipped upstream tag check for `{repo}` (network unavailable)"
            )
            continue
        by_tag, tag_of_sha = info
        exact = by_tag.get(tag)
        if exact is not None:
            if exact == pin:
                continue
            actual = tag_of_sha.get(pin)
            if actual is None:
                errors.append(
                    f"{rel}:{lineno}: `{repo}@{pin[:12]}...` is not any published tag commit on `{repo}` (comment claims `{tag}`)"
                )
            elif _major_tag(actual) == _major_tag(tag):
                warnings.append(
                    f"{rel}:{lineno}: `{repo}` pin resolves to `{actual}` while comment says `{tag}`"
                )
            else:
                errors.append(
                    f"{rel}:{lineno}: `{repo}` pin resolves to `{actual}`, mismatching major of comment `{tag}`"
                )
            continue

        actual = tag_of_sha.get(pin)
        if actual is not None:
            errors.append(
                f"{rel}:{lineno}: tag `{tag}` does not exist on `{repo}`; pin resolves to `{actual}`"
            )
        else:
            warnings.append(
                f"{rel}:{lineno}: could not verify tag `{tag}` or pin `{pin[:12]}...` on `{repo}`"
            )
    return errors, warnings


def check_actions_sha_pinning(
    root: Path = ROOT,
    *,
    skip_pin_check: bool | None = None,
    tag_fetcher: TagFetcher = _fetch_upstream_tags,
) -> list[str]:
    errors: list[str] = []
    wf_dir = root / ".github" / "workflows"
    if not wf_dir.is_dir():
        return ["Missing .github/workflows/ directory."]

    if skip_pin_check is None:
        skip_pin_check = os.environ.get("SKIP_PIN_CHECK") == "1"

    pin_tasks: list[tuple[str, int, str, str, str]] = []

    for yml in sorted(wf_dir.glob("*.yml")):
        rel = yml.relative_to(root).as_posix()
        text = yml.read_text(encoding="utf-8")
        stripped = _strip_yaml_comments(text)

        if not TOP_LEVEL_PERMISSIONS_RE.search(stripped):
            errors.append(f"{rel}: missing explicit top-level `permissions:` block")
        if RUNS_ON_RE.search(stripped) and not TIMEOUT_MINUTES_RE.search(stripped):
            errors.append(f"{rel}: jobs using `runs-on:` must declare `timeout-minutes:`")
        if PULL_REQUEST_TARGET_RE.search(stripped):
            errors.append(f"{rel}: `pull_request_target` is forbidden by supply-chain governance")

        lines = text.splitlines()
        for idx, line in enumerate(lines):
            lineno = idx + 1
            if line.lstrip().startswith("#"):
                continue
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
                continue

            if CHECKOUT_ACTION_RE.search(target):
                step_body = _extract_step_block(lines, idx)
                if not PERSIST_CRED_FALSE_RE.search(step_body):
                    errors.append(
                        f"{rel}:{lineno}: `{target}` step must explicitly set `persist-credentials: false`"
                    )

            tag_m = ACTION_TAG_COMMENT_RE.search(line)
            if tag_m and not skip_pin_check:
                action_path, pin = target.rsplit("@", 1)
                parts = action_path.split("/")
                if len(parts) >= 2 and len(pin) == 40:
                    pin_tasks.append((rel, lineno, f"{parts[0]}/{parts[1]}", pin, tag_m.group(1)))

    if pin_tasks and not skip_pin_check:
        pin_errors, pin_warnings = verify_action_tag_pins(pin_tasks, fetcher=tag_fetcher)
        for warning in pin_warnings:
            print(f"Governance warning: {warning}", file=sys.stderr)
        errors.extend(pin_errors)

    return errors


def check_stage1_runtime_abi_contract(root: Path = ROOT) -> list[str]:
    """Verify every `fmx_*(` runtime call emitted by Stage-1 C23 codegen exists in `fermix_std.h`."""
    errors: list[str] = []
    emit_path = root / "bootstrap" / "stage1" / "src" / "emit_c23.fmx"
    runtime_hdr = root / "crates" / "fermix-std" / "runtime" / "fermix_std.h"
    if not emit_path.is_file() or not runtime_hdr.is_file():
        return ["Missing emit_c23.fmx or fermix_std.h for Stage-1 runtime ABI contract check."]

    emitted = sorted(
        {
            sym
            for lit in C_STRING_LITERAL_RE.findall(emit_path.read_text(encoding="utf-8"))
            for sym in DEFINED_FMX_SYM_RE.findall(lit)
        }
    )
    if not emitted:
        return ["Stage-1 emit_c23.fmx emitted zero `fmx_*` runtime calls (unexpected parser drift)."]

    defined = set(DEFINED_FMX_SYM_RE.findall(runtime_hdr.read_text(encoding="utf-8")))
    # Also recognize self-contained `static FMX_INLINE` helpers emitted inline by Stage-1 preamble.
    inline_def_re = re.compile(r'FMX_MAYBE_UNUSED\s+static\s+(?:FMX_INLINE|inline)[^\n"]*\b(fmx_[a-z0-9_]+)\s*\(')
    for src_name in ("emit_expr.fmx", "emit_c23.fmx"):
        src_path = root / "bootstrap" / "stage1" / "src" / src_name
        if src_path.is_file():
            defined.update(inline_def_re.findall(src_path.read_text(encoding="utf-8")))
    for sym in emitted:
        if sym not in defined:
            errors.append(
                f"Stage-1 emit_c23.fmx emits runtime call `{sym}(...)` which is missing from crates/fermix-std/runtime/fermix_std.h"
            )
    return errors


def check_binary_size_budget_doc(root: Path = ROOT) -> list[str]:
    """Ensure docs/BINARY_SIZE_BUDGET.md exists and references FERMIX1_SIZE_LIMIT_BYTES."""
    budget_doc = root / "docs" / "BINARY_SIZE_BUDGET.md"
    if not budget_doc.is_file():
        return ["Missing required binary size budget policy doc: docs/BINARY_SIZE_BUDGET.md"]
    text = budget_doc.read_text(encoding="utf-8")
    if "FERMIX1_SIZE_LIMIT_BYTES" not in text:
        return [
            "docs/BINARY_SIZE_BUDGET.md must reference `FERMIX1_SIZE_LIMIT_BYTES` "
            "(budget SSOT in scripts/verify-bootstrap.py)."
        ]
    return []


def check_spec_diagnostic_codes(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    diag_rs = root / "crates" / "fermix-check" / "src" / "diag.rs"
    spec_md = root / "SPEC.md"
    if not diag_rs.is_file() or not spec_md.is_file():
        return ["Missing diag.rs or SPEC.md for diagnostic sync audit."]

    spec_text = spec_md.read_text(encoding="utf-8")
    sources: tuple[tuple[str, Path], ...] = (
        ("crates/fermix-check/src/diag.rs", diag_rs),
        ("bootstrap/stage1/src/checker.fmx", root / "bootstrap" / "stage1" / "src" / "checker.fmx"),
        ("scripts/verify-stress.py", root / "scripts" / "verify-stress.py"),
    )
    diag_code_re = re.compile(r"""['"](E\d{4})['"]""")
    for rel, src_path in sources:
        if not src_path.is_file():
            continue
        codes = sorted(set(diag_code_re.findall(src_path.read_text(encoding="utf-8"))))
        for code in codes:
            if code not in spec_text:
                errors.append(f"Diagnostic code {code} exists in {rel} but is undocumented in SPEC.md")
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
                if f"fermix {cmd}" not in text and f"|{cmd}" not in text and f"{cmd}|" not in text:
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
    all_errors.extend(check_binary_size_budget_doc())
    all_errors.extend(check_spec_diagnostic_codes())
    all_errors.extend(check_doc_ssot_invariants())
    all_errors.extend(check_stage1_runtime_abi_contract())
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
