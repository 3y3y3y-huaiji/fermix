"""Unit tests for scripts/check_stage0_freeze.py Stage-0 mechanical freeze gate."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path
from types import ModuleType
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _load_stage0_freeze() -> ModuleType:
    script = ROOT / "scripts" / "check_stage0_freeze.py"
    spec = importlib.util.spec_from_file_location("check_stage0_freeze_script", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


freeze = _load_stage0_freeze()


class Stage0FreezeTests(unittest.TestCase):
    def test_path_classification_frozen_vs_exempt(self) -> None:
        frozen_cases = (
            "Cargo.toml",
            "Cargo.lock",
            "./Cargo.toml",
            "crates/fermix-cli/src/main.rs",
            "crates/fermix-check/Cargo.toml",
            "crates/fermix-std/src/lib.rs",
            "crates\\fermix-abi\\src\\layout.rs",
        )
        for path in frozen_cases:
            self.assertTrue(freeze.is_frozen_stage0_path(path), f"expected frozen: {path}")

        allowed_cases = (
            "crates/fermix-std/runtime/fermix_std.c",
            "crates/fermix-std/runtime/fermix_std.h",
            "crates/fermix-std/std/sync.fmx",
            "crates/fermix-std/std/core.fmx",
            "./crates/fermix-std/runtime/fermix_std.c",
            "crates\\fermix-std\\runtime\\fermix_std.c",
            "bootstrap/stage1/fermix1.fmx",
            "bootstrap/seed/fermix1.c",
            "scripts/check_stage0_freeze.py",
            "README.md",
            ".github/workflows/stage0-freeze.yml",
        )
        for path in allowed_cases:
            self.assertFalse(freeze.is_frozen_stage0_path(path), f"expected allowed: {path}")

    def test_fast_path_passes_without_running_bootstrap(self) -> None:
        called = False

        def fake_bootstrap(_root: Path) -> int:
            nonlocal called
            called = True
            return 0

        rc, msg = freeze.evaluate_stage0_freeze(
            [
                "bootstrap/stage1/src/emit_expr.fmx",
                "crates/fermix-std/runtime/fermix_std.c",
                "README.md",
            ],
            set(),
            run_bootstrap=True,
            bootstrap_runner=fake_bootstrap,
        )
        self.assertEqual(rc, 0)
        self.assertFalse(called)
        self.assertIn("PASSED", msg)

    def test_frozen_path_without_break_glass_fails_with_bilingual_message(self) -> None:
        rc, msg = freeze.evaluate_stage0_freeze(
            ["crates/fermix-abi/src/layout.rs", "Cargo.toml"],
            {"enhancement"},
            run_bootstrap=True,
        )
        self.assertEqual(rc, 1)
        self.assertIn("stage0-break-glass", msg)
        self.assertIn("--with-stage0", msg)
        self.assertIn("简体中文", msg)
        self.assertIn("English", msg)
        self.assertIn("crates/fermix-abi/src/layout.rs", msg)
        self.assertIn("Cargo.toml", msg)
        self.assertIn("bootstrap/stage1/", msg)

    def test_frozen_path_with_break_glass_runs_mandatory_bootstrap(self) -> None:
        calls: list[Path] = []

        def fake_bootstrap(root: Path) -> int:
            calls.append(root)
            return 0

        rc, msg = freeze.evaluate_stage0_freeze(
            ["crates/fermix-check/src/checker.rs"],
            {"stage0-break-glass"},
            run_bootstrap=True,
            repo_root=ROOT,
            bootstrap_runner=fake_bootstrap,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(calls, [ROOT])
        self.assertIn("--with-stage0", msg)
        self.assertIn("PASSED", msg)

    def test_default_bootstrap_runner_passes_with_stage0_flag(self) -> None:
        fake_proc = mock.Mock(returncode=0)
        with mock.patch.object(freeze.subprocess, "run", return_value=fake_proc) as run_mock:
            rc = freeze.default_bootstrap_runner(ROOT)
        self.assertEqual(rc, 0)
        run_mock.assert_called_once_with(
            [freeze.sys.executable, str(ROOT / "scripts" / "verify-bootstrap.py"), "--with-stage0"],
            cwd=ROOT,
            check=False,
        )

    def test_break_glass_propagates_bootstrap_failure(self) -> None:
        rc, msg = freeze.evaluate_stage0_freeze(
            ["Cargo.lock"],
            {"stage0-break-glass"},
            run_bootstrap=True,
            bootstrap_runner=lambda _root: 1,
        )
        self.assertEqual(rc, 1)
        self.assertIn("--with-stage0", msg)
        self.assertIn("FAILED", msg)

    def test_parse_labels_supports_json_and_csv(self) -> None:
        self.assertEqual(
            freeze.parse_labels(labels_json='["bug", "stage0-break-glass"]'),
            {"bug", "stage0-break-glass"},
        )
        self.assertEqual(
            freeze.parse_labels(labels_arg=["docs,stage0-break-glass"]),
            {"docs", "stage0-break-glass"},
        )


if __name__ == "__main__":
    unittest.main()
