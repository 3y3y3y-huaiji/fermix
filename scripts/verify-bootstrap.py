#!/usr/bin/env python3
"""Verify the Fermix Stage-1 self-hosting fixed-point bootstrap chain.

Chain:
  1. Stage-0 (`fermix build --std`) compiles `bootstrap/stage1/fermix1.fmx` -> `stage1`
  2. Stage-1 (`stage1`) compiles `bootstrap/stage1/fermix1.fmx` -> `stage2.c`
  3. System C23 compiler compiles `stage2.c` + `libfermix_std.a` -> `stage2`
  4. Stage-2 (`stage2`) compiles `bootstrap/stage1/fermix1.fmx` -> `stage3.c`
  5. Assert SHA-256(`stage2.c`) == SHA-256(`stage3.c`) (byte-for-byte fixed point).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def find_c_compiler() -> str:
    for candidate in [os.environ.get("CC"), "gcc", "clang"]:
        if candidate and shutil.which(candidate):
            return candidate
    raise RuntimeError("No C compiler (CC/gcc/clang) found on PATH")


def find_fermix_bin(root: Path) -> Path:
    exe = ".exe" if os.name == "nt" else ""
    env_bin = os.environ.get("FERMIX_BIN")
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)
    target_dir = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    for profile in ("release", "debug"):
        cand = target_dir / profile / f"fermix{exe}"
        if cand.is_file():
            return cand
    subprocess.run(["cargo", "build", "--bin", "fermix"], cwd=root, check=True)
    return target_dir / "debug" / f"fermix{exe}"


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    src = root / "bootstrap" / "stage1" / "fermix1.fmx"
    if not src.is_file():
        print(f"error: missing {src}", file=sys.stderr)
        return 1

    fermix = find_fermix_bin(root)
    cc = find_c_compiler()
    exe = ".exe" if os.name == "nt" else ""

    with tempfile.TemporaryDirectory(prefix="fermix_bootstrap_") as tmp:
        work = Path(tmp)
        cache_dir = work / "cache"
        stage1 = work / f"stage1{exe}"
        stage2_c = work / "stage2.c"
        stage2 = work / f"stage2{exe}"
        stage3_c = work / "stage3.c"

        env = os.environ.copy()
        env["FERMIX_CACHE_DIR"] = str(cache_dir)

        subprocess.run(
            [str(fermix), "build", "--std", str(src), "-o", str(stage1)],
            cwd=root,
            env=env,
            check=True,
        )
        subprocess.run([str(stage1), str(src), str(stage2_c)], cwd=root, check=True)

        std_libs = list(cache_dir.rglob("libfermix_std.a"))
        if not std_libs:
            print("error: libfermix_std.a not found in cache", file=sys.stderr)
            return 1
        std_lib = std_libs[0]

        subprocess.run(
            [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(stage2_c), str(std_lib), "-o", str(stage2)],
            cwd=root,
            check=True,
        )
        subprocess.run([str(stage2), str(src), str(stage3_c)], cwd=root, check=True)

        h2 = sha256_file(stage2_c)
        h3 = sha256_file(stage3_c)
        if h2 != h3:
            print(f"BOOTSTRAP FIXED-POINT FAILED:\n  stage2.c: {h2}\n  stage3.c: {h3}", file=sys.stderr)
            return 1

        print(f"BOOTSTRAP FIXED-POINT PASSED ({stage2_c.stat().st_size} bytes, SHA-256: {h2})")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
