#!/usr/bin/env python3
"""Standalone Stage-1 self-hosted verification harness (zero Rust required).

Usage:
    python3 bootstrap/stage1/tests/verify_examples.py --stage1 <path_to_fermix1_bin> [--cc gcc|clang]

Verifies:
  a) `stage1 version` exits 0.
  b) `stage1 check` exits 0 on all clean Stage-1 modules, examples, and the E2E suite.
  c) `stage1 check bootstrap/stage1/tests/test_checker.fmx <diag_file>` exits non-zero
     and emits all 6 required diagnostic codes: E1010, E2006, E2007, E2004, E1008, E1002.
  d) `stage1 emit` + `cc -std=c23 -O2 -Wall -Wextra -Werror` compiles and executes (exit 0):
       - bootstrap/stage1/stdlib_core.fmx
       - bootstrap/stage1/tests/test_stdlib_core.fmx
       - bootstrap/stage1/tests/stage1_e2e_suite.fmx
       - bootstrap/stage1/tests/types_emit.fmx (linked with fermix_std.c)
       - bootstrap/stage1/tests/lowering.fmx (linked with fermix_std.c)
       - examples/scoped_unsafe.fmx
       - examples/self_host_primitives.fmx (linked with fermix_std.c)
  e) `stage1 build` builds native binaries directly via Stage-1 `build` and executes
     them with exit 0 and verified stdout (`examples/scoped_unsafe.fmx`,
     `bootstrap/stage1/tests/test_stack_array_struct.fmx`, and
     `bootstrap/stage1/tests/test_stdlib_core.fmx`).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Sequence

CLEAN_CHECK_FILES: tuple[str, ...] = (
    "bootstrap/stage1/fermix1.fmx",
    "bootstrap/stage1/tests/types_emit.fmx",
    "bootstrap/stage1/tests/checker.fmx",
    "bootstrap/stage1/tests/lowering.fmx",
    "bootstrap/stage1/stdlib_core.fmx",
    "examples/hello.fmx",
    "examples/scoped_unsafe.fmx",
    "examples/self_host_primitives.fmx",
    "bootstrap/stage1/tests/stage1_e2e_suite.fmx",
    "bootstrap/stage1/tests/test_stack_array_struct.fmx",
    "bootstrap/stage1/tests/test_stdlib_core.fmx",
)

EXPECTED_DIAG_CODES: tuple[str, ...] = (
    "E1010",
    "E2006",
    "E2007",
    "E2004",
    "E1008",
    "E1002",
)

EMIT_TARGETS: tuple[tuple[str, bool], ...] = (
    ("bootstrap/stage1/stdlib_core.fmx", False),
    ("bootstrap/stage1/tests/test_stdlib_core.fmx", False),
    ("bootstrap/stage1/tests/stage1_e2e_suite.fmx", False),
    ("bootstrap/stage1/tests/types_emit.fmx", True),
    ("bootstrap/stage1/tests/lowering.fmx", True),
    ("examples/scoped_unsafe.fmx", False),
    ("examples/self_host_primitives.fmx", True),
)


def resolve_c_compiler(requested_cc: str | None) -> str:
    if requested_cc:
        if Path(requested_cc).is_file():
            return str(Path(requested_cc).resolve())
        resolved = shutil.which(requested_cc)
        if resolved:
            return resolved
        raise RuntimeError(f"Requested C compiler not found: {requested_cc}")

    for candidate in (os.environ.get("CC"), "gcc", "clang"):
        if not candidate:
            continue
        if Path(candidate).is_file():
            return str(Path(candidate).resolve())
        resolved = shutil.which(candidate)
        if resolved:
            return resolved
    raise RuntimeError("No C23 compiler (CC/gcc/clang) found on PATH")


def run_cmd(
    cmd: Sequence[str],
    cwd: Path,
    env: dict[str, str] | None = None,
    expect_success: bool = True,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        list(cmd),
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
    )
    if expect_success and proc.returncode != 0:
        details = [
            f"Command failed with exit code {proc.returncode}: {' '.join(cmd)}",
        ]
        if proc.stdout.strip():
            details.append(f"stdout:\n{proc.stdout.strip()}")
        if proc.stderr.strip():
            details.append(f"stderr:\n{proc.stderr.strip()}")
        raise RuntimeError("\n".join(details))
    return proc


def verify_version(stage1: Path, root: Path, env: dict[str, str]) -> None:
    run_cmd([str(stage1), "version"], cwd=root, env=env, expect_success=True)
    print("[PASS] stage1 version")


def verify_clean_checks(stage1: Path, root: Path, env: dict[str, str]) -> None:
    for rel_path in CLEAN_CHECK_FILES:
        src = root / rel_path
        if not src.is_file():
            raise RuntimeError(f"Missing expected source file: {src}")
        run_cmd([str(stage1), "check", str(src)], cwd=root, env=env, expect_success=True)
        print(f"[PASS] stage1 check {rel_path}")


def verify_negative_checker(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
) -> None:
    neg_fixture = root / "bootstrap" / "stage1" / "tests" / "test_checker.fmx"
    if not neg_fixture.is_file():
        raise RuntimeError(f"Missing negative checker fixture: {neg_fixture}")
    diag_file = work / "test_checker_diag.txt"
    proc = run_cmd(
        [str(stage1), "check", str(neg_fixture), str(diag_file)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if proc.returncode == 0:
        raise RuntimeError(
            "Stage-1 checker unexpectedly exited 0 on negative fixture test_checker.fmx"
        )
    if not diag_file.is_file():
        raise RuntimeError(f"Stage-1 checker did not create diagnostic file: {diag_file}")
    diag_text = diag_file.read_text(encoding="utf-8")
    missing = [code for code in EXPECTED_DIAG_CODES if code not in diag_text]
    if missing:
        raise RuntimeError(
            f"Stage-1 checker diagnostics missing codes {missing}.\nOutput:\n{diag_text}"
        )
    print(
        "[PASS] stage1 check test_checker.fmx "
        f"(exit {proc.returncode}, all {len(EXPECTED_DIAG_CODES)} codes present)"
    )


def verify_emit_compile_run(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    std_dir = root / "crates" / "fermix-std" / "runtime"
    std_c = std_dir / "fermix_std.c"
    if not std_c.is_file():
        raise RuntimeError(f"Missing Fermix runtime C source: {std_c}")

    for idx, (rel_path, link_std) in enumerate(EMIT_TARGETS):
        src = root / rel_path
        if not src.is_file():
            raise RuntimeError(f"Missing emit target: {src}")
        stem = f"{idx}_{src.stem}"
        out_c = work / f"{stem}.c"
        out_bin = work / f"{stem}{exe_suffix}"

        run_cmd(
            [str(stage1), "emit", str(src), str(out_c)],
            cwd=root,
            env=env,
            expect_success=True,
        )
        if not out_c.is_file():
            raise RuntimeError(f"stage1 emit did not produce C output: {out_c}")

        cc_cmd: list[str] = [
            cc,
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            str(out_c),
        ]
        if link_std:
            cc_cmd.extend([str(std_c), f"-I{std_dir}"])
        cc_cmd.extend(["-o", str(out_bin)])

        run_cmd(cc_cmd, cwd=root, env=env, expect_success=True)
        run_cmd([str(out_bin)], cwd=root, env=env, expect_success=True)
        tag = " + fermix_std.c" if link_std else ""
        print(f"[PASS] stage1 emit + cc -std=c23{tag} + run: {rel_path}")


def verify_stage1_build(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    src = root / "examples" / "scoped_unsafe.fmx"
    if not src.is_file():
        raise RuntimeError(f"Missing build target: {src}")
    out_bin = work / f"scoped_unsafe_built{exe_suffix}"

    run_cmd(
        [str(stage1), "build", str(src), "-o", str(out_bin)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    if not out_bin.is_file():
        raise RuntimeError(f"stage1 build did not produce binary: {out_bin}")
    run_cmd([str(out_bin)], cwd=root, env=env, expect_success=True)
    print("[PASS] stage1 build + run: examples/scoped_unsafe.fmx")

    bst_src = root / "bootstrap" / "stage1" / "tests" / "test_stack_array_struct.fmx"
    if not bst_src.is_file():
        raise RuntimeError(f"Missing build target: {bst_src}")
    bst_bin = work / f"test_stack_array_struct_built{exe_suffix}"
    run_cmd(
        [str(stage1), "build", str(bst_src), "-o", str(bst_bin)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    if not bst_bin.is_file():
        raise RuntimeError(f"stage1 build did not produce binary: {bst_bin}")
    bst_proc = run_cmd([str(bst_bin)], cwd=root, env=env, expect_success=True)
    expected_lines = (
        "stack_bst_count = 9",
        "stack_bst_min = 20",
        "stack_bst_max = 80",
        "stack_bst_sum = 450",
    )
    for expected_line in expected_lines:
        if expected_line not in bst_proc.stdout:
            raise RuntimeError(
                f"Unexpected output from test_stack_array_struct: {bst_proc.stdout!r} "
                f"(missing {expected_line!r})"
            )
    print("[PASS] stage1 build + run + output: bootstrap/stage1/tests/test_stack_array_struct.fmx")

    stdlib_src = root / "bootstrap" / "stage1" / "tests" / "test_stdlib_core.fmx"
    if not stdlib_src.is_file():
        raise RuntimeError(f"Missing build target: {stdlib_src}")
    stdlib_bin = work / f"test_stdlib_core_built{exe_suffix}"
    run_cmd(
        [str(stage1), "build", str(stdlib_src), "-o", str(stdlib_bin)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    if not stdlib_bin.is_file():
        raise RuntimeError(f"stage1 build did not produce binary: {stdlib_bin}")
    stdlib_proc = run_cmd([str(stdlib_bin)], cwd=root, env=env, expect_success=True)
    stdlib_expected_lines = (
        "strview_hash = 3214735720",
        "ringbuf_wrap_mut = 7777",
        "intvec_sum = 140",
        "intmap_probe_val = 4444",
    )
    for expected_line in stdlib_expected_lines:
        if expected_line not in stdlib_proc.stdout:
            raise RuntimeError(
                f"Unexpected output from test_stdlib_core: {stdlib_proc.stdout!r} "
                f"(missing {expected_line!r})"
            )
    print("[PASS] stage1 build + run + output: bootstrap/stage1/tests/test_stdlib_core.fmx")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the Stage-1 self-hosted Fermix verification suite (zero Rust)."
    )
    parser.add_argument(
        "--stage1",
        required=True,
        type=Path,
        help="Path to the Stage-1 fermix1 compiler binary.",
    )
    parser.add_argument(
        "--cc",
        default=None,
        help="Optional C23 compiler to use (e.g., gcc or clang).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    root = Path(__file__).resolve().parents[3]
    stage1 = args.stage1.resolve()
    if not stage1.is_file():
        print(f"error: Stage-1 binary not found: {stage1}", file=sys.stderr)
        return 1

    try:
        cc = resolve_c_compiler(args.cc)
        env = os.environ.copy()
        env["CC"] = cc
        exe_suffix = ".exe" if os.name == "nt" else ""

        with tempfile.TemporaryDirectory(prefix="fermix_stage1_verify_") as tmp:
            work = Path(tmp)
            verify_version(stage1, root, env)
            verify_clean_checks(stage1, root, env)
            verify_negative_checker(stage1, root, work, env)
            verify_emit_compile_run(stage1, cc, root, work, env, exe_suffix)
            verify_stage1_build(stage1, root, work, env, exe_suffix)

        print("STAGE-1 SELF-HOSTED VERIFICATION SUITE PASSED")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
