"""Fast unit tests for scripts/verify-stress.py manifest, discovery, and CLI flags (Issue #100)."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "verify-stress.py"
STRESS_DIR = REPO_ROOT / "tests" / "stress"


def load_stress_module() -> Any:
    spec = importlib.util.spec_from_file_location("verify_stress", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    # Python 3.14+ dataclasses require module registration before exec_module.
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestVerifyStress(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = load_stress_module()

    def test_repo_manifest_sync_and_five_categories_covered(self) -> None:
        errors = self.mod.validate_manifest(self.mod.STRESS_CASES, STRESS_DIR)
        self.assertEqual(errors, [])

        discovered = self.mod.discover_stress_files(STRESS_DIR)
        self.assertEqual(len(discovered), len(self.mod.STRESS_CASES))
        self.assertGreaterEqual(len(discovered), 16)
        self.assertTrue(all(c.mode != "xfail" for c in self.mod.STRESS_CASES))

        non_xfail_cats = {c.category for c in self.mod.STRESS_CASES if c.mode != "xfail"}
        self.assertEqual(non_xfail_cats, self.mod.REQUIRED_CATEGORIES)

    def test_validate_manifest_catches_unregistered_and_missing_files(self) -> None:
        with tempfile.TemporaryDirectory(prefix="stress_manifest_test_") as tmp:
            tmp_dir = Path(tmp)
            # Empty dir -> missing files
            missing_errors = self.mod.validate_manifest(self.mod.STRESS_CASES, tmp_dir)
            self.assertTrue(any("missing stress fixture" in e for e in missing_errors))

            # Populate all manifest files + one extra unregistered file
            for case in self.mod.STRESS_CASES:
                (tmp_dir / case.file).write_text("module stub;\n", encoding="utf-8")
            (tmp_dir / "99_unregistered.fmx").write_text("module extra;\n", encoding="utf-8")

            unreg_errors = self.mod.validate_manifest(self.mod.STRESS_CASES, tmp_dir)
            self.assertEqual(len(unreg_errors), 1)
            self.assertIn("99_unregistered.fmx", unreg_errors[0])

    def test_select_cases_filters_by_category_name_and_skip_xfail(self) -> None:
        all_cases = self.mod.STRESS_CASES
        kernel_only = self.mod.select_cases(all_cases, category="kernel_freestanding")
        self.assertGreaterEqual(len(kernel_only), 2)
        self.assertTrue(all(c.category == "kernel_freestanding" for c in kernel_only))

        synthetic_xfail = self.mod.StressCase(
            name="synthetic_xfail",
            file="synthetic_xfail.fmx",
            category="enums_match",
            mode="xfail",
            xfail_stage="gcc",
            xfail_reason="synthetic filter test",
        )
        with_xfail = (*all_cases, synthetic_xfail)
        no_xfail = self.mod.select_cases(with_xfail, skip_xfail=True)
        self.assertTrue(all(c.mode != "xfail" for c in no_xfail))
        self.assertEqual(len(no_xfail), len(all_cases))

        single = self.mod.select_cases(all_cases, names=["07_dominated_interval_bce"])
        self.assertEqual([c.name for c in single], ["07_dominated_interval_bce"])

    def test_verify_bce_counts_pass_and_fail(self) -> None:
        case = self.mod.StressCase(
            name="bce_unit",
            file="bce_unit.fmx",
            category="slice_bulk_bce",
            mode="asan_ubsan",
            bce_zero_checks=("guarded_fn",),
            bce_nonzero_checks=("unguarded_fn",),
        )
        good_c = (
            "int64_t guarded_fn(const uint8_t *buf, size_t len) { return buf[0]; }\n"
            "int64_t unguarded_fn(const uint8_t *buf, size_t len) { return buf[fmx_idx_check(0, len)]; }\n"
        )
        self.assertIsNone(self.mod.verify_bce_counts(good_c, case))

        bad_c = (
            "int64_t guarded_fn(const uint8_t *buf, size_t len) { return buf[fmx_idx_check(0, len)]; }\n"
            "int64_t unguarded_fn(const uint8_t *buf, size_t len) { return buf[fmx_idx_check(0, len)]; }\n"
        )
        err = self.mod.verify_bce_counts(bad_c, case)
        self.assertIsNotNone(err)
        self.assertIn("expected 0 fmx_idx_check", err)

        bad_range_c = (
            "int64_t guarded_fn(const uint8_t *buf, size_t len) { return fmx_slice_check_range(len, 0, 16); }\n"
            "int64_t unguarded_fn(const uint8_t *buf, size_t len) { return buf[fmx_idx_check(0, len)]; }\n"
        )
        err_range = self.mod.verify_bce_counts(bad_range_c, case)
        self.assertIsNotNone(err_range)
        self.assertIn("expected 0 fmx_slice_check_range", err_range)

    def test_strip_line_comments_ignores_comment_raw_ffi(self) -> None:
        src = "// Zero-raw(FFI) comment\nfn main() -> i32 { return 0; }\n"
        self.assertNotIn("raw(FFI)", self.mod.strip_line_comments(src))

    def test_cli_list_and_json_flags(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = self.mod.main(["--list", "--skip-xfail", "--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertIsInstance(payload, list)
        self.assertGreaterEqual(len(payload), 11)
        self.assertTrue(all(item["mode"] != "xfail" for item in payload))

        buf_txt = io.StringIO()
        with redirect_stdout(buf_txt):
            rc_txt = self.mod.main(["--list", "--category", "enums_match"])
        self.assertEqual(rc_txt, 0)
        self.assertIn("03_tagged_enums_complex_match", buf_txt.getvalue())


if __name__ == "__main__":
    unittest.main()
