#!/usr/bin/env python3
"""One-command end-to-end verification for `examples/fmx_motor_ctrl/` (#43 P4.1).

Verifies:
  1. `fermix1 check` (or `--compiler`) passes cleanly on `motor_ctrl.fmx`.
  2. `emit --lib --profile=freestanding --c-std=c99` produces zero-libc C99
     (no `<stdio.h>`, `<stdlib.h>`, `<string.h>`, `fprintf`, or `abort`),
     compiles cleanly under:
       `cc -std=c99 -pedantic -ffreestanding -fno-builtin -O2 -Wall -Wextra -Werror -c`
     and reports `.text` / `.data` / `.bss` object sizes.
  3. `emit --profile=verify` produces a valid `fmx-lean-v1` `.lean` file with
     zero `sorry` and zero external imports; if Lean 4 (`lean`) is available,
     runs `lean -D warningAsError=true` and verifies zero `sorryAx`.
  4. `host_sim.c` compiles and passes under both C99 (`-std=c99 -pedantic`)
     and C23 (`-std=c23`) with `-Wall -Wextra -Werror -fsanitize=address,undefined`,
     reporting `sizeof(MotorCtrl)` and verifying normal ramp, PWM clamping,
     bad-CRC drop, 85 C cutoff, 75 C latch, 70 C recovery, batch stream,
     and custom `FMX_TRAP(code)` freestanding hook.
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Sequence

BANNED_FREESTANDING_TOKENS: tuple[str, ...] = (
    "<stdio.h>",
    "<stdlib.h>",
    "<string.h>",
    "fprintf",
    "abort",
)


def detect_cc(requested_cc: str | None) -> list[str]:
    """Resolve a C compiler via --cc -> $CC -> gcc -> clang -> zig cc."""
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

    raise RuntimeError("No C compiler found. Set CC or install gcc, clang, or zig.")


def detect_lean() -> str | None:
    """Resolve `lean` from PATH or ~/.elan/bin/lean."""
    found = shutil.which("lean")
    if found:
        return found
    elan_lean = Path.home() / ".elan" / "bin" / "lean"
    if elan_lean.is_file():
        return str(elan_lean)
    return None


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


def build_stage1_from_seed(cc: list[str], repo_root: Path, workdir: Path) -> Path:
    seed_c = repo_root / "bootstrap" / "seed" / "fermix1.c"
    std_c = repo_root / "crates" / "fermix-std" / "runtime" / "fermix_std.c"
    std_inc = std_c.parent
    if not seed_c.is_file():
        raise RuntimeError(f"Missing seed compiler source: {seed_c}")
    if not std_c.is_file():
        raise RuntimeError(f"Missing Fermix runtime source: {std_c}")

    stage1_bin = workdir / ("fermix1.exe" if platform.system() == "Windows" else "fermix1")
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


def verify_freestanding_c99(
    compiler: Path,
    cc: list[str],
    repo_root: Path,
    fmx_src: Path,
    workdir: Path,
) -> tuple[Path, Path, str]:
    out_prefix = workdir / "motor_ctrl"
    run_cmd(
        [
            str(compiler),
            "emit",
            "--lib",
            "--profile=freestanding",
            "--c-std=c99",
            str(fmx_src),
            str(out_prefix),
        ],
        cwd=repo_root,
    )
    c_path = workdir / "motor_ctrl.c"
    h_path = workdir / "motor_ctrl.h"
    if not c_path.is_file() or not h_path.is_file():
        raise RuntimeError("emit --lib did not produce motor_ctrl.c and motor_ctrl.h")

    c_text = c_path.read_text(encoding="utf-8")
    h_text = h_path.read_text(encoding="utf-8")
    for token in BANNED_FREESTANDING_TOKENS:
        if token in c_text:
            raise RuntimeError(f"Freestanding C unexpectedly contains `{token}`")
        if token in h_text:
            raise RuntimeError(f"Freestanding header unexpectedly contains `{token}`")

    for required_meta in (
        "FMX_MAX_LOOP_ITERS_motor_uart_parse_frame 4u",
        "FMX_MAX_LOOP_ITERS_motor_ctrl_process_batch 16u",
        "no_recursion=1",
    ):
        if required_meta not in h_text:
            raise RuntimeError(f"Missing expected static budget metadata in header: {required_meta}")

    obj_path = workdir / "motor_ctrl.o"
    run_cmd(
        [
            *cc,
            "-std=c99",
            "-pedantic",
            "-ffreestanding",
            "-fno-builtin",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-c",
            str(c_path),
            "-o",
            str(obj_path),
        ],
        cwd=repo_root,
    )

    size_summary = f"obj_bytes={obj_path.stat().st_size}"
    size_tool = shutil.which("size")
    if size_tool:
        res = run_cmd([size_tool, str(obj_path)], cwd=repo_root)
        lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
        if len(lines) >= 2:
            cols = lines[1].split()
            if len(cols) >= 4:
                size_summary = (
                    f".text={cols[0]} B, .data={cols[1]} B, .bss={cols[2]} B, "
                    f"total={cols[3]} B"
                )
    return c_path, obj_path, size_summary


def verify_lean_export(
    compiler: Path,
    repo_root: Path,
    fmx_src: Path,
    workdir: Path,
) -> str:
    lean_path = workdir / "motor_ctrl.lean"
    run_cmd(
        [
            str(compiler),
            "emit",
            "--profile=verify",
            str(fmx_src),
            str(lean_path),
        ],
        cwd=repo_root,
    )
    lean_text = lean_path.read_text(encoding="utf-8")

    for required in (
        "-- fermix1 emit-lean schema: fmx-lean-v1",
        "namespace FermixObligation",
        "inductive MotorState where",
        "structure MotorCtrl where",
        "theorem obligation_0",
        "#print axioms obligation_0",
    ):
        if required not in lean_text:
            raise RuntimeError(f"Exported Lean file missing required fragment: `{required}`")

    if re.search(r"\bsorry\b", lean_text):
        raise RuntimeError("Exported Lean file contains forbidden `sorry`")
    if "\nimport " in lean_text or lean_text.startswith("import "):
        raise RuntimeError("Exported Lean file must have zero external `import` statements")

    obligations = re.findall(r"^theorem\s+(obligation_\d+)\b", lean_text, flags=re.MULTILINE)
    lean_bin = detect_lean()
    if lean_bin:
        res = run_cmd(
            [lean_bin, "-D", "warningAsError=true", str(lean_path)],
            cwd=repo_root,
        )
        combined = f"{res.stdout}{res.stderr}"
        if "sorryAx" in combined:
            raise RuntimeError(f"Lean kernel reported `sorryAx`:\n{combined}")
        return (
            f"PASS (Lean 4 kernel `-D warningAsError=true`, "
            f"{len(obligations)} obligations proved, 0 sorry, 0 sorryAx)"
        )

    return (
        f"PASS (schema fmx-lean-v1 static audit: {len(obligations)} obligations, "
        f"0 sorry; `lean` binary not on PATH so kernel step skipped)"
    )


def verify_host_sim(
    cc: list[str],
    repo_root: Path,
    host_sim_c: Path,
    workdir: Path,
) -> tuple[str, str]:
    use_sanitizers = platform.system() != "Windows"
    san_flags = ["-fsanitize=address,undefined"] if use_sanitizers else []
    sizeof_line = ""

    for tag, std_flags in (
        ("c99", ["-std=c99", "-pedantic"]),
        ("c23", ["-std=c23"]),
    ):
        bin_path = workdir / f"host_sim_{tag}"
        run_cmd(
            [
                *cc,
                *std_flags,
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                *san_flags,
                f"-I{workdir}",
                str(host_sim_c),
                "-o",
                str(bin_path),
            ],
            cwd=repo_root,
        )
        res = run_cmd([str(bin_path)], cwd=repo_root)
        if "host_sim PASS:" not in res.stdout:
            raise RuntimeError(f"host_sim_{tag} did not print PASS banner:\n{res.stdout}")
        if not sizeof_line:
            for line in res.stdout.splitlines():
                if line.startswith("sizeof(MotorCtrl)="):
                    sizeof_line = line.strip()
                    break

    san_label = "ASan+UBSan (C99 & C23)" if use_sanitizers else "C99 & C23 (sanitizers N/A on Windows)"
    return sizeof_line or "sizeof(MotorCtrl)=unknown", f"PASS ({san_label})"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="End-to-end verification for examples/fmx_motor_ctrl (#43 P4.1)."
    )
    parser.add_argument(
        "--compiler",
        type=Path,
        default=None,
        help="Path to existing fermix1/fermix binary (defaults to building fermix1 from bootstrap/seed/fermix1.c).",
    )
    parser.add_argument(
        "--cc",
        type=str,
        default=None,
        help="C compiler command (defaults to $CC -> gcc -> clang -> zig cc).",
    )
    args = parser.parse_args()

    example_dir = Path(__file__).resolve().parent
    repo_root = example_dir.parent.parent
    fmx_src = example_dir / "motor_ctrl.fmx"
    host_sim_c = example_dir / "host_sim.c"

    cc = detect_cc(args.cc)

    with tempfile.TemporaryDirectory(prefix="fmx_motor_ctrl_") as tmp:
        workdir = Path(tmp)
        if args.compiler is not None:
            compiler = args.compiler.resolve()
        else:
            compiler = build_stage1_from_seed(cc, repo_root, workdir)

        # 1. Semantic check
        run_cmd([str(compiler), "check", str(fmx_src)], cwd=repo_root)
        print("[1/4] check: PASS")

        # 2. Freestanding C99 codegen + -ffreestanding compile + size
        _, _, size_summary = verify_freestanding_c99(
            compiler, cc, repo_root, fmx_src, workdir
        )
        print(f"[2/4] freestanding C99 (-ffreestanding -fno-builtin -Werror): PASS ({size_summary})")

        # 3. Lean 4 verification export (--profile=verify)
        lean_summary = verify_lean_export(compiler, repo_root, fmx_src, workdir)
        print(f"[3/4] verify (Lean 4 fmx-lean-v1): {lean_summary}")

        # 4. Host simulation under ASan + UBSan
        sizeof_summary, sim_summary = verify_host_sim(cc, repo_root, host_sim_c, workdir)
        print(f"[4/4] host_sim ({sizeof_summary}): {sim_summary}")

    print("ALL MOTOR_CTRL VERTICAL SLICE CHECKS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
