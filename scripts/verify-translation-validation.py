#!/usr/bin/env python3
"""End-to-end Lean 4 Translation Validation Gate for Fermix Stage-1 (`fmx-tv-v1`, Issue #106).

Runs `fermix1 emit-tv` over a corpus of Fermix programs exercising `defer`, `errdefer`,
nested LIFO unwinding (`retOk` and `retErr`), `inout` take-and-reinit (`sink`),
`if` branches, and `@print` / `@assert` builtins, then verifies every emitted
`fmx-tv-v1` JSON witness with Lean 4 `lake exe fmx-tv --check <witness.json>`.

Also runs negative mutation checks by mutating real `fermix1`-emitted witnesses
(dropping a `builtinPrint` node and swapping LIFO unwind order) and asserting
that `lake exe fmx-tv --check` rejects them with exit code 1 (`FAIL`).
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SEED_C = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_DIR = REPO_ROOT / "crates" / "fermix-std" / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"

FERMIX_FORMAL_REPO = "https://github.com/fermix-lang/fermix-formal.git"
FERMIX_FORMAL_SHA = "d5b01bea425b9bd5cb847267a279fe902f3e1dd6"

DISALLOWED_CORE_OPS = frozenset({"block", "defer", "errdefer"})


@dataclass(frozen=True)
class TvCorpusCase:
    name: str
    source: str
    expected_fn: str = "main"


CORPUS: tuple[TvCorpusCase, ...] = (
    TvCorpusCase(
        name="inline_defer_print",
        source=(
            "module tv_inline_defer;\n"
            "fn main() -> i32 {\n"
            "    defer @print(42);\n"
            "    @print(1);\n"
            "    return 0;\n"
            "}\n"
        ),
    ),
    TvCorpusCase(
        name="block_defer_print",
        source=(
            "module tv_block_defer;\n"
            "fn main() -> i32 {\n"
            "    defer {\n"
            "        @print(42);\n"
            "    }\n"
            "    @print(1);\n"
            "    return 0;\n"
            "}\n"
        ),
    ),
    TvCorpusCase(
        name="nested_lifo_defer_errdefer_ret_err",
        source=(
            "module tv_nested_lifo_err;\n"
            "fn main() -> i32 {\n"
            "    {\n"
            "        defer @print(10);\n"
            "        errdefer @print(20);\n"
            "        {\n"
            "            defer @print(30);\n"
            "            errdefer @print(40);\n"
            "            fail 7;\n"
            "        }\n"
            "    }\n"
            "}\n"
        ),
    ),
    TvCorpusCase(
        name="nested_lifo_defer_errdefer_ret_ok",
        source=(
            "module tv_nested_lifo_ok;\n"
            "fn main() -> i32 {\n"
            "    {\n"
            "        defer @print(10);\n"
            "        errdefer @print(20);\n"
            "        {\n"
            "            defer @print(30);\n"
            "            errdefer @print(40);\n"
            "            return 0;\n"
            "        }\n"
            "    }\n"
            "}\n"
        ),
    ),
    TvCorpusCase(
        name="inout_sink_reinit_with_defer",
        source=(
            "module tv_sink_reinit;\n"
            "fn replace_and_log(inout w: i64) -> i64 {\n"
            "    defer @print(99);\n"
            "    let owned: i64 = sink w;\n"
            "    w = 77;\n"
            "    @print(5);\n"
            "    return 0;\n"
            "}\n"
        ),
        expected_fn="replace_and_log",
    ),
    TvCorpusCase(
        name="if_branch_assert_and_defer",
        source=(
            "module tv_if_assert_defer;\n"
            "fn main() -> i32 {\n"
            "    defer @print(100);\n"
            "    if 1 < 2 {\n"
            "        defer @print(50);\n"
            "        @assert(true);\n"
            "        @print(10);\n"
            "    } else {\n"
            "        @print(999);\n"
            "    }\n"
            "    return 0;\n"
            "}\n"
        ),
    ),
)


def find_c_compiler() -> str:
    for candidate in (os.environ.get("CC"), "gcc", "clang", "cc"):
        if candidate and shutil.which(candidate):
            return candidate
    raise RuntimeError("No C compiler (CC/gcc/clang/cc) found on PATH")


def find_lake_bin() -> Path:
    found = shutil.which("lake")
    if found:
        return Path(found)
    elan_lake = Path.home() / ".elan" / "bin" / "lake"
    if elan_lake.is_file() and os.access(elan_lake, os.X_OK):
        return elan_lake
    raise RuntimeError("Lean 4 `lake` binary not found on PATH or in ~/.elan/bin/lake")


def build_stage1_from_seed(work: Path) -> Path:
    cc = find_c_compiler()
    exe = ".exe" if os.name == "nt" else ""
    stage1_bin = work / f"fermix1_tv{exe}"
    cmd = [
        cc,
        "-std=c23",
        "-O2",
        "-Wall",
        "-Wextra",
        "-Werror",
        str(SEED_C),
        str(RUNTIME_C),
        f"-I{RUNTIME_DIR}",
        "-o",
        str(stage1_bin),
    ]
    subprocess.run(cmd, cwd=REPO_ROOT, check=True)
    return stage1_bin


def lean_env(lake_bin: Path) -> dict[str, str]:
    env = os.environ.copy()
    lake_dir = str(lake_bin.parent)
    current_path = env.get("PATH", "")
    if lake_dir not in current_path.split(os.pathsep):
        env["PATH"] = f"{lake_dir}{os.pathsep}{current_path}"
    return env


def prepare_formal_repo(formal_dir_arg: Path | None, work: Path, lake_bin: Path) -> Path:
    env = lean_env(lake_bin)
    if formal_dir_arg is not None:
        formal_dir = formal_dir_arg.resolve()
        if not formal_dir.is_dir():
            raise RuntimeError(f"--formal-dir does not exist: {formal_dir}")
        built_exe = formal_dir / ".lake" / "build" / "bin" / "fmx-tv"
        if not built_exe.is_file():
            subprocess.run([str(lake_bin), "build", "fmx-tv"], cwd=formal_dir, env=env, check=True)
        return formal_dir

    formal_dir = work / "fermix-formal"
    formal_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=formal_dir, check=True)
    subprocess.run(["git", "remote", "add", "origin", FERMIX_FORMAL_REPO], cwd=formal_dir, check=True)
    subprocess.run(
        ["git", "fetch", "--depth", "1", "origin", FERMIX_FORMAL_SHA],
        cwd=formal_dir,
        check=True,
    )
    subprocess.run(["git", "checkout", "-q", "FETCH_HEAD"], cwd=formal_dir, check=True)
    subprocess.run([str(lake_bin), "build", "fmx-tv"], cwd=formal_dir, env=env, check=True)
    return formal_dir


def collect_ops(node: dict[str, Any]) -> set[str]:
    ops: set[str] = set()
    op = node.get("op")
    if isinstance(op, str):
        ops.add(op)
    for key in ("s1", "s2", "body", "tBranch", "fBranch"):
        child = node.get(key)
        if isinstance(child, dict):
            ops.update(collect_ops(child))
    return ops


def run_fmx_tv_check(
    lake_bin: Path, formal_dir: Path, witness_path: Path
) -> tuple[int, dict[str, Any], str]:
    env = lean_env(lake_bin)
    proc = subprocess.run(
        [str(lake_bin), "exe", "fmx-tv", "--check", str(witness_path)],
        cwd=formal_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    raw = proc.stdout.strip() or proc.stderr.strip()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"fmx-tv did not return valid JSON (rc={proc.returncode}): {raw}\nstderr: {proc.stderr}"
        ) from exc
    return proc.returncode, parsed, raw


def mutate_drop_builtin_print(node: dict[str, Any], target_val: int) -> bool:
    """Replace the first `builtinPrint` with `val == target_val` by `skip`."""
    if node.get("op") == "builtinPrint" and node.get("val") == target_val:
        node.clear()
        node["op"] = "skip"
        return True
    for key in ("s1", "s2", "body", "tBranch", "fBranch"):
        child = node.get(key)
        if isinstance(child, dict) and mutate_drop_builtin_print(child, target_val):
            return True
    return False


def mutate_swap_print_vals(node: dict[str, Any], val_a: int, val_b: int) -> int:
    """Swap two `builtinPrint` payload values in-place to simulate broken LIFO ordering."""
    swapped = 0
    if node.get("op") == "builtinPrint":
        if node.get("val") == val_a:
            node["val"] = val_b
            swapped += 1
        elif node.get("val") == val_b:
            node["val"] = val_a
            swapped += 1
    for key in ("s1", "s2", "body", "tBranch", "fBranch"):
        child = node.get(key)
        if isinstance(child, dict):
            swapped += mutate_swap_print_vals(child, val_a, val_b)
    return swapped


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify Fermix Stage-1 `emit-tv` JSON witnesses with Lean 4 `lake exe fmx-tv --check`."
    )
    parser.add_argument(
        "--stage1",
        type=Path,
        default=None,
        help="Path to prebuilt `fermix1` binary (defaults to compiling `bootstrap/seed/fermix1.c`).",
    )
    parser.add_argument(
        "--formal-dir",
        type=Path,
        default=None,
        help=(
            "Path to local `fermix-formal` checkout (defaults to cloning "
            f"{FERMIX_FORMAL_REPO}@{FERMIX_FORMAL_SHA[:12]} into a temp directory)."
        ),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    lake_bin = find_lake_bin()

    with tempfile.TemporaryDirectory(prefix="fermix_tv_gate_") as tmp:
        work = Path(tmp)
        stage1_bin = args.stage1.resolve() if args.stage1 is not None else build_stage1_from_seed(work)
        if not stage1_bin.is_file():
            raise RuntimeError(f"Stage-1 binary not found: {stage1_bin}")

        formal_dir = prepare_formal_repo(args.formal_dir, work, lake_bin)

        emitted_witnesses: dict[str, dict[str, Any]] = {}

        # 1. Positive corpus checks: emit-tv -> Lean 4 fmx-tv --check == PASS (rc 0)
        for idx, case in enumerate(CORPUS):
            fmx_path = work / f"{case.name}.fmx"
            json_path = work / f"{case.name}.json"
            fmx_path.write_text(case.source, encoding="utf-8")

            if idx == 0:
                # Exercise stdout mode when <output.json> is omitted, then write to file for fmx-tv
                proc_stdout = subprocess.run(
                    [str(stage1_bin), "emit-tv", str(fmx_path)],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                stdout_witness = json.loads(proc_stdout.stdout)
                json_path.write_text(json.dumps(stdout_witness) + "\n", encoding="utf-8")
            else:
                subprocess.run(
                    [str(stage1_bin), "emit-tv", str(fmx_path), str(json_path)],
                    cwd=REPO_ROOT,
                    check=True,
                )

            witness = json.loads(json_path.read_text(encoding="utf-8"))
            if witness.get("schema") != "fmx-tv-v1":
                raise RuntimeError(f"{case.name}: unexpected schema {witness.get('schema')!r}")
            if witness.get("name") != case.expected_fn:
                raise RuntimeError(
                    f"{case.name}: expected fn name {case.expected_fn!r}, got {witness.get('name')!r}"
                )

            lowered_ops = collect_ops(witness["lowered"])
            forbidden = lowered_ops & DISALLOWED_CORE_OPS
            if forbidden:
                raise RuntimeError(
                    f"{case.name}: lowered Core IR is not defer-free; found {sorted(forbidden)}"
                )

            rc, verdict, raw = run_fmx_tv_check(lake_bin, formal_dir, json_path)
            if rc != 0 or verdict.get("status") != "PASS":
                raise RuntimeError(
                    f"POSITIVE TV CHECK FAILED for {case.name} (rc={rc}): {raw}"
                )
            print(f"[PASS] {case.name} -> fmx-tv PASS (fn={case.expected_fn})")
            emitted_witnesses[case.name] = witness

        # 2. Negative mutation check A: drop `@print(42)` from lowered inline_defer_print
        neg_drop = copy.deepcopy(emitted_witnesses["inline_defer_print"])
        if not mutate_drop_builtin_print(neg_drop["lowered"], 42):
            raise RuntimeError("Failed to mutate inline_defer_print lowered IR (builtinPrint 42 not found)")
        neg_drop_path = work / "neg_drop_builtin_print.json"
        neg_drop_path.write_text(json.dumps(neg_drop) + "\n", encoding="utf-8")
        rc_drop, verdict_drop, raw_drop = run_fmx_tv_check(lake_bin, formal_dir, neg_drop_path)
        if rc_drop != 1 or verdict_drop.get("status") != "FAIL":
            raise RuntimeError(
                f"NEGATIVE MUTATION CHECK (drop builtinPrint) UNEXPECTEDLY PASSED (rc={rc_drop}): {raw_drop}"
            )
        print("[PASS] negative_mutation_drop_builtin_print -> fmx-tv rejected (rc=1, FAIL)")

        # 3. Negative mutation check B: swap LIFO unwind order (40 <-> 30) in nested_lifo_defer_errdefer_ret_err
        neg_lifo = copy.deepcopy(emitted_witnesses["nested_lifo_defer_errdefer_ret_err"])
        swapped_count = mutate_swap_print_vals(neg_lifo["lowered"], 40, 30)
        if swapped_count < 2:
            raise RuntimeError(
                f"Failed to mutate nested LIFO witness (expected >= 2 swaps, got {swapped_count})"
            )
        neg_lifo_path = work / "neg_swap_lifo_order.json"
        neg_lifo_path.write_text(json.dumps(neg_lifo) + "\n", encoding="utf-8")
        rc_lifo, verdict_lifo, raw_lifo = run_fmx_tv_check(lake_bin, formal_dir, neg_lifo_path)
        if rc_lifo != 1 or verdict_lifo.get("status") != "FAIL":
            raise RuntimeError(
                f"NEGATIVE MUTATION CHECK (swap LIFO order) UNEXPECTEDLY PASSED (rc={rc_lifo}): {raw_lifo}"
            )
        print("[PASS] negative_mutation_swap_lifo_order -> fmx-tv rejected (rc=1, FAIL)")

    print(
        f"TRANSLATION VALIDATION GATE PASSED: {len(CORPUS)}/{len(CORPUS)} positive witnesses verified + "
        "2/2 negative mutations rejected by Lean 4 fmx-tv."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
