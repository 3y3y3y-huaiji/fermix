"""Unit tests for scripts/verify-translation-validation.py and CI wiring (Issue #106)."""

from __future__ import annotations

import copy
import importlib.util
import sys
import re
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "verify-translation-validation.py"
CI_YML_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"


def load_tv_module() -> Any:
    spec = importlib.util.spec_from_file_location("verify_translation_validation", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestVerifyTranslationValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = load_tv_module()

    def test_pinned_formal_sha_format(self) -> None:
        sha = self.mod.FERMIX_FORMAL_SHA
        self.assertRegex(sha, re.compile(r"^[0-9a-f]{40}$"))
        self.assertEqual(sha, "d5b01bea425b9bd5cb847267a279fe902f3e1dd6")

    def test_corpus_covers_six_required_scenarios(self) -> None:
        names = [case.name for case in self.mod.CORPUS]
        self.assertGreaterEqual(len(names), 6)
        self.assertIn("inline_defer_print", names)
        self.assertIn("block_defer_print", names)
        self.assertIn("nested_lifo_defer_errdefer_ret_err", names)
        self.assertIn("nested_lifo_defer_errdefer_ret_ok", names)
        self.assertIn("inout_sink_reinit_with_defer", names)
        self.assertIn("if_branch_assert_and_defer", names)

    def test_collect_ops_and_mutations(self) -> None:
        tree: dict[str, Any] = {
            "op": "seq",
            "s1": {"op": "builtinPrint", "val": 40},
            "s2": {
                "op": "seq",
                "s1": {"op": "builtinPrint", "val": 30},
                "s2": {"op": "retErr", "errCode": 7},
            },
        }
        self.assertEqual(self.mod.collect_ops(tree), {"seq", "builtinPrint", "retErr"})

        dropped = copy.deepcopy(tree)
        self.assertTrue(self.mod.mutate_drop_builtin_print(dropped, 40))
        self.assertEqual(dropped["s1"], {"op": "skip"})

        swapped = copy.deepcopy(tree)
        self.assertEqual(self.mod.mutate_swap_print_vals(swapped, 40, 30), 2)
        self.assertEqual(swapped["s1"]["val"], 30)
        self.assertEqual(swapped["s2"]["s1"]["val"], 40)

    def test_ci_wires_tv_gate_and_preserves_ruleset_names(self) -> None:
        ci_text = CI_YML_PATH.read_text(encoding="utf-8")
        self.assertIn("python3 scripts/verify-translation-validation.py", ci_text)
        self.assertIn("name: Governance, Format & Clippy", ci_text)
        self.assertIn("name: Test Matrix (${{ matrix.os }})", ci_text)
        self.assertIn("name: Lean 4.36 Triple-Check Gate", ci_text)


if __name__ == "__main__":
    unittest.main()
