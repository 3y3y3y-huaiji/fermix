"""End-to-end Stage-1 Track #98a regression tests: pure math operator overloading & SIMD ergonomics.

Locks down the behaviors introduced in PR #185 (`#98a`) across `fermix1 check`,
C23 emission, strict C23 compilation (`-std=c23 -O2 -Wall -Wextra -Werror`),
and native execution:
1. Inherent `impl` pure math operator overloads (`add`, `sub`, `mul`, `eq`, `neg`)
2. Trait `impl` symbolic operator overload (`fn +`)
3. Negative purity & value-type contract guards (`E1006` on `using(...)`, `inout`, `resilient`)
4. `Simd[T, N]` `reduce_add`, scalar broadcast multiply (`v * s`), and `.splat(...)`
5. 32-byte SIMD C23 macro split (`#if defined(__AVX__)` for floats vs `#if defined(__AVX2__)` for ints)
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


class Stage1OperatorOverloadAndSimdErgonomicsTests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    compiler: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fmx_98a_regression_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = _find_cc()
        cls.compiler = _resolve_stage1_compiler(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _check_emit_compile_run(self, name: str, source: str) -> str:
        src_path = self.work / f"{name}.fmx"
        c_path = self.work / f"{name}.c"
        exe = ".exe" if os.name == "nt" else ""
        bin_path = self.work / f"{name}{exe}"
        src_path.write_text(source, encoding="utf-8")

        chk = _run([str(self.compiler), "check", str(src_path)])
        self.assertEqual(
            chk.returncode,
            0,
            f"[{name}] fermix1 check failed:\nstdout:\n{chk.stdout}\nstderr:\n{chk.stderr}",
        )

        em = _run([str(self.compiler), "emit", str(src_path), str(c_path)])
        self.assertEqual(
            em.returncode,
            0,
            f"[{name}] fermix1 emit failed:\nstdout:\n{em.stdout}\nstderr:\n{em.stderr}",
        )

        cc_res = _run(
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
            cc_res.returncode,
            0,
            f"[{name}] C23 compile failed:\nstdout:\n{cc_res.stdout}\nstderr:\n{cc_res.stderr}",
        )

        run_res = _run([str(bin_path)])
        self.assertEqual(
            run_res.returncode,
            0,
            f"[{name}] executable returned {run_res.returncode}:\nstdout:\n{run_res.stdout}\nstderr:\n{run_res.stderr}",
        )
        return c_path.read_text(encoding="utf-8")

    def _expect_check_error(self, name: str, source: str, expected_code: str) -> None:
        src_path = self.work / f"{name}.fmx"
        src_path.write_text(source, encoding="utf-8")
        chk = _run([str(self.compiler), "check", str(src_path)])
        combined = chk.stdout + "\n" + chk.stderr
        self.assertNotEqual(chk.returncode, 0, f"[{name}] expected check failure, got 0")
        self.assertIn(expected_code, combined, f"[{name}] expected {expected_code} in:\n{combined}")

    def test_pure_math_operator_overloading_inherent_impl(self) -> None:
        src = """
struct Vec2 {
    x: i64,
    y: i64,
}

impl Vec2 {
    fn add(self: Vec2, rhs: Vec2) -> Vec2 {
        return Vec2.{ x: self.x + rhs.x, y: self.y + rhs.y };
    }

    fn sub(self: Vec2, rhs: Vec2) -> Vec2 {
        return Vec2.{ x: self.x - rhs.x, y: self.y - rhs.y };
    }

    fn mul(self: Vec2, rhs: Vec2) -> Vec2 {
        return Vec2.{ x: self.x * rhs.x, y: self.y * rhs.y };
    }

    fn neg(self: Vec2) -> Vec2 {
        return Vec2.{ x: -self.x, y: -self.y };
    }

    fn eq(self: Vec2, rhs: Vec2) -> bool {
        return self.x == rhs.x && self.y == rhs.y;
    }
}

fn main() -> i32 {
    let a: Vec2 = Vec2.{ x: 3, y: 4 };
    let b: Vec2 = Vec2.{ x: 1, y: 2 };
    let s: Vec2 = a + b;
    let d: Vec2 = a - b;
    let p: Vec2 = a * b;
    let n: Vec2 = -b;
    let expected: Vec2 = Vec2.{ x: 4, y: 6 };
    if !(s == expected) { return 1; }
    if d.x != 2 || d.y != 2 { return 2; }
    if p.x != 3 || p.y != 8 { return 3; }
    if n.x != -1 || n.y != -2 { return 4; }
    return 0;
}
"""
        self._check_emit_compile_run("op_overload_inherent", src)

    def test_pure_math_operator_overloading_trait_symbol(self) -> None:
        src = """
trait Add {
    fn +(self: Self, rhs: Self) -> Self;
}

struct Complex {
    re: i64,
    im: i64,
}

impl Add for Complex {
    fn +(self: Complex, rhs: Complex) -> Complex {
        return Complex.{ re: self.re + rhs.re, im: self.im + rhs.im };
    }
}

fn main() -> i32 {
    let a: Complex = Complex.{ re: 5, im: -2 };
    let b: Complex = Complex.{ re: 7, im: 9 };
    let c: Complex = a + b;
    if c.re != 12 || c.im != 7 { return 1; }
    return 0;
}
"""
        self._check_emit_compile_run("op_overload_trait_symbol", src)

    def test_operator_overload_negative_purity_and_resilient_guards(self) -> None:
        impure_using = """
struct V { x: i64 }
impl V {
    fn add(self: V, rhs: V) -> V using (FFI) {
        return V.{ x: self.x + rhs.x };
    }
}
fn main() -> i32 { return 0; }
"""
        self._expect_check_error("op_neg_using", impure_using, "E1006")

        inout_param = """
struct V { x: i64 }
impl V {
    fn add(inout self: V, rhs: V) -> V {
        return V.{ x: self.x + rhs.x };
    }
}
fn main() -> i32 { return 0; }
"""
        self._expect_check_error("op_neg_inout", inout_param, "E1006")

        resilient_target = """
resilient struct R { x: i64 }
impl R {
    fn add(self: R, rhs: R) -> R {
        return R.{ x: self.x + rhs.x };
    }
}
fn main() -> i32 { return 0; }
"""
        self._expect_check_error("op_neg_resilient", resilient_target, "E1006")

    def test_simd_reduce_add_and_scalar_broadcast_mul(self) -> None:
        src = """
fn main() -> i32 {
    let vi: Simd[i64, 5] = Simd[i64, 5].{ 1, 2, 3, 4, 5 };
    let scaled_i: Simd[i64, 5] = vi * 3;
    let sum_i: i64 = scaled_i.reduce_add();
    if sum_i != 45 { return 1; }

    let vf: Simd[f32, 5] = Simd[f32, 5].splat(2.0);
    let gain: f32 = 1.5;
    let scaled_f: Simd[f32, 5] = vf * gain;
    let sum_f: f32 = scaled_f.reduce_add();
    if sum_f < 14.9 || sum_f > 15.1 { return 2; }
    return 0;
}
"""
        self._check_emit_compile_run("simd_reduce_add_broadcast", src)

    def test_simd_32b_avx_vs_avx2_macro_split(self) -> None:
        src = """
fn main() -> i32 {
    let a_f: Simd[f32, 8] = Simd[f32, 8].splat(1.0);
    let b_f: Simd[f32, 8] = Simd[f32, 8].splat(2.0);
    let c_f: Simd[f32, 8] = a_f + b_f;
    if c_f.reduce_add() < 23.9 || c_f.reduce_add() > 24.1 { return 1; }

    let a_i: Simd[i32, 8] = Simd[i32, 8].splat(3);
    let b_i: Simd[i32, 8] = Simd[i32, 8].splat(4);
    let c_i: Simd[i32, 8] = a_i + b_i;
    if c_i.reduce_add() != 56 { return 2; }
    return 0;
}
"""
        c_text = self._check_emit_compile_run("simd_32b_avx_split", src)
        self.assertIn("#if defined(__AVX__)", c_text)
        self.assertIn("#if defined(__AVX2__)", c_text)


if __name__ == "__main__":
    unittest.main()
