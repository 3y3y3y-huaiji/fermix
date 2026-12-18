"""Regression tests for Stage-1 C23 codegen readability and ISO-C/MSVC hygiene:
1. Zero `__fmx_inout_` parameter prefixes (direct `<name>` / `emit_c_ident` emission).
2. Zero C string literals >= 4,095 bytes in emitted Stage-1 C and clean
   `-Woverlength-strings -Werror=overlength-strings` syntax check.
3. Per-function 0-based `__fmx_try_<N>` numbering invariant to blank lines or
   comments inserted above a function, including multiple and nested `?`/`catch`
   expressions in the same function.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
STAGE1_SRC = ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
INOUT_TEST_SRC = ROOT / "bootstrap" / "stage1" / "tests" / "test_inout_inplace_and_e1008.fmx"
RUNTIME_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_INC = ROOT / "runtime"
CC = os.environ.get("CC", "gcc")


def _resolve_stage1(work: Path) -> Path:
    env_bin = os.environ.get("FERMIX_STAGE1_BIN")
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)

    seed_bin = work / "seed_fermix1"
    subprocess.run(
        [CC, "-std=c23", "-O2", f"-I{RUNTIME_INC}", str(SEED_C), str(RUNTIME_C), "-o", str(seed_bin)],
        cwd=ROOT,
        check=True,
    )
    stage1_c = work / "stage1_cur.c"
    subprocess.run(
        [str(seed_bin), "emit", str(STAGE1_SRC), str(stage1_c)],
        cwd=ROOT,
        check=True,
    )
    stage1_bin = work / "stage1_cur"
    subprocess.run(
        [CC, "-std=c23", "-O2", f"-I{RUNTIME_INC}", str(stage1_c), str(RUNTIME_C), "-o", str(stage1_bin)],
        cwd=ROOT,
        check=True,
    )
    return stage1_bin


def _extract_fn_body(c_src: str, fn_name: str) -> str:
    m = re.search(rf"\b{re.escape(fn_name)}\([^;{{}}]*\)\s*\{{", c_src)
    assert m is not None, f"Function definition {fn_name!r} not found in emitted C"
    start = m.start()
    brace = m.end() - 1
    depth = 0
    for idx in range(brace, len(c_src)):
        ch = c_src[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return c_src[start : idx + 1]
    raise AssertionError(f"Unbalanced braces for {fn_name!r}")


class TestStage1C23CodegenHygiene(unittest.TestCase):
    _tmpdir: tempfile.TemporaryDirectory[str]
    work: Path
    stage1: Path
    stage1_emitted_c: Path
    stage1_emitted_text: str

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="fmx_c23_hygiene_")
        cls.work = Path(cls._tmpdir.name)
        cls.stage1 = _resolve_stage1(cls.work)
        cls.stage1_emitted_c = cls.work / "stage1_emitted.c"
        subprocess.run(
            [str(cls.stage1), "emit", str(STAGE1_SRC), str(cls.stage1_emitted_c)],
            cwd=ROOT,
            check=True,
        )
        cls.stage1_emitted_text = cls.stage1_emitted_c.read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def test_no_fmx_inout_prefix_in_emitted_c(self) -> None:
        self.assertNotIn("__fmx_inout_", self.stage1_emitted_text)

        inout_c = self.work / "inout_audit.c"
        subprocess.run(
            [str(self.stage1), "emit", str(INOUT_TEST_SRC), str(inout_c)],
            cwd=ROOT,
            check=True,
        )
        emitted = inout_c.read_text(encoding="utf-8")
        self.assertNotIn("__fmx_inout_", emitted)
        self.assertIn("RingQueue * FMX_RESTRICT q", emitted)
        self.assertIn("q->head = head;", emitted)
        self.assertIn("(*x) = fmx_wrap_add_i64((*x), delta);", emitted)

    def test_inout_c_keyword_param_name_escaped_cleanly(self) -> None:
        kw_fmx = self.work / "inout_kw.fmx"
        kw_fmx.write_text(
            """\
module inout_kw;

fn bump(inout default: i64, delta: i64) {
    default = default + delta;
}

fn main() -> i32 {
    var v: i64 = 10;
    bump(inout v, 32);
    if v != 42 { return 1; }
    return 0;
}
""",
            encoding="utf-8",
        )
        kw_c = self.work / "inout_kw.c"
        kw_bin = self.work / "inout_kw_bin"
        subprocess.run([str(self.stage1), "emit", str(kw_fmx), str(kw_c)], cwd=ROOT, check=True)
        emitted = kw_c.read_text(encoding="utf-8")
        self.assertNotIn("__fmx_inout_", emitted)
        self.assertIn("int64_t * FMX_RESTRICT _fmx_default", emitted)
        subprocess.run(
            [CC, "-std=c23", "-Wall", "-Wextra", "-Werror", str(kw_c), "-o", str(kw_bin)],
            cwd=ROOT,
            check=True,
        )
        subprocess.run([str(kw_bin)], cwd=ROOT, check=True)

    def test_no_overlength_string_literals_in_stage1_c(self) -> None:
        overlength: list[tuple[int, str]] = []
        for match in re.finditer(r'"(?:\\.|[^"\\])*"', self.stage1_emitted_text):
            lit = match.group(0)
            if len(lit) >= 4095:
                overlength.append((len(lit), lit[:80]))
        self.assertEqual(
            overlength,
            [],
            f"Found C string literals >= 4095 bytes: {overlength}",
        )
        res = subprocess.run(
            [
                CC,
                "-std=c23",
                "-Woverlength-strings",
                "-Werror=overlength-strings",
                "-fsyntax-only",
                f"-I{RUNTIME_INC}",
                str(self.stage1_emitted_c),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            res.returncode,
            0,
            f"gcc -Woverlength-strings failed:\n{res.stderr}",
        )

    def test_per_function_zero_based_try_ids_invariant_to_leading_lines(self) -> None:
        base_body = """\
module try_hygiene;

fn check_pos(x: i64) -> i64 ! i32 {
    if x < 0 { fail 1; }
    return x;
}

fn check_unit(x: i64) -> () ! i32 {
    if x == 0 { fail 2; }
    return ();
}

fn first_fn(a: i64, b: i64) -> i64 ! i32 {
    let x: i64 = check_pos(a)?;
    check_unit(b)?;
    var y: i64 = 0;
    y = check_pos(b)?;
    return check_pos(x + y)?;
}

fn second_fn(a: i64, b: i64) -> i64 ! i32 {
    let u: i64 = check_pos(a) catch e => {
        let fallback: i64 = check_pos(b) catch _ => 7;
        fallback + (e as i64)
    };
    return check_pos(u)?;
}

fn main() -> i32 {
    let r1: i64 = first_fn(10, 20) catch -1;
    let r2: i64 = second_fn(-5, 3) catch -1;
    if r1 != 30 { return 1; }
    if r2 != 4 { return 2; }
    return 0;
}
"""
        shifted_body = base_body.replace(
            "fn second_fn(",
            ("// padding comment line\n\n" * 15) + "fn second_fn(",
        )

        f1 = self.work / "try_base.fmx"
        f2 = self.work / "try_shifted.fmx"
        c1 = self.work / "try_base.c"
        c2 = self.work / "try_shifted.c"
        f1.write_text(base_body, encoding="utf-8")
        f2.write_text(shifted_body, encoding="utf-8")

        subprocess.run([str(self.stage1), "emit", str(f1), str(c1)], cwd=ROOT, check=True)
        subprocess.run([str(self.stage1), "emit", str(f2), str(c2)], cwd=ROOT, check=True)

        text1 = c1.read_text(encoding="utf-8")
        text2 = c2.read_text(encoding="utf-8")

        first_fn_1 = _extract_fn_body(text1, "first_fn")
        second_fn_1 = _extract_fn_body(text1, "second_fn")
        second_fn_2 = _extract_fn_body(text2, "second_fn")

        first_decls = re.findall(r"auto __fmx_try_(\d+)\b", first_fn_1)
        second_decls_1 = re.findall(r"auto __fmx_try_(\d+)\b", second_fn_1)
        second_decls_2 = re.findall(r"auto __fmx_try_(\d+)\b", second_fn_2)

        self.assertEqual(first_decls, ["0", "1", "2", "3"])
        self.assertEqual(second_decls_1, ["0", "1", "2"])
        self.assertEqual(second_decls_2, second_decls_1)
        self.assertEqual(second_fn_1, second_fn_2)

        # Verify generated C compiles cleanly and runs with expected results
        try_bin = self.work / "try_base_bin"
        subprocess.run(
            [CC, "-std=c23", "-Wall", "-Wextra", "-Werror", str(c1), "-o", str(try_bin)],
            cwd=ROOT,
            check=True,
        )
        subprocess.run([str(try_bin)], cwd=ROOT, check=True)


if __name__ == "__main__":
    unittest.main()
