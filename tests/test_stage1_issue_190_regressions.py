"""End-to-end Stage-1 regression tests for fermix-lang/fermix#190.

Covers both Stage-1 regressions across `check`, C23 `emit`, strict C23
compilation (`-std=c23 -O2 -Wall -Wextra -Werror`), and native execution:
1. `if` expressions whose binary comparison RHS is an uppercase identifier /
   constant followed by an identifier then-branch (`if v == C { a } else { b }`)
   must not be misparsed as a dotless struct literal.
2. `.inout.` (and plain) UFCS method sugar calling a free function with slice
   (`[T]`) arguments — fixed arrays, existing `[T]` slices, subslices, both
   read-only and `inout` — must pass both the pointer and hidden slice length.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_DIR = ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"


def _find_cc() -> str:
    for cand in (os.environ.get("CC"), "gcc", "clang", "cc"):
        if cand:
            resolved = shutil.which(cand)
            if resolved:
                return resolved
    raise RuntimeError("No C compiler found on PATH (set CC or install gcc/clang)")


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def _resolve_stage1_compiler(work: Path, cc: str) -> Path:
    override = os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")
    if override:
        override_path = Path(override)
        if not override_path.is_file():
            raise RuntimeError(f"Configured Stage-1 compiler binary does not exist: {override_path}")
        return override_path

    exe = ".exe" if os.name == "nt" else ""
    out = work / f"fermix1{exe}"
    proc = _run(
        [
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
            str(out),
        ]
    )
    if proc.returncode != 0 or not out.is_file():
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"Failed to compile Stage-1 seed with {cc}: {detail}")
    return out


class Stage1Issue190RegressionTests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    stage1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fermix_issue_190_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = _find_cc()
        cls.stage1 = _resolve_stage1_compiler(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _run_e2e(self, case_name: str, source: str, expected_rc: int = 0) -> str:
        src_path = self.work / f"{case_name}.fmx"
        c_path = self.work / f"{case_name}.c"
        exe = ".exe" if os.name == "nt" else ""
        bin_path = self.work / f"{case_name}{exe}"
        src_path.write_text(source, encoding="utf-8")

        chk = _run([str(self.stage1), "check", str(src_path)])
        self.assertEqual(
            chk.returncode,
            0,
            f"[{case_name}] check failed (rc={chk.returncode}):\n"
            f"stdout:\n{chk.stdout}\nstderr:\n{chk.stderr}",
        )

        emit = _run([str(self.stage1), "emit", str(src_path), str(c_path)])
        self.assertEqual(
            emit.returncode,
            0,
            f"[{case_name}] emit failed (rc={emit.returncode}):\n"
            f"stdout:\n{emit.stdout}\nstderr:\n{emit.stderr}",
        )

        comp = _run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(c_path),
                str(RUNTIME_C),
                f"-I{RUNTIME_DIR}",
                "-o",
                str(bin_path),
            ]
        )
        self.assertEqual(
            comp.returncode,
            0,
            f"[{case_name}] C23 compile failed (rc={comp.returncode}):\n"
            f"stdout:\n{comp.stdout}\nstderr:\n{comp.stderr}\n"
            f"emitted C:\n{c_path.read_text(encoding='utf-8')}",
        )

        run = _run([str(bin_path)])
        self.assertEqual(
            run.returncode,
            expected_rc,
            f"[{case_name}] execution rc={run.returncode}, expected {expected_rc}:\n"
            f"stdout:\n{run.stdout}\nstderr:\n{run.stderr}",
        )
        return c_path.read_text(encoding="utf-8")

    def test_if_expr_uppercase_const_comparison_not_struct_lit(self) -> None:
        """Issue #190 bug 1: `if v == C { a } else { b }` must not parse `C { a }` as struct literal."""
        source = """\
module repro_if5;

const C: u32 = 0u32;
const LIMIT: u32 = 10u32;

struct Pair {
    x: i64,
    y: i64
}

fn select_eq(v: u32, a: i64, b: i64) -> i64 {
    let x = if v == C { a } else { b };
    return x;
}

fn select_chain(v: u32, a: i64, b: i64, c: i64) -> i64 {
    let res = if v == C { a } else if v < LIMIT { b } else { c };
    return res;
}

fn make_pair(v: u32, a: i64, b: i64) -> Pair {
    let p = if v == C { Pair.{ x: a, y: b } } else { Pair.{ x: b, y: a } };
    return p;
}

fn main() -> i32 {
    let r1 = select_eq(0u32, 10, 20);
    let r2 = select_eq(1u32, 10, 20);
    let r3 = select_chain(0u32, 1, 2, 3);
    let r4 = select_chain(5u32, 1, 2, 3);
    let r5 = select_chain(99u32, 1, 2, 3);
    let p0 = make_pair(0u32, 7, 9);
    let p1 = make_pair(2u32, 7, 9);
    if r1 != 10 { return 1; }
    if r2 != 20 { return 2; }
    if r3 != 1 { return 3; }
    if r4 != 2 { return 4; }
    if r5 != 3 { return 5; }
    if p0.x != 7 || p0.y != 9 { return 6; }
    if p1.x != 9 || p1.y != 7 { return 7; }
    return 0;
}
"""
        emitted = self._run_e2e("issue_190_if_expr_const", source, expected_rc=0)
        self.assertNotIn("(C){", emitted)
        self.assertNotIn("(LIMIT){", emitted)

    def test_dotless_struct_literal_still_rejected_e1005(self) -> None:
        """Dotless struct literal on a real struct type must still fail check with E1005."""
        source = """\
module repro_dotless_struct;

struct Boxed {
    a: i64
}

fn main() -> i32 {
    let a: i64 = 1;
    let b = Boxed { a };
    return b.a as i32;
}
"""
        src_path = self.work / "issue_190_dotless_e1005.fmx"
        src_path.write_text(source, encoding="utf-8")
        chk = _run([str(self.stage1), "check", str(src_path)])
        self.assertNotEqual(chk.returncode, 0)
        self.assertIn("E1005", chk.stdout + chk.stderr)

    def test_inout_method_sugar_fixed_array_to_inout_slice(self) -> None:
        """Issue #190 bug 2: exact repro — `.inout.` method sugar passing fixed array to `inout [T]`."""
        source = """\
module repro_slice;

struct Ctx { n: i64 }

fn ctx_touch(inout c: Ctx, inout buf: [u32], v: u32) -> i64 {
    if buf.len > 0 { buf[0] = v; }
    return c.n + (buf.len as i64);
}

fn main() -> i32 {
    var c = Ctx.{ n: 1 };
    var buf: [u32; 4] = [1u32, 2u32, 3u32, 4u32];
    let r = c.inout.touch(inout buf, 7u32);
    return (r + (buf[0] as i64)) as i32;
}
"""
        # Expected: r = 1 + 4 = 5; buf[0] = 7; total = 12
        emitted = self._run_e2e("issue_190_inout_fixed_array_slice", source, expected_rc=12)
        self.assertIn("ctx_touch(&(c), buf, (size_t)4, 7)", emitted)

    def test_method_sugar_slice_variants_inout_readonly_and_subslice(self) -> None:
        """Issue #190 bug 2 matrix: existing `[T]` slice, read-only `[T]`, subslice, and plain `.method`."""
        source = """\
module repro_slice_matrix;

struct Acc {
    bias: i64
}

fn acc_bump(inout a: Acc, inout dst: [u32], src: [u32], delta: u32) -> i64 {
    if dst.len > 0 && src.len > 0 {
        dst[0] = src[0] + delta;
    }
    a.bias = a.bias + (dst.len as i64) + (src.len as i64);
    return a.bias;
}

fn acc_sum(a: Acc, xs: [u32]) -> i64 {
    var total: i64 = a.bias;
    var i: usize = 0;
    while i < xs.len {
        total = total + (xs[i] as i64);
        i = i + 1;
    }
    return total;
}

fn forward_slices(inout a: Acc, inout dst: [u32], src: [u32]) -> i64 {
    return a.inout.bump(inout dst, src, 5u32);
}

fn main() -> i32 {
    var a = Acc.{ bias: 2 };
    var dst: [u32; 3] = [10u32, 20u32, 30u32];
    let src: [u32; 2] = [3u32, 4u32];

    // 1. Fixed arrays passed to inout [u32] and read-only [u32] via .inout. sugar
    let b1 = a.inout.bump(inout dst, src, 1u32);
    // dst[0] = 3 + 1 = 4, a.bias = 2 + 3 + 2 = 7
    if b1 != 7 || dst[0] != 4u32 { return 1; }

    // 2. Existing [u32] slice parameters forwarded via .inout. sugar
    let b2 = forward_slices(inout a, inout dst, src);
    // dst[0] = 3 + 5 = 8, a.bias = 7 + 3 + 2 = 12
    if b2 != 12 || dst[0] != 8u32 { return 2; }

    // 3. Subslice passed via .inout. sugar
    let b3 = a.inout.bump(inout dst[1..3], src[1..2], 2u32);
    // dst[1] = src[1] + 2 = 6, a.bias = 12 + 2 + 1 = 15
    if b3 != 15 || dst[1] != 6u32 { return 3; }

    // 4. Plain (non-.inout.) method sugar with read-only slice argument
    let s1 = a.sum(dst);
    // 15 + (8 + 6 + 30) = 59
    if s1 != 59 { return 4; }

    return 0;
}
"""
        self._run_e2e("issue_190_slice_matrix", source, expected_rc=0)


if __name__ == "__main__":
    unittest.main()
