#!/usr/bin/env python3
"""Unit tests for standalone zero-dependency `scripts/abi_diff.py` and two-stage PR diff bot."""

from __future__ import annotations

import json
import re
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
SUMMARY_WORKFLOW_PATH = ROOT / ".github" / "workflows" / "pr-abi-summary.yml"
COMMENT_WORKFLOW_PATH = ROOT / ".github" / "workflows" / "pr-abi-comment.yml"
CI_WORKFLOW_PATH = ROOT / ".github" / "workflows" / "ci.yml"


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


class SemanticPrSummaryTests(unittest.TestCase):
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(CLI), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_l1_classification_no_abi_change(self) -> None:
        diff_text = (
            "diff --git a/README.md b/README.md\n"
            "--- a/README.md\n"
            "+++ b/README.md\n"
            "@@ -1 +1,2 @@\n"
            "+Updated intro paragraph.\n"
            "diff --git a/tests/abi_v1_rc_golden/resilient_export.h b/tests/abi_v1_rc_golden/resilient_export.h\n"
            "--- a/tests/abi_v1_rc_golden/resilient_export.h\n"
            "+++ b/tests/abi_v1_rc_golden/resilient_export.h\n"
            "@@ -1 +1 @@\n"
            "-/* fermix-provenance: build=1 */\n"
            "+/* fermix-provenance: build=2 */\n"
        )
        report = abi_diff.analyze_pr_diff(diff_text)
        self.assertEqual(report.abi.classification, abi_diff.ABI_CLASS_NONE)
        self.assertEqual(report.abi.touched_files, ())
        self.assertEqual(report.high_risk_files, ())
        self.assertFalse(report.capability_tcb.red_team_recommended)
        self.assertEqual(report.subsystem_counts["docs"], 1)
        self.assertEqual(report.subsystem_counts["tests"], 1)

    def test_l1_classification_additive_exports_diags_and_cli(self) -> None:
        diff_text = (
            "diff --git a/tests/abi_v1_rc_golden/resilient_export.fmxi b/tests/abi_v1_rc_golden/resilient_export.fmxi\n"
            "--- a/tests/abi_v1_rc_golden/resilient_export.fmxi\n"
            "+++ b/tests/abi_v1_rc_golden/resilient_export.fmxi\n"
            "@@ -12,0 +13 @@\n"
            '+@export("C") pub fn account_balance(acc: Account) -> Money;\n'
            "diff --git a/bootstrap/stage1/src/cli.fmx b/bootstrap/stage1/src/cli.fmx\n"
            "--- a/bootstrap/stage1/src/cli.fmx\n"
            "+++ b/bootstrap/stage1/src/cli.fmx\n"
            "@@ -40,0 +41,2 @@\n"
            '+    if cstr_eq(cmd, "explain-diff") { return 0; }\n'
            '+    emit_diag(out, "E9012", "new diagnostic");\n'
            "diff --git a/examples/demo.fmx b/examples/demo.fmx\n"
            "--- a/examples/demo.fmx\n"
            "+++ b/examples/demo.fmx\n"
            "@@ -5,0 +6,2 @@\n"
            "+@frozen pub struct Vec2 { pub x: f64, pub y: f64 }\n"
            "+export fn demo_helper(x: i64) -> i64 { return x; }\n"
        )
        report = abi_diff.analyze_pr_diff(diff_text)
        self.assertEqual(report.abi.classification, abi_diff.ABI_CLASS_ADDITIVE)
        self.assertEqual(report.abi.added_diagnostic_codes, ("E9012",))
        self.assertEqual(report.abi.added_cli_subcommands, ("explain-diff",))
        self.assertTrue(
            any("account_balance" in d for d in report.abi.added_declarations),
            report.abi.added_declarations,
        )
        self.assertTrue(
            any("Vec2" in d for d in report.abi.added_declarations),
            report.abi.added_declarations,
        )
        md = abi_diff.render_pr_summary_markdown(report)
        self.assertIn(abi_diff.STICKY_COMMENT_MARKER, md)
        self.assertIn("L1 · Contract & ABI Surface", md)
        self.assertIn("E9012", md)
        self.assertIn("explain-diff", md)

    def test_l1_classification_breaking_and_fail_on_breaking_flag(self) -> None:
        diff_text = (
            "diff --git a/tests/abi_v1_rc_golden/resilient_export.fmxi b/tests/abi_v1_rc_golden/resilient_export.fmxi\n"
            "--- a/tests/abi_v1_rc_golden/resilient_export.fmxi\n"
            "+++ b/tests/abi_v1_rc_golden/resilient_export.fmxi\n"
            "@@ -10,2 +10 @@\n"
            '-@export("C") pub fn money_add(a: Money, b: Money) -> Money;\n'
            "-vwt fmx_vwt_resilient_export_Account {\n"
            "+vwt fmx_vwt_resilient_export_Account {\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            diff_path = Path(tmp) / "breaking.diff"
            json_path = Path(tmp) / "pr-diff-report.json"
            diff_path.write_text(diff_text, encoding="utf-8")

            # Default radar mode exits 0 even on breaking ABI changes.
            proc_radar = self._run_cli(
                "--pr-summary",
                "--diff-file",
                str(diff_path),
                "--json-out",
                str(json_path),
                "--markdown",
            )
            self.assertEqual(proc_radar.returncode, 0, proc_radar.stdout + proc_radar.stderr)
            self.assertIn(abi_diff.ABI_CLASS_BREAKING, proc_radar.stdout)

            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema"], "fermix-pr-diff-v1")
            self.assertEqual(payload["l1_contract_abi"]["classification"], abi_diff.ABI_CLASS_BREAKING)

            # Optional hard-enforcement flag exits 1 on breaking ABI changes.
            proc_strict = self._run_cli(
                "--pr-summary",
                "--diff-file",
                str(diff_path),
                "--fail-on-breaking",
                "--markdown",
            )
            self.assertEqual(proc_strict.returncode, 1)

    def test_l2_raw_capabilities_and_high_risk_tcb(self) -> None:
        diff_text = (
            "diff --git a/bootstrap/stage1/src/checker.fmx b/bootstrap/stage1/src/checker.fmx\n"
            "--- a/bootstrap/stage1/src/checker.fmx\n"
            "+++ b/bootstrap/stage1/src/checker.fmx\n"
            "@@ -1 +1,3 @@\n"
            '+    emit_diag(out, "E2007", "`raw(Mem)` string literal should be ignored");\n'
            "+    raw(Mem, FFI) { memcpy(dst, src, n); }\n"
            "diff --git a/runtime/fermix_std.c b/runtime/fermix_std.c\n"
            "--- a/runtime/fermix_std.c\n"
            "+++ b/runtime/fermix_std.c\n"
            "@@ -1 +1,2 @@\n"
            "+/* runtime */\n"
            "diff --git a/tools/fermix-pkg/src/main.fmx b/tools/fermix-pkg/src/main.fmx\n"
            "--- a/tools/fermix-pkg/src/main.fmx\n"
            "+++ b/tools/fermix-pkg/src/main.fmx\n"
            "@@ -1 +1,2 @@\n"
            "+    raw(IO) { write_fd(1, buf); }\n"
        )
        report = abi_diff.analyze_pr_diff(diff_text)
        self.assertEqual(
            report.high_risk_files,
            (
                "bootstrap/stage1/src/checker.fmx",
                "runtime/fermix_std.c",
                "tools/fermix-pkg/src/main.fmx",
            ),
        )
        self.assertEqual(len(report.capability_tcb.added_raw_capabilities), 2)
        self.assertEqual(report.capability_tcb.added_raw_kinds, ("FFI", "IO", "Mem"))
        self.assertTrue(report.capability_tcb.red_team_recommended)

        md = abi_diff.render_pr_summary_markdown(report)
        self.assertIn("L2 · Capability & TCB Boundary", md)
        self.assertIn("Red-Team / Doc Tavern v4", md)
        self.assertIn("`raw(FFI)`", md)
        self.assertIn("`raw(IO)`", md)
        self.assertIn("`raw(Mem)`", md)

    def test_l3_assertions_and_test_naming_violations(self) -> None:
        diff_text = (
            "diff --git a/tests/test_issue_42_regression.py b/tests/test_issue_42_regression.py\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/tests/test_issue_42_regression.py\n"
            "@@ -0,0 +1,2 @@\n"
            "+    self.assertEqual(1, 1)\n"
            "diff --git a/bootstrap/stage1/tests/rfc_99_edge_case.fmx b/bootstrap/stage1/tests/rfc_99_edge_case.fmx\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/bootstrap/stage1/tests/rfc_99_edge_case.fmx\n"
            "@@ -0,0 +1,2 @@\n"
            "+@assert(x > 0);\n"
            "diff --git a/tests/test_existing.py b/tests/test_existing.py\n"
            "--- a/tests/test_existing.py\n"
            "+++ b/tests/test_existing.py\n"
            "@@ -10,4 +10 @@\n"
            "-    self.assertEqual(a, b)\n"
            "-    self.assertRaises(RuntimeError, fn)\n"
            "-    assert ok\n"
            "-    FMX_TRAP(0)\n"
            "+    _Static_assert(1, \"ok\")\n"
        )
        report = abi_diff.analyze_pr_diff(diff_text)
        self.assertEqual(report.assertions.added, 3)
        self.assertEqual(report.assertions.removed, 4)
        self.assertEqual(report.assertions.net_delta, -1)
        self.assertEqual(len(report.test_entropy.naming_violations), 2)
        violated_files = [v.file for v in report.test_entropy.naming_violations]
        self.assertIn("tests/test_issue_42_regression.py", violated_files)
        self.assertIn("bootstrap/stage1/tests/rfc_99_edge_case.fmx", violated_files)

        payload = report.to_dict()
        self.assertTrue(payload["l3_test_entropy"]["assertion_delta"]["warning"])
        self.assertEqual(len(payload["l3_test_entropy"]["test_naming_violations"]), 2)

        md = abi_diff.render_pr_summary_markdown(report)
        self.assertIn("L3 · Test & Entropy Health", md)
        self.assertIn("WARNING: Net test assertions decreased (`-1`)", md)
        self.assertIn("test_issue_42_regression.py", md)

    def test_two_stage_minimal_tcb_workflows_structure(self) -> None:
        self.assertTrue(SUMMARY_WORKFLOW_PATH.is_file(), f"Missing: {SUMMARY_WORKFLOW_PATH}")
        self.assertTrue(COMMENT_WORKFLOW_PATH.is_file(), f"Missing: {COMMENT_WORKFLOW_PATH}")

        summary_yml = SUMMARY_WORKFLOW_PATH.read_text(encoding="utf-8")
        comment_yml = COMMENT_WORKFLOW_PATH.read_text(encoding="utf-8")
        ci_yml = CI_WORKFLOW_PATH.read_text(encoding="utf-8")

        # Stage 1: strictly read-only pull_request artifact producer.
        self.assertIn("name: PR ABI Diff Summary", summary_yml)
        self.assertIn("pull_request:", summary_yml)
        self.assertIn("types: [opened, synchronize, reopened]", summary_yml)
        self.assertNotIn("pull_request_target", summary_yml)
        self.assertIn("contents: read", summary_yml)
        self.assertNotIn("pull-requests: write", summary_yml)
        self.assertIn("pr-abi-summary-${{ github.event.pull_request.number }}", summary_yml)
        self.assertIn("cancel-in-progress: true", summary_yml)
        self.assertIn("timeout-minutes:", summary_yml)
        self.assertIn("persist-credentials: false", summary_yml)
        self.assertIn("--json-out pr-diff-report.json", summary_yml)
        self.assertIn("actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9", summary_yml)

        ci_checkout_m = re.search(r"uses:\s*(actions/checkout@[0-9a-f]{40})", ci_yml)
        self.assertIsNotNone(ci_checkout_m)
        assert ci_checkout_m is not None
        self.assertIn(ci_checkout_m.group(1), summary_yml)

        # Stage 2: minimal-TCB workflow_run commenter (never checks out PR code).
        self.assertIn("name: PR ABI Diff Commenter", comment_yml)
        self.assertIn("workflow_run:", comment_yml)
        self.assertIn('workflows: ["PR ABI Diff Summary"]', comment_yml)
        self.assertIn("pull-requests: write", comment_yml)
        self.assertIn("actions: read", comment_yml)
        self.assertIn("github.event.workflow_run.event == 'pull_request'", comment_yml)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", comment_yml)
        self.assertNotIn("actions/checkout", comment_yml)
        # Top-level permissions must be read-only; write permissions scoped to job level.
        top_section = comment_yml.split("jobs:", 1)[0]
        self.assertIn("contents: read", top_section)
        self.assertNotIn("pull-requests: write", top_section)
        self.assertNotIn("issues: write", top_section)
        job_section = comment_yml.split("jobs:", 1)[1]
        self.assertIn("pull-requests: write", job_section)
        self.assertIn("issues: write", job_section)
        self.assertIn("actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333", comment_yml)
        self.assertIn("^[0-9]+$", comment_yml)
        # Fail-closed workflow_run -> PR trust boundary verification before any write.
        self.assertIn("WORKFLOW_RUN_ID: ${{ github.event.workflow_run.id }}", comment_yml)
        self.assertIn("WORKFLOW_RUN_HEAD_SHA: ${{ github.event.workflow_run.head_sha }}", comment_yml)
        self.assertIn('gh api "repos/${REPO}/actions/runs/${WORKFLOW_RUN_ID}"', comment_yml)
        self.assertIn('gh api "repos/${REPO}/pulls/${PR_NUMBER}"', comment_yml)
        verify_idx = comment_yml.index('gh api "repos/${REPO}/actions/runs/${WORKFLOW_RUN_ID}"')
        write_idx = comment_yml.index("--method PATCH")
        self.assertLess(verify_idx, write_idx)
        self.assertIn(abi_diff.STICKY_COMMENT_MARKER, comment_yml)
        self.assertIn("--method PATCH", comment_yml)
        self.assertIn("--method POST", comment_yml)



    def test_review_and_impact_labels_and_comment_workflow_allowlist(self) -> None:
        docs_diff = """diff --git a/docs/guide.md b/docs/guide.md
--- a/docs/guide.md
+++ b/docs/guide.md
@@ -1 +1,2 @@
 # Guide
+Extra line
"""
        fast_report = abi_diff.analyze_pr_diff(docs_diff)
        self.assertEqual(fast_report.review_label, "review:fast")
        self.assertEqual(fast_report.impact_labels, ())
        self.assertEqual(fast_report.to_dict()["labels"]["all"], ["review:fast"])

        seed_tcb_diff = """diff --git a/runtime/fermix_std.c b/runtime/fermix_std.c
--- a/runtime/fermix_std.c
+++ b/runtime/fermix_std.c
@@ -1 +1,2 @@
+// raw(Mem)
+int x = 1;
diff --git a/bootstrap/seed/fermix1.c b/bootstrap/seed/fermix1.c
--- a/bootstrap/seed/fermix1.c
+++ b/bootstrap/seed/fermix1.c
@@ -1 +1,2 @@
+/* seed */
"""
        deep_report = abi_diff.analyze_pr_diff(seed_tcb_diff)
        self.assertEqual(deep_report.review_label, "review:deep")
        self.assertIn("impact:tcb", deep_report.impact_labels)
        self.assertIn("impact:seed", deep_report.impact_labels)
        md = abi_diff.render_pr_summary_markdown(deep_report)
        self.assertIn("`review:deep`", md)
        self.assertIn("`impact:tcb`", md)
        self.assertIn("`impact:seed`", md)

        wf_text = (Path(__file__).resolve().parents[1] / ".github/workflows/pr-abi-comment.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("issues: write", wf_text)
        for lbl in ("review:fast", "review:standard", "review:deep", "impact:abi", "impact:tcb", "impact:seed"):
            self.assertIn(lbl, wf_text)


    def test_render_pr_summary_has_collapsible_zh_i18n(self) -> None:
        report = abi_diff.analyze_pr_diff(
            "diff --git a/docs/guide.md b/docs/guide.md\n--- a/docs/guide.md\n+++ b/docs/guide.md\n@@ -1 +1 @@\n-a\n+b\n",
            base_ref="origin/main",
            head_ref="HEAD",
        )
        md = abi_diff.render_pr_summary_markdown(report)
        self.assertIn("<details>\n<summary>简体中文</summary>", md)
        self.assertIn("</details>", md)
        self.assertIn("无 ABI 变更", md)
        self.assertIn("L1 · 契约与 ABI 面", md)
        self.assertIn("L2 · 能力与 TCB 边界", md)
        self.assertIn("L3 · 测试与熵健康", md)
        self.assertLess(md.index("<details>"), md.index("## Fermix PR ABI & Structured Diff Summary"))

if __name__ == "__main__":
    unittest.main()
