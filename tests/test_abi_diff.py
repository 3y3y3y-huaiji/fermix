#!/usr/bin/env python3
"""Unit tests for standalone zero-dependency `scripts/abi_diff.py`."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import abi_diff

CLI = SCRIPTS_DIR / "abi_diff.py"


class AbiDiffUnitTests(unittest.TestCase):
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(CLI), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_strip_provenance_header_block_and_line(self) -> None:
        src = (
            "/* fermix-provenance: compiler=fermix1 commit=abc123 */\n"
            "// fermix-provenance: target=x86_64-linux\n"
            "#pragma once\n"
            "int32_t foo(void);\n"
        )
        self.assertEqual(
            abi_diff.strip_provenance_header(src),
            "#pragma once\nint32_t foo(void);\n",
        )

    def test_strip_provenance_header_multiline_block(self) -> None:
        src = (
            "/* fermix-provenance:\n"
            " * tool: fermix1\n"
            " * hash: 0123456789abcdef\n"
            " */\n"
            "typedef struct S { int32_t x; } S;\n"
        )
        self.assertEqual(
            abi_diff.strip_provenance_header(src),
            "typedef struct S { int32_t x; } S;\n",
        )

    def test_strip_provenance_preserves_non_provenance_and_embedded(self) -> None:
        leading_comment = "/* Generated header license */\n// fermix-provenance: late\nint x;\n"
        self.assertEqual(abi_diff.strip_provenance_header(leading_comment), leading_comment)

        fmxi = '// fermix-module-interface v1.0\nabi_version = "FMX1";\n'
        self.assertEqual(abi_diff.strip_provenance_header(fmxi), fmxi)

        embedded = "int x = 1;\n/* fermix-provenance: embedded */\nint y = 2;\n"
        self.assertEqual(abi_diff.strip_provenance_header(embedded), embedded)

    def test_identical_files_and_dirs_exit_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            f1 = base / "a.h"
            f2 = base / "b.h"
            content = "typedef struct Money { int64_t cents; } Money;\n"
            f1.write_text(content, encoding="utf-8")
            f2.write_text(content, encoding="utf-8")

            ok, out = abi_diff.diff_abi_paths(f1, f2)
            self.assertTrue(ok)
            self.assertEqual(out, "")

            proc = self._run_cli(str(f1), str(f2))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(proc.stdout, "")

            d1 = base / "d1"
            d2 = base / "d2"
            (d1 / "sub").mkdir(parents=True)
            (d2 / "sub").mkdir(parents=True)
            (d1 / "sub" / "api.h").write_text(content, encoding="utf-8")
            (d2 / "sub" / "api.h").write_text(content, encoding="utf-8")

            proc_dir = self._run_cli(str(d1), str(d2))
            self.assertEqual(proc_dir.returncode, 0, proc_dir.stdout + proc_dir.stderr)
            self.assertEqual(proc_dir.stdout, "")

    def test_provenance_only_difference(self) -> None:
        old = (
            "/* fermix-provenance: build=100 ts=2026-12-01 */\n"
            "// fermix-provenance: host=ci-1\n"
            "int64_t add(int64_t a, int64_t b);\n"
        )
        new = (
            "/* fermix-provenance: build=101 ts=2026-12-17 */\n"
            "// fermix-provenance: host=ci-2\n"
            "int64_t add(int64_t a, int64_t b);\n"
        )
        self.assertEqual(abi_diff.diff_abi_texts(old, new, ignore_provenance=True), [])
        strict_lines = abi_diff.diff_abi_texts(old, new, ignore_provenance=False)
        self.assertTrue(strict_lines)
        self.assertIn("-/* fermix-provenance: build=100", "".join(strict_lines))
        self.assertIn("+/* fermix-provenance: build=101", "".join(strict_lines))

        with tempfile.TemporaryDirectory() as tmp:
            p_old = Path(tmp) / "old.h"
            p_new = Path(tmp) / "new.h"
            p_old.write_text(old, encoding="utf-8")
            p_new.write_text(new, encoding="utf-8")

            proc_default = self._run_cli(str(p_old), str(p_new))
            self.assertEqual(proc_default.returncode, 0, proc_default.stdout + proc_default.stderr)

            proc_strict = self._run_cli(str(p_old), str(p_new), "--strict-provenance")
            self.assertEqual(proc_strict.returncode, 1)
            self.assertIn("fermix-provenance", proc_strict.stdout)

    def test_real_abi_difference_always_flagged(self) -> None:
        old = (
            "/* fermix-provenance: build=1 */\n"
            "typedef struct S { int32_t a; } S;\n"
        )
        new = (
            "/* fermix-provenance: build=2 */\n"
            "typedef struct S { int64_t a; } S;\n"
        )
        lines = abi_diff.diff_abi_texts(old, new, ignore_provenance=True)
        diff_str = "".join(lines)
        self.assertIn("-typedef struct S { int32_t a; } S;", diff_str)
        self.assertIn("+typedef struct S { int64_t a; } S;", diff_str)

        with tempfile.TemporaryDirectory() as tmp:
            p_old = Path(tmp) / "old.h"
            p_new = Path(tmp) / "new.h"
            p_old.write_text(old, encoding="utf-8")
            p_new.write_text(new, encoding="utf-8")

            proc = self._run_cli(str(p_old), str(p_new))
            self.assertEqual(proc.returncode, 1)
            self.assertIn("---", proc.stdout)
            self.assertIn("+++", proc.stdout)
            self.assertIn("int64_t", proc.stdout)

    def test_directory_diff_missing_and_added_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            d_old = base / "old"
            d_new = base / "new"
            d_old.mkdir()
            d_new.mkdir()

            (d_old / "kept.h").write_text("int kept(void);\n", encoding="utf-8")
            (d_new / "kept.h").write_text("int kept(void);\n", encoding="utf-8")
            (d_old / "removed.h").write_text("int old_fn(void);\n", encoding="utf-8")
            (d_new / "added.h").write_text("int new_fn(void);\n", encoding="utf-8")

            proc = self._run_cli(str(d_old), str(d_new))
            self.assertEqual(proc.returncode, 1)
            self.assertIn("removed.h", proc.stdout)
            self.assertIn("added.h", proc.stdout)
            self.assertNotIn("kept.h", proc.stdout)

    def test_non_provenance_leading_comment_difference_flagged(self) -> None:
        old = "/* ABI contract v1 */\nint f(void);\n"
        new = "/* ABI contract v2 */\nint f(void);\n"
        lines = abi_diff.diff_abi_texts(old, new, ignore_provenance=True)
        self.assertTrue(lines)
        diff_str = "".join(lines)
        self.assertIn("-/* ABI contract v1 */", diff_str)
        self.assertIn("+/* ABI contract v2 */", diff_str)

        with tempfile.TemporaryDirectory() as tmp:
            p_old = Path(tmp) / "old.h"
            p_new = Path(tmp) / "new.h"
            p_old.write_text(old, encoding="utf-8")
            p_new.write_text(new, encoding="utf-8")

            proc = self._run_cli(str(p_old), str(p_new))
            self.assertEqual(proc.returncode, 1)


if __name__ == "__main__":
    unittest.main()
