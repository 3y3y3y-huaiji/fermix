"""End-to-end tests for Stage-1 --profile=library / --trap=hook (issue #200)."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_INC = ROOT / "runtime"
CC = os.environ.get("CC", "gcc")


def _build_fermix1(work: Path) -> Path:
    out = work / "fermix1"
    subprocess.run(
        [CC, "-std=c23", "-O2", f"-I{RUNTIME_INC}", str(SEED_C), str(RUNTIME_C), "-o", str(out)],
        check=True,
    )
    return out


class TestStage1LibraryTrapHook(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="fmx_trap_hook_")
        cls.work = Path(cls._tmpdir.name)
        cls.fermix1 = _build_fermix1(cls.work)

        cls.sample_fmx = cls.work / "lib_sample.fmx"
        cls.sample_fmx.write_text(
            """\
pub fn get_elem(arr: [i64; 3], idx: i64) -> i64 {
    return arr[idx];
}

pub fn check_pos(x: i64) -> i64 {
    @assert(x > 0, "must be positive");
    return x;
}
""",
            encoding="utf-8",
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def _emit(self, flags: list[str], out_name: str) -> Path:
        out_c = self.work / out_name
        subprocess.run(
            [str(self.fermix1), "emit", *flags, str(self.sample_fmx), str(out_c)],
            check=True,
        )
        return out_c

    def test_emitted_c_is_zero_stdio_and_flags_match(self) -> None:
        c_profile = self._emit(["--profile=library"], "lib_profile.c").read_text(encoding="utf-8")
        c_hook = self._emit(["--trap=hook"], "lib_hook.c").read_text(encoding="utf-8")
        self.assertEqual(c_profile, c_hook)

        self.assertNotIn("#include <stdio.h>", c_profile)
        self.assertNotIn("fprintf", c_profile)
        self.assertNotIn("fflush", c_profile)
        self.assertNotIn("abort()", c_profile)
        self.assertIn("typedef void (*fmx_trap_handler_t)(int code, const char *file, int line);", c_profile)
        self.assertIn("FMX_WEAK void fmx_set_trap_handler(fmx_trap_handler_t fn)", c_profile)
        self.assertIn("FMX_WEAK void fmx_trap_handler(int code, const char *file, int line)", c_profile)
        self.assertIn("#define FMX_TRAP(code) fmx_trap_dispatch((int)(code), __FILE__, __LINE__)", c_profile)

    def test_default_emit_unchanged(self) -> None:
        c_default = self._emit([], "default.c").read_text(encoding="utf-8")
        self.assertIn("#include <stdio.h>", c_default)
        self.assertIn("fprintf(stderr", c_default)
        self.assertIn("fflush(stderr)", c_default)
        self.assertIn("abort();", c_default)
        self.assertNotIn("fmx_trap_dispatch", c_default)

    def test_invalid_trap_mode_rejected(self) -> None:
        proc = subprocess.run(
            [str(self.fermix1), "emit", "--trap=bogus", str(self.sample_fmx), str(self.work / "bad.c")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)

    def test_registered_handler_catches_oob_and_contract_without_abort(self) -> None:
        prefix = self.work / "reg_lib"
        subprocess.run([str(self.fermix1), "emit", "--lib", "--profile=library", str(self.sample_fmx), str(prefix)], check=True)
        lib_c = self.work / "reg_lib.c"
        host_c = self.work / "reg_host.c"
        host_c.write_text(
            """\
#include <setjmp.h>
#include <stdint.h>
#include <stdio.h>

typedef void (*fmx_trap_handler_t)(int code, const char *file, int line);
extern void fmx_set_trap_handler(fmx_trap_handler_t fn);
extern int64_t get_elem(const int64_t arr[3], int64_t idx);
extern int64_t check_pos(int64_t x);

static jmp_buf g_jb;
static volatile int g_last_code = 0;

static void my_trap(int code, const char *file, int line) {
    (void)file;
    (void)line;
    g_last_code = code;
    longjmp(g_jb, 1);
}

int main(void) {
    int64_t arr[3] = {10, 20, 30};
    fmx_set_trap_handler(my_trap);

    if (get_elem(arr, 1) != 20) return 1;

    g_last_code = 0;
    if (setjmp(g_jb) == 0) {
        (void)get_elem(arr, 99);
        return 2; /* should have trapped */
    }
    if (g_last_code != 1) return 3; /* FMX_TRAP_OOB == 1 */

    g_last_code = 0;
    if (setjmp(g_jb) == 0) {
        (void)check_pos(-5);
        return 4; /* should have trapped */
    }
    if (g_last_code != 2) return 5; /* FMX_TRAP_CONTRACT == 2 */

    if (check_pos(7) != 7) return 6;
    printf("OK registered handler\\n");
    return 0;
}
""",
            encoding="utf-8",
        )
        exe = self.work / "reg_host"
        subprocess.run(
            [
                CC, "-std=c23", "-Wall", "-Wextra", "-Werror",
                "-fsanitize=address,undefined",
                str(lib_c), str(host_c), "-o", str(exe),
            ],
            check=True,
        )
        proc = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
        self.assertIn("OK registered handler", proc.stdout)

    def test_weak_symbol_override_catches_oob_without_abort(self) -> None:
        prefix = self.work / "weak_lib"
        subprocess.run([str(self.fermix1), "emit", "--lib", "--trap=hook", str(self.sample_fmx), str(prefix)], check=True)
        lib_c = self.work / "weak_lib.c"
        host_c = self.work / "weak_host.c"
        host_c.write_text(
            """\
#include <setjmp.h>
#include <stdint.h>
#include <stdio.h>

extern int64_t get_elem(const int64_t arr[3], int64_t idx);

static jmp_buf g_jb;
static volatile int g_last_code = 0;

void fmx_trap_handler(int code, const char *file, int line) {
    (void)file;
    (void)line;
    g_last_code = code;
    longjmp(g_jb, 1);
}

int main(void) {
    int64_t arr[3] = {10, 20, 30};
    if (setjmp(g_jb) == 0) {
        (void)get_elem(arr, 42);
        return 1;
    }
    if (g_last_code != 1) return 2;
    printf("OK weak override\\n");
    return 0;
}
""",
            encoding="utf-8",
        )
        exe = self.work / "weak_host"
        subprocess.run(
            [
                CC, "-std=c23", "-Wall", "-Wextra", "-Werror",
                "-fsanitize=address,undefined",
                str(lib_c), str(host_c), "-o", str(exe),
            ],
            check=True,
        )
        proc = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
        self.assertIn("OK weak override", proc.stdout)

    def test_emit_lib_pair_with_profile_library(self) -> None:
        prefix = self.work / "embed_mod"
        subprocess.run(
            [str(self.fermix1), "emit", "--lib", "--profile=library", str(self.sample_fmx), str(prefix)],
            check=True,
        )
        c_text = (self.work / "embed_mod.c").read_text(encoding="utf-8")
        self.assertIn("fmx_trap_dispatch", c_text)
        self.assertNotIn("fprintf", c_text)


if __name__ == "__main__":
    unittest.main()
