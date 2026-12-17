"""End-to-end Stage-1 DX tests for #202 part 2:
- `fermix capabilities` (`fmx-capabilities-v1` manifest) and `version --format=json`
- `fermix explain-abi` and `fermix export-h --explain-abi` from shared `AbiModule`
- Stable `fix_id` enrichment in `fermix check --format=json`
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SEED_C = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_DIR = REPO_ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"
MANIFEST_PATH = REPO_ROOT / "ssot" / "manifest.json"
RESILIENT_FIXTURE = "examples/resilient_export.fmx"


def _find_cc() -> str:
    for cand in (os.environ.get("CC"), "gcc", "clang", "cc"):
        if cand:
            resolved = shutil.which(cand)
            if resolved:
                return resolved
    raise RuntimeError("No C compiler found (set CC or install gcc/clang)")


def _build_stage1(work: Path) -> Path:
    cc = _find_cc()
    exe = ".exe" if os.name == "nt" else ""
    out = work / f"fermix1{exe}"
    common = [
        "-O2",
        "-fwrapv",
        "-Wall",
        "-Wextra",
        "-Werror",
        str(SEED_C),
        str(RUNTIME_C),
        f"-I{RUNTIME_DIR}",
        "-o",
        str(out),
    ]
    last_err = ""
    for std in ("c23", "c2x"):
        proc = subprocess.run(
            [cc, f"-std={std}", *common],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and out.is_file():
            return out
        last_err = (proc.stderr or proc.stdout).strip()
    raise RuntimeError(f"Failed to build Stage-1 seed with {cc}: {last_err[:500]}")


def _run(stage1: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(stage1), *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def _json_obj(raw: str, label: str) -> dict[str, Any]:
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise TypeError(f"{label} must decode to a JSON object")
    return parsed


class Stage1DxCapabilitiesTests(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    work: Path
    stage1: Path

    @classmethod
    def setUpClass(cls) -> None:
        if not SEED_C.is_file():
            raise RuntimeError(f"Missing Stage-1 seed source: {SEED_C}")
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_dx_caps_")
        cls.work = Path(cls._tmp.name)
        cls.stage1 = _build_stage1(cls.work)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_capabilities_manifest_and_version_json(self) -> None:
        manifest = _json_obj(MANIFEST_PATH.read_text(encoding="utf-8"), "manifest")

        proc = _run(self.stage1, ["capabilities"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        caps = _json_obj(proc.stdout, "capabilities")
        self.assertEqual(caps.get("schema"), "fmx-capabilities-v1")
        self.assertEqual(caps.get("compiler"), "fermix")
        self.assertEqual(caps.get("version"), manifest["compiler_version"])
        self.assertEqual(caps.get("abi"), manifest["abi_version"])
        self.assertEqual(caps.get("abi_protocol"), manifest["abi_protocol"])

        commands = caps.get("commands")
        self.assertIsInstance(commands, list)
        for cmd in (
            "check",
            "emit",
            "build",
            "run",
            "test",
            "export-h",
            "explain-abi",
            "import-h",
            "bindgen-rust",
            "emit-fmxi",
            "emit-core",
            "emit-fcore-v2",
            "capabilities",
            "version",
        ):
            self.assertIn(cmd, commands)

        profiles = caps.get("profiles")
        self.assertIsInstance(profiles, list)
        for prof in ("hosted", "freestanding", "audit", "verify", "library", "kernel"):
            self.assertIn(prof, profiles)

        c_stds = caps.get("c_standards")
        self.assertEqual(c_stds, ["c23", "c99", "c89"])

        features = caps.get("features")
        self.assertIsInstance(features, list)
        for feat in (
            "dyn_interface",
            "escaping_closures",
            "async_await",
            "library_trap_hook",
            "json_diagnostics",
            "diagnostic_fix_ids",
            "explain_abi",
        ):
            self.assertIn(feat, features)

        proc_fmt = _run(self.stage1, ["capabilities", "--format=json"])
        self.assertEqual(proc_fmt.returncode, 0, proc_fmt.stderr)
        self.assertEqual(proc_fmt.stdout, proc.stdout)

        ver = _run(self.stage1, ["version", "--format=json"])
        self.assertEqual(ver.returncode, 0, ver.stderr)
        ver_obj = _json_obj(ver.stdout, "version --format=json")
        self.assertEqual(ver_obj.get("compiler"), "fermix")
        self.assertEqual(ver_obj.get("abi"), manifest["abi_version"])

    def test_explain_abi_and_export_h_explain_abi_parity(self) -> None:
        standalone = _run(self.stage1, ["explain-abi", RESILIENT_FIXTURE])
        self.assertEqual(standalone.returncode, 0, standalone.stderr)
        report = standalone.stdout

        self.assertIn("Fermix ABI Boundary Report", report)
        self.assertIn("Module: resilient_export", report)
        self.assertIn("struct Money: frozen (C layout, 2 fields)", report)
        self.assertIn("field cents: i64 -> C: int64_t", report)
        self.assertIn("field currency_code: u32 -> C: uint32_t", report)
        self.assertIn("struct Account: resilient (opaque C handle", report)
        self.assertIn("fmx_vwt_resilient_export_Account", report)
        self.assertIn("C signature: Money money_add(Money a, Money b);", report)
        self.assertIn(
            "C signature: int64_t account_deposit(Account * FMX_RESTRICT acc, Money amount);",
            report,
        )
        self.assertIn("param acc: Account [mode: inout (mutable borrow)]", report)
        self.assertIn("using: none (pure)", report)

        via_export_h = _run(self.stage1, ["export-h", "--explain-abi", RESILIENT_FIXTURE])
        self.assertEqual(via_export_h.returncode, 0, via_export_h.stderr)
        self.assertEqual(via_export_h.stdout, report)

    def test_explain_abi_modes_and_using_capabilities(self) -> None:
        src = self.work / "abi_modes.fmx"
        src.write_text(
            "module abi_modes;\n"
            "frozen struct Vec2 {\n"
            "    pub x: f64,\n"
            "    pub y: f64,\n"
            "}\n"
            'export "C" fn update_vec(inout dst: Vec2, in src: Vec2, sink tag: i64) -> i64 using (FFI, Mem) {\n'
            "    dst.x = src.x;\n"
            "    return tag;\n"
            "}\n",
            encoding="utf-8",
        )
        out_txt = self.work / "abi_modes_report.txt"
        proc = _run(self.stage1, ["explain-abi", str(src), "-o", str(out_txt)])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        text = out_txt.read_text(encoding="utf-8")
        self.assertIn("struct Vec2: frozen (C layout, 2 fields)", text)
        self.assertIn("using: FFI, Mem", text)
        self.assertIn("param dst: Vec2 [mode: inout (mutable borrow)]", text)
        self.assertIn("param src: Vec2 [mode: in (immutable borrow)]", text)
        self.assertIn("param tag: i64 [mode: sink (move/consume)]", text)

    def test_check_json_deterministic_fix_ids(self) -> None:
        cases = [
            (
                "let_mut.fmx",
                "module m_let_mut;\nfn main() -> i32 { let mut x: i64 = 1; return 0; }\n",
                "E1005",
                "replace_let_mut_with_var",
            ),
            (
                "dotless_struct.fmx",
                "module m_dotless;\nstruct Pt { x: i64 }\nfn f() -> Pt { return Pt { x: 1 }; }\nfn main() -> i32 { return 0; }\n",
                "E1005",
                "use_dot_struct_literal",
            ),
            (
                "unused_cap.fmx",
                "module m_unused;\nfn helper() -> i64 using (FFI) { return 42; }\nfn main() -> i32 { return 0; }\n",
                "E2008",
                "remove_unused_capability",
            ),
            (
                "missing_cap.fmx",
                "module m_missing;\nfn helper() -> i64 { raw(Mem) { return 1; } }\nfn main() -> i32 { return 0; }\n",
                "E2007",
                "add_missing_capability",
            ),
            (
                "fallback_none.fmx",
                "module m_fallback;\nfn main() -> i32 { let x: i64 = true; return x; }\n",
                "E1006",
                "none",
            ),
        ]

        for filename, code, expected_code, expected_fix_id in cases:
            with self.subTest(case=filename):
                path = self.work / filename
                path.write_text(code, encoding="utf-8")
                proc = _run(self.stage1, ["check", "--format=json", str(path)])
                self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                diags = json.loads(proc.stdout)
                self.assertIsInstance(diags, list)
                self.assertGreaterEqual(len(diags), 1)
                matched = [
                    d for d in diags
                    if d.get("code") == expected_code and d.get("fix_id") == expected_fix_id
                ]
                self.assertTrue(
                    matched,
                    f"Expected code={expected_code} fix_id={expected_fix_id}, got: {diags}",
                )
                for d in diags:
                    self.assertIn("hint", d)
                    self.assertIn("fix_id", d)
                    self.assertIsInstance(d["fix_id"], str)


if __name__ == "__main__":
    unittest.main()
