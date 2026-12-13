#!/usr/bin/env python3
"""Verify the Fermix Stage-1 self-hosting fixed-point bootstrap chain.

Modes:
  default:
    1. Stage-0 (`fermix build --std`) compiles `bootstrap/stage1/fermix1.fmx` -> `stage1`
    2. Stage-1 (`stage1`) compiles `bootstrap/stage1/fermix1.fmx` -> `stage2.c`
    3. System C23 compiler compiles `stage2.c` + `libfermix_std.a` -> `stage2`
    4. Stage-2 (`stage2`) compiles `bootstrap/stage1/fermix1.fmx` -> `stage3.c`
    5. Assert SHA-256(`stage2.c`) == SHA-256(`stage3.c`) (byte-for-byte fixed point).
    6. Compile and execute all Stage-1 feature modules (`bootstrap/stage1/tests/types_emit.fmx`,
       `bootstrap/stage1/tests/lowering.fmx`, `bootstrap/stage1/tests/checker.fmx`) using `stage2`.

  --from-seed:
    1. Compile `bootstrap/seed/fermix1.c` + `fermix_std.c` directly with the C23 compiler
       (zero Rust required) -> `stage1_seed`.
    2. `stage1_seed` compiles `bootstrap/stage1/fermix1.fmx` -> `stage2.c`.
    3. Assert SHA-256(`bootstrap/seed/fermix1.c`) == SHA-256(`stage2.c`).
    4. Compile and execute all Stage-1 feature modules (`bootstrap/stage1/tests/types_emit.fmx`,
       `bootstrap/stage1/tests/lowering.fmx`, `bootstrap/stage1/tests/checker.fmx`) using `stage1_seed`.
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


def verify_stage1_modules(root: Path, compiler: Path, cc: str, exe: str, work: Path) -> None:
    stage1_dir = root / "bootstrap" / "stage1"
    stage1_tests_dir = stage1_dir / "tests"
    std_c = root / "crates" / "fermix-std" / "runtime" / "fermix_std.c"
    std_inc = root / "crates" / "fermix-std" / "runtime"
    modules = ["types_emit", "lowering", "checker"]
    bins: dict[str, Path] = {}

    for mod in modules:
        src = stage1_tests_dir / f"{mod}.fmx"
        out_c = work / f"{mod}.c"
        out_bin = work / f"{mod}{exe}"
        subprocess.run([str(compiler), str(src), str(out_c)], cwd=root, check=True)
        subprocess.run(
            [
                cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(out_c),
                str(std_c),
                f"-I{std_inc}",
                "-o",
                str(out_bin),
            ],
            cwd=root,
            check=True,
        )
        bins[mod] = out_bin

    subprocess.run([str(bins["types_emit"])], cwd=root, check=True)
    subprocess.run([str(bins["lowering"])], cwd=root, check=True)

    for clean_src in [
        stage1_dir / "fermix1.fmx",
        stage1_tests_dir / "types_emit.fmx",
        stage1_tests_dir / "lowering.fmx",
        stage1_tests_dir / "checker.fmx",
    ]:
        diag = work / f"diag_{clean_src.name}.txt"
        subprocess.run([str(bins["checker"]), str(clean_src), str(diag)], cwd=root, check=True)

    neg_fixture = stage1_dir / "tests" / "test_checker.fmx"
    neg_diag = work / "diag_test_checker.txt"
    proc = subprocess.run([str(bins["checker"]), str(neg_fixture), str(neg_diag)], cwd=root)
    if proc.returncode == 0:
        raise RuntimeError("Stage-1 checker unexpectedly accepted negative fixture test_checker.fmx")
    diag_text = neg_diag.read_text(encoding="utf-8")
    for expected_code in ("E1010", "E2006", "E2007", "E2004", "E1008", "E1002"):
        if expected_code not in diag_text:
            raise RuntimeError(f"Stage-1 checker missing expected diagnostic {expected_code}")
    print("STAGE-1 MODULES VERIFIED (types_emit, lowering, checker self-compiled & passed)")
    examples_script = stage1_dir / "tests" / "verify_examples.py"
    if examples_script.is_file():
        subprocess.run(
            [sys.executable, str(examples_script), "--stage1", str(compiler), "--cc", cc],
            cwd=root,
            check=True,
        )
    all_examples_script = stage1_dir / "tests" / "verify_all_examples.py"
    if all_examples_script.is_file():
        subprocess.run(
            [sys.executable, str(all_examples_script), "--stage1", str(compiler), "--cc", cc],
            cwd=root,
            check=True,
        )
    stdlib_core = stage1_dir / "stdlib_core.fmx"
    if stdlib_core.is_file():
        sc_c = work / "stdlib_core.c"
        sc_bin = work / f"stdlib_core{exe}"
        subprocess.run([str(compiler), "emit", str(stdlib_core), str(sc_c)], cwd=root, check=True)
        subprocess.run(
            [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(sc_c), "-o", str(sc_bin)],
            cwd=root,
            check=True,
        )
        subprocess.run([str(sc_bin)], cwd=root, check=True)
    kernel_dir = root / "examples" / "prod_packet_kernel"
    if (kernel_dir / "packet_kernel.fmx").is_file():
        kp_prefix = work / "packet_kernel"
        subprocess.run(
            [str(compiler), "emit", "--lib", str(kernel_dir / "packet_kernel.fmx"), str(kp_prefix)],
            cwd=root,
            check=True,
        )
        host_bin = work / f"host_c_demo{exe}"
        subprocess.run(
            [
                cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{work}",
                str(kernel_dir / "host_c_demo.c"),
                f"{kp_prefix}.c",
                "-o",
                str(host_bin),
            ],
            cwd=root,
            check=True,
        )
        subprocess.run([str(host_bin)], cwd=root, check=True)
        subprocess.run(
            [sys.executable, str(kernel_dir / "host_python_demo.py"), "--c-src", f"{kp_prefix}.c"],
            cwd=root,
            check=True,
        )


def verify_from_seed(root: Path, src: Path, cc: str, exe: str) -> int:
    seed = root / "bootstrap" / "seed" / "fermix1.c"
    std_c = root / "crates" / "fermix-std" / "runtime" / "fermix_std.c"
    std_inc = root / "crates" / "fermix-std" / "runtime"
    if not seed.is_file():
        print(f"error: missing seed {seed}", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="fermix_seed_boot_") as tmp:
        work = Path(tmp)
        stage1 = work / f"stage1_seed{exe}"
        stage2_c = work / "stage2.c"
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
                str(stage1),
            ],
            cwd=root,
            check=True,
        )
        subprocess.run([str(stage1), str(src), str(stage2_c)], cwd=root, check=True)
        h_seed = sha256_file(seed)
        h2 = sha256_file(stage2_c)
        if h_seed != h2:
            print(f"SEED FIXED-POINT FAILED:\n  seed:     {h_seed}\n  stage2.c: {h2}", file=sys.stderr)
            return 1
        print(f"ZERO-RUST SEED BOOTSTRAP PASSED ({stage2_c.stat().st_size} bytes, SHA-256: {h2})")
        verify_stage1_modules(root, stage1, cc, exe, work)
        return 0


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    src = root / "bootstrap" / "stage1" / "fermix1.fmx"
    if not src.is_file():
        print(f"error: missing {src}", file=sys.stderr)
        return 1

    cc = find_c_compiler()
    exe = ".exe" if os.name == "nt" else ""
    if "--from-seed" in sys.argv[1:]:
        return verify_from_seed(root, src, cc, exe)

    fermix = find_fermix_bin(root)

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
        verify_stage1_modules(root, stage2, cc, exe, work)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
