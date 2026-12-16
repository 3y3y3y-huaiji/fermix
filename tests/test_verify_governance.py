"""Unit tests for scripts/verify-governance.py SHA-1 and SHA-256 commit pinning."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent


def _load_verify_governance() -> ModuleType:
    script = ROOT / "scripts" / "verify-governance.py"
    spec = importlib.util.spec_from_file_location("verify_governance_script", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gov = _load_verify_governance()


class VerifyGovernanceShaPinTests(unittest.TestCase):
    def test_sha_pin_regex_accepts_sha1_and_sha256_and_rejects_invalid(self) -> None:
        sha1 = "a" * 40
        sha256 = "0123456789abcdef" * 4
        self.assertIsNotNone(gov.SHA_PIN_RE.match(f"actions/checkout@{sha1}"))
        self.assertIsNotNone(gov.SHA_PIN_RE.match(f"actions/checkout@{sha256}"))

        for bad in (
            "actions/checkout@v7",
            f"actions/checkout@{'a' * 7}",
            f"actions/checkout@{'a' * 39}",
            f"actions/checkout@{'a' * 41}",
            f"actions/checkout@{'a' * 63}",
            f"actions/checkout@{'a' * 65}",
            f"actions/checkout@{'A' * 40}",
            f"actions/checkout@{'A' * 64}",
            f"actions/checkout@{'g' * 40}",
            f"actions/checkout@{'g' * 64}",
            "actions/checkout",
        ):
            self.assertIsNone(gov.SHA_PIN_RE.match(bad), f"expected rejection for {bad}")

    def test_check_actions_sha_pinning_accepts_sha1_and_sha256_workflows(self) -> None:
        sha1 = "a" * 40
        sha256 = "b" * 64
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "valid.yml").write_text(
                "permissions:\n"
                "  contents: read\n"
                "jobs:\n"
                "  test:\n"
                "    steps:\n"
                "      - uses: ./.github/actions/local\n"
                f"      - uses: actions/checkout@{sha1}\n"
                "        with:\n"
                "          persist-credentials: false\n"
                f"      - uses: astral-sh/setup-uv@{sha256}\n",
                encoding="utf-8",
            )
            self.assertEqual(gov.check_actions_sha_pinning(root), [])

            (wf_dir / "invalid.yml").write_text(
                "permissions:\n"
                "  contents: read\n"
                "jobs:\n"
                "  test:\n"
                "    steps:\n"
                f"      - uses: actions/checkout@{'c' * 41}\n"
                f"      - uses: actions/checkout@{'d' * 63}\n",
                encoding="utf-8",
            )
            errors = gov.check_actions_sha_pinning(root)
            self.assertEqual(len(errors), 2)

    def test_repo_workflows_pass_sha_pinning(self) -> None:
        self.assertEqual(gov.check_actions_sha_pinning(ROOT), [])


    def test_doc_ssot_invariants_pass_on_repo(self) -> None:
        self.assertEqual(gov.check_doc_ssot_invariants(ROOT), [])

    def test_doc_ssot_invariants_catches_drift(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "bootstrap" / "stage1").mkdir(parents=True)
            (root / "bootstrap" / "stage1" / "fermix1.fmx").write_text(
                'if cstr_eq(cmd, "build") {}\nif cstr_eq(cmd, "emit") {}\n',
                encoding="utf-8",
            )
            (root / "bootstrap" / "stage1" / "stdlib_generic.fmx").write_text(
                "// generic containers\n",
                encoding="utf-8",
            )
            (root / "README.md").write_text(
                "# Fermix (v0.2 Stage-0 Compiler)\n"
                "fermix build\n"
                "[broken](docs/does_not_exist.md)\n",
                encoding="utf-8",
            )
            (root / "README.zh-CN.md").write_text(
                "# Fermix 编程语言（v0.2 Stage-0 编译器）\nfermix build\n",
                encoding="utf-8",
            )
            (root / "AGENTS.md").write_text("锁定 40 位完整 Commit SHA\n", encoding="utf-8")
            (root / "SPEC.md").write_text(
                "### 3.12 ABI v1.0.0-beta.1 (`1.0.0-beta.1`) Contract Specification\n",
                encoding="utf-8",
            )

            errors = gov.check_doc_ssot_invariants(root)
            self.assertTrue(any("README.md" in e and "stale Stage-0" in e for e in errors))
            self.assertTrue(any("README.zh-CN.md" in e and "stale Stage-0" in e for e in errors))
            self.assertTrue(any("`emit`" in e and "README.md" in e for e in errors))
            self.assertTrue(any("AGENTS.md" in e and "40-char-only" in e for e in errors))
            self.assertTrue(any("broken local markdown link" in e for e in errors))
            self.assertTrue(any("ABI version drifted from SPEC.md" in e and "README.md" in e for e in errors))
            self.assertTrue(any("ABI version drifted from SPEC.md" in e and "README.zh-CN.md" in e for e in errors))
            self.assertTrue(any("stdlib_generic.fmx" in e and "README.md" in e for e in errors))
            self.assertTrue(any("stdlib_generic.fmx" in e and "README.zh-CN.md" in e for e in errors))


    def test_workflow_supply_chain_hygiene_rejects_violations(self) -> None:
        sha1 = "a" * 40
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "bad.yml").write_text(
                "# permissions: read-all\n"
                "on:\n"
                "  pull_request_target:\n"
                "jobs:\n"
                "  test:\n"
                "    runs-on: ubuntu-latest\n"
                "    steps:\n"
                f"      - uses: actions/checkout@{sha1} # v7\n",
                encoding="utf-8",
            )
            errors = gov.check_actions_sha_pinning(root, skip_pin_check=True)
            self.assertTrue(any("permissions:" in e for e in errors), errors)
            self.assertTrue(any("timeout-minutes:" in e for e in errors), errors)
            self.assertTrue(any("pull_request_target" in e for e in errors), errors)
            self.assertTrue(any("persist-credentials: false" in e for e in errors), errors)

    def test_verify_action_tag_pins_catches_mismatch_and_handles_offline(self) -> None:
        fake_fetcher = lambda _repo: (
            {"v7": "a" * 40, "v4": "b" * 40},
            {"a" * 40: "v7", "b" * 40: "v4"},
        )
        errors, warnings = gov.verify_action_tag_pins(
            [(".github/workflows/ci.yml", 10, "actions/checkout", "b" * 40, "v7")],
            fetcher=fake_fetcher,
        )
        self.assertEqual(len(errors), 1)
        self.assertIn("mismatching major", errors[0])
        self.assertEqual(warnings, [])

        offline_errors, offline_warnings = gov.verify_action_tag_pins(
            [(".github/workflows/ci.yml", 10, "actions/checkout", "a" * 40, "v7")],
            fetcher=lambda _repo: None,
        )
        self.assertEqual(offline_errors, [])
        self.assertEqual(len(offline_warnings), 1)

    def test_stage1_runtime_abi_contract_passes_on_repo_and_catches_missing_symbol(self) -> None:
        self.assertEqual(gov.check_stage1_runtime_abi_contract(ROOT), [])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "bootstrap" / "stage1" / "src").mkdir(parents=True)
            (root / "crates" / "fermix-std" / "runtime").mkdir(parents=True)
            (root / "bootstrap" / "stage1" / "src" / "emit_c23.fmx").write_text(
                'emit("fmx_str_new(); fmx_ghost_runtime_fn();")\n',
                encoding="utf-8",
            )
            (root / "crates" / "fermix-std" / "runtime" / "fermix_std.h").write_text(
                "void fmx_str_new(void);\n",
                encoding="utf-8",
            )
            errors = gov.check_stage1_runtime_abi_contract(root)
            self.assertEqual(len(errors), 1)
            self.assertIn("fmx_ghost_runtime_fn", errors[0])


    def test_binary_size_budget_doc_passes_on_repo_and_catches_drift(self) -> None:
        self.assertEqual(gov.check_binary_size_budget_doc(ROOT), [])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertEqual(len(gov.check_binary_size_budget_doc(root)), 1)
            (root / "docs").mkdir()
            (root / "docs" / "BINARY_SIZE_BUDGET.md").write_text("# Budget\n", encoding="utf-8")
            errors = gov.check_binary_size_budget_doc(root)
            self.assertEqual(len(errors), 1)
            self.assertIn("FERMIX1_SIZE_LIMIT_BYTES", errors[0])
            (root / "docs" / "BINARY_SIZE_BUDGET.md").write_text(
                "# Budget\nTracks `FERMIX1_SIZE_LIMIT_BYTES`.\n", encoding="utf-8"
            )
            self.assertEqual(gov.check_binary_size_budget_doc(root), [])

    def test_spec_diagnostic_codes_covers_checker_and_stress(self) -> None:
        self.assertEqual(gov.check_spec_diagnostic_codes(ROOT), [])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "crates" / "fermix-check" / "src").mkdir(parents=True)
            (root / "bootstrap" / "stage1" / "src").mkdir(parents=True)
            (root / "scripts").mkdir(parents=True)
            (root / "SPEC.md").write_text("E1001 E1002\n", encoding="utf-8")
            (root / "crates" / "fermix-check" / "src" / "diag.rs").write_text(
                'const A: &str = "E1001";\n', encoding="utf-8"
            )
            (root / "bootstrap" / "stage1" / "src" / "checker.fmx").write_text(
                'emit_diag("E9991");\n', encoding="utf-8"
            )
            (root / "scripts" / "verify-stress.py").write_text(
                'EXPECTED = "E9992"\n', encoding="utf-8"
            )
            errors = gov.check_spec_diagnostic_codes(root)
            self.assertEqual(len(errors), 2)
            self.assertTrue(any("E9991" in e and "checker.fmx" in e for e in errors))
            self.assertTrue(any("E9992" in e and "verify-stress.py" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
