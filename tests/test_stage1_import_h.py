"""End-to-end tests for `fermix1 import-h` (fermix-lang/fermix#84).

Verifies C header translation via host `clang -Xclang -ast-dump=json`:
  - Realistic C header with `#include <stdint.h>`, `#define` integer macros,
    `typedef struct`, anonymous `typedef struct`, `enum`, primitive `typedef`,
    and `extern` functions with `const`/`mut`/`void` pointers -> passes `fermix1 check`
  - Bidirectional round-trip: `fermix1 export-h` -> `fermix1 import-h` -> `fermix1 check`
  - Stdout vs `[out.fmx]` / `-o <out.fmx>` output modes
  - Negative cases: missing header file, invalid C header, missing CLI arguments
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SEED_C = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_DIR = REPO_ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"
RESILIENT_EXPORT_FMX = REPO_ROOT / "examples" / "resilient_export.fmx"


def _find_cc() -> str:
    for cand in (os.environ.get("CC"), "gcc", "clang", "cc"):
        if cand:
            resolved = shutil.which(cand)
            if resolved:
                return resolved
    raise RuntimeError("No C compiler found (set CC or install gcc/clang)")


def _build_stage1(work: Path) -> Path:
    cc = _find_cc()
    exe = ".exe" if os.name == "nt" else ""
    out = work / f"fermix1{exe}"
    common = [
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
    last_err = ""
    for std in ("c23", "c2x"):
        proc = subprocess.run(
            [cc, f"-std={std}", *common],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            return out
        last_err = proc.stderr
    raise RuntimeError(f"Failed to compile fermix1 seed:\n{last_err}")


@unittest.skipUnless(shutil.which("clang"), "host clang is required for import-h tests")
class TestStage1ImportH(unittest.TestCase):
    _tmp_dir: tempfile.TemporaryDirectory[str]
    _fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_dir = tempfile.TemporaryDirectory(prefix="fermix_test_importh_")
        cls._fermix1 = _build_stage1(Path(cls._tmp_dir.name))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp_dir.cleanup()

    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self._fermix1), *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_import_realistic_c_header_passes_check(self) -> None:
        work = Path(self._tmp_dir.name) / "realistic"
        work.mkdir(exist_ok=True)
        hdr = work / "demo_api.h"
        hdr.write_text(
            """\
#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>

#define API_VERSION 3
#define ERR_INVALID -2
#define FLAG_MASK 0xFF
#define IGNORED_FN_MACRO(x) ((x) + 1)

typedef uint32_t handle_id;

typedef struct Point {
    int32_t x;
    int32_t y;
    double weight;
} Point;

typedef struct {
    int8_t tag;
    int16_t code;
    uint16_t port;
    float ratio;
} PacketMeta;

typedef struct OpaqueSession OpaqueSession;

enum Status {
    STATUS_OK = 0,
    STATUS_ERR = -1,
    STATUS_BUSY = 2,
    STATUS_NEXT
};

extern int32_t add_points(const Point *a, Point *out);
void reset_buf(void *buf, size_t len);
const void *find_byte(const uint8_t *data, size_t n, uint8_t target);
bool check_handle(handle_id id, int64_t ts, unsigned long long flags, OpaqueSession *sess);
""",
            encoding="utf-8",
        )

        out_fmx = work / "demo_api.fmx"
        imp = self._run("import-h", str(hdr), str(out_fmx))
        self.assertEqual(imp.returncode, 0, msg=f"import-h failed:\n{imp.stderr}")
        self.assertTrue(out_fmx.is_file())
        text = out_fmx.read_text(encoding="utf-8")

        # Verify expected declarations
        self.assertIn("module demo_api;", text)
        self.assertIn("const API_VERSION: i32 = 3;", text)
        self.assertIn("const ERR_INVALID: i32 = -2;", text)
        self.assertIn("const FLAG_MASK: i32 = 0xFF;", text)
        self.assertNotIn("IGNORED_FN_MACRO", text)
        self.assertIn("type handle_id = u32;", text)
        self.assertIn("frozen struct Point {", text)
        self.assertEqual(text.count("frozen struct Point {"), 1)
        self.assertIn("weight: f64,", text)
        self.assertIn("frozen struct PacketMeta {", text)
        self.assertIn("tag: i8,", text)
        self.assertIn("code: i16,", text)
        self.assertIn("port: u16,", text)
        self.assertIn("ratio: f32,", text)
        self.assertIn("frozen struct OpaqueSession {", text)
        self.assertIn("const STATUS_OK: i32 = 0;", text)
        self.assertIn("const STATUS_ERR: i32 = -1;", text)
        self.assertIn("const STATUS_BUSY: i32 = 2;", text)
        self.assertIn("const STATUS_NEXT: i32 = 3;", text)
        self.assertIn(
            'extern "C" fn add_points(a: *Point, out: *var Point) -> i32 using(FFI);',
            text,
        )
        self.assertIn(
            'extern "C" fn reset_buf(buf: *var u8, len: usize) using(FFI);',
            text,
        )
        self.assertIn(
            'extern "C" fn find_byte(data: *u8, n: usize, target: u8) -> *u8 using(FFI);',
            text,
        )
        self.assertIn(
            'extern "C" fn check_handle(id: handle_id, ts: i64, flags: u64, sess: *var OpaqueSession) -> bool using(FFI);',
            text,
        )
        # Ensure stdint/system declarations were filtered out
        self.assertNotIn("__int64_t", text)
        self.assertNotIn("int_fast", text)

        # Must pass `fermix1 check`
        chk = self._run("check", str(out_fmx))
        self.assertEqual(
            chk.returncode,
            0,
            msg=f"fermix1 check failed on imported header:\n{chk.stderr}\n{chk.stdout}\n--- SOURCE ---\n{text}",
        )

        # Stdout mode matches file output
        imp_stdout = self._run("import-h", str(hdr))
        self.assertEqual(imp_stdout.returncode, 0, msg=imp_stdout.stderr)
        self.assertEqual(imp_stdout.stdout, text)

    def test_roundtrip_export_h_to_import_h_passes_check(self) -> None:
        work = Path(self._tmp_dir.name) / "roundtrip"
        work.mkdir(exist_ok=True)
        exported_h = work / "resilient_export.h"
        imported_fmx = work / "resilient_imported.fmx"

        exp = self._run("export-h", str(RESILIENT_EXPORT_FMX), "-o", str(exported_h))
        self.assertEqual(exp.returncode, 0, msg=f"export-h failed:\n{exp.stderr}")
        self.assertTrue(exported_h.is_file())

        imp = self._run("import-h", str(exported_h), "-o", str(imported_fmx))
        self.assertEqual(imp.returncode, 0, msg=f"import-h failed:\n{imp.stderr}")
        text = imported_fmx.read_text(encoding="utf-8")

        self.assertIn("frozen struct Money {", text)
        self.assertIn("cents: i64,", text)
        self.assertIn("currency_code: u32,", text)
        self.assertIn("frozen struct Account {", text)
        self.assertIn(
            'extern "C" fn money_add(a: Money, b: Money) -> Money using(FFI);',
            text,
        )
        self.assertIn(
            'extern "C" fn account_deposit(acc: *var Account, amount: Money) -> i64 using(FFI);',
            text,
        )

        chk = self._run("check", str(imported_fmx))
        self.assertEqual(
            chk.returncode,
            0,
            msg=f"fermix1 check failed on round-trip imported header:\n{chk.stderr}\n{chk.stdout}\n--- SOURCE ---\n{text}",
        )

    def test_negative_missing_and_invalid_headers(self) -> None:
        missing = self._run("import-h", "/tmp/definitely_missing_fermix_header_84.h")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("cannot read header file", missing.stderr)

        no_args = self._run("import-h")
        self.assertEqual(no_args.returncode, 2)
        self.assertIn("missing required header file", no_args.stderr)

        work = Path(self._tmp_dir.name) / "bad_c"
        work.mkdir(exist_ok=True)
        bad_h = work / "broken.h"
        bad_h.write_text("struct Broken { int x ;;;; @@@ };\n", encoding="utf-8")
        bad_res = self._run("import-h", str(bad_h))
        self.assertNotEqual(bad_res.returncode, 0)
        self.assertIn("clang failed to parse", bad_res.stderr)


if __name__ == "__main__":
    unittest.main()
