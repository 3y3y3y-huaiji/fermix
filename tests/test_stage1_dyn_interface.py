"""End-to-end Stage-1 tests for `dyn Interface` 2-word fat pointers and `"FMX1"` PWT headers."""

from __future__ import annotations

import subprocess
import unittest

try:
    from tests._stage1_harness import Stage1TestCase, run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase, run_cmd as _run


class Stage1DynInterfaceTests(Stage1TestCase):
    work_prefix = "fmx_stage1_dyn_iface_"

    def _check(self, name: str, source: str) -> subprocess.CompletedProcess[str]:
        return self.check_fmx(name, source)

    def _compile_emit_run(self, name: str, source: str) -> tuple[str, subprocess.CompletedProcess[str]]:
        return self.check_emit_compile_run(
            name,
            source,
            link_runtime=False,
            sanitize="address,undefined",
        )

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
