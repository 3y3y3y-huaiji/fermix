#!/usr/bin/env python3
"""Comprehensive zero-Rust Stage-1 all-examples verification harness.

Usage:
    python3 bootstrap/stage1/tests/verify_all_examples.py --stage1 <path_to_fermix1_bin> [--cc gcc|clang]

Verifies:
  a) All 12 executable official examples under `examples/`:
       hello.fmx, scoped_unsafe.fmx, self_host_primitives.fmx, restrict_loop.fmx,
       static_contracts.fmx, c_ffi_math.fmx, subscript_yield.fmx, enum_match.fmx,
       error_handling.fmx, drop_raii.fmx, generic_bounds.fmx, interface_dispatch.fmx
     For each: `stage1 emit` -> `cc -std=c23 -O2 -Wall -Wextra -Werror`
     (linking `-lm` for `c_ffi_math.fmx` and `fermix_std.c` for
     `self_host_primitives.fmx`) -> execute binary and assert exit 0.
  b) Library export mode:
     `stage1 emit --lib examples/resilient_export.fmx <tmp>/resilient` produces
     both `resilient.h` and `resilient.c` and compiles cleanly as an object file
     (`cc -std=c23 -O2 -Wall -Wextra -Werror -c resilient.c`).
  c) Multi-file diamond import:
     `stage1 emit bootstrap/stage1/tests/multi_file/main_app.fmx <tmp>/multi.c`
     -> `cc -std=c23 -O2 -Wall -Wextra -Werror` -> execute binary (assert exit 0).
  d) Negative safety check:
     `stage1 check examples/safety_fail.fmx` exits non-zero.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


@dataclass(frozen=True)
class ExampleSpec:
    rel_path: str
    link_std: bool = False
    link_math: bool = False


EXECUTABLE_EXAMPLES: tuple[ExampleSpec, ...] = (
    ExampleSpec("examples/hello.fmx"),
    ExampleSpec("examples/scoped_unsafe.fmx"),
    ExampleSpec("examples/self_host_primitives.fmx", link_std=True),
    ExampleSpec("examples/restrict_loop.fmx"),
    ExampleSpec("examples/static_contracts.fmx"),
    ExampleSpec("examples/c_ffi_math.fmx", link_math=True),
    ExampleSpec("examples/subscript_yield.fmx"),
    ExampleSpec("examples/enum_match.fmx"),
    ExampleSpec("examples/error_handling.fmx"),
    ExampleSpec("examples/drop_raii.fmx"),
    ExampleSpec("examples/generic_bounds.fmx"),
    ExampleSpec("examples/interface_dispatch.fmx"),
)

LIBRARY_EXAMPLE_REL: str = "examples/resilient_export.fmx"
MULTI_FILE_MAIN_REL: str = "bootstrap/stage1/tests/multi_file/main_app.fmx"
NEGATIVE_SAFETY_REL: str = "examples/safety_fail.fmx"

C23_FLAGS: tuple[str, ...] = (
    "-std=c23",
    "-O2",
    "-Wall",
    "-Wextra",
    "-Werror",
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


def verify_executable_examples(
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

    for idx, spec in enumerate(EXECUTABLE_EXAMPLES):
        src = root / spec.rel_path
        if not src.is_file():
            raise RuntimeError(f"Missing official example: {src}")

        stem = f"ex_{idx:02d}_{src.stem}"
        out_c = work / f"{stem}.c"
        out_bin = work / f"{stem}{exe_suffix}"

        run_cmd(
            [str(stage1), "emit", str(src), str(out_c)],
            cwd=root,
            env=env,
            expect_success=True,
        )
        if not out_c.is_file() or out_c.stat().st_size == 0:
            raise RuntimeError(f"stage1 emit did not produce non-empty C output: {out_c}")

        cc_cmd: list[str] = [cc, *C23_FLAGS, str(out_c)]
        if spec.link_std:
            cc_cmd.extend([str(std_c), f"-I{std_dir}"])
        cc_cmd.extend(["-o", str(out_bin)])
        if spec.link_math:
            cc_cmd.append("-lm")

        run_cmd(cc_cmd, cwd=root, env=env, expect_success=True)
        run_cmd([str(out_bin)], cwd=root, env=env, expect_success=True)

        extras: list[str] = []
        if spec.link_std:
            extras.append("fermix_std.c")
        if spec.link_math:
            extras.append("-lm")
        tag = f" (+ {', '.join(extras)})" if extras else ""
        print(f"[PASS] example{tag}: {spec.rel_path}")


def verify_library_export(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
) -> None:
    src = root / LIBRARY_EXAMPLE_REL
    if not src.is_file():
        raise RuntimeError(f"Missing library export example: {src}")

    out_prefix = work / "resilient"
    out_h = work / "resilient.h"
    out_c = work / "resilient.c"
    out_obj = work / "resilient.o"

    run_cmd(
        [str(stage1), "emit", "--lib", str(src), str(out_prefix)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    if not out_h.is_file() or out_h.stat().st_size == 0:
        raise RuntimeError(f"stage1 emit --lib did not produce non-empty header: {out_h}")
    if not out_c.is_file() or out_c.stat().st_size == 0:
        raise RuntimeError(f"stage1 emit --lib did not produce non-empty C source: {out_c}")

    run_cmd(
        [cc, *C23_FLAGS, "-c", str(out_c), "-o", str(out_obj)],
        cwd=work,
        env=env,
        expect_success=True,
    )
    if not out_obj.is_file() or out_obj.stat().st_size == 0:
        raise RuntimeError(f"C compiler did not produce object file: {out_obj}")

    print(f"[PASS] library export (--lib + -c): {LIBRARY_EXAMPLE_REL}")


def verify_multi_file_diamond(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    src = root / MULTI_FILE_MAIN_REL
    if not src.is_file():
        raise RuntimeError(f"Missing multi-file diamond-import entry point: {src}")

    out_c = work / "multi.c"
    out_bin = work / f"multi{exe_suffix}"

    run_cmd(
        [str(stage1), "emit", str(src), str(out_c)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    if not out_c.is_file() or out_c.stat().st_size == 0:
        raise RuntimeError(f"stage1 emit did not produce non-empty C output: {out_c}")

    run_cmd(
        [cc, *C23_FLAGS, str(out_c), "-o", str(out_bin)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    run_cmd([str(out_bin)], cwd=root, env=env, expect_success=True)
    print(f"[PASS] multi-file diamond import: {MULTI_FILE_MAIN_REL}")


def verify_negative_safety(
    stage1: Path,
    root: Path,
    env: dict[str, str],
) -> None:
    src = root / NEGATIVE_SAFETY_REL
    if not src.is_file():
        raise RuntimeError(f"Missing negative safety example: {src}")

    proc = run_cmd(
        [str(stage1), "check", str(src)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if proc.returncode == 0:
        raise RuntimeError(
            f"stage1 check unexpectedly exited 0 on negative safety fixture: {NEGATIVE_SAFETY_REL}"
        )
    print(f"[PASS] negative safety check (exit {proc.returncode}): {NEGATIVE_SAFETY_REL}")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the comprehensive zero-Rust Stage-1 all-examples verification suite."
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

        with tempfile.TemporaryDirectory(prefix="fermix_all_examples_") as tmp:
            work = Path(tmp)
            verify_executable_examples(stage1, cc, root, work, env, exe_suffix)
            verify_library_export(stage1, cc, root, work, env)
            verify_multi_file_diamond(stage1, cc, root, work, env, exe_suffix)
            verify_negative_safety(stage1, root, env)

        print("ALL-EXAMPLES STAGE-1 VERIFICATION SUITE PASSED")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
