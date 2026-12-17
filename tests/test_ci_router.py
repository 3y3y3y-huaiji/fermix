#!/usr/bin/env python3
"""Unit tests for the Explicit CI Manifest Router (.github/ci-routes.json + scripts/ci_router.py)."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = REPO_ROOT / ".github" / "ci-routes.json"
ROUTER_PATH = REPO_ROOT / "scripts" / "ci_router.py"
CI_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"


def _load_router_module() -> Any:
    spec = importlib.util.spec_from_file_location("ci_router", ROUTER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


router = _load_router_module()


class TestCIManifestRouter(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest = router.load_manifest(MANIFEST_PATH)

    def test_manifest_schema_and_existing_paths(self) -> None:
        self.assertEqual(self.manifest["schema"], "fermix-ci-routes-v1")
        for ev in ("push", "merge_group", "workflow_dispatch"):
            self.assertIn(ev, self.manifest["always_full_events"])
        for req_path in (
            ".github/ci-routes.json",
            "scripts/ci_router.py",
            ".github/workflows/ci.yml",
        ):
            self.assertIn(req_path, self.manifest["always_full_paths"])
            self.assertTrue(
                (REPO_ROOT / req_path).exists(),
                f"always_full_paths entry does not exist: {req_path}",
            )

        # Verify all tracked top-level entries are registered in known_top_level_paths
        known = set(self.manifest["known_top_level_paths"])
        git_proc = subprocess.run(
            ["git", "ls-tree", "--name-only", "HEAD"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        if git_proc.returncode == 0:
            tracked_top = {
                line.strip() for line in git_proc.stdout.splitlines() if line.strip()
            }
            missing_from_manifest = tracked_top - known
            self.assertEqual(
                missing_from_manifest,
                set(),
                f"Tracked top-level paths missing from known_top_level_paths: {missing_from_manifest}",
            )
            stale_in_manifest = known - tracked_top
            # Allow any newly added untracked top-level path on disk, reject truly nonexistent ones
            truly_stale = {p for p in stale_in_manifest if not (REPO_ROOT / p).exists()}
            self.assertEqual(
                truly_stale,
                set(),
                f"Stale top-level paths in known_top_level_paths: {truly_stale}",
            )

        # Verify every lane pattern resolves to an existing file, directory prefix, or glob match
        for lane_name in router.REQUIRED_LANES:
            self.assertIn(lane_name, self.manifest["lanes"])
            patterns = self.manifest["lanes"][lane_name].get("patterns", [])
            for pat in patterns:
                if pat.endswith("/**"):
                    prefix = pat[: -len("/**")]
                    self.assertTrue(
                        (REPO_ROOT / prefix).exists(),
                        f"Lane {lane_name!r} prefix does not exist: {prefix}",
                    )
                elif any(ch in pat for ch in ("*", "?", "[")):
                    matches = list(REPO_ROOT.glob(pat))
                    self.assertTrue(
                        len(matches) > 0,
                        f"Lane {lane_name!r} glob matches no files: {pat}",
                    )
                else:
                    self.assertTrue(
                        (REPO_ROOT / pat).exists(),
                        f"Lane {lane_name!r} concrete path does not exist: {pat}",
                    )

    def test_merge_group_and_push_force_full(self) -> None:
        for event in ("merge_group", "push", "workflow_dispatch"):
            res = router.compute_routes(
                self.manifest,
                event=event,
                files=["README.md"],
            )
            self.assertEqual(res["mode"], "full")
            self.assertTrue(all(res["lanes"].values()), f"{event} must enable all lanes")

    def test_docs_only_pr_runs_only_governance(self) -> None:
        res = router.compute_routes(
            self.manifest,
            event="pull_request",
            files=["README.md", "docs/STAGE0_FREEZE.md"],
        )
        self.assertEqual(res["mode"], "pr-routed")
        self.assertEqual(
            res["lanes"],
            {
                "governance": True,
                "compiler_bootstrap": False,
                "abi_and_examples": False,
                "stress_and_asm": False,
                "lean_formal": False,
                "tools_and_editor": False,
            },
        )

    def test_docs_abi_pr_enables_abi_lane(self) -> None:
        res = router.compute_routes(
            self.manifest,
            event="pull_request",
            files=["docs/abi.md"],
        )
        self.assertEqual(res["mode"], "pr-routed")
        self.assertEqual(
            res["lanes"],
            {
                "governance": True,
                "compiler_bootstrap": False,
                "abi_and_examples": True,
                "stress_and_asm": False,
                "lean_formal": False,
                "tools_and_editor": False,
            },
        )

    def test_tools_only_pr_enables_governance_and_tools(self) -> None:
        res = router.compute_routes(
            self.manifest,
            event="pull_request",
            files=["tools/fermix-fmt/fermix_fmt.py"],
        )
        self.assertEqual(res["mode"], "pr-routed")
        self.assertEqual(
            res["lanes"],
            {
                "governance": True,
                "compiler_bootstrap": False,
                "abi_and_examples": False,
                "stress_and_asm": False,
                "lean_formal": False,
                "tools_and_editor": True,
            },
        )

    def test_stage1_compiler_pr_enables_compiler_abi_stress_lean(self) -> None:
        res = router.compute_routes(
            self.manifest,
            event="pull_request",
            files=["bootstrap/stage1/src/emit_c23.fmx"],
        )
        self.assertEqual(res["mode"], "pr-routed")
        self.assertEqual(
            res["lanes"],
            {
                "governance": True,
                "compiler_bootstrap": True,
                "abi_and_examples": True,
                "stress_and_asm": True,
                "lean_formal": True,
                "tools_and_editor": False,
            },
        )

    def test_always_full_path_forces_full(self) -> None:
        for full_path in (
            ".github/ci-routes.json",
            "scripts/ci_router.py",
            ".github/workflows/ci.yml",
        ):
            res = router.compute_routes(
                self.manifest,
                event="pull_request",
                files=[full_path],
            )
            self.assertEqual(res["mode"], "full", f"{full_path} must force full mode")
            self.assertTrue(all(res["lanes"].values()))

    def test_unknown_top_level_path_fails_closed_full(self) -> None:
        res = router.compute_routes(
            self.manifest,
            event="pull_request",
            files=["new_dir/foo.txt"],
        )
        self.assertEqual(res["mode"], "full")
        self.assertIn("new_dir", res["reason"])
        self.assertTrue(all(res["lanes"].values()))

    def test_missing_shas_without_files_fails_closed_full(self) -> None:
        res = router.compute_routes(
            self.manifest,
            event="pull_request",
            base_sha=None,
            head_sha=None,
            files=None,
        )
        self.assertEqual(res["mode"], "full")
        self.assertTrue(all(res["lanes"].values()))

    def test_cli_outputs_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "github_output.txt"
            sum_file = Path(tmpdir) / "step_summary.md"
            proc = subprocess.run(
                [
                    "python3",
                    str(ROUTER_PATH),
                    "--manifest",
                    str(MANIFEST_PATH),
                    "--event",
                    "pull_request",
                    "--files",
                    "docs/abi.md",
                    "--github-output",
                    str(out_file),
                    "--step-summary",
                    str(sum_file),
                    "--json",
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["mode"], "pr-routed")
            self.assertTrue(payload["lanes"]["governance"])
            self.assertTrue(payload["lanes"]["abi_and_examples"])
            self.assertFalse(payload["lanes"]["lean_formal"])

            out_text = out_file.read_text(encoding="utf-8")
            self.assertIn("mode=pr-routed\n", out_text)
            self.assertIn("abi_and_examples=true\n", out_text)
            self.assertIn("lean_formal=false\n", out_text)

            sum_text = sum_file.read_text(encoding="utf-8")
            self.assertIn("### CI Manifest Route", sum_text)
            self.assertIn("`abi_and_examples`", sum_text)

    def test_ci_workflow_invokes_router_and_preserves_required_job_names(self) -> None:
        ci_text = CI_WORKFLOW_PATH.read_text(encoding="utf-8")
        self.assertIn("scripts/ci_router.py", ci_text)
        for required_name in (
            "name: CI Manifest Route",
            "name: Governance, Format & Clippy",
            "name: Lean 4.36 Triple-Check Gate",
            "name: Test Matrix (${{ matrix.os }})",
        ):
            self.assertIn(
                required_name,
                ci_text,
                f"Required job display name missing from ci.yml: {required_name}",
            )
        # Ensure no job-level `if:` skip on lean-triple-check or test-matrix
        for job_id in ("lean-triple-check", "test-matrix"):
            m = re.search(
                rf"(?m)^  {re.escape(job_id)}:\n(.*?)(?=^  [a-zA-Z0-9_-]+:|\Z)",
                ci_text,
                re.DOTALL,
            )
            self.assertIsNotNone(m, f"Job {job_id!r} not found in ci.yml")
            job_block = m.group(1)
            steps_idx = job_block.find("\n    steps:")
            self.assertGreater(steps_idx, 0)
            header = job_block[:steps_idx]
            self.assertNotRegex(
                header,
                r"(?m)^    if:",
                f"Job {job_id!r} must not have a job-level `if:` skip (breaks Rulesets)",
            )


if __name__ == "__main__":
    unittest.main()
