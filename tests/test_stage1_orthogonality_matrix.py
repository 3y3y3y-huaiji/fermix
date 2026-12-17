"""End-to-end Stage-1 orthogonality matrix regression tests.

Covers all five Stage-1 feature-composition bug families across check,
C23 emission, strict C23 compilation (`-std=c23 -O2 -Wall -Wextra -Werror`),
and native execution:
1. Type inference on stack closures and generic call returns
2. Generic type arguments containing nested `Simd[T, N]` types
3. `if @cpu_has(Avx2)` expression branches with SIMD capability dispatch
4. `raw(FFI)` blocks used as rvalue expressions and `defer` with nested `match`
5. `if`-expression branches containing `catch` and `var`/`inout` `Simd[T, N]` indexing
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


class Stage1OrthogonalityMatrixTests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    stage1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fermix_ortho_matrix_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = _find_cc()
        cls.stage1 = _resolve_stage1_compiler(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _run_e2e(self, case_name: str, source: str) -> None:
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
                f"-I{RUNTIME_DIR}",
                str(c_path),
                str(RUNTIME_C),
                "-o",
                str(bin_path),
            ]
        )
        self.assertEqual(
            comp.returncode,
            0,
            f"[{case_name}] C23 compile failed (rc={comp.returncode}):\n"
            f"stdout:\n{comp.stdout}\nstderr:\n{comp.stderr}",
        )

        run = _run([str(bin_path)])
        self.assertEqual(
            run.returncode,
            0,
            f"[{case_name}] binary exited non-zero (rc={run.returncode}):\n"
            f"stdout:\n{run.stdout}\nstderr:\n{run.stderr}",
        )

    def test_e1_inferred_stack_closure(self) -> None:
        self._run_e2e(
            "e1_inferred_stack_closure",
            """module e1_inferred_stack_closure;

fn apply(x: i64, cb: fn(i64) -> i64) -> i64 {
    return cb(x);
}

fn main() -> i32 {
    let f = fn(x: i64) -> i64 => x + 1;
    let direct: i64 = f(41);
    let via_cb: i64 = apply(41, f);
    if direct == 42 && via_cb == 42 {
        return 0;
    }
    return 1;
}
""",
        )

    def test_e1_inferred_generic_call_return(self) -> None:
        self._run_e2e(
            "e1_inferred_generic_call_return",
            """module e1_inferred_generic_call_return;

fn id[T](x: T) -> T {
    return x;
}

fn main() -> i32 {
    let v = id.[i64](42);
    if v == 42 {
        return 0;
    }
    return 1;
}
""",
        )

    def test_generic_nested_simd_type_arg(self) -> None:
        self._run_e2e(
            "generic_nested_simd_type_arg",
            """module generic_nested_simd_type_arg;

fn take_first[T](x: T) -> T {
    return x;
}

fn main() -> i32 {
    let a: Simd[i64, 3] = Simd[i64, 3].{ 10, 20, 30 };
    let b: Simd[i64, 3] = take_first.[Simd[i64, 3]](a);
    if b[0] == 10 && b[1] == 20 && b[2] == 30 {
        return 0;
    }
    return 1;
}
""",
        )

    def test_if_else_cpu_has_simd_add(self) -> None:
        self._run_e2e(
            "if_else_cpu_has_simd_add",
            """module if_else_cpu_has_simd_add;

fn vadd(a: Simd[i64, 3], b: Simd[i64, 3]) -> Simd[i64, 3] using (Avx2) {
    return a + b;
}

fn combine(x: Simd[i64, 3], y: Simd[i64, 3]) -> Simd[i64, 3] {
    return if @cpu_has(Avx2) { vadd(x, y) } else { x + y };
}

fn main() -> i32 {
    let x: Simd[i64, 3] = Simd[i64, 3].{ 1, 2, 3 };
    let y: Simd[i64, 3] = Simd[i64, 3].{ 10, 20, 30 };
    let z: Simd[i64, 3] = combine(x, y);
    if z[0] == 11 && z[1] == 22 && z[2] == 33 {
        return 0;
    }
    return 1;
}
""",
        )

    def test_raw_ffi_block_as_rvalue_expr(self) -> None:
        self._run_e2e(
            "raw_ffi_block_as_rvalue_expr",
            """module raw_ffi_block_as_rvalue_expr;

extern "C" fn abs(x: i32) -> i32;

fn compute_abs(v: i32) -> i32 using (FFI) {
    var dst: i32 = 0;
    dst = raw(FFI) { abs(v) };
    return dst;
}

fn main() -> i32 using (FFI) {
    let r: i32 = compute_abs(-42);
    if r == 42 {
        return 0;
    }
    return 1;
}
""",
        )

    def test_defer_nested_match_expr(self) -> None:
        self._run_e2e(
            "defer_nested_match_expr",
            """module defer_nested_match_expr;

enum Tag {
    Small,
    Big(i64),
}

fn apply_on_exit(t: Tag, inout acc: i64) {
    defer {
        acc += match t {
            Tag.Small => 7,
            Tag.Big(n) => n * 2,
        };
    }
    acc += 1;
}

fn main() -> i32 {
    var acc: i64 = 0;
    apply_on_exit(Tag.Small, inout acc);
    apply_on_exit(Tag.Big(10), inout acc);
    if acc == 29 {
        return 0;
    }
    return 1;
}
""",
        )

    def test_if_expr_branch_with_catch(self) -> None:
        self._run_e2e(
            "if_expr_branch_with_catch",
            """module if_expr_branch_with_catch;

fn fast(n: i64) -> i64 ! i32 {
    if n < 0 {
        fail 1;
    }
    return n * 2;
}

fn pick(cond: bool, n: i64) -> i64 {
    return if cond { fast(n) catch _e => -1 } else { 10 };
}

fn main() -> i32 {
    let a: i64 = pick(true, 9);
    let b: i64 = pick(true, -5);
    let c: i64 = pick(false, 9);
    if a == 18 && b == -1 && c == 10 {
        return 0;
    }
    return 1;
}
""",
        )

    def test_var_inout_simd_index_read(self) -> None:
        self._run_e2e(
            "var_inout_simd_index_read",
            """module var_inout_simd_index_read;

fn bump(inout v: Simd[i64, 3]) {
    v = v + Simd[i64, 3].splat(5);
}

fn main() -> i32 {
    var a = Simd[i64, 3].{ 1, 2, 3 };
    bump(inout a);
    if a[0] == 6 && a[1] == 7 && a[2] == 8 {
        return 0;
    }
    return 1;
}
""",
        )


if __name__ == "__main__":
    unittest.main()
