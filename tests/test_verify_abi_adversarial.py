"""Pure sub-second unit tests for scripts/verify-abi-adversarial.py and abi-adversarial.yml."""

from __future__ import annotations

import importlib.util
import re
import sys
import unittest
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent


def _load_verify_abi_adversarial() -> ModuleType:
    script = ROOT / "scripts" / "verify-abi-adversarial.py"
    spec = importlib.util.spec_from_file_location("verify_abi_adversarial_script", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


adv_gate = _load_verify_abi_adversarial()


class VerifyAbiAdversarialCliTests(unittest.TestCase):
    def test_parse_args_defaults(self) -> None:
        ns = adv_gate.parse_args([])
        self.assertIsNone(ns.stage1)
        self.assertIsNone(ns.cc)
        self.assertIsNone(ns.cxx)
        self.assertFalse(ns.require_cxx)
        self.assertFalse(ns.require_rust)
        self.assertEqual(ns.mode, "all")

    def test_parse_args_explicit_flags(self) -> None:
        ns = adv_gate.parse_args(
            [
                "--stage1",
                "/tmp/fermix1_test",
                "--cc",
                "gcc",
                "--cxx",
                "g++",
                "--require-cxx",
                "--require-rust",
                "--mode=rust",
            ]
        )
        self.assertEqual(ns.stage1, Path("/tmp/fermix1_test"))
        self.assertEqual(ns.cc, "gcc")
        self.assertEqual(ns.cxx, "g++")
        self.assertTrue(ns.require_cxx)
        self.assertTrue(ns.require_rust)
        self.assertEqual(ns.mode, "rust")


class VerifyAbiAdversarialSymbolAuditTests(unittest.TestCase):
    def test_parse_nm_defined_symbols_ignores_undefined_and_strips_versions(self) -> None:
        sample = (
            "                 U host_callback\n"
            "                 w __cxa_finalize@GLIBC_2.2.5\n"
            "0000000000001220 T adv_frame_checksum@@FERMIX_1\n"
            "0000000000003d80 D fmx_vwt_abi_adversarial_OpaqueLedger\n"
            "0000000000001240 T adv_pair_mix\n"
        )
        syms = adv_gate.parse_nm_defined_symbols(sample)
        self.assertEqual(
            syms,
            {
                "adv_frame_checksum",
                "fmx_vwt_abi_adversarial_OpaqueLedger",
                "adv_pair_mix",
            },
        )

    def test_audit_exported_symbols_passes_on_clean_exports_and_standard_elf_symbols(self) -> None:
        defined = set(adv_gate.EXPECTED_EXPORTED_SYMBOLS) | {"_init", "_fini", "_edata", "_end"}
        errors = adv_gate.audit_exported_symbols(
            defined,
            adv_gate.EXPECTED_EXPORTED_SYMBOLS,
            adv_gate.FORBIDDEN_INTERNAL_SYMBOLS,
        )
        self.assertEqual(errors, [])

    def test_audit_exported_symbols_detects_missing_export_and_internal_leak(self) -> None:
        defined = set(adv_gate.EXPECTED_EXPORTED_SYMBOLS) - {"fmx_vwt_abi_adversarial_OpaqueLedger"}
        defined.add("internal_mix_helper")
        defined.add("unexpected_private_fn")
        errors = adv_gate.audit_exported_symbols(
            defined,
            adv_gate.EXPECTED_EXPORTED_SYMBOLS,
            adv_gate.FORBIDDEN_INTERNAL_SYMBOLS,
        )
        self.assertEqual(len(errors), 3)
        joined = "\n".join(errors)
        self.assertIn("missing expected exported symbol: `fmx_vwt_abi_adversarial_OpaqueLedger`", joined)
        self.assertIn("leaked internal helper symbol in shared library: `internal_mix_helper`", joined)
        self.assertIn("unexpected leaked dynamic symbol: `unexpected_private_fn`", joined)


class VerifyAbiAdversarialWorkflowTests(unittest.TestCase):
    def test_workflow_path_filters_sha_pinning_and_non_interference(self) -> None:
        wf_path = ROOT / ".github" / "workflows" / "abi-adversarial.yml"
        self.assertTrue(wf_path.is_file(), f"missing workflow: {wf_path}")
        text = wf_path.read_text(encoding="utf-8")

        # Tiered path filter + scheduled + manual triggers
        for required_path in (
            "bootstrap/stage1/**",
            "bootstrap/seed/fermix1.c",
            "crates/fermix-std/runtime/**",
            "scripts/verify-abi-adversarial.py",
            ".github/workflows/abi-adversarial.yml",
        ):
            self.assertIn(required_path, text)
        self.assertIn("schedule:", text)
        self.assertIn("workflow_dispatch:", text)

        # Supply-chain hygiene & SHA pinning
        self.assertIn("permissions:\n  contents: read", text)
        self.assertIn("persist-credentials: false", text)
        self.assertIn("timeout-minutes:", text)
        self.assertNotIn("pull_request_target", text)

        uses_lines = [line.strip() for line in text.splitlines() if "uses:" in line]
        self.assertTrue(uses_lines)
        sha_pin_re = re.compile(r"^uses:\s+[^@\s]+@[0-9a-f]{40}\s+#\s+v\d+")
        for line in uses_lines:
            self.assertRegex(line, sha_pin_re, f"unpinned action in abi-adversarial.yml: {line}")

        # Must invoke the adversarial gate with both --require-cxx and --require-rust
        self.assertIn("scripts/verify-abi-adversarial.py", text)
        self.assertIn("--require-cxx", text)
        self.assertIn("--require-rust", text)

        # Non-interference: ci.yml must retain its existing required job names intact
        ci_text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        for required_job_name in (
            "Governance, Format & Clippy",
            "Lean 4.36 Triple-Check Gate",
            "Test Matrix (${{ matrix.os }})",
        ):
            self.assertIn(required_job_name, ci_text)


if __name__ == "__main__":
    unittest.main()
