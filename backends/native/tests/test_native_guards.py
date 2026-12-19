#!/usr/bin/env python3
"""Standalone fail-closed regression checks for the pure-Fermix native backends.

Verifies negative guard paths without external runtime dependencies:
CORE_ASSERT, CORE_DROP, capacity overflow, unwritable ELF64 output paths,
and ELF64 direct-emitter buffer overflow fail-closed behavior.
"""

from __future__ import annotations

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
NATIVE_DIR = ROOT / "backends" / "native"

MINIMAL_ENV = {
    "PATH": "/nonexistent",
    **{k: v for k, v in os.environ.items() if k in ("HOME", "LANG", "LC_ALL")},
}


def _load_build_module():
    spec = importlib.util.spec_from_file_location("fermix_native_build", NATIVE_DIR / "build.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(cmd: list[str], *, input_text: str | None = None, env: dict[str, str] | None = None):
    import subprocess

    return subprocess.run(
        cmd,
        cwd=ROOT,
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
        env=env or MINIMAL_ENV,
    )


class TestNativeGuards(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_native_guards_")
        cls.work = Path(cls._tmp.name)
        build = _load_build_module()
        cls.build = build
        cc = build.find_cc()
        cls.stage1 = build.build_stage1(cc=cc, out=cls.work / "fermix1_stage1")
        cls.native_bin = build.emit_and_build(
            cls.stage1,
            NATIVE_DIR / "fermix_native.fmx",
            cls.work / "fermix-native",
            cc=cc,
            work=cls.work,
        )
        cls.n1_bin = build.emit_and_build(
            cls.stage1,
            NATIVE_DIR / "fcore_to_x86_64.fmx",
            cls.work / "fcore_to_x86_64",
            cc=cc,
            work=cls.work,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _write_fcore(self, name: str, body: str) -> Path:
        path = self.work / name
        path.write_text(body, encoding="utf-8")
        return path

    def _assert_backend_fails_closed(self, fcore: Path, needle: str) -> None:
        n1 = _run([str(self.n1_bin)], input_text=fcore.read_text(encoding="utf-8"))
        self.assertNotEqual(n1.returncode, 0, "fcore_to_x86_64 must fail closed")
        self.assertIn(needle, n1.stderr)

        out_elf = self.work / (fcore.stem + ".elf")
        native = _run([str(self.native_bin), str(fcore), "-o", str(out_elf)])
        self.assertNotEqual(native.returncode, 0, "fermix-native must fail closed")
        self.assertIn(needle, native.stderr)
        self.assertFalse(out_elf.exists(), "fermix-native must not emit ELF output on failure")

    def test_core_assert_fails_closed(self) -> None:
        fcore = self._write_fcore(
            "assert.fcore2",
            "fn main() {\n  CORE_ASSERT x\n  CORE_TAGGED_RET[plain] const_i64(0)\n}\n",
        )
        self._assert_backend_fails_closed(fcore, "CORE_ASSERT")

    def test_core_drop_fails_closed(self) -> None:
        fcore = self._write_fcore(
            "drop.fcore2",
            "fn main() {\n  CORE_DROP[defer] x\n  CORE_TAGGED_RET[plain] const_i64(0)\n}\n",
        )
        self._assert_backend_fails_closed(fcore, "CORE_DROP")

    def test_capacity_overflow_fails_closed(self) -> None:
        lines = ["fn main() {"]
        lines.extend(f"  CORE_VALUE id{i}" for i in range(4200))
        lines.append("  CORE_TAGGED_RET[plain] const_i64(0)")
        lines.append("}")
        fcore = self._write_fcore("overflow.fcore2", "\n".join(lines) + "\n")
        self._assert_backend_fails_closed(fcore, "capacity overflow")

    def test_unwritable_output_path_fails_closed(self) -> None:
        fcore = self._write_fcore(
            "minimal.fcore2",
            "fn main() {\n  CORE_TAGGED_RET[plain] const_i64(0)\n}\n",
        )
        out_elf = self.work / "missing_dir" / "out.elf"
        proc = _run([str(self.native_bin), str(fcore), "-o", str(out_elf)])
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("failed to write ELF64 file", proc.stderr)
        self.assertFalse(out_elf.exists())

    def test_elf64_direct_overflow_fails_closed(self) -> None:
        out_dir = self.work / "elf64_out"
        out_dir.mkdir()
        src = (NATIVE_DIR / "elf64_direct.fmx").read_text(encoding="utf-8")
        src = src.replace("const BUF_CAP: i64 = 4096;", "const BUF_CAP: i64 = 128;")
        src = src.replace("/tmp/fermix-verify", str(out_dir))
        src_path = self.work / "elf64_direct_overflow.fmx"
        src_path.write_text(src, encoding="utf-8")
        binary = self.build.emit_and_build(
            self.stage1,
            src_path,
            self.work / "elf64_direct_overflow",
            cc=self.build.find_cc(),
            work=self.work,
        )
        proc = _run([str(binary)])
        self.assertNotEqual(proc.returncode, 0, "elf64_direct must fail closed on overflow")
        self.assertIn("overflow", proc.stderr.lower())
        self.assertEqual(list(out_dir.iterdir()), [], "no ELF artifact may be written on overflow")

    def test_negative_guard_binaries_do_not_need_path_tools(self) -> None:
        # Re-run a normal guard check with an explicitly empty PATH to prove
        # the host binaries invoke no external assembler/linker/toolchain.
        fcore = self._write_fcore(
            "assert_path.fcore2",
            "fn main() {\n  CORE_ASSERT x\n  CORE_TAGGED_RET[plain] const_i64(0)\n}\n",
        )
        proc = _run([str(self.native_bin), str(fcore), "-o", str(self.work / "x.elf")])
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("CORE_ASSERT", proc.stderr)


if __name__ == "__main__":
    unittest.main()
