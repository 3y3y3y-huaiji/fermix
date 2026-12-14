#!/usr/bin/env python3
"""Deterministic ABI v1.0 RC (`1.0-rc1`) golden snapshot verification gate.

Builds the zero-Rust Stage-1 compiler (`fermix1`) from `bootstrap/seed/fermix1.c`
(or uses `--compiler <path>`), regenerates all ABI v1.0 RC C header and Rust
binding outputs in a temporary directory, verifies key ABI contract invariants,
and diffs every generated file byte-for-byte against `tests/abi_v1_rc_golden/`.
"""

from __future__ import annotations

import argparse
import difflib
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GOLDEN_DIR = ROOT / "tests" / "abi_v1_rc_golden"


@dataclass(frozen=True)
class SnapshotSpec:
    """One deterministic ABI v1.0 RC output artifact to generate and verify."""

    golden_name: str
    subcommand: str
    source_rel: str
    extra_args: tuple[str, ...] = ()
    required_substrings: tuple[str, ...] = ()


ABI_V1_RC_SNAPSHOTS: tuple[SnapshotSpec, ...] = (
    SnapshotSpec(
        golden_name="test_abi_v1_rc_contracts.freestanding.c89.h",
        subcommand="export-h",
        source_rel="bootstrap/stage1/tests/test_abi_v1_rc_contracts.fmx",
        extra_args=("--profile=freestanding", "--c-std=c89"),
        required_substrings=(
            "#ifndef FERMIX_ABI_HEADER_H",
            "#define FMX_TRAP_OOB 1",
            "#define FMX_TRAP_ARITH 5",
            "void fermix_trap(uint32_t trap_code);",
            "FMX_RESTRICT",
        ),
    ),
    SnapshotSpec(
        golden_name="test_abi_v1_rc_contracts.freestanding.c99.h",
        subcommand="export-h",
        source_rel="bootstrap/stage1/tests/test_abi_v1_rc_contracts.fmx",
        extra_args=("--profile=freestanding", "--c-std=c99"),
        required_substrings=(
            "#pragma once",
            "#define FMX_TRAP_OOB 1",
            "#define FMX_TRAP_ARITH 5",
            "void fermix_trap(uint32_t trap_code);",
            "FMX_RESTRICT",
        ),
    ),
    SnapshotSpec(
        golden_name="test_abi_v1_rc_contracts.freestanding.c23.h",
        subcommand="export-h",
        source_rel="bootstrap/stage1/tests/test_abi_v1_rc_contracts.fmx",
        extra_args=("--profile=freestanding", "--c-std=c23"),
        required_substrings=(
            "#pragma once",
            "#define FMX_TRAP_OOB 1",
            "#define FMX_TRAP_ARITH 5",
            "void fermix_trap(uint32_t trap_code);",
            "FMX_RESTRICT",
        ),
    ),
    SnapshotSpec(
        golden_name="test_abi_v1_rc_contracts.rs",
        subcommand="bindgen-rust",
        source_rel="bootstrap/stage1/tests/test_abi_v1_rc_contracts.fmx",
        required_substrings=(
            "pub enum AbiStatus",
            "pub struct FixedLayoutFrame",
            "pub struct PtrWidthSpan",
            "fn abi_scalar_mix(",
            "fn abi_slice_sum(",
        ),
    ),
    SnapshotSpec(
        golden_name="resilient_export.h",
        subcommand="export-h",
        source_rel="examples/resilient_export.fmx",
        required_substrings=(
            "typedef struct Money",
            "typedef struct Account",
            "Money money_add(Money a, Money b);",
            "int64_t account_deposit(Account * FMX_RESTRICT acc, Money amount);",
        ),
    ),
    SnapshotSpec(
        golden_name="resilient_export.rs",
        subcommand="bindgen-rust",
        source_rel="examples/resilient_export.fmx",
        required_substrings=(
            "pub struct Money",
            "Opaque ABI-resilient Fermix handle.",
            "pub struct Account",
            "_private: [u8; 0],",
        ),
    ),
    SnapshotSpec(
        golden_name="widget_v1.h",
        subcommand="export-h",
        source_rel="examples/resilient_abi_upgrade/widget_v1.fmx",
        required_substrings=(
            "typedef struct Widget",
            "uint32_t widget_abi_version(void);",
            "uint64_t widget_size(void);",
            "uint64_t widget_align(void);",
        ),
    ),
    SnapshotSpec(
        golden_name="widget_v1.rs",
        subcommand="bindgen-rust",
        source_rel="examples/resilient_abi_upgrade/widget_v1.fmx",
        required_substrings=(
            "Opaque ABI-resilient Fermix handle.",
            "pub struct Widget",
            "_private: [u8; 0],",
            "pub fn widget_abi_version() -> u32",
        ),
    ),
)


def find_c_compiler() -> str:
    """Locate a C23-capable host compiler via CC / gcc / clang."""
    for candidate in (os.environ.get("CC"), "gcc", "clang"):
        if candidate and shutil.which(candidate):
            return candidate
    raise RuntimeError("No C compiler (CC/gcc/clang) found on PATH")


def build_stage1_from_seed(root: Path, work_dir: Path, cc: str) -> Path:
    """Compile zero-Rust Stage-1 `fermix1` directly from `bootstrap/seed/fermix1.c`."""
    seed = root / "bootstrap" / "seed" / "fermix1.c"
    std_c = root / "crates" / "fermix-std" / "runtime" / "fermix_std.c"
    std_inc = root / "crates" / "fermix-std" / "runtime"
    if not seed.is_file():
        raise FileNotFoundError(f"Missing C23 bootstrap seed: {seed}")
    if not std_c.is_file():
        raise FileNotFoundError(f"Missing Fermix C23 runtime: {std_c}")

    exe = ".exe" if os.name == "nt" else ""
    out_bin = work_dir / f"fermix1_abi_gate{exe}"
    subprocess.run(
        [
            cc,
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            str(seed),
            str(std_c),
            f"-I{std_inc}",
            "-o",
            str(out_bin),
        ],
        cwd=root,
        check=True,
    )
    return out_bin


def generate_snapshots(
    compiler: Path,
    root: Path,
    out_dir: Path,
    specs: tuple[SnapshotSpec, ...] = ABI_V1_RC_SNAPSHOTS,
) -> dict[str, bytes]:
    """Run `compiler` to regenerate all ABI v1.0 RC snapshots into `out_dir`."""
    generated: dict[str, bytes] = {}
    for spec in specs:
        src = root / spec.source_rel
        if not src.is_file():
            raise FileNotFoundError(f"Missing ABI fixture source: {src}")
        out_path = out_dir / spec.golden_name
        cmd = [
            str(compiler),
            spec.subcommand,
            *spec.extra_args,
            str(src),
            "-o",
            str(out_path),
        ]
        subprocess.run(cmd, cwd=root, check=True)
        generated[spec.golden_name] = out_path.read_bytes()
    return generated


def verify_vwt_fmx1_signature(root: Path) -> list[str]:
    """Verify the canonical `"FMX1"` (0x464D_5831) resilient VWT signature remains locked."""
    errors: list[str] = []
    resilient_rs = root / "crates" / "fermix-abi" / "src" / "resilient.rs"
    if resilient_rs.is_file():
        text = resilient_rs.read_text(encoding="utf-8")
        if "0x464D_5831" not in text and "FMX1" not in text:
            errors.append(
                'crates/fermix-abi/src/resilient.rs: missing canonical "FMX1" (0x464D_5831) VWT magic'
            )
    spec_md = root / "SPEC.md"
    if spec_md.is_file():
        spec_text = spec_md.read_text(encoding="utf-8")
        if "FMX1" not in spec_text:
            errors.append('SPEC.md: missing canonical "FMX1" resilient VWT ABI specification')
    return errors


def diff_snapshots(
    generated: dict[str, bytes],
    golden_dir: Path,
    specs: tuple[SnapshotSpec, ...] = ABI_V1_RC_SNAPSHOTS,
) -> list[str]:
    """Compare regenerated snapshots byte-for-byte against `golden_dir`."""
    errors: list[str] = []
    for spec in specs:
        name = spec.golden_name
        actual_bytes = generated.get(name)
        if actual_bytes is None:
            errors.append(f"{name}: snapshot was not generated")
            continue

        actual_text = actual_bytes.decode("utf-8", errors="replace")
        for needle in spec.required_substrings:
            if needle not in actual_text:
                errors.append(f"{name}: missing required ABI v1.0 RC contract token `{needle}`")

        golden_path = golden_dir / name
        if not golden_path.is_file():
            errors.append(
                f"{name}: missing golden snapshot file at {golden_path.as_posix()} "
                "(run `python3 scripts/verify-abi-v1-rc.py --update` if intentionally updating)"
            )
            continue

        expected_bytes = golden_path.read_bytes()
        if actual_bytes != expected_bytes:
            expected_lines = expected_bytes.decode("utf-8", errors="replace").splitlines(
                keepends=True
            )
            actual_lines = actual_text.splitlines(keepends=True)
            diff_text = "".join(
                difflib.unified_diff(
                    expected_lines,
                    actual_lines,
                    fromfile=f"golden/{name}",
                    tofile=f"generated/{name}",
                )
            )
            errors.append(f"{name}: ABI v1.0 RC golden snapshot mismatch:\n{diff_text}")

    return errors


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify Fermix ABI v1.0 RC (`1.0-rc1`) golden snapshots."
    )
    parser.add_argument(
        "--compiler",
        type=Path,
        default=None,
        help="Path to an existing Stage-1 `fermix1` executable (default: build from bootstrap/seed/fermix1.c).",
    )
    parser.add_argument(
        "--golden-dir",
        type=Path,
        default=DEFAULT_GOLDEN_DIR,
        help="Directory containing checked-in golden ABI snapshots.",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="Overwrite golden snapshot files with freshly generated Stage-1 outputs.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    golden_dir: Path = args.golden_dir

    with tempfile.TemporaryDirectory(prefix="fermix_abi_v1_rc_") as tmp:
        work_dir = Path(tmp)
        if args.compiler is not None:
            compiler = args.compiler.resolve()
            if not compiler.is_file():
                print(f"error: specified --compiler does not exist: {compiler}", file=sys.stderr)
                return 1
        else:
            cc = find_c_compiler()
            compiler = build_stage1_from_seed(ROOT, work_dir, cc)

        gen_dir = work_dir / "generated"
        gen_dir.mkdir(parents=True, exist_ok=True)
        generated = generate_snapshots(compiler, ROOT, gen_dir)

        if args.update:
            golden_dir.mkdir(parents=True, exist_ok=True)
            for name, payload in generated.items():
                (golden_dir / name).write_bytes(payload)
            print(
                f"Updated {len(generated)} ABI v1.0 RC golden snapshots in "
                f"{golden_dir.relative_to(ROOT).as_posix() if golden_dir.is_relative_to(ROOT) else golden_dir}."
            )
            return 0

        errors = verify_vwt_fmx1_signature(ROOT)
        errors.extend(diff_snapshots(generated, golden_dir))
        if errors:
            print("ABI v1.0 RC golden snapshot gate FAILED:", file=sys.stderr)
            for err in errors:
                print(f"\n{err}", file=sys.stderr)
            return 1

    print(
        f"ABI v1.0 RC golden snapshot gate PASSED: {len(ABI_V1_RC_SNAPSHOTS)} snapshots "
        "matched byte-for-byte (C89/C99/C23 freestanding headers, Rust bindings, and resilient FMX1 ABI)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
