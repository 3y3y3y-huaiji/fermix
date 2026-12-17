"""End-to-end Stage-1 tests for `dyn Interface` 2-word fat pointers (`#98b`, Wave 2a).

Validates across `fermix1 check`, C23 `emit`, GCC 15 (`-std=c23 -Wall -Wextra -Werror
-fsanitize=address,undefined`), and native execution:
1. Two concrete structs implementing the same `interface`, coerced to `dyn Interface`
   both as function parameters and as local bindings, dispatched polymorphically.
2. Emitted C23 contains the 40-byte `"FMX1"` `FmxPwtHeader`, `FmxPwt_<Iface>`,
   `FmxDyn_<Iface>` 2-word fat-pointer struct with static size assertion, and runs
   cleanly under ASan + UBSan.
3. Non-dyn-compatible interfaces (generic method, missing `self`, `Self` return)
   used as `dyn Interface` are rejected with diagnostic `E1011`.
4. Capability bound mismatch on an `impl` method for a `dyn`-dispatched interface
   is rejected with diagnostic `E2001`.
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


def _run(cmd: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=ROOT,
        env=env,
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
            "-I",
            str(RUNTIME_DIR),
            str(SEED_C),
            str(RUNTIME_C),
            "-o",
            str(out),
        ]
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Failed to compile bootstrap seed compiler:\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        )
    return out


class Stage1DynInterfaceTests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fmx_stage1_dyn_iface_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = _find_cc()
        cls.fermix1 = _resolve_stage1_compiler(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _check(self, name: str, source: str) -> subprocess.CompletedProcess[str]:
        fmx = self.work / f"{name}.fmx"
        fmx.write_text(source, encoding="utf-8")
        return _run([str(self.fermix1), "check", str(fmx)])

    def _compile_emit_run(self, name: str, source: str) -> tuple[str, subprocess.CompletedProcess[str]]:
        fmx = self.work / f"{name}.fmx"
        c_file = self.work / f"{name}.c"
        exe = ".exe" if os.name == "nt" else ""
        bin_file = self.work / f"{name}{exe}"
        fmx.write_text(source, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", str(fmx)])
        self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stdout}\n{chk.stderr}")

        em = _run([str(self.fermix1), "emit", str(fmx), str(c_file)])
        self.assertEqual(em.returncode, 0, f"emit failed:\n{em.stdout}\n{em.stderr}")
        c_text = c_file.read_text(encoding="utf-8")

        cc_res = _run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fsanitize=address,undefined",
                str(c_file),
                "-o",
                str(bin_file),
            ]
        )
        self.assertEqual(cc_res.returncode, 0, f"C23 compile failed:\n{cc_res.stdout}\n{cc_res.stderr}")

        env = os.environ.copy()
        env["ASAN_OPTIONS"] = "detect_leaks=1"
        run_res = _run([str(bin_file)], env=env)
        return c_text, run_res

    def test_dyn_interface_polymorphic_dispatch_and_pwt_header(self) -> None:
        src = """interface Calc {
    fn apply(self: Self, x: i64) -> i64;
}

struct Adder {
    bias: i64,
}

impl Calc for Adder {
    fn apply(self: Adder, x: i64) -> i64 {
        return x + self.bias;
    }
}

struct Scaler {
    factor: i64,
}

impl Calc for Scaler {
    fn apply(self: Scaler, x: i64) -> i64 {
        return x * self.factor;
    }
}

fn eval_dyn(c: dyn Calc, x: i64) -> i64 {
    return c.apply(x);
}

fn main() -> i32 {
    let a: Adder = Adder.{ bias: 10 };
    let s: Scaler = Scaler.{ factor: 3 };
    let r1: i64 = eval_dyn(a, 5);
    let r2: i64 = eval_dyn(s, 7);
    let da: dyn Calc = a;
    let ds: dyn Calc = s;
    let r3: i64 = da.apply(2);
    let r4: i64 = ds.apply(4);
    if r1 == 15 && r2 == 21 && r3 == 12 && r4 == 12 {
        return 0;
    }
    return 1;
}
"""
        c_text, run_res = self._compile_emit_run("dyn_calc", src)
        self.assertEqual(run_res.returncode, 0, f"binary failed:\n{run_res.stdout}\n{run_res.stderr}")
        self.assertIn("FERMIX_PWT_MAGIC", c_text)
        self.assertIn("0x464D5831", c_text)
        self.assertIn("FmxPwtHeader", c_text)
        self.assertIn("typedef struct FmxPwt_", c_text)
        self.assertIn("FmxPwt_Calc;", c_text)
        self.assertIn("typedef struct FmxDyn_Calc", c_text)
        self.assertIn("sizeof(FmxDyn_Calc) == 2 * sizeof(void *)", c_text)
        self.assertIn("fmx_pwt_call_", c_text)
        self.assertIn("_Calc_apply", c_text)

    def test_e1011_generic_method_not_dyn_compatible(self) -> None:
        src = """interface BadGeneric {
    fn map[T](self: Self, x: T) -> i64;
}

fn use_bad(b: dyn BadGeneric) -> i64 {
    return 0;
}

fn main() -> i32 {
    return 0;
}
"""
        res = self._check("e1011_generic", src)
        self.assertNotEqual(res.returncode, 0, "expected E1011 failure for generic method")
        self.assertIn("E1011", res.stdout + res.stderr)

    def test_e1011_missing_self_not_dyn_compatible(self) -> None:
        src = """interface BadNoSelf {
    fn make(x: i64) -> i64;
}

fn use_bad(b: dyn BadNoSelf) -> i64 {
    return 0;
}

fn main() -> i32 {
    return 0;
}
"""
        res = self._check("e1011_noself", src)
        self.assertNotEqual(res.returncode, 0, "expected E1011 failure for missing self")
        self.assertIn("E1011", res.stdout + res.stderr)

    def test_e1011_self_return_not_dyn_compatible(self) -> None:
        src = """interface BadSelfRet {
    fn clone_me(self: Self) -> Self;
}

fn use_bad(b: dyn BadSelfRet) -> i64 {
    return 0;
}

fn main() -> i32 {
    return 0;
}
"""
        res = self._check("e1011_selfret", src)
        self.assertNotEqual(res.returncode, 0, "expected E1011 failure for Self return")
        self.assertIn("E1011", res.stdout + res.stderr)

    def test_e2001_impl_exceeds_iface_capabilities(self) -> None:
        src = """interface Pure {
    fn compute(self: Self, x: i64) -> i64;
}

struct Worker {
    v: i64,
}

impl Pure for Worker {
    fn compute(self: Worker, x: i64) -> i64 using (IO) {
        return x + self.v;
    }
}

fn call_it(p: dyn Pure, x: i64) -> i64 {
    return p.compute(x);
}

fn main() -> i32 {
    let w: Worker = Worker.{ v: 1 };
    let r: i64 = call_it(w, 2);
    if r == 3 { return 0; }
    return 1;
}
"""
        res = self._check("e2001_cap", src)
        self.assertNotEqual(res.returncode, 0, "expected E2001 failure for capability mismatch")
        self.assertIn("E2001", res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
