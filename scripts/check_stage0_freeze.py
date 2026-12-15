#!/usr/bin/env python3
"""Stage-0 mechanical freeze gate for Fermix pull requests.

Enforces ADR-10 / docs/STAGE0_FREEZE.md mechanically in CI:
  - Frozen Rust Stage-0 paths:
      * `Cargo.toml`
      * `Cargo.lock`
      * any path under `crates/` EXCEPT `crates/fermix-std/runtime/` and `crates/fermix-std/std/`
  - If no frozen paths are modified -> PASS immediately (fast path).
  - If frozen paths are modified without the `stage0-break-glass` label -> FAIL.
  - If frozen paths are modified WITH the `stage0-break-glass` label -> ALLOW,
    and when `--run-bootstrap` is set, mandatorily execute full Stage-0 ->
    Stage-1 -> Stage-1 bootstrap parity (`python3 scripts/verify-bootstrap.py --with-stage0`).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent
BREAK_GLASS_LABEL = "stage0-break-glass"
EXEMPT_PREFIXES = ("crates/fermix-std/runtime/", "crates/fermix-std/std/")


def normalize_repo_path(path: str) -> str:
    """Normalize a repository-relative path to POSIX forward slashes without leading `./`."""
    norm = path.strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def is_frozen_stage0_path(path: str) -> bool:
    """Return True if `path` falls within the mechanically frozen Rust Stage-0 surface."""
    norm = normalize_repo_path(path)
    if not norm:
        return False
    if norm in ("Cargo.toml", "Cargo.lock"):
        return True
    if norm.startswith("crates/"):
        if any(norm == pref.rstrip("/") or norm.startswith(pref) for pref in EXEMPT_PREFIXES):
            return False
        return True
    return False


def find_frozen_paths(changed_files: list[str]) -> list[str]:
    """Return a sorted, deduplicated list of frozen Stage-0 paths from `changed_files`."""
    return sorted({normalize_repo_path(p) for p in changed_files if is_frozen_stage0_path(p)})


def parse_labels(
    labels_arg: list[str] | None = None,
    labels_json: str | None = None,
) -> set[str]:
    """Parse PR labels from CLI flags and/or JSON/comma-separated environment strings."""
    result: set[str] = set()
    for item in labels_arg or []:
        for part in item.split(","):
            cleaned = part.strip()
            if cleaned:
                result.add(cleaned)

    raw_json = (labels_json or "").strip()
    if raw_json:
        if raw_json.startswith("["):
            parsed = json.loads(raw_json)
            if isinstance(parsed, list):
                for entry in parsed:
                    if isinstance(entry, str) and entry.strip():
                        result.add(entry.strip())
                    elif isinstance(entry, dict) and isinstance(entry.get("name"), str):
                        name = entry["name"].strip()
                        if name:
                            result.add(name)
        else:
            for part in raw_json.split(","):
                cleaned = part.strip()
                if cleaned:
                    result.add(cleaned)
    return result


def get_changed_files_from_git(base_ref: str, head_ref: str, repo_root: Path = ROOT) -> list[str]:
    """Compute changed files between `base_ref` and `head_ref` using git merge-base diff."""
    cmd = ["git", "diff", "--name-only", f"{base_ref}...{head_ref}"]
    proc = subprocess.run(cmd, cwd=repo_root, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        fallback = ["git", "diff", "--name-only", base_ref, head_ref]
        proc = subprocess.run(fallback, cwd=repo_root, capture_output=True, text=True, check=True)
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def format_freeze_violation_message(frozen_files: list[str]) -> str:
    """Format a clear bilingual error message for unapproved Rust Stage-0 edits."""
    file_lines = "\n".join(f"  - {f}" for f in frozen_files)
    return (
        "Stage-0 Mechanical Freeze Gate FAILED / Rust Stage-0 机械冻结门禁失败\n"
        "\n"
        "[简体中文]\n"
        "以下受冻结保护的 Rust Stage-0 路径在本次 PR 中被修改，但未附加紧急豁免标签 "
        f"`{BREAK_GLASS_LABEL}`：\n"
        f"{file_lines}\n"
        "\n"
        "依据 ADR-10 与 `docs/STAGE0_FREEZE.zh-CN.md`，Rust Stage-0（`Cargo.toml`、`Cargo.lock` 及 "
        "`crates/` 下除 `crates/fermix-std/runtime/` 与 `crates/fermix-std/std/` 外的全部路径）已进入 CI 机械冻结状态。\n"
        "所有后续 `#52`、`#32`、`#30`、`#31`、`#34`、`#35` 特性与工程工作均须直接在纯 Fermix 自举 "
        "Stage-1（`bootstrap/stage1/`）中推进。\n"
        f"如确需执行紧急安全补丁或工具链兼容修复，请由维护者为本 PR 添加 `{BREAK_GLASS_LABEL}` 标签，"
        "门禁将自动强制运行完整 `python3 scripts/verify-bootstrap.py --with-stage0`"
        "（Stage-0 -> Stage-1 -> Stage-1）自举等价性校验。\n"
        "\n"
        "[English]\n"
        "The following mechanically frozen Rust Stage-0 paths were modified without the "
        f"`{BREAK_GLASS_LABEL}` emergency override label:\n"
        f"{file_lines}\n"
        "\n"
        "Per ADR-10 and `docs/STAGE0_FREEZE.md`, Rust Stage-0 (`Cargo.toml`, `Cargo.lock`, and "
        "`crates/` excluding `crates/fermix-std/runtime/` and `crates/fermix-std/std/`) is mechanically frozen in CI.\n"
        "All subsequent `#52`, `#32`, `#30`, `#31`, `#34`, and `#35` work belongs strictly in "
        "self-hosted Stage-1 (`bootstrap/stage1/`).\n"
        f"For emergency maintenance, apply the `{BREAK_GLASS_LABEL}` label to this PR; the gate "
        "will then mandatorily run full Stage-0 -> Stage-1 -> Stage-1 bootstrap parity "
        "(`python3 scripts/verify-bootstrap.py --with-stage0`)."
    )


def default_bootstrap_runner(repo_root: Path) -> int:
    """Run full Stage-0 -> Stage-1 -> Stage-1 bootstrap parity verification."""
    proc = subprocess.run(
        [sys.executable, str(repo_root / "scripts" / "verify-bootstrap.py"), "--with-stage0"],
        cwd=repo_root,
        check=False,
    )
    return proc.returncode


def evaluate_stage0_freeze(
    changed_files: list[str],
    labels: set[str],
    *,
    run_bootstrap: bool = False,
    repo_root: Path = ROOT,
    bootstrap_runner: Callable[[Path], int] = default_bootstrap_runner,
) -> tuple[int, str]:
    """Evaluate the Stage-0 freeze policy and return `(exit_code, message)`."""
    frozen = find_frozen_paths(changed_files)
    if not frozen:
        return (
            0,
            "Stage-0 Mechanical Freeze Gate PASSED (fast path): no frozen Rust Stage-0 paths modified.",
        )

    if BREAK_GLASS_LABEL not in labels:
        return 1, format_freeze_violation_message(frozen)

    notice = (
        f"Stage-0 Mechanical Freeze Gate: `{BREAK_GLASS_LABEL}` override active for "
        f"{len(frozen)} frozen path(s): {', '.join(frozen)}."
    )
    if not run_bootstrap:
        return 0, f"{notice} Bootstrap parity check deferred (--run-bootstrap not set)."

    rc = bootstrap_runner(repo_root)
    if rc != 0:
        return (
            rc,
            f"{notice}\nMandatory bootstrap parity (`python3 scripts/verify-bootstrap.py --with-stage0`) FAILED (exit {rc}).",
        )
    return (
        0,
        f"{notice}\nMandatory bootstrap parity (`python3 scripts/verify-bootstrap.py --with-stage0`) PASSED.",
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Enforce the Fermix Rust Stage-0 mechanical freeze gate."
    )
    parser.add_argument("--base-ref", default=None, help="Base git ref or commit SHA for PR diff.")
    parser.add_argument("--head-ref", default="HEAD", help="Head git ref or commit SHA for PR diff.")
    parser.add_argument(
        "--file",
        dest="files",
        action="append",
        default=None,
        help="Explicitly specify changed file path(s) instead of running git diff.",
    )
    parser.add_argument(
        "--label",
        dest="labels",
        action="append",
        default=None,
        help="PR label(s) (repeatable or comma-separated).",
    )
    parser.add_argument(
        "--labels-json",
        default=os.environ.get("PR_LABELS_JSON", ""),
        help="JSON array (or comma-separated list) of PR label names (defaults to PR_LABELS_JSON env).",
    )
    parser.add_argument(
        "--run-bootstrap",
        action="store_true",
        help="Mandatorily execute `python3 scripts/verify-bootstrap.py --with-stage0` when break-glass is active.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.files is not None:
        changed_files = args.files
    elif args.base_ref:
        changed_files = get_changed_files_from_git(args.base_ref, args.head_ref, ROOT)
    else:
        print("error: provide either --base-ref or --file", file=sys.stderr)
        return 2

    labels = parse_labels(args.labels, args.labels_json)
    rc, message = evaluate_stage0_freeze(
        changed_files,
        labels,
        run_bootstrap=args.run_bootstrap,
        repo_root=ROOT,
    )
    stream = sys.stdout if rc == 0 else sys.stderr
    print(message, file=stream)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
