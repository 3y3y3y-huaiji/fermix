#!/usr/bin/env python3
"""Dual-track builder for the Fermix toolchain.

From the same source tree this script produces:

  * `fermix`        minimal core compiler (stripped size <= 8 MiB)
  * `fermix-fmt`    standalone formatter sibling binary
  * `fermix-lsp`    standalone JSON-RPC language server sibling binary
  * `fermix-native` standalone x86_64/ELF64 native backend sibling binary
  * `fermix-full`   all-in-one bundle with unified CLI dispatch
                    (`check`/`emit`/`fmt`/`lsp`/`native`, <= 10 MiB)
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOL_DIR.parent.parent
SEED_C = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_DIR = REPO_ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"

FMT_SRC = REPO_ROOT / "tools" / "fermix-fmt" / "fermix_fmt.fmx"
LSP_SRC = REPO_ROOT / "tools" / "fermix-lsp" / "fermix_lsp.fmx"
NATIVE_SRC = REPO_ROOT / "backends" / "native" / "fermix_native.fmx"
DISPATCH_SRC = TOOL_DIR / "fermix_full.c"

CORE_SIZE_LIMIT_BYTES: int = 8_388_608  # 8 MiB
FULL_SIZE_LIMIT_BYTES: int = 10_485_760  # 10 MiB

PAYLOAD_NAMES: tuple[tuple[str, str], ...] = (
    ("fermix", "fermix"),
    ("fermix-fmt", "fermix_fmt"),
    ("fermix-lsp", "fermix_lsp"),
    ("fermix-native", "fermix_native"),
)


def _exe_suffix() -> str:
    return ".exe" if os.name == "nt" else ""


def find_c_compiler() -> tuple[str, str]:
    """Return (compiler_path, std_flag) probing `-std=c23` then `-std=c2x`."""
    probe = "int main(void) { return 0; }\n"
    with tempfile.TemporaryDirectory(prefix="fermix_full_cc_probe_") as tmp:
        probe_c = Path(tmp) / "probe.c"
        probe_c.write_text(probe, encoding="utf-8")
        seen: set[str] = set()
        for candidate in (os.environ.get("CC"), "gcc", "clang", "cc"):
            if not candidate or candidate in seen:
                continue
            seen.add(candidate)
            resolved = shutil.which(candidate) or (candidate if Path(candidate).is_file() else None)
            if not resolved:
                continue
            for std in ("-std=c23", "-std=c2x"):
                proc = subprocess.run(
                    [resolved, std, "-fsyntax-only", str(probe_c)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if proc.returncode == 0:
                    return resolved, std
    raise RuntimeError("No C23/C2x compiler found (set CC or install gcc/clang)")


def _stage1_link_flags() -> list[str]:
    if sys.platform == "darwin":
        return ["-Wl,-dead_strip"]
    if os.name != "nt":
        return ["-Wl,--gc-sections"]
    return []


def run_cc(
    cc: str,
    std: str,
    args: list[str],
    *,
    cwd: Path = REPO_ROOT,
    size_flags: bool = False,
) -> None:
    cmd = [cc, std]
    if size_flags:
        cmd.extend(
            [
                "-O2",
                "-fno-asynchronous-unwind-tables",
                "-ffunction-sections",
                "-fdata-sections",
                "-Wall",
                "-Wextra",
                "-Werror",
                *_stage1_link_flags(),
            ]
        )
    else:
        cmd.extend(["-O2", "-Wall", "-Wextra", "-Werror"])
    cmd.extend(args)
    proc = subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            "C compiler failed:\n"
            + " ".join(cmd)
            + f"\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )


def strip_binary(binary: Path) -> None:
    strip_bin = shutil.which("strip")
    if not strip_bin:
        return
    subprocess.run([strip_bin, str(binary)], check=False, capture_output=True)


def stripped_size_bytes(binary: Path, work: Path | None = None) -> int:
    """Measure binary size after stripping a temporary copy."""
    strip_bin = shutil.which("strip")
    if not strip_bin:
        return binary.stat().st_size
    ctx = None
    if work is None:
        ctx = tempfile.TemporaryDirectory(prefix="fermix_full_measure_")
        work = Path(ctx.name)
    try:
        copy = work / f"{binary.name}.measure"
        shutil.copy2(binary, copy)
        proc = subprocess.run([strip_bin, str(copy)], check=False, capture_output=True)
        measured = copy if proc.returncode == 0 else binary
        return measured.stat().st_size
    finally:
        if ctx is not None:
            ctx.cleanup()


def emit_c(compiler: Path, fmx_src: Path, out_c: Path) -> None:
    proc = subprocess.run(
        [str(compiler), "emit", str(fmx_src), str(out_c)],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Stage-1 emit failed for {fmx_src}:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )


def compile_fmx_tool(
    compiler: Path,
    fmx_src: Path,
    out_bin: Path,
    work: Path,
    cc: str,
    std: str,
) -> Path:
    out_c = work / f"{out_bin.stem}.c"
    emit_c(compiler, fmx_src, out_c)
    out_bin.parent.mkdir(parents=True, exist_ok=True)
    run_cc(
        cc,
        std,
        ["-DFMX_SINGLE_THREADED", str(out_c), str(RUNTIME_C), f"-I{RUNTIME_DIR}", "-o", str(out_bin)],
    )
    strip_binary(out_bin)
    return out_bin


def build_core(out_bin: Path, cc: str, std: str) -> Path:
    out_bin.parent.mkdir(parents=True, exist_ok=True)
    run_cc(
        cc,
        std,
        ["-DFMX_SINGLE_THREADED", str(SEED_C), str(RUNTIME_C), f"-I{RUNTIME_DIR}", "-o", str(out_bin)],
        size_flags=True,
    )
    strip_binary(out_bin)
    return out_bin


def _write_payloads_c(payloads: dict[str, Path], out_c: Path, out_h: Path) -> None:
    lines: list[str] = [
        "/* Generated by tools/fermix-full/build.py — do not edit. */",
        "#include <stddef.h>",
        "",
    ]
    header: list[str] = [
        "/* Generated by tools/fermix-full/build.py — do not edit. */",
        "#ifndef FERMIX_FULL_PAYLOADS_H",
        "#define FERMIX_FULL_PAYLOADS_H",
        "",
    ]
    for artifact_name, symbol in PAYLOAD_NAMES:
        data = payloads[artifact_name].read_bytes()
        lines.append(f"const unsigned char fermix_full_payload_{symbol}[] = {{")
        for i in range(0, len(data), 20):
            chunk = data[i : i + 20]
            lines.append("    " + ",".join(f"0x{b:02x}" for b in chunk) + ",")
        lines.append("};")
        lines.append("")
        header.append(f"extern const unsigned char fermix_full_payload_{symbol}[];")
        header.append(
            f"#define FERMIX_FULL_PAYLOAD_{symbol.upper()}_LEN {len(data)}UL"
        )
        header.append("")
    header.append("#endif")
    out_c.write_text("\n".join(lines), encoding="utf-8")
    out_h.write_text("\n".join(header) + "\n", encoding="utf-8")


def build_full_bundle(
    out_bin: Path,
    payloads: dict[str, Path],
    work: Path,
    cc: str,
    std: str,
) -> Path:
    payloads_c = work / "fermix_full_payloads.c"
    payloads_h = work / "fermix_full_payloads.h"
    _write_payloads_c(payloads, payloads_c, payloads_h)
    out_bin.parent.mkdir(parents=True, exist_ok=True)
    run_cc(
        cc,
        std,
        [str(DISPATCH_SRC), str(payloads_c), f"-I{work}", "-o", str(out_bin)],
    )
    strip_binary(out_bin)
    return out_bin


def build_all(
    out_dir: Path,
    *,
    cc: str | None = None,
    std: str | None = None,
    work: Path | None = None,
) -> dict[str, Path]:
    if cc is None or std is None:
        detected_cc, detected_std = find_c_compiler()
        cc = cc or detected_cc
        std = std or detected_std
    assert cc is not None and std is not None
    out_dir.mkdir(parents=True, exist_ok=True)
    ctx = None
    if work is None:
        ctx = tempfile.TemporaryDirectory(prefix="fermix_full_build_")
        work = Path(ctx.name)
    try:
        suffix = _exe_suffix()
        core = build_core(out_dir / f"fermix{suffix}", cc, std)
        fmt = compile_fmx_tool(core, FMT_SRC, out_dir / f"fermix-fmt{suffix}", work, cc, std)
        lsp = compile_fmx_tool(core, LSP_SRC, out_dir / f"fermix-lsp{suffix}", work, cc, std)
        native = compile_fmx_tool(
            core, NATIVE_SRC, out_dir / f"fermix-native{suffix}", work, cc, std
        )
        artifacts = {
            "fermix": core,
            "fermix-fmt": fmt,
            "fermix-lsp": lsp,
            "fermix-native": native,
        }
        full = build_full_bundle(
            out_dir / f"fermix-full{suffix}", artifacts, work, cc, std
        )
        artifacts["fermix-full"] = full
        return artifacts
    finally:
        if ctx is not None:
            ctx.cleanup()


def verify_size_budgets(
    artifacts: dict[str, Path], work: Path | None = None
) -> dict[str, int]:
    """Enforce core <= 8 MiB and full bundle <= 10 MiB stripped size budgets."""
    ctx = None
    if work is None:
        ctx = tempfile.TemporaryDirectory(prefix="fermix_full_sizes_")
        work = Path(ctx.name)
    try:
        sizes = {
            name: stripped_size_bytes(path, work)
            for name, path in artifacts.items()
        }
        core_size = sizes["fermix"]
        if core_size > CORE_SIZE_LIMIT_BYTES:
            raise RuntimeError(
                f"core fermix exceeds 8 MiB budget: {core_size} > {CORE_SIZE_LIMIT_BYTES} bytes"
            )
        full_size = sizes["fermix-full"]
        if full_size > FULL_SIZE_LIMIT_BYTES:
            raise RuntimeError(
                f"fermix-full exceeds 10 MiB budget: {full_size} > {FULL_SIZE_LIMIT_BYTES} bytes"
            )
        return sizes
    finally:
        if ctx is not None:
            ctx.cleanup()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build split Fermix tools and the fermix-full unified bundle"
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=TOOL_DIR / "build",
        help="Directory for built binaries (default: tools/fermix-full/build)",
    )
    parser.add_argument("--cc", help="C compiler path (default: auto-detect)")
    parser.add_argument(
        "--std",
        choices=("-std=c23", "-std=c2x", "c23", "c2x"),
        help="C standard flag (default: auto-detect)",
    )
    args = parser.parse_args()
    std = None
    if args.std:
        std = args.std if args.std.startswith("-std=") else f"-std={args.std}"
    artifacts = build_all(args.out_dir, cc=args.cc, std=std)
    sizes = verify_size_budgets(artifacts)
    for name in ("fermix", "fermix-fmt", "fermix-lsp", "fermix-native", "fermix-full"):
        path = artifacts[name]
        print(f"{name}: {path} ({sizes[name]} bytes stripped)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
