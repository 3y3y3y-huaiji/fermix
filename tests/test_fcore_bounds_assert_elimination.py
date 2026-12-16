"""Regression tests for F-Core IR CORE_ASSERT[bounds] elimination."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "bootstrap" / "seed" / "fermix1.c"
STD_C = ROOT / "crates" / "fermix-std" / "runtime" / "fermix_std.c"
STD_INC = ROOT / "crates" / "fermix-std" / "runtime"


def _find_cc() -> str:
    for candidate in ("gcc", "clang", "cc"):
        found = shutil.which(candidate)
        if found:
            return found
    raise RuntimeError("No C compiler found on PATH")


def _extract_eliminated_asserts(core_ir: str) -> int:
    m = re.search(r"eliminated_asserts=(\d+)", core_ir)
    if not m:
        raise AssertionError(f"Missing eliminated_asserts stat in F-Core IR:\n{core_ir[:400]}")
    return int(m.group(1))


class FCoreBoundsAssertEliminationTests(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    _compiler: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fcore_bce_test_")
        prebuilt = os.environ.get("FERMIX_STAGE1_BIN")
        if prebuilt and Path(prebuilt).is_file():
            cls._compiler = Path(prebuilt).resolve()
            return
        work = Path(cls._tmp.name)
        exe = ".exe" if os.name == "nt" else ""
        cls._compiler = work / f"fermix_stage1{exe}"
        cc = _find_cc()
        subprocess.run(
            [
                cc,
                "-std=c23",
                "-O1",
                str(SEED),
                str(STD_C),
                f"-I{STD_INC}",
                "-o",
                str(cls._compiler),
            ],
            cwd=ROOT,
            check=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _emit_core(self, src_path: Path, no_opt: bool = False) -> str:
        with tempfile.TemporaryDirectory(prefix="fcore_emit_") as td:
            out = Path(td) / "out.fcore"
            cmd = [str(self._compiler), "emit-core"]
            if no_opt:
                cmd.append("--no-opt")
            cmd.extend([str(src_path), str(out)])
            subprocess.run(cmd, cwd=ROOT, check=True)
            return out.read_text(encoding="utf-8")

    def _emit_core_inline(self, code: str, no_opt: bool = False) -> str:
        with tempfile.TemporaryDirectory(prefix="fcore_inline_") as td:
            src = Path(td) / "snippet.fmx"
            src.write_text(code, encoding="utf-8")
            return self._emit_core(src, no_opt=no_opt)

    def test_ring_buffer_demo_eliminates_all_five_bounds_asserts(self) -> None:
        demo = ROOT / "examples" / "verify_demos" / "ring_buffer.fmx"
        raw_ir = self._emit_core(demo, no_opt=True)
        opt_ir_1 = self._emit_core(demo, no_opt=False)
        opt_ir_2 = self._emit_core(demo, no_opt=False)

        # Determinism check
        self.assertEqual(opt_ir_1, opt_ir_2)

        # Pre-opt has 5 bounds asserts (1 bitmask in ring_drain_checksum + 4 fixed-array in ring_buffer_self_test)
        self.assertEqual(raw_ir.count("CORE_ASSERT[bounds,unknown]"), 5)
        self.assertEqual(_extract_eliminated_asserts(raw_ir), 0)

        # Post-opt eliminates all 5 proven bounds asserts
        self.assertEqual(opt_ir_1.count("CORE_ASSERT[bounds,unknown]"), 0)
        self.assertEqual(_extract_eliminated_asserts(opt_ir_1), 5)

    def test_positive_bitmask_min_len_and_fixed_array_intervals(self) -> None:
        code = """module pos_bce;

fn bitmask_slice(buf: [u8], head: u64, i: u64) -> u8 where requires(buf.len >= 256) {
    let slot: u64 = @wrap_add.[u64](head, i) & 255;
    let a: u8 = buf[slot];
    let b: u8 = buf[(head + i) & 15];
    return a + b;
}

fn fixed_array_param(arr: [u8; 16], x: u64) -> u8 {
    let c0: u8 = arr[0];
    let c15: u8 = arr[15];
    let m: u8 = arr[x & 15];
    let shifted: u64 = (x & 7) + 1;
    let sub_ok: u8 = arr[shifted - 1];
    return c0 + c15 + m + sub_ok;
}

fn loop_and_branch_guards(buf: [u8], n: u64) -> u64 where requires(buf.len >= 16) {
    var acc: u64 = 0;
    var i: u64 = 0;
    while i < 16 {
        acc = acc + (buf[i] as u64);
        i = i + 1;
    }
    if n < buf.len {
        acc = acc + (buf[n] as u64);
    }
    return acc;
}
"""
        raw_ir = self._emit_core_inline(code, no_opt=True)
        opt_ir = self._emit_core_inline(code, no_opt=False)

        self.assertEqual(raw_ir.count("CORE_ASSERT[bounds,unknown]"), 8)
        self.assertEqual(opt_ir.count("CORE_ASSERT[bounds,unknown]"), 0)
        self.assertEqual(_extract_eliminated_asserts(opt_ir), 8)

    def test_negative_soundness_never_eliminates_unsafe_or_unknown_bounds(self) -> None:
        code = """module neg_bce;

struct Holder {
    arr: [u8],
}

fn oob_and_negative_const() -> u8 {
    var ring: [u8; 256] = [0; 256];
    let a: u8 = ring[256];
    let b: u8 = ring[-1];
    return a + b;
}

fn wide_bitmask_and_unbounded(buf: [u8], idx: u64, sidx: i64) -> u8 where requires(buf.len >= 128) {
    let a: u8 = buf[idx & 255];
    let b: u8 = buf[idx];
    let c: u8 = buf[sidx];
    return a + b + c;
}

fn unsafe_subtraction(arr: [u8; 256], x: u64) -> u8 {
    let m: u64 = x & 15;
    let a: u8 = arr[m - 1];
    let b: u8 = arr[x - 1];
    return a + b;
}

fn mutated_after_loop_guard(arr: [u8; 16]) -> u8 {
    var i: u64 = 0;
    var acc: u8 = 0;
    while i < 16 {
        i = i + 1;
        acc = acc + arr[i];
    }
    return acc;
}

fn struct_field_name_collision(h: Holder) -> u8 {
    var arr: [u8; 256] = [0; 256];
    return h.arr[0];
}
"""
        raw_ir = self._emit_core_inline(code, no_opt=True)
        opt_ir = self._emit_core_inline(code, no_opt=False)

        # Every single one of the 9 indexing sites is unsafe or unprovable -> ZERO eliminations!
        self.assertEqual(raw_ir.count("CORE_ASSERT[bounds,unknown]"), 9)
        self.assertEqual(opt_ir.count("CORE_ASSERT[bounds,unknown]"), 9)
        self.assertEqual(_extract_eliminated_asserts(opt_ir), 0)


if __name__ == "__main__":
    unittest.main()
