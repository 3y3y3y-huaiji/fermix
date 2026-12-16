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




def compile_pwt_provider(
    stage1: Path,
    cc: list[str],
    repo_root: Path,
    fmx_path: Path,
    emit_prefix: Path,
    so_out: Path,
    hdr_out: Path,
    rs_out: Path,
    fmxi_out: Path,
) -> None:
    diag_file = emit_prefix.with_suffix(".diag")
    run_cmd([str(stage1), "check", str(fmx_path), str(diag_file)], cwd=repo_root)
    run_cmd([str(stage1), "emit", "--lib", str(fmx_path), str(emit_prefix)], cwd=repo_root)
    run_cmd([str(stage1), "export-h", str(fmx_path), "-o", str(hdr_out)], cwd=repo_root)
    run_cmd([str(stage1), "bindgen-rust", str(fmx_path), "-o", str(rs_out)], cwd=repo_root)
    run_cmd([str(stage1), "emit-fmxi", str(fmx_path), "-o", str(fmxi_out)], cwd=repo_root)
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
            str(emit_prefix.with_suffix(".c")),
            f"-I{emit_prefix.parent}",
            "-o",
            str(so_out),
        ],
        cwd=repo_root,
    )


def verify_pwt_bidirectional_hot_upgrade(
    stage1: Path,
    cc: list[str],
    rustc: str,
    repo_root: Path,
    example_dir: Path,
    workdir: Path,
    dl_flags: Sequence[str],
    asan_env: dict[str, str],
) -> None:
    """Verify v1.0 <-> v1.1 Monotonic-Prefix PWT dynamic .so hot-upgrade (C23 ASan+UBSan & Rust)."""
    pwt_dir = workdir / "pwt_hot_upgrade"
    pwt_dir.mkdir(parents=True, exist_ok=True)

    so_v1_0 = pwt_dir / "libmeter_v1_0.so"
    so_v1_1 = pwt_dir / "libmeter_v1_1.so"
    hdr_v1_0 = pwt_dir / "meter_v1_0.h"
    hdr_v1_1 = pwt_dir / "meter_v1_1.h"
    rs_v1_0 = pwt_dir / "meter_v1_0.rs"
    rs_v1_1 = pwt_dir / "meter_v1_1.rs"
    fmxi_v1_0 = pwt_dir / "meter_v1_0.fmxi"
    fmxi_v1_1 = pwt_dir / "meter_v1_1.fmxi"

    compile_pwt_provider(
        stage1, cc, repo_root, example_dir / "meter_pwt_v1.fmx",
        pwt_dir / "meter_v1_0_lib", so_v1_0, hdr_v1_0, rs_v1_0, fmxi_v1_0,
    )
    compile_pwt_provider(
        stage1, cc, repo_root, example_dir / "meter_pwt_v1_1.fmx",
        pwt_dir / "meter_v1_1_lib", so_v1_1, hdr_v1_1, rs_v1_1, fmxi_v1_1,
    )

    # Verify .fmxi monotonic-prefix metadata parity
    fmxi0_txt = fmxi_v1_0.read_text(encoding="utf-8")
    fmxi1_txt = fmxi_v1_1.read_text(encoding="utf-8")
    if "pwt fmx_pwt_meter_Meter abi_minor=0 slots=2 hash=0x" not in fmxi0_txt:
        raise AssertionError(f"v1.0 .fmxi missing PWT summary:\n{fmxi0_txt}")
    if "pwt fmx_pwt_meter_Meter abi_minor=1 slots=3 hash=0x" not in fmxi1_txt:
        raise AssertionError(f"v1.1 .fmxi missing PWT summary:\n{fmxi1_txt}")
    if "slot[2]: bonus(self: Self, extra: i64) -> i64 [default];" not in fmxi1_txt:
        raise AssertionError(f"v1.1 .fmxi missing default slot[2]:\n{fmxi1_txt}")

    c_v1_0_src = pwt_dir / "pwt_caller_v1_0.c"
    c_v1_0_src.write_text(
        r"""#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include "meter_v1_0.h"

typedef void (*gauge_init_fn)(void *, int64_t);

int main(int argc, char **argv) {
    if (argc != 2) { return 2; }
    void *h = dlopen(argv[1], RTLD_NOW);
    if (!h) { fprintf(stderr, "dlopen: %s\n", dlerror()); return 3; }
    const fermix_vwt_t *vwt = (const fermix_vwt_t *)dlsym(h, "fmx_vwt_meter_Gauge");
    const FmxPwtHeader *pwt = (const FmxPwtHeader *)dlsym(h, "fmx_pwt_meter_Meter_for_Gauge");
    gauge_init_fn init_fn = NULL;
    *(void **)&init_fn = dlsym(h, "gauge_init");
    if (!vwt || !pwt || !init_fn) { return 4; }
    void *buf = aligned_alloc((size_t)vwt->align, (size_t)vwt->size);
    if (!buf) { return 5; }
    init_fn(buf, 10);
    int64_t v = fmx_pwt_call_meter_Meter_value(pwt, buf);
    int64_t s = fmx_pwt_call_meter_Meter_scaled(pwt, buf, 3);
    printf("C23 v1.0 caller OK: minor=%u slots=%u bytes=%u value=%lld scaled=%lld\n",
           (unsigned)pwt->abi_minor, (unsigned)pwt->slot_count, (unsigned)pwt->table_bytes,
           (long long)v, (long long)s);
    free(buf);
    dlclose(h);
    return 0;
}
""",
        encoding="utf-8",
    )

    c_v1_1_src = pwt_dir / "pwt_caller_v1_1.c"
    c_v1_1_src.write_text(
        r"""#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include "meter_v1_1.h"

typedef void (*gauge_init_fn)(void *, int64_t);

int main(int argc, char **argv) {
    if (argc != 2) { return 2; }
    void *h = dlopen(argv[1], RTLD_NOW);
    if (!h) { fprintf(stderr, "dlopen: %s\n", dlerror()); return 3; }
    const fermix_vwt_t *vwt = (const fermix_vwt_t *)dlsym(h, "fmx_vwt_meter_Gauge");
    const FmxPwtHeader *pwt = (const FmxPwtHeader *)dlsym(h, "fmx_pwt_meter_Meter_for_Gauge");
    gauge_init_fn init_fn = NULL;
    *(void **)&init_fn = dlsym(h, "gauge_init");
    if (!vwt || !pwt || !init_fn) { return 4; }
    void *buf = aligned_alloc((size_t)vwt->align, (size_t)vwt->size);
    if (!buf) { return 5; }
    init_fn(buf, 10);
    int64_t v = fmx_pwt_call_meter_Meter_value(pwt, buf);
    int64_t s = fmx_pwt_call_meter_Meter_scaled(pwt, buf, 3);
    int64_t b = fmx_pwt_call_meter_Meter_bonus(pwt, buf, 7);
    printf("C23 v1.1 caller OK: minor=%u slots=%u bytes=%u value=%lld scaled=%lld bonus=%lld\n",
           (unsigned)pwt->abi_minor, (unsigned)pwt->slot_count, (unsigned)pwt->table_bytes,
           (long long)v, (long long)s, (long long)b);
    free(buf);
    dlclose(h);
    return 0;
}
""",
        encoding="utf-8",
    )

    c_v1_0_bin = pwt_dir / "pwt_caller_v1_0"
    c_v1_1_bin = pwt_dir / "pwt_caller_v1_1"
    for src_f, bin_f in [(c_v1_0_src, c_v1_0_bin), (c_v1_1_src, c_v1_1_bin)]:
        run_cmd(
            [
                *cc, "-std=c23", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
                "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                str(src_f), f"-I{pwt_dir}", *dl_flags, "-o", str(bin_f),
            ],
            cwd=repo_root,
        )

    c0_sha = sha256_file(c_v1_0_bin)
    c1_sha = sha256_file(c_v1_1_bin)

    ptr_bytes = 8 if sys.maxsize > 2**32 else 4
    bytes_v1_0 = 40 + 2 * ptr_bytes
    bytes_v1_1 = 40 + 3 * ptr_bytes

    # C23 Forward hot-upgrade: v1.0 caller -> v1.0 .so, then UNRECOMPILED -> v1.1 .so
    out_c0_0 = run_cmd([str(c_v1_0_bin), str(so_v1_0)], cwd=pwt_dir, env=asan_env).stdout.strip()
    out_c0_1 = run_cmd([str(c_v1_0_bin), str(so_v1_1)], cwd=pwt_dir, env=asan_env).stdout.strip()
    assert sha256_file(c_v1_0_bin) == c0_sha
    exp_c0_0 = f"C23 v1.0 caller OK: minor=0 slots=2 bytes={bytes_v1_0} value=10 scaled=30"
    exp_c0_1 = f"C23 v1.0 caller OK: minor=1 slots=3 bytes={bytes_v1_1} value=10 scaled=30"
    if out_c0_0 != exp_c0_0 or out_c0_1 != exp_c0_1:
        raise AssertionError(f"C23 v1.0 caller mismatch: got ({out_c0_0!r}, {out_c0_1!r})")
    print(f"[Step 7a] {out_c0_0}")
    print(f"[Step 7b] {out_c0_1} (forward hot-upgrade, SHA-256 unchanged)")

    # C23 Backward fallback: v1.1 caller -> v1.1 .so, then UNRECOMPILED -> v1.0 .so (slot 2 -> default thunk = 107)
    out_c1_1 = run_cmd([str(c_v1_1_bin), str(so_v1_1)], cwd=pwt_dir, env=asan_env).stdout.strip()
    out_c1_0 = run_cmd([str(c_v1_1_bin), str(so_v1_0)], cwd=pwt_dir, env=asan_env).stdout.strip()
    assert sha256_file(c_v1_1_bin) == c1_sha
    exp_c1_1 = f"C23 v1.1 caller OK: minor=1 slots=3 bytes={bytes_v1_1} value=10 scaled=30 bonus=1022"
    exp_c1_0 = f"C23 v1.1 caller OK: minor=0 slots=2 bytes={bytes_v1_0} value=10 scaled=30 bonus=107"
    if out_c1_1 != exp_c1_1 or out_c1_0 != exp_c1_0:
        raise AssertionError(f"C23 v1.1 caller mismatch: got ({out_c1_1!r}, {out_c1_0!r})")
    print(f"[Step 7c] {out_c1_1}")
    print(f"[Step 7d] {out_c1_0} (backward fallback thunk, ASan+UBSan clean)")

    # Rust v1.0 & v1.1 callers compiled against Stage-1 bindgen-rust outputs
    rust_common = """use core::ffi::{c_char, c_int, c_void};
use std::ffi::CString;

unsafe extern "C" {
    fn dlopen(filename: *const c_char, flag: c_int) -> *mut c_void;
    fn dlsym(handle: *mut c_void, symbol: *const c_char) -> *mut c_void;
    fn dlclose(handle: *mut c_void) -> c_int;
}

#[repr(C)]
struct FmxVwtPrefix {
    magic: u32,
    vwt_size: u32,
    flags: u32,
    abi_minor: u16,
    proof_alg: u16,
    size: u64,
    align: u64,
}
"""
    rs_driver_0 = pwt_dir / "rust_pwt_v1_0.rs"
    rs_driver_0.write_text(
        "mod meter_v1_0;\nuse meter_v1_0::*;\n" + rust_common + """
fn main() {
    let so = std::env::args().nth(1).expect("so path");
    let c_so = CString::new(so).unwrap();
    unsafe {
        let h = dlopen(c_so.as_ptr(), 2);
        assert!(!h.is_null(), "dlopen failed");
        let vwt = dlsym(h, c"fmx_vwt_meter_Gauge".as_ptr()) as *const FmxVwtPrefix;
        let pwt = dlsym(h, c"fmx_pwt_meter_Meter_for_Gauge".as_ptr()) as *const FmxPwtHeader;
        let init_ptr = dlsym(h, c"gauge_init".as_ptr());
        assert!(!vwt.is_null() && !pwt.is_null() && !init_ptr.is_null());
        let init_fn: unsafe extern "C" fn(*mut c_void, i64) = core::mem::transmute(init_ptr);
        let size = (*vwt).size as usize;
        let mut buf = vec![0u64; (size + 7) / 8];
        init_fn(buf.as_mut_ptr() as *mut c_void, 10);
        let v = fmx_pwt_call_meter_Meter_value(pwt, buf.as_ptr() as *const c_void);
        let s = fmx_pwt_call_meter_Meter_scaled(pwt, buf.as_ptr() as *const c_void, 3);
        let hdr = *pwt;
        println!("Rust v1.0 caller OK: minor={} slots={} bytes={} value={} scaled={}",
                 hdr.abi_minor, hdr.slot_count, hdr.table_bytes, v, s);
        dlclose(h);
    }
}
""",
        encoding="utf-8",
    )

    rs_driver_1 = pwt_dir / "rust_pwt_v1_1.rs"
    rs_driver_1.write_text(
        "mod meter_v1_1;\nuse meter_v1_1::*;\n" + rust_common + """
fn main() {
    let so = std::env::args().nth(1).expect("so path");
    let c_so = CString::new(so).unwrap();
    unsafe {
        let h = dlopen(c_so.as_ptr(), 2);
        assert!(!h.is_null(), "dlopen failed");
        let vwt = dlsym(h, c"fmx_vwt_meter_Gauge".as_ptr()) as *const FmxVwtPrefix;
        let pwt = dlsym(h, c"fmx_pwt_meter_Meter_for_Gauge".as_ptr()) as *const FmxPwtHeader;
        let init_ptr = dlsym(h, c"gauge_init".as_ptr());
        assert!(!vwt.is_null() && !pwt.is_null() && !init_ptr.is_null());
        let init_fn: unsafe extern "C" fn(*mut c_void, i64) = core::mem::transmute(init_ptr);
        let size = (*vwt).size as usize;
        let mut buf = vec![0u64; (size + 7) / 8];
        init_fn(buf.as_mut_ptr() as *mut c_void, 10);
        let v = fmx_pwt_call_meter_Meter_value(pwt, buf.as_ptr() as *const c_void);
        let s = fmx_pwt_call_meter_Meter_scaled(pwt, buf.as_ptr() as *const c_void, 3);
        let b = fmx_pwt_call_meter_Meter_bonus(pwt, buf.as_ptr() as *const c_void, 7);
        let hdr = *pwt;
        println!("Rust v1.1 caller OK: minor={} slots={} bytes={} value={} scaled={} bonus={}",
                 hdr.abi_minor, hdr.slot_count, hdr.table_bytes, v, s, b);
        dlclose(h);
    }
}
""",
        encoding="utf-8",
    )

    rs_bin_0 = pwt_dir / "rust_pwt_v1_0"
    rs_bin_1 = pwt_dir / "rust_pwt_v1_1"
    for rsrc, rbin in [(rs_driver_0, rs_bin_0), (rs_driver_1, rs_bin_1)]:
        run_cmd([rustc, "--edition=2024", "-O", str(rsrc), "-o", str(rbin)], cwd=pwt_dir)

    r0_sha = sha256_file(rs_bin_0)
    r1_sha = sha256_file(rs_bin_1)

    out_r0_0 = run_cmd([str(rs_bin_0), str(so_v1_0)], cwd=pwt_dir).stdout.strip()
    out_r0_1 = run_cmd([str(rs_bin_0), str(so_v1_1)], cwd=pwt_dir).stdout.strip()
    assert sha256_file(rs_bin_0) == r0_sha
    exp_r0_0 = f"Rust v1.0 caller OK: minor=0 slots=2 bytes={bytes_v1_0} value=10 scaled=30"
    exp_r0_1 = f"Rust v1.0 caller OK: minor=1 slots=3 bytes={bytes_v1_1} value=10 scaled=30"
    if out_r0_0 != exp_r0_0 or out_r0_1 != exp_r0_1:
        raise AssertionError(f"Rust v1.0 caller mismatch: got ({out_r0_0!r}, {out_r0_1!r})")
    print(f"[Step 7e] {out_r0_0}")
    print(f"[Step 7f] {out_r0_1} (forward hot-upgrade, SHA-256 unchanged)")

    out_r1_1 = run_cmd([str(rs_bin_1), str(so_v1_1)], cwd=pwt_dir).stdout.strip()
    out_r1_0 = run_cmd([str(rs_bin_1), str(so_v1_0)], cwd=pwt_dir).stdout.strip()
    assert sha256_file(rs_bin_1) == r1_sha
    exp_r1_1 = f"Rust v1.1 caller OK: minor=1 slots=3 bytes={bytes_v1_1} value=10 scaled=30 bonus=1022"
    exp_r1_0 = f"Rust v1.1 caller OK: minor=0 slots=2 bytes={bytes_v1_0} value=10 scaled=30 bonus=107"
    if out_r1_1 != exp_r1_1 or out_r1_0 != exp_r1_0:
        raise AssertionError(f"Rust v1.1 caller mismatch: got ({out_r1_1!r}, {out_r1_0!r})")
    print(f"[Step 7g] {out_r1_1}")
    print(f"[Step 7h] {out_r1_0} (backward fallback thunk, SHA-256 unchanged)")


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

        # Step 7: Verify bidirectional v1.0 <-> v1.1 Monotonic-Prefix PWT hot-upgrade (C23 & Rust)
        verify_pwt_bidirectional_hot_upgrade(
            stage1=stage1,
            cc=cc,
            rustc=rustc,
            repo_root=repo_root,
            example_dir=example_dir,
            workdir=workdir,
            dl_flags=dl_flags,
            asan_env=asan_env,
        )

    print("ALL CHECKS PASSED: Zero-recompilation Resilient ABI & PWT v1.0 <-> v1.1 hot-upgrade verified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
