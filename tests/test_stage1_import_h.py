"""End-to-end tests for `fermix1 import-h` C header translation via host clang AST."""

from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import REPO_ROOT, Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import REPO_ROOT, Stage1TestCase

RESILIENT_EXPORT_FMX = REPO_ROOT / "examples" / "resilient_export.fmx"


@unittest.skipUnless(shutil.which("clang"), "host clang is required for import-h tests")
class TestStage1ImportH(Stage1TestCase):
    work_prefix = "fermix_test_importh_"

    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self.run_fmx(*args)

    def test_import_realistic_c_header_passes_check(self) -> None:
        work = self.work / "realistic"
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
        work = self.work / "roundtrip"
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

        work = self.work / "bad_c"
        work.mkdir(exist_ok=True)
        bad_h = work / "broken.h"
        bad_h.write_text("struct Broken { int x ;;;; @@@ };\n", encoding="utf-8")
        bad_res = self._run("import-h", str(bad_h))
        self.assertNotEqual(bad_res.returncode, 0)
        self.assertIn("clang failed to parse", bad_res.stderr)


if __name__ == "__main__":
    unittest.main()
