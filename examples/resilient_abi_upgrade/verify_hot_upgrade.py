#!/usr/bin/env python3
"""One-command end-to-end proof of Fermix Resilient ABI v1.0 -> v1.1 hot-upgrade.

Proves:
  1. Stage-1 `fermix1 emit --lib` compiles `widget_v1.fmx` (size=16) -> `libwidget.so`
     with ISO C23 `-Wall -Wextra -Werror`.
  2. `rust_host/main.rs` (`#![forbid(unsafe_code)]`, zero external crates) compiles
     ONCE into `rust_host_bin`; its SHA-256 digest is recorded.
  3. `rust_host_bin libwidget.so` runs against v1.0 -> `abi=v1.0 size=16 align=8 score=115 drops=1`.
  4. Stage-1 `fermix1 emit --lib` compiles `widget_v1_1.fmx` (size=32, +2 fields) and
     overwrites `libwidget.so` IN PLACE.
  5. The EXACT SAME UNRECOMPILED `rust_host_bin` (SHA-256 verified identical!) runs
     against the hot-upgraded `libwidget.so` -> `abi=v1.1 size=32 align=8 score=115 drops=1`.
  6. `host_c_asan.c` compiled with `-fsanitize=address,undefined` exercises both v1.0
     and v1.1 `.so` libraries with zero UB and zero memory leaks.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Sequence


def detect_cc(requested_cc: str | None) -> list[str]:
    """Resolve a C23 compiler via --cc -> $CC -> gcc -> clang -> zig cc."""
    candidates: list[list[str]] = []
    if requested_cc:
        candidates.append(shlex.split(requested_cc))
    else:
        env_cc = os.environ.get("CC", "").strip()
        if env_cc:
            candidates.append(shlex.split(env_cc))
        candidates.extend([["gcc"], ["clang"], ["zig", "cc"]])

    for cmd in candidates:
        exe = cmd[0]
        if Path(exe).is_file():
            return [str(Path(exe).resolve()), *cmd[1:]]
        resolved = shutil.which(exe)
        if resolved:
            return [resolved, *cmd[1:]]

    raise RuntimeError(
        "No C23 compiler found. Set CC or install gcc, clang, or zig."
    )


def detect_rustc() -> str:
    rustc = shutil.which("rustc")
    if rustc:
        return rustc
    raise RuntimeError("`rustc` not found on PATH.")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def run_cmd(
    cmd: Sequence[str],
    cwd: Path,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        list(cmd),
        cwd=str(cwd),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command failed (exit {proc.returncode}): {' '.join(cmd)}\n"
            f"--- stdout ---\n{proc.stdout}\n"
            f"--- stderr ---\n{proc.stderr}"
        )
    return proc


def build_stage1_from_seed(
    cc: list[str], repo_root: Path, workdir: Path
) -> Path:
    seed_c = repo_root / "bootstrap" / "seed" / "fermix1.c"
    std_c = repo_root / "crates" / "fermix-std" / "runtime" / "fermix_std.c"
    std_inc = std_c.parent
    if not seed_c.is_file():
        raise RuntimeError(f"Missing seed compiler source: {seed_c}")
    if not std_c.is_file():
        raise RuntimeError(f"Missing Fermix runtime source: {std_c}")

    stage1_bin = workdir / "fermix1"
    run_cmd(
        [
            *cc,
            "-std=c23",
            "-O2",
            str(seed_c),
            str(std_c),
            f"-I{std_inc}",
            "-o",
            str(stage1_bin),
        ],
        cwd=repo_root,
    )
    run_cmd([str(stage1_bin), "version"], cwd=repo_root)
    return stage1_bin


def compile_widget_so(
    stage1: Path,
    cc: list[str],
    repo_root: Path,
    example_dir: Path,
    fmx_path: Path,
    emit_prefix: Path,
    so_out: Path,
    extra_cflags: Sequence[str] = (),
) -> None:
    diag_file = emit_prefix.with_suffix(".diag")
    run_cmd(
        [str(stage1), "check", str(fmx_path), str(diag_file)],
        cwd=repo_root,
    )
    run_cmd(
        [str(stage1), "emit", "--lib", str(fmx_path), str(emit_prefix)],
        cwd=repo_root,
    )
    emitted_c = emit_prefix.with_suffix(".c")
    state_c = example_dir / "widget_state.c"
    run_cmd(
        [
            *cc,
            "-shared",
            "-fPIC",
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            *extra_cflags,
            str(emitted_c),
            str(state_c),
            f"-I{emit_prefix.parent}",
            "-o",
            str(so_out),
        ],
        cwd=repo_root,
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify Fermix Resilient ABI v1.0 -> v1.1 hot-upgrade."
    )
    parser.add_argument(
        "--stage1",
        type=Path,
        default=None,
        help="Path to an existing Stage-1 `fermix1` binary (otherwise built from bootstrap/seed/fermix1.c).",
    )
    parser.add_argument(
        "--cc",
        type=str,
        default=None,
        help="Override C23 compiler (default: $CC -> gcc -> clang -> zig cc).",
    )
    args = parser.parse_args()

    example_dir = Path(__file__).resolve().parent
    repo_root = example_dir.parent.parent
    cc = detect_cc(args.cc)
    rustc = detect_rustc()
    is_linux = platform.system() == "Linux"
    dl_flags = ["-ldl"] if is_linux else []

    with tempfile.TemporaryDirectory(prefix="fermix_resilient_abi_") as tmp:
        workdir = Path(tmp)

        if args.stage1 is not None:
            stage1 = args.stage1.resolve()
            if not stage1.is_file():
                raise RuntimeError(f"--stage1 binary not found: {stage1}")
        else:
            stage1 = build_stage1_from_seed(cc, repo_root, workdir)

        live_so = workdir / "libwidget.so"
        v1_so_copy = workdir / "libwidget_v1_0.so"
        v1_1_so_copy = workdir / "libwidget_v1_1.so"

        # Step 1: Compile widget_v1.fmx -> libwidget.so (v1.0, size=16)
        compile_widget_so(
            stage1=stage1,
            cc=cc,
            repo_root=repo_root,
            example_dir=example_dir,
            fmx_path=example_dir / "widget_v1.fmx",
            emit_prefix=workdir / "widget_v1",
            so_out=live_so,
        )
        shutil.copy2(live_so, v1_so_copy)
        print("[Step 1] Compiled widget_v1.fmx -> libwidget.so (v1.0)")

        # Step 2: Compile zero-unsafe Rust host ONCE (zero external crates)
        rlib_path = workdir / "libfermix_dyn.rlib"
        rust_bin = workdir / "rust_host_bin"
        run_cmd(
            [
                rustc,
                "--edition=2021",
                "--crate-type=rlib",
                "--crate-name=fermix_dyn",
                "-O",
                str(example_dir / "rust_host" / "fermix_dyn.rs"),
                "-o",
                str(rlib_path),
            ],
            cwd=repo_root,
        )
        run_cmd(
            [
                rustc,
                "--edition=2021",
                "-O",
                str(example_dir / "rust_host" / "main.rs"),
                "--extern",
                f"fermix_dyn={rlib_path}",
                "-o",
                str(rust_bin),
            ],
            cwd=repo_root,
        )
        host_sha_before = sha256_file(rust_bin)
        print(
            f"[Step 2] Compiled zero-unsafe rust_host_bin ONCE (SHA-256: {host_sha_before})"
        )

        # Step 3: Run rust_host_bin against v1.0 libwidget.so
        v1_run = run_cmd([str(rust_bin), str(live_so)], cwd=workdir)
        v1_line = v1_run.stdout.strip()
        print(f"[Step 3] {v1_line}")
        expected_v1 = "Rust host OK: abi=v1.0 size=16 align=8 score=115 drops=1"
        if v1_line != expected_v1:
            raise AssertionError(
                f"v1.0 mismatch:\n  expected: {expected_v1}\n  actual:   {v1_line}"
            )

        # Step 4: Compile widget_v1_1.fmx -> overwrite libwidget.so IN PLACE (v1.1, size=32)
        compile_widget_so(
            stage1=stage1,
            cc=cc,
            repo_root=repo_root,
            example_dir=example_dir,
            fmx_path=example_dir / "widget_v1_1.fmx",
            emit_prefix=workdir / "widget_v1_1",
            so_out=live_so,
        )
        shutil.copy2(live_so, v1_1_so_copy)
        print(
            "[Step 4] Hot-upgraded libwidget.so IN PLACE with widget_v1_1.fmx (v1.1, size=32)"
        )

        # Step 5: Run EXACT SAME UNRECOMPILED rust_host_bin against v1.1 libwidget.so
        host_sha_after = sha256_file(rust_bin)
        if host_sha_after != host_sha_before:
            raise AssertionError(
                f"rust_host_bin SHA-256 changed! {host_sha_before} != {host_sha_after}"
            )
        v1_1_run = run_cmd([str(rust_bin), str(live_so)], cwd=workdir)
        v1_1_line = v1_1_run.stdout.strip()
        print(
            f"[Step 5] {v1_1_line} (host SHA-256 unchanged: {host_sha_after[:16]}...)"
        )
        expected_v1_1 = "Rust host OK: abi=v1.1 size=32 align=8 score=115 drops=1"
        if v1_1_line != expected_v1_1:
            raise AssertionError(
                f"v1.1 mismatch:\n  expected: {expected_v1_1}\n  actual:   {v1_1_line}"
            )

        # Step 6: Run C23 ASan + UBSan host against both v1.0 and v1.1 .so
        asan_bin = workdir / "host_c_asan"
        run_cmd(
            [
                *cc,
                "-std=c23",
                "-O1",
                "-g",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                str(example_dir / "host_c_asan.c"),
                *dl_flags,
                "-o",
                str(asan_bin),
            ],
            cwd=repo_root,
        )
        asan_env = os.environ.copy()
        asan_env.setdefault("UBSAN_OPTIONS", "print_stacktrace=1:halt_on_error=1")
        asan_run = run_cmd(
            [str(asan_bin), str(v1_so_copy), str(v1_1_so_copy)],
            cwd=workdir,
            env=asan_env,
        )
        asan_lines = [
            line.strip()
            for line in asan_run.stdout.splitlines()
            if line.strip()
        ]
        for line in asan_lines:
            print(f"[Step 6] {line}")

        expected_asan = [
            "C23 ASan+UBSan host OK: abi=v1.0 size=16 align=8 score=115 drops=2",
            "C23 ASan+UBSan host OK: abi=v1.1 size=32 align=8 score=115 drops=2",
        ]
        if asan_lines != expected_asan:
            raise AssertionError(
                f"ASan+UBSan output mismatch:\n  expected: {expected_asan}\n  actual:   {asan_lines}"
            )

    print("ALL CHECKS PASSED: Zero-recompilation Resilient ABI v1.0 -> v1.1 hot-upgrade verified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
