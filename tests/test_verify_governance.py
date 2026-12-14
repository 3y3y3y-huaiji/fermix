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
                "fermix1 build\n"
                "[broken](docs/does_not_exist.md)\n",
                encoding="utf-8",
            )
            (root / "README.zh-CN.md").write_text(
                "# Fermix 编程语言（v0.2 Stage-0 编译器）\nfermix1 build\n",
                encoding="utf-8",
            )
            (root / "AGENTS.md").write_text("锁定 40 位完整 Commit SHA\n", encoding="utf-8")
            (root / "SPEC.md").write_text(
                "### 3.12 ABI v1.0.1 RC (`1.0.1-rc1`) Contract Specification\n",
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


if __name__ == "__main__":
    unittest.main()
