"""End-to-end Stage-1 tests for `sink fn` escaping owned closures (`#98b`, Wave 2b).

Validates across `fermix1 check`, C23 `emit`, GCC 15 (`-std=c23 -Wall -Wextra -Werror
-fsanitize=address,undefined`), and native execution:
1. Escaping `sink [a, b] fn(...)` closure returned from a factory function, outliving
   its factory stack frame, invoked multiple times cleanly.
2. Emitted C23 contains the 2-word `FmxOwnedClosure` fat pointer, `FmxClosureVTable`,
   static size assertion, concrete env struct, and deterministic LIFO `drop` hook.
3. Strict LIFO drop order of multiple owned `Drop` captures (second before first) and
   idempotent double-drop guard under ASan + UBSan with leak detection enabled.
4. Zero-capture escaping `sink fn(...)` closure works with zero heap allocation.
5. Negative diagnostics:
   - `E1002`: use of a variable after it was moved into an escaping `sink fn` closure.
   - `E1004`: escaping a non-escaping stack closure via `return`.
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


def _asan_env() -> dict[str, str]:
    env = os.environ.copy()
    existing = env.get("ASAN_OPTIONS", "")
    if "detect_leaks" not in existing:
        env["ASAN_OPTIONS"] = (existing + ":detect_leaks=1").lstrip(":")
    return env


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


class Stage1EscapingClosuresTests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fmx_stage1_owned_cl_")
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

    def _compile_emit_run(
        self, name: str, source: str, extra_c_harness: str | None = None
    ) -> tuple[str, subprocess.CompletedProcess[str]]:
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
        if extra_c_harness:
            c_text = c_text + "\n" + extra_c_harness
            c_file.write_text(c_text, encoding="utf-8")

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
        self.assertEqual(
            cc_res.returncode,
            0,
            f"C23 compile failed:\nstdout:\n{cc_res.stdout}\nstderr:\n{cc_res.stderr}\n--- C ---\n{c_text}",
        )

        run_res = _run([str(bin_file)], env=_asan_env())
        self.assertEqual(
            run_res.returncode,
            0,
            f"executable failed ({run_res.returncode}):\nstdout:\n{run_res.stdout}\nstderr:\n{run_res.stderr}",
        )
        return c_text, run_res

    def test_escaping_owned_closure_factory_and_lifo_drop(self) -> None:
        src = """module test_owned_cl;

struct Token {
    tag: i64,
    val: i64,
}

impl Drop for Token {
    fn drop(sink self: Token) using (IO) {
        @print("drop:");
        @print(self.tag);
        @print(";");
    }
}

fn make_adder(scale: i64) -> sink fn(i64) -> i64 using (IO, Alloc) {
    let first: Token = Token.{ tag: 101, val: 10 };
    let second: Token = Token.{ tag: 202, val: 20 };
    return sink [first, second, scale] fn(x: i64) -> i64 {
        return (first.val + second.val + x) * scale;
    };
}

fn run_once() -> i64 using (IO) {
    let f: sink fn(i64) -> i64 = make_adder(3);
    let r1: i64 = f(5);
    let r2: i64 = f(10);
    return r1 + r2;
}

fn main() -> i64 using (IO) {
    let total: i64 = run_once();
    @assert(total == (35 * 3 + 40 * 3));
    @print("total:");
    @print(total);
    return 0;
}
"""
        c_text, run_res = self._compile_emit_run("owned_cl_lifo", src)
        self.assertIn("typedef struct FmxClosureVTable", c_text)
        self.assertIn("typedef struct FmxOwnedClosure", c_text)
        self.assertIn("sizeof(FmxOwnedClosure) == 2 * sizeof(void *)", c_text)
        self.assertIn("__fmx_ocl_drop(&f);", c_text)
        self.assertIn("__fmx_cl_drop_", c_text)
        self.assertIn("_fmx_heap_backed", c_text)
        # Strict LIFO order: second (202) MUST be dropped before first (101)
        self.assertIn("drop:202;drop:101;", run_res.stdout.replace("\n", "").replace(" ", ""))
        self.assertIn("total:225", run_res.stdout.replace("\n", "").replace(" ", ""))

    def test_escaping_closure_double_drop_idempotent_under_asan(self) -> None:
        src = """module test_double_drop;

struct Item {
    id: i64,
}

impl Drop for Item {
    fn drop(sink self: Item) using (IO) {
        @print("D");
        @print(self.id);
    }
}

fn make_cl(a: i64) -> sink fn(i64) -> i64 using (IO, Alloc) {
    let item: Item = Item.{ id: a };
    return sink [item] fn(x: i64) -> i64 {
        return item.id + x;
    };
}

fn main() -> i64 {
    return 0;
}
"""
        # Verify generated __fmx_ocl_drop is idempotent when invoked twice directly
        fmx = self.work / "double_drop.fmx"
        c_file = self.work / "double_drop.c"
        bin_file = self.work / "double_drop"
        fmx.write_text(src, encoding="utf-8")
        chk = _run([str(self.fermix1), "check", str(fmx)])
        self.assertEqual(chk.returncode, 0, f"{chk.stdout}\n{chk.stderr}")
        em = _run([str(self.fermix1), "emit", str(fmx), str(c_file)])
        self.assertEqual(em.returncode, 0, f"{em.stdout}\n{em.stderr}")
        c_text = c_file.read_text(encoding="utf-8")
        # Append a C driver calling make_cl, invoking twice, and calling __fmx_ocl_drop twice
        harness = """
int fmx_double_drop_check(void) {
    FmxOwnedClosure c = make_cl(42);
    int64_t v = ((int64_t (*)(void *, int64_t))c.vtable->call)(c.env, 8);
    if (v != 50) return 1;
    __fmx_ocl_drop(&c);
    __fmx_ocl_drop(&c);
    if (c.env != NULL) return 2;
    return 0;
}
"""
        c_text = c_text.replace("return 0;\n}", "return fmx_double_drop_check();\n}", 1)
        c_text = c_text.replace("int main(int argc, char **argv)", harness + "\nint main(int argc, char **argv)", 1)
        c_file.write_text(c_text, encoding="utf-8")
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
        self.assertEqual(cc_res.returncode, 0, f"{cc_res.stdout}\n{cc_res.stderr}")
        run_res = _run([str(bin_file)], env=_asan_env())
        self.assertEqual(run_res.returncode, 0, f"{run_res.stdout}\n{run_res.stderr}")
        # Dropped exactly ONCE even though __fmx_ocl_drop was called twice
        self.assertEqual(run_res.stdout.replace("\n", "").replace(" ", ""), "D42")

    def test_zero_capture_escaping_closure_no_malloc(self) -> None:
        src = """module test_zero_cap;

fn make_inc() -> sink fn(i64) -> i64 {
    return sink fn(x: i64) -> i64 {
        return x + 1;
    };
}

fn main() -> i64 {
    let f: sink fn(i64) -> i64 = make_inc();
    @assert(f(41) == 42);
    @assert(f(99) == 100);
    return 0;
}
"""
        c_text, _ = self._compile_emit_run("zero_cap_owned_cl", src)
        self.assertIn("FmxOwnedClosure", c_text)
        self.assertNotIn("malloc(", c_text)

    def test_e1002_use_after_sink_capture_rejected(self) -> None:
        src = """module test_e1002_cl;

struct Res {
    v: i64,
}

fn bad() -> i64 using (Alloc) {
    let r: Res = Res.{ v: 7 };
    let f: sink fn(i64) -> i64 = sink [r] fn(x: i64) -> i64 {
        return r.v + x;
    };
    return r.v + f(1);
}
"""
        res = self._check("neg_e1002_cl", src)
        self.assertNotEqual(res.returncode, 0, "Expected E1002 rejection for use-after-sink capture")
        self.assertIn("E1002", res.stdout + res.stderr)

    def test_e1004_escaping_stack_closure_rejected(self) -> None:
        src = """module test_e1004_cl;

fn bad(k: i64) -> fn(i64) -> i64 {
    return fn(x: i64) -> i64 => x + k;
}
"""
        res = self._check("neg_e1004_cl", src)
        self.assertNotEqual(res.returncode, 0, "Expected E1004 rejection for escaping stack closure")
        self.assertIn("E1004", res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
