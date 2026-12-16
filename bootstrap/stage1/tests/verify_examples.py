#!/usr/bin/env python3
"""Unified zero-Rust Stage-1 self-hosted verification harness.

Usage:
    python3 bootstrap/stage1/tests/verify_examples.py --stage1 <path_to_fermix1_bin> [--cc gcc|clang]

Verifies (single pass, no duplicate compilation across runners):
  a) `stage1 version` exits 0.
  b) `stage1 check` exits 0 on Stage-1 sources, contract tests, and official examples.
  c) Negative semantic checks:
       - `stage1 check bootstrap/stage1/tests/test_checker.fmx <diag_file>` exits non-zero
         and emits all 6 required diagnostic codes: E1010, E2006, E2007, E2004, E1008, E1002.
       - `stage1 check examples/safety_fail.fmx` exits non-zero.
  d) `stage1 emit` + `cc -std=c23 -O2 -Wall -Wextra -Werror` compiles and executes (exit 0):
       - All 13 executable official examples under `examples/`
       - Stage-1 contract tests (`stdlib_core.fmx`, `test_stdlib_core.fmx`,
         `stage1_e2e_suite.fmx`, `test_bitwise_pack_and_result.fmx`,
         `test_exhaustive_match_and_catch.fmx`)
       - Multi-file diamond import (`bootstrap/stage1/tests/multi_file/main_app.fmx`)
  e) Library export mode:
       - `stage1 emit --lib examples/resilient_export.fmx <tmp>/resilient` produces
         non-empty `.h` + `.c` and compiles cleanly with `-c`.
  f) `stage1 build` builds native binaries directly via Stage-1 `build` and verifies
     stdout (`examples/scoped_unsafe.fmx`, `bootstrap/stage1/tests/test_stack_array_struct.fmx`,
     and `bootstrap/stage1/tests/test_stdlib_core.fmx`).
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class EmitTarget:
    rel_path: str
    link_std: bool = False
    link_math: bool = False


CLEAN_CHECK_FILES: tuple[str, ...] = (
    "bootstrap/stage1/fermix1.fmx",
    "bootstrap/stage1/stdlib_core.fmx",
    "bootstrap/stage1/stdlib_generic.fmx",
    "bootstrap/stage1/tests/stage1_e2e_suite.fmx",
    "bootstrap/stage1/tests/test_stack_array_struct.fmx",
    "bootstrap/stage1/tests/test_stdlib_core.fmx",
    "bootstrap/stage1/tests/test_generic_containers.fmx",
    "bootstrap/stage1/tests/test_generic_containers_tsan.fmx",
    "bootstrap/stage1/tests/test_bitwise_pack_and_result.fmx",
    "bootstrap/stage1/tests/test_exhaustive_match_and_catch.fmx",
    "bootstrap/stage1/tests/test_inout_inplace_and_e1008.fmx",
    "bootstrap/stage1/tests/test_safety_p0_g1_g2_g4.fmx",
    "bootstrap/stage1/tests/test_narrow_int_layout.fmx",
    "bootstrap/stage1/tests/test_unit_enum_match.fmx",
    "bootstrap/stage1/tests/test_slice_views.fmx",
    "bootstrap/stage1/tests/test_verify_triple_check.fmx",
    "bootstrap/stage1/tests/test_lean_code_extraction.fmx",
    "bootstrap/stage1/tests/test_native_asm_and_bare_metal.fmx",
    "bootstrap/stage1/tests/test_os_primitives_p1.fmx",
    "bootstrap/stage1/tests/test_os_primitives_p1_lib.fmx",
    "bootstrap/stage1/tests/test_syntax_expressiveness_e2_e4.fmx",
    "bootstrap/stage1/tests/test_core_ir_lowering.fmx",
    "bootstrap/stage1/tests/test_core_ir_unit.fmx",
    "bootstrap/stage1/tests/test_fcore_p2_p3_unified.fmx",
    "bootstrap/stage1/tests/test_resilient_module_abi.fmx",
    "bootstrap/stage1/tests/test_ghost_observe_contracts.fmx",
    "examples/hello.fmx",
    "examples/scoped_unsafe.fmx",
    "examples/self_host_primitives.fmx",
    "examples/fpga_dsp_axis.fmx",
)

EXPECTED_DIAG_CODES: tuple[str, ...] = (
    "E1010",
    "E2006",
    "E2007",
    "E2004",
    "E1008",
    "E1002",
)

EMIT_TARGETS: tuple[EmitTarget, ...] = (
    # Official runnable examples
    EmitTarget("examples/hello.fmx"),
    EmitTarget("examples/scoped_unsafe.fmx"),
    EmitTarget("examples/self_host_primitives.fmx", link_std=True),
    EmitTarget("examples/restrict_loop.fmx"),
    EmitTarget("examples/static_contracts.fmx"),
    EmitTarget("examples/c_ffi_math.fmx", link_math=True),
    EmitTarget("examples/subscript_yield.fmx"),
    EmitTarget("examples/enum_match.fmx"),
    EmitTarget("examples/error_handling.fmx"),
    EmitTarget("examples/drop_raii.fmx"),
    EmitTarget("examples/generic_bounds.fmx"),
    EmitTarget("examples/interface_dispatch.fmx"),
    EmitTarget("examples/fpga_dsp_axis.fmx"),
    # Stage-1 contract tests & multi-file import
    EmitTarget("bootstrap/stage1/stdlib_core.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_stdlib_core.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_generic_containers.fmx"),
    EmitTarget("bootstrap/stage1/tests/stage1_e2e_suite.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_bitwise_pack_and_result.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_exhaustive_match_and_catch.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_inout_inplace_and_e1008.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_safety_p0_g1_g2_g4.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_narrow_int_layout.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_unit_enum_match.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_slice_views.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_verify_triple_check.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_lean_code_extraction.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_core_ir_lowering.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_core_ir_unit.fmx", link_std=True),
    EmitTarget("bootstrap/stage1/tests/test_fcore_p2_p3_unified.fmx"),
    EmitTarget("bootstrap/stage1/tests/test_ghost_observe_contracts.fmx"),
    EmitTarget("bootstrap/stage1/tests/multi_file/main_app.fmx"),
)

LIBRARY_EXAMPLE_REL: str = "examples/resilient_export.fmx"
NEGATIVE_CHECKER_REL: str = "bootstrap/stage1/tests/test_checker.fmx"
NEGATIVE_SAFETY_REL: str = "examples/safety_fail.fmx"

C23_FLAGS: tuple[str, ...] = (
    "-std=c23",
    "-O2",
    "-Wall",
    "-Wextra",
    "-Werror",
)


def resolve_c_compiler(requested_cc: str | None) -> str:
    if requested_cc:
        if Path(requested_cc).is_file():
            return str(Path(requested_cc).resolve())
        resolved = shutil.which(requested_cc)
        if resolved:
            return resolved
        raise RuntimeError(f"Requested C compiler not found: {requested_cc}")

    for candidate in (os.environ.get("CC"), "gcc", "clang"):
        if not candidate:
            continue
        if Path(candidate).is_file():
            return str(Path(candidate).resolve())
        resolved = shutil.which(candidate)
        if resolved:
            return resolved
    raise RuntimeError("No C23 compiler (CC/gcc/clang) found on PATH")


def run_cmd(
    cmd: Sequence[str],
    cwd: Path,
    env: dict[str, str] | None = None,
    expect_success: bool = True,
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        list(cmd),
        check=False,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if expect_success and proc.returncode != 0:
        details = [f"Command failed with exit code {proc.returncode}: {' '.join(cmd)}"]
        if proc.stdout.strip():
            details.append(f"stdout:\n{proc.stdout.strip()}")
        if proc.stderr.strip():
            details.append(f"stderr:\n{proc.stderr.strip()}")
        raise RuntimeError("\n".join(details))
    return proc


def verify_version(stage1: Path, root: Path, env: dict[str, str]) -> None:
    for flag in ("version", "--version", "-V"):
        proc = run_cmd([str(stage1), flag], cwd=root, env=env, expect_success=True)
        out = proc.stdout.strip()
        if "fermix 1.0.0-beta.1" not in out or "ABI 1.0.0-beta.1" not in out:
            raise RuntimeError(f"Unexpected output for `{flag}`: {out!r}")
    jproc = run_cmd([str(stage1), "version", "--format=json"], cwd=root, env=env, expect_success=True)
    jdata = json.loads(jproc.stdout)
    if (
        jdata.get("compiler") != "fermix"
        or jdata.get("version") != "1.0.0-beta.1"
        or jdata.get("abi") != "1.0.0-beta.1"
    ):
        raise RuntimeError(f"Unexpected JSON from `version --format=json`: {jdata!r}")
    print("[PASS] stage1 version / --version / -V / version --format=json")


def verify_clean_checks(stage1: Path, root: Path, env: dict[str, str]) -> None:
    for rel_path in CLEAN_CHECK_FILES:
        src = root / rel_path
        if not src.is_file():
            raise RuntimeError(f"Missing expected source file: {src}")
        run_cmd([str(stage1), "check", str(src)], cwd=root, env=env, expect_success=True)
        print(f"[PASS] stage1 check {rel_path}")


def verify_negative_checks(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
) -> None:
    neg_fixture = root / NEGATIVE_CHECKER_REL
    if not neg_fixture.is_file():
        raise RuntimeError(f"Missing negative checker fixture: {neg_fixture}")
    diag_file = work / "test_checker_diag.txt"
    proc = run_cmd(
        [str(stage1), "check", str(neg_fixture), str(diag_file)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if proc.returncode == 0:
        raise RuntimeError(
            f"Stage-1 checker unexpectedly exited 0 on negative fixture {NEGATIVE_CHECKER_REL}"
        )
    if not diag_file.is_file():
        raise RuntimeError(f"Stage-1 checker did not create diagnostic file: {diag_file}")
    diag_text = diag_file.read_text(encoding="utf-8")
    missing = [code for code in EXPECTED_DIAG_CODES if code not in diag_text]
    if missing:
        raise RuntimeError(
            f"Stage-1 checker diagnostics missing codes {missing}.\nOutput:\n{diag_text}"
        )
    print(
        f"[PASS] stage1 check {NEGATIVE_CHECKER_REL} "
        f"(exit {proc.returncode}, all {len(EXPECTED_DIAG_CODES)} codes present)"
    )

    safety_src = root / NEGATIVE_SAFETY_REL
    if not safety_src.is_file():
        raise RuntimeError(f"Missing negative safety example: {safety_src}")
    s_proc = run_cmd(
        [str(stage1), "check", str(safety_src)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if s_proc.returncode == 0:
        raise RuntimeError(
            f"stage1 check unexpectedly exited 0 on negative safety fixture: {NEGATIVE_SAFETY_REL}"
        )
    print(f"[PASS] negative safety check (exit {s_proc.returncode}): {NEGATIVE_SAFETY_REL}")


def verify_emit_compile_run(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    std_dir = root / "crates" / "fermix-std" / "runtime"
    std_c = std_dir / "fermix_std.c"
    if not std_c.is_file():
        raise RuntimeError(f"Missing Fermix runtime C source: {std_c}")

    for idx, spec in enumerate(EMIT_TARGETS):
        src = root / spec.rel_path
        if not src.is_file():
            raise RuntimeError(f"Missing emit target: {src}")
        stem = f"t{idx:02d}_{src.stem}"
        out_c = work / f"{stem}.c"
        out_bin = work / f"{stem}{exe_suffix}"

        run_cmd(
            [str(stage1), "emit", str(src), str(out_c)],
            cwd=root,
            env=env,
            expect_success=True,
        )
        if not out_c.is_file() or out_c.stat().st_size == 0:
            raise RuntimeError(f"stage1 emit did not produce non-empty C output: {out_c}")

        cc_cmd: list[str] = [cc, *C23_FLAGS, str(out_c)]
        if spec.link_std:
            cc_cmd.extend([str(std_c), f"-I{std_dir}"])
        cc_cmd.extend(["-o", str(out_bin)])
        if spec.link_math:
            cc_cmd.append("-lm")

        run_cmd(cc_cmd, cwd=root, env=env, expect_success=True)
        run_cmd([str(out_bin)], cwd=root, env=env, expect_success=True)

        extras: list[str] = []
        if spec.link_std:
            extras.append("fermix_std.c")
        if spec.link_math:
            extras.append("-lm")
        tag = f" (+ {', '.join(extras)})" if extras else ""
        print(f"[PASS] stage1 emit + cc -std=c23{tag} + run: {spec.rel_path}")


def verify_library_export(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
) -> None:
    src = root / LIBRARY_EXAMPLE_REL
    if not src.is_file():
        raise RuntimeError(f"Missing library export example: {src}")

    out_prefix = work / "resilient"
    out_h = work / "resilient.h"
    out_c = work / "resilient.c"
    out_obj = work / "resilient.o"

    run_cmd(
        [str(stage1), "emit", "--lib", str(src), str(out_prefix)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    if not out_h.is_file() or out_h.stat().st_size == 0:
        raise RuntimeError(f"stage1 emit --lib did not produce non-empty header: {out_h}")
    if not out_c.is_file() or out_c.stat().st_size == 0:
        raise RuntimeError(f"stage1 emit --lib did not produce non-empty C source: {out_c}")

    run_cmd(
        [cc, *C23_FLAGS, "-c", str(out_c), "-o", str(out_obj)],
        cwd=work,
        env=env,
        expect_success=True,
    )
    if not out_obj.is_file() or out_obj.stat().st_size == 0:
        raise RuntimeError(f"C compiler did not produce object file: {out_obj}")

    print(f"[PASS] library export (--lib + -c): {LIBRARY_EXAMPLE_REL}")


def verify_dynamic_subslice_flatten_audit(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify dynamic lower-bound zero-copy sub-slices (`wire[17..ct_end]`, `pkt[q_next..pkt.len]`) in `@flatten` Pass 2 & C23 codegen."""
    fdir = work / "dynamic_subslice_flatten"
    fdir.mkdir(parents=True, exist_ok=True)

    # 1. Positive: guarded `wire[17..ct_end]`, `pkt[q_next..pkt.len]`, and `buf[lo..hi]`
    #    pass `check`, `emit-tv --mode=flatten-audit` (topIntervalCount == 0, residualAssertCount == 0),
    #    emit 0 `fmx_idx_check`/`fmx_subslice_off`/`fermix_trap` calls in `@flatten` functions,
    #    and compile/execute cleanly under strict `-std=c23 -pedantic`.
    pos_fmx = fdir / "pos_dynamic_subslice.fmx"
    pos_tv = fdir / "pos_dynamic_subslice.tv.json"
    pos_c = fdir / "pos_dynamic_subslice.c"
    pos_exe = fdir / f"pos_dynamic_subslice{exe_suffix}"
    pos_fmx.write_text(
        "module pos_dynamic_subslice;\n"
        "@flatten\n"
        "export \"C\" fn quic_slice_early_exit(in wire: [u8], ct_end: usize) -> u64 {\n"
        "    if wire.len < ct_end || ct_end < 17 { return 0; }\n"
        "    let body: [u8] = wire[17..ct_end];\n"
        "    var acc: u64 = 0;\n"
        "    for i in 0..body.len { acc = @wrap_add.[u64](acc, body[i] as u64); }\n"
        "    return acc;\n"
        "}\n"
        "@flatten\n"
        "export \"C\" fn dns_tail_early_exit(in pkt: [u8], q_next: usize) -> u64 {\n"
        "    if q_next > pkt.len { return 0; }\n"
        "    let rest: [u8] = pkt[q_next..pkt.len];\n"
        "    var pos: usize = 0;\n"
        "    var acc: u64 = 0;\n"
        "    while pos + 4 <= rest.len {\n"
        "        acc = @wrap_add.[u64](acc, (rest[pos] as u64) + (rest[pos + 3] as u64));\n"
        "        pos += 4;\n"
        "    }\n"
        "    return acc;\n"
        "}\n"
        "@flatten\n"
        "export \"C\" fn dyn_lo_hi_pos_if(in buf: [u8], lo: usize, hi: usize) -> u64 {\n"
        "    if lo <= hi && hi <= buf.len {\n"
        "        let sub: [u8] = buf[lo..hi];\n"
        "        var acc: u64 = 0;\n"
        "        for i in 0..sub.len { acc = @wrap_add.[u64](acc, sub[i] as u64); }\n"
        "        return acc;\n"
        "    }\n"
        "    return 0;\n"
        "}\n"
        "fn main() -> i32 {\n"
        "    var buf: [u8; 32] = [0; 32];\n"
        "    for i in 0..32 { buf[i] = (i + 1) as u8; }\n"
        "    @assert(quic_slice_early_exit(in buf[0..32], 21) == (18 + 19 + 20 + 21));\n"
        "    @assert(quic_slice_early_exit(in buf[0..32], 10) == 0);\n"
        "    @assert(dns_tail_early_exit(in buf[0..32], 24) == (25 + 28 + 29 + 32));\n"
        "    @assert(dyn_lo_hi_pos_if(in buf[0..32], 2, 5) == (3 + 4 + 5));\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(pos_fmx)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-tv", "--mode=flatten-audit", str(pos_fmx), str(pos_tv)], cwd=root, env=env)
    tv_data = json.loads(pos_tv.read_text(encoding="utf-8"))
    for fname in ("quic_slice_early_exit", "dns_tail_early_exit", "dyn_lo_hi_pos_if"):
        ff = next(f for f in tv_data["functions"] if f["name"] == fname)
        if not ff["flattenAnnotated"] or ff["topIntervalCount"] != 0 or ff["residualAssertCount"] != 0:
            raise RuntimeError(f"Expected clean flatten-audit for {fname}, got: {ff}")
    run_cmd([str(stage1), "emit", str(pos_fmx), str(pos_c)], cwd=root, env=env)
    c_text = pos_c.read_text(encoding="utf-8")
    for fname in ("quic_slice_early_exit", "dns_tail_early_exit", "dyn_lo_hi_pos_if"):
        idx = c_text.find(f" {fname}(")
        if idx < 0:
            raise RuntimeError(f"Function {fname} not found in emitted C23")
        fn_end = c_text.find("\n}\n", idx)
        body_c = c_text[idx:fn_end]
        for forbidden in ("fmx_idx_check(", "fmx_subslice_off(", "fermix_trap(", "fermix_trap_code("):
            if forbidden in body_c:
                raise RuntimeError(f"Forbidden trap/check {forbidden} emitted in @flatten {fname}")
    run_cmd(
        [cc, "-std=c23", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror",
         str(pos_c), str(root / "crates/fermix-std/runtime/fermix_std.c"),
         "-I", str(root / "crates/fermix-std/runtime"), "-o", str(pos_exe)],
        cwd=root,
        env=env,
    )
    run_cmd([str(pos_exe)], cwd=root, env=env)

    # 2. Negative cases: unguarded or partially guarded dynamic sub-slices MUST be rejected with E6001
    neg_cases = [
        (
            "neg_missing_lo_guard.fmx",
            "module neg_missing_lo_guard;\n"
            "@flatten\n"
            "fn bad_lo(in wire: [u8], ct_end: usize) -> u64 {\n"
            "    if wire.len < ct_end { return 0; }\n"
            "    let body: [u8] = wire[17..ct_end];\n"
            "    return body.len as u64;\n"
            "}\n",
        ),
        (
            "neg_missing_hi_guard.fmx",
            "module neg_missing_hi_guard;\n"
            "@flatten\n"
            "fn bad_hi(in wire: [u8], ct_end: usize) -> u64 {\n"
            "    if ct_end < 17 { return 0; }\n"
            "    let body: [u8] = wire[17..ct_end];\n"
            "    return body.len as u64;\n"
            "}\n",
        ),
        (
            "neg_dns_unguarded.fmx",
            "module neg_dns_unguarded;\n"
            "@flatten\n"
            "fn bad_dns(in pkt: [u8], q_next: usize) -> u64 {\n"
            "    let rest: [u8] = pkt[q_next..pkt.len];\n"
            "    return rest.len as u64;\n"
            "}\n",
        ),
        (
            "neg_signed_missing_nonneg.fmx",
            "module neg_signed_missing_nonneg;\n"
            "@flatten\n"
            "fn bad_signed(in pkt: [u8], q_next: i64) -> u64 {\n"
            "    if q_next > (pkt.len as i64) { return 0; }\n"
            "    let rest: [u8] = pkt[q_next..pkt.len];\n"
            "    return rest.len as u64;\n"
            "}\n",
        ),
        (
            "neg_wrong_demorgan_and.fmx",
            "module neg_wrong_demorgan_and;\n"
            "@flatten\n"
            "fn bad_demorgan(in wire: [u8], ct_end: usize) -> u64 {\n"
            "    if wire.len < ct_end && ct_end < 17 { return 0; }\n"
            "    let body: [u8] = wire[17..ct_end];\n"
            "    return body.len as u64;\n"
            "}\n",
        ),
    ]
    for fname, src_code in neg_cases:
        nf = fdir / fname
        nf.write_text(src_code, encoding="utf-8")
        proc = subprocess.run([str(stage1), "check", str(nf)], cwd=root, env=env, text=True, capture_output=True)
        if proc.returncode == 0 or "E6001" not in (proc.stdout + proc.stderr):
            raise RuntimeError(
                f"Expected E6001 for {fname}, got rc={proc.returncode}: {proc.stdout}{proc.stderr}"
            )
    print("[PASS] dynamic sub-slice @flatten Pass 2 + C23 BCE positive & 5 E6001 negative tests")


def verify_cursor_flatten_sync_and_expr_if_match(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify DynamicCursorBce `@flatten` Pass 2 sync and first-class `if`/`match` RHS value expressions."""
    fdir = work / "cursor_flatten_and_expr_if_match"
    fdir.mkdir(parents=True, exist_ok=True)

    # 1. Positive: `@flatten` dual-slice `while pos + 4 <= src.len && pos + 4 <= dst.len`
    #    passes `check`, `emit-tv --mode=flatten-audit` (topIntervalCount == 0, residualAssertCount == 0),
    #    and strict `-std=c23 -pedantic` compilation + execution.
    pos_cursor = fdir / "pos_cursor_flatten.fmx"
    pos_cursor_tv = fdir / "pos_cursor_flatten.tv.json"
    pos_cursor_c = fdir / "pos_cursor_flatten.c"
    pos_cursor_exe = fdir / f"pos_cursor_flatten{exe_suffix}"
    pos_cursor.write_text(
        "module pos_cursor_flatten;\n"
        "@flatten\n"
        "export \"C\" fn dual_copy4(inout dst: [u8], src: [u8]) -> u64 {\n"
        "    var pos: usize = 0;\n"
        "    var acc: u64 = 0;\n"
        "    while pos + 4 <= src.len && pos + 4 <= dst.len {\n"
        "        dst[pos] = src[pos];\n"
        "        dst[pos + 1] = src[pos + 1];\n"
        "        dst[pos + 2] = src[pos + 2];\n"
        "        dst[pos + 3] = src[pos + 3];\n"
        "        acc = acc + (src[pos] as u64) + (src[pos + 3] as u64);\n"
        "        pos = pos + 4;\n"
        "    }\n"
        "    return acc;\n"
        "}\n"
        "fn main() -> i32 {\n"
        "    var src: [u8; 8] = [0; 8];\n"
        "    var dst: [u8; 8] = [0; 8];\n"
        "    for i in 0..8 { src[i] = (i + 1) as u8; }\n"
        "    let s: u64 = dual_copy4(inout dst, src);\n"
        "    @assert(s == (1 + 4 + 5 + 8));\n"
        "    @assert(dst[7] == 8);\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(pos_cursor)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-tv", "--mode=flatten-audit", str(pos_cursor), str(pos_cursor_tv)], cwd=root, env=env)
    tv_data = json.loads(pos_cursor_tv.read_text(encoding="utf-8"))
    flat_fn = next(f for f in tv_data["functions"] if f["name"] == "dual_copy4")
    if not flat_fn["flattenAnnotated"] or flat_fn["topIntervalCount"] != 0 or flat_fn["residualAssertCount"] != 0:
        raise RuntimeError(f"Expected clean flatten-audit for dual_copy4, got: {flat_fn}")
    run_cmd([str(stage1), "emit", str(pos_cursor), str(pos_cursor_c)], cwd=root, env=env)
    run_cmd(
        [cc, "-std=c23", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror",
         str(pos_cursor_c), str(root / "crates/fermix-std/runtime/fermix_std.c"),
         "-I", str(root / "crates/fermix-std/runtime"), "-o", str(pos_cursor_exe)],
        cwd=root,
        env=env,
    )
    run_cmd([str(pos_cursor_exe)], cwd=root, env=env)

    # 2. Negative: `@flatten` out-of-range `src[pos + 4]` under `pos + 4 <= src.len` rejected with E6001
    neg_oob = fdir / "neg_cursor_oob.fmx"
    neg_oob.write_text(
        "module neg_cursor_oob;\n"
        "@flatten\n"
        "fn bad_oob(src: [u8]) -> u64 {\n"
        "    var pos: usize = 0;\n"
        "    var acc: u64 = 0;\n"
        "    while pos + 4 <= src.len {\n"
        "        acc = acc + (src[pos + 4] as u64);\n"
        "        pos += 4;\n"
        "    }\n"
        "    return acc;\n"
        "}\n",
        encoding="utf-8",
    )
    p_oob = subprocess.run([str(stage1), "check", str(neg_oob)], cwd=root, env=env, text=True, capture_output=True)
    if p_oob.returncode == 0 or "E6001" not in (p_oob.stdout + p_oob.stderr):
        raise RuntimeError(f"Expected E6001 for out-of-range cursor access, got rc={p_oob.returncode}: {p_oob.stdout}{p_oob.stderr}")

    # 3. Negative: `@flatten` signed cursor without `pos >= 0` rejected with E6001
    neg_signed = fdir / "neg_cursor_signed.fmx"
    neg_signed.write_text(
        "module neg_cursor_signed;\n"
        "@flatten\n"
        "fn bad_signed(src: [u8], pos: i64) -> u64 {\n"
        "    if pos + 4 <= src.len {\n"
        "        return src[pos + 3] as u64;\n"
        "    }\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    p_signed = subprocess.run([str(stage1), "check", str(neg_signed)], cwd=root, env=env, text=True, capture_output=True)
    if p_signed.returncode == 0 or "E6001" not in (p_signed.stdout + p_signed.stderr):
        raise RuntimeError(f"Expected E6001 for unproven non-negative signed cursor, got rc={p_signed.returncode}: {p_signed.stdout}{p_signed.stderr}")

    # 4. Positive: `let x = if ... else ...` & `let y = match pkt { ... }` (payload enum + block arms),
    #    strict portable C23 (zero GNU `({...})`), and `emit-core` CORE_BRANCH + CORE_BIND.
    pos_expr = fdir / "pos_expr_if_match.fmx"
    pos_expr_c = fdir / "pos_expr_if_match.c"
    pos_expr_core = fdir / "pos_expr_if_match.core"
    pos_expr_exe = fdir / f"pos_expr_if_match{exe_suffix}"
    pos_expr.write_text(
        "module pos_expr_if_match;\n"
        "enum Ev { None, Val(u64), Pair(u64, u64) }\n"
        "fn eval_ev(e: Ev, flag: bool) -> u64 {\n"
        "    let base: u64 = match e {\n"
        "        Ev.None => 0,\n"
        "        Ev.Val(v) => v + 1,\n"
        "        Ev.Pair(a, b) => { let s: u64 = a + b; s * 2 },\n"
        "    };\n"
        "    let adj: u64 = if flag { let k: u64 = base + 3; k } else if base > 5 { base - 1 } else { 1 };\n"
        "    var res: u64 = 0;\n"
        "    res = match e { Ev.None => adj, Ev.Val(v) => adj + v, Ev.Pair(a, b) => adj + a + b };\n"
        "    return if res > 20 { res } else { res + 10 };\n"
        "}\n"
        "fn main() -> i32 {\n"
        "    @assert(eval_ev(Ev.None, false) == 11);\n"
        "    @assert(eval_ev(Ev.Val(5), true) == 24);\n"
        "    @assert(eval_ev(Ev.Pair(3, 4), false) == 30);\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(pos_expr)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-core", str(pos_expr), str(pos_expr_core)], cwd=root, env=env)
    core_txt = pos_expr_core.read_text(encoding="utf-8")
    if "CORE_BRANCH" not in core_txt or "CORE_BIND[payload]" not in core_txt:
        raise RuntimeError(f"Expected CORE_BRANCH and CORE_BIND[payload] in emit-core output")
    run_cmd([str(stage1), "emit", str(pos_expr), str(pos_expr_c)], cwd=root, env=env)
    c_txt = pos_expr_c.read_text(encoding="utf-8")
    if "({" in c_txt:
        raise RuntimeError("Found forbidden GNU statement expression `({` in emitted C23!")
    run_cmd(
        [cc, "-std=c23", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror",
         str(pos_expr_c), str(root / "crates/fermix-std/runtime/fermix_std.c"),
         "-I", str(root / "crates/fermix-std/runtime"), "-o", str(pos_expr_exe)],
        cwd=root,
        env=env,
    )
    run_cmd([str(pos_expr_exe)], cwd=root, env=env)

    # 5. Negative: `let x = if cond { 1 };` (missing `else`) rejected with E1006
    neg_if_no_else = fdir / "neg_if_no_else.fmx"
    neg_if_no_else.write_text(
        "module neg_if_no_else;\n"
        "fn f(c: bool) -> i64 {\n"
        "    let x: i64 = if c { 1 };\n"
        "    return x;\n"
        "}\n",
        encoding="utf-8",
    )
    p_no_else = subprocess.run([str(stage1), "check", str(neg_if_no_else)], cwd=root, env=env, text=True, capture_output=True)
    if p_no_else.returncode == 0 or "E1006" not in (p_no_else.stdout + p_no_else.stderr):
        raise RuntimeError(f"Expected E1006 for if-expr missing else, got rc={p_no_else.returncode}: {p_no_else.stdout}{p_no_else.stderr}")

    # 6. Negative: incompatible branch types `let x = if c { true } else { 1 };` rejected with E1006
    neg_if_mismatch = fdir / "neg_if_mismatch.fmx"
    neg_if_mismatch.write_text(
        "module neg_if_mismatch;\n"
        "fn f(c: bool) -> i64 {\n"
        "    let x: i64 = if c { true } else { 1 };\n"
        "    return x;\n"
        "}\n",
        encoding="utf-8",
    )
    p_mm = subprocess.run([str(stage1), "check", str(neg_if_mismatch)], cwd=root, env=env, text=True, capture_output=True)
    if p_mm.returncode == 0 or "E1006" not in (p_mm.stdout + p_mm.stderr):
        raise RuntimeError(f"Expected E1006 for incompatible if-expr branch types, got rc={p_mm.returncode}: {p_mm.stdout}{p_mm.stderr}")

    # 7. Negative: non-exhaustive `let y: u64 = match ...` rejected with E1008
    neg_match_nonexh = fdir / "neg_match_nonexh.fmx"
    neg_match_nonexh.write_text(
        "module neg_match_nonexh;\n"
        "enum Color { Red, Green, Blue }\n"
        "fn f(c: Color) -> u64 {\n"
        "    let y: u64 = match c {\n"
        "        Color.Red => 1,\n"
        "        Color.Green => 2,\n"
        "    };\n"
        "    return y;\n"
        "}\n",
        encoding="utf-8",
    )
    p_nonexh = subprocess.run([str(stage1), "check", str(neg_match_nonexh)], cwd=root, env=env, text=True, capture_output=True)
    if p_nonexh.returncode == 0 or "E3005" not in (p_nonexh.stdout + p_nonexh.stderr):
        raise RuntimeError(f"Expected E3005 for non-exhaustive match-expr, got rc={p_nonexh.returncode}: {p_nonexh.stdout}{p_nonexh.stderr}")

    print("[PASS] cursor_flatten_sync_and_expr_if_match (pos+neg @flatten cursor BCE + portable if/match RHS exprs)")


def verify_stage1_build(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    build_checks: tuple[tuple[str, str, tuple[str, ...]], ...] = (
        ("examples/scoped_unsafe.fmx", "scoped_unsafe_built", ()),
        (
            "bootstrap/stage1/tests/test_stack_array_struct.fmx",
            "test_stack_array_struct_built",
            (
                "stack_bst_count = 9",
                "stack_bst_min = 20",
                "stack_bst_max = 80",
                "stack_bst_sum = 450",
            ),
        ),
        (
            "bootstrap/stage1/tests/test_stdlib_core.fmx",
            "test_stdlib_core_built",
            (
                "strview_hash = 3214735720",
                "ringbuf_wrap_mut = 7777",
                "intvec_sum = 140",
                "intmap_probe_val = 4444",
            ),
        ),
    )

    for rel_path, bin_stem, expected_lines in build_checks:
        src = root / rel_path
        if not src.is_file():
            raise RuntimeError(f"Missing build target: {src}")
        out_bin = work / f"{bin_stem}{exe_suffix}"
        run_cmd(
            [str(stage1), "build", str(src), "-o", str(out_bin)],
            cwd=root,
            env=env,
            expect_success=True,
        )
        if not out_bin.is_file():
            raise RuntimeError(f"stage1 build did not produce binary: {out_bin}")
        proc = run_cmd([str(out_bin)], cwd=root, env=env, expect_success=True)
        for expected_line in expected_lines:
            if expected_line not in proc.stdout:
                raise RuntimeError(
                    f"Unexpected output from {rel_path}: {proc.stdout!r} "
                    f"(missing {expected_line!r})"
                )
        label = "build + run + output" if expected_lines else "build + run"
        print(f"[PASS] stage1 {label}: {rel_path}")



def verify_inout_inplace_and_e1008(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify in-place inout, const-ptr large structs, C-ABI preservation, and E1008 root checks."""
    src = root / "bootstrap/stage1/tests/test_inout_inplace_and_e1008.fmx"
    out_c = work / "test_inout_inplace_and_e1008_audit.c"
    run_cmd([str(stage1), "emit", str(src), str(out_c)], cwd=root, env=env, expect_success=True)
    emitted = out_c.read_text(encoding="utf-8")

    # 1. `inout` must use direct in-place pointer access with zero copy-in/copy-out
    for expected in (
        "RingQueue * FMX_RESTRICT __fmx_inout_q",
        "__fmx_inout_q->head = head;",
        "__fmx_inout_q->buf[",
        "(*__fmx_inout_q) = (*replacement);",
        "(*__fmx_inout_x) += delta;",
        "const RingQueue * FMX_RESTRICT q",
        "q->head",
        "q->buf[",
        "int64_t ffi_ring_len(RingQueue q)",
        "int64_t small_sum(SmallPair p)",
        "int64_t ring_mutate_local_copy(RingQueue q, int64_t head)",
    ):
        if expected not in emitted:
            raise RuntimeError(f"Expected C23 pattern missing in emitted output: {expected!r}")

    for forbidden in (
        "= *__fmx_inout_",
        "*__fmx_inout_q = q;",
        "*__fmx_inout_x = x;",
        "int64_t ffi_ring_len(const RingQueue * FMX_RESTRICT",
    ):
        if forbidden in emitted:
            raise RuntimeError(f"Forbidden C23 pattern found in emitted output: {forbidden!r}")

    # 2. Compile & execute with -std=c23 -O2 -fwrapv -Wall -Wextra -Werror
    opt_bin = work / f"test_inout_inplace_opt{exe_suffix}"
    run_cmd(
        [cc, "-std=c23", "-O2", "-fwrapv", "-Wall", "-Wextra", "-Werror", str(out_c), "-o", str(opt_bin)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    run_cmd([str(opt_bin)], cwd=root, env=env, expect_success=True)
    print("[PASS] stage1 C23 in-place inout & const-ptr audit (-O2 -fwrapv)")

    # 3. Compile & execute under ASan+UBSan on non-Windows hosts
    if os.name != "nt":
        san_bin = work / f"test_inout_inplace_san{exe_suffix}"
        san_proc = subprocess.run(
            [
                cc,
                "-std=c23",
                "-O1",
                "-g",
                "-fwrapv",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(out_c),
                "-o",
                str(san_bin),
            ],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
        )
        if san_proc.returncode == 0:
            run_cmd([str(san_bin)], cwd=root, env=env, expect_success=True)
            print("[PASS] stage1 C23 in-place inout & const-ptr runtime (ASan+UBSan)")
        else:
            raise RuntimeError(
                f"ASan+UBSan compilation failed:\nstdout:\n{san_proc.stdout}\nstderr:\n{san_proc.stderr}"
            )

    # 4. Negative E1008 test: mutating a field of an immutable `let` struct must still fail with E1008
    neg_fmx = work / "neg_e1008_immutable_field.fmx"
    neg_fmx.write_text(
        "module neg_e1008_immutable_field;\n"
        "struct Pair { head: i64, tail: i64 }\n"
        "fn bad(q: Pair) -> i64 {\n"
        "    q.head = 1;\n"
        "    return q.head;\n"
        "}\n"
        "fn main() -> i32 { return 0; }\n",
        encoding="utf-8",
    )
    neg_diag = work / "neg_e1008_immutable_field.diag"
    run_cmd([str(stage1), "check", str(neg_fmx), str(neg_diag)], cwd=root, env=env, expect_success=False)
    diag_text = neg_diag.read_text(encoding="utf-8") if neg_diag.is_file() else ""
    if "E1008" not in diag_text or "`q`" not in diag_text:
        raise RuntimeError(f"Expected E1008 on root receiver `q`, got: {diag_text!r}")
    print("[PASS] stage1 E1008 immutable struct field mutation check")

    # 5. Strict call-site `inout` mode (`E1007`) and mutable place (`E1008`) checks
    inout_cases = [
        (
            "missing_inout_direct",
            "module t;\nfn bump(inout v: i64) { v += 1; }\nfn main() -> i32 { var x: i64 = 1; bump(x); return 0; }\n",
            "E1007",
        ),
        (
            "missing_inout_second_arg",
            "module t;\nfn add_to(d: i64, inout v: i64) { v += d; }\nfn main() -> i32 { var x: i64 = 1; add_to(2, x); return 0; }\n",
            "E1007",
        ),
        (
            "unexpected_inout",
            "module t;\nfn read_v(v: i64) -> i64 { return v; }\nfn main() -> i32 { var x: i64 = 1; let _ = read_v(inout x); return 0; }\n",
            "E1007",
        ),
        (
            "missing_inout_generic",
            "module t;\nfn reset_g[T](inout a: T, b: T) { a = b; }\nfn main() -> i32 { var x: i64 = 1; reset_g.[i64](x, 2); return 0; }\n",
            "E1007",
        ),
        (
            "missing_inout_extern",
            "module t;\nextern \"C\" fn c_bump(inout v: i64) using (FFI);\nfn f() using (FFI) { var x: i64 = 1; c_bump(x); }\nfn main() -> i32 { return 0; }\n",
            "E1007",
        ),
        (
            "non_place_literal_inout",
            "module t;\nfn bump(inout v: i64) { v += 1; }\nfn main() -> i32 { bump(inout 42); return 0; }\n",
            "E1008",
        ),
        (
            "non_place_expr_inout",
            "module t;\nfn bump(inout v: i64) { v += 1; }\nfn main() -> i32 { var x: i64 = 1; bump(inout x + 1); return 0; }\n",
            "E1008",
        ),
        (
            "immutable_let_inout",
            "module t;\nfn bump(inout v: i64) { v += 1; }\nfn main() -> i32 { let c: i64 = 1; bump(inout c); return 0; }\n",
            "E1008",
        ),
    ]
    for cname, csrc, expected_code in inout_cases:
        cfmx = work / f"neg_inout_{cname}.fmx"
        cdiag = work / f"neg_inout_{cname}.diag"
        cfmx.write_text(csrc, encoding="utf-8")
        run_cmd([str(stage1), "check", str(cfmx), str(cdiag)], cwd=root, env=env, expect_success=False)
        ctext = cdiag.read_text(encoding="utf-8") if cdiag.is_file() else ""
        if expected_code not in ctext:
            raise RuntimeError(f"Case {cname}: expected {expected_code}, got: {ctext!r}")
    print(f"[PASS] stage1 strict call-site inout checks ({len(inout_cases)} cases verified: E1007/E1008)")




def verify_safety_p0_g1_g2_g4(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify P0 safety gaps G1 (MVS exclusivity), G2 (loop sink/Drop/drop flags), and G4 (caps/Send)."""
    src = root / "bootstrap/stage1/tests/test_safety_p0_g1_g2_g4.fmx"
    out_c = work / "test_safety_p0_g1_g2_g4_audit.c"
    run_cmd([str(stage1), "emit", str(src), str(out_c)], cwd=root, env=env, expect_success=True)
    emitted = out_c.read_text(encoding="utf-8")

    # 1. Audit C23 runtime drop flags for conditional sink & reassignment
    for expected in (
        "bool _fmx_drop_b = true;",
        "(_fmx_drop_b = false, b)",
        "if (_fmx_drop_b) { TrackedBox_drop(b); }",
        "_fmx_drop_b = true;",
    ):
        if expected not in emitted:
            raise RuntimeError(f"Expected drop-flag C23 pattern missing: {expected!r}")

    # 2. Execute positive G1/G2/G4 suite under ASan+UBSan (zero double-free, zero leak)
    if os.name != "nt":
        san_bin = work / f"test_safety_p0_san{exe_suffix}"
        run_cmd(
            [
                cc,
                "-std=c23",
                "-O1",
                "-g",
                "-fwrapv",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(out_c),
                "-o",
                str(san_bin),
            ],
            cwd=root,
            env=env,
            expect_success=True,
        )
        proc = run_cmd([str(san_bin)], cwd=root, env=env, expect_success=True)
        if "p0_safety_g1_g2_g4_passed" not in proc.stdout:
            raise RuntimeError(f"Unexpected stdout from ASan+UBSan P0 safety test: {proc.stdout!r}")
        print("[PASS] stage1 P0 safety G1/G2/G4 drop-flag runtime (ASan+UBSan)")

    # 3. Negative regression cases covering every sub-requirement of G1, G2, and G4
    neg_cases: tuple[tuple[str, str, str], ...] = (
        # G1: MVS exclusivity (inout x let, receiver alias, dynamic/duplicate array indices)
        (
            "g1_inout_let_same",
            "E1003",
            "module g1_a; fn f(inout a: i64, b: i64) {} fn bad() { var x: i64 = 1; f(inout x, x); }\n",
        ),
        (
            "g1_let_inout_reversed",
            "E1003",
            "module g1_b; fn f(a: i64, inout b: i64) {} fn bad() { var x: i64 = 1; f(x, inout x); }\n",
        ),
        (
            "g1_inout_field_vs_parent",
            "E1003",
            "module g1_c; struct S { a: i64, b: i64 } fn f(inout a: i64, s: S) {} fn bad() { var s: S = S.{ a: 1, b: 2 }; f(inout s.a, s); }\n",
        ),
        (
            "g1_inout_parent_vs_field",
            "E1003",
            "module g1_d; struct S { a: i64, b: i64 } fn f(inout s: S, a: i64) {} fn bad() { var s: S = S.{ a: 1, b: 2 }; f(inout s, s.a); }\n",
        ),
        (
            "g1_receiver_alias_same",
            "E1003",
            "module g1_e; struct S { a: i64 } fn bad() { var x: S = S.{ a: 1 }; x.m(inout x); }\n",
        ),
        (
            "g1_receiver_alias_field",
            "E1003",
            "module g1_f; struct S { a: i64, b: i64 } fn bad() { var s: S = S.{ a: 1, b: 2 }; s.m(inout s.a); }\n",
        ),
        (
            "g1_dynamic_array_index_inout",
            "E1003",
            "module g1_g; fn f(inout a: i64, inout b: i64) {} fn bad(i: i64, j: i64) { var a: [i64; 4] = [0, 1, 2, 3]; f(inout a[i], inout a[j]); }\n",
        ),
        (
            "g1_same_const_array_index_inout",
            "E1003",
            "module g1_h; fn f(inout a: i64, inout b: i64) {} fn bad() { var a: [i64; 4] = [0, 1, 2, 3]; f(inout a[0], inout a[0]); }\n",
        ),
        (
            "g1_dynamic_array_inout_read",
            "E1003",
            "module g1_i; fn f(inout a: i64, b: i64) {} fn bad(i: i64, j: i64) { var a: [i64; 4] = [0, 1, 2, 3]; f(inout a[i], a[j]); }\n",
        ),
        # G2: Loop sink fixpoint + Drop implicit shallow copy prevention
        (
            "g2_while_loop_sink_witness",
            "E1002",
            "module g2_a; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} fn bad() { var x: G = G.{ id: 1 }; var i: i64 = 0; while i < 2 { eat(sink x); i += 1; } }\n",
        ),
        (
            "g2_for_loop_sink_witness",
            "E1002",
            "module g2_b; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} fn bad() { var x: G = G.{ id: 1 }; for i in 0..2 { eat(sink x); } }\n",
        ),
        (
            "g2_while_branch_sink_witness",
            "E1002",
            "module g2_c; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} fn bad(flag: bool) { var x: G = G.{ id: 1 }; var i: i64 = 0; while i < 2 { if flag { eat(sink x); } i += 1; } }\n",
        ),
        (
            "g2_drop_shallow_copy_let",
            "E1002",
            "module g2_d; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn bad() { let x: G = G.{ id: 1 }; let y: G = x; }\n",
        ),
        (
            "g2_drop_shallow_copy_inferred_var",
            "E1002",
            "module g2_e; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn mk() -> G { return G.{ id: 1 }; } fn bad() { let x = mk(); var y = x; }\n",
        ),
        (
            "g2_drop_by_value_twice",
            "E1002",
            "module g2_f; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn take_val(g: G) {} fn bad() { let x: G = G.{ id: 1 }; take_val(x); take_val(x); }\n",
        ),
        # G4: Complete capability propagation + enum/inferred-type Send check
        (
            "g4_transitive_mem",
            "E2007",
            "module g4_a; fn mem_fn() using (Mem) { raw(Mem) { let a: i64 = 1; a; } } fn bad() { mem_fn(); }\n",
        ),
        (
            "g4_transitive_asm",
            "E2007",
            "module g4_b; fn asm_fn() using (Asm) { raw(Asm) { let a: i64 = 1; a; } } fn bad() { asm_fn(); }\n",
        ),
        (
            "g4_transitive_spawn",
            "E5002",
            "module g4_c; fn sp_fn() using (Spawn) {} fn bad() { sp_fn(); }\n",
        ),
        (
            "g4_enum_raw_ptr_not_send",
            "E5001",
            "module g4_d; enum RawHandle { None, Ptr(*u8) } fn bad(h: RawHandle) using (Spawn) { spawn(worker, h); }\n",
        ),
        (
            "g4_struct_wrapping_non_send_enum",
            "E5001",
            "module g4_e; enum RawHandle { None, Ptr(*var i64) } struct Wrap { h: RawHandle } fn bad(w: Wrap) using (Spawn) { spawn(worker, w); }\n",
        ),
        (
            "g4_inferred_let_non_send",
            "E5001",
            "module g4_f; struct VecI64 { p: *var i64 } fn make_vec() -> VecI64 { return VecI64.{ p: 0 }; } fn bad() using (Spawn) { let v = make_vec(); spawn(worker, v); }\n",
        ),
        (
            "g4_call_expr_arg_non_send",
            "E5001",
            "module g4_g; struct VecI64 { p: *var i64 } fn make_vec() -> VecI64 { return VecI64.{ p: 0 }; } fn bad() using (Spawn) { spawn(worker, make_vec()); }\n",
        ),
        (
            "g4_enum_variant_arg_non_send",
            "E5001",
            "module g4_h; enum RawHandle { None, Ptr(*u8) } fn bad(p: *u8) using (Spawn) { spawn(worker, RawHandle.Ptr(p)); }\n",
        ),
    )

    for name, expected_code, code in neg_cases:
        fmx_file = work / f"neg_{name}.fmx"
        diag_file = work / f"neg_{name}.diag"
        fmx_file.write_text(code, encoding="utf-8")
        proc = run_cmd(
            [str(stage1), "check", str(fmx_file), str(diag_file)],
            cwd=root,
            env=env,
            expect_success=False,
        )
        diag_text = diag_file.read_text(encoding="utf-8") if diag_file.is_file() else ""
        if proc.returncode == 0 or expected_code not in diag_text:
            raise RuntimeError(
                f"Negative P0 safety case `{name}` failed: expected non-zero + {expected_code}, "
                f"got rc={proc.returncode}, diag={diag_text!r}"
            )
    print(f"[PASS] stage1 P0 safety G1/G2/G4 negative checks ({len(neg_cases)} cases verified)")




def verify_narrow_int_layout_and_e1006(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify narrow-int compact struct layout, C23 ABI headers, and E1006 parity."""
    src = root / "bootstrap/stage1/tests/test_narrow_int_layout.fmx"
    lib_prefix = work / "narrow_layout_lib"
    run_cmd([str(stage1), "emit", "--lib", str(src), str(lib_prefix)], cwd=root, env=env)
    hdr_path = work / "narrow_layout_lib.h"
    c_path = work / "narrow_layout_lib.c"
    hdr = hdr_path.read_text(encoding="utf-8")

    required_tokens = (
        "uint8_t magic;",
        "uint8_t flags;",
        "uint8_t payload[4];",
        "uint16_t crc;",
        "int8_t status;",
        "int16_t temp_c;",
        "uint32_t ticks;",
        "int32_t bias;",
        "int16_t samples[4];",
        "uint16_t adc[4];",
        "uint16_t uart_checksum(UartFrame f);",
    )
    for tok in required_tokens:
        if tok not in hdr:
            raise RuntimeError(f"Expected `{tok}` in Stage-1 narrow-int header, got:\n{hdr}")

    host_c = work / "narrow_layout_host.c"
    host_c.write_text(
        r"""#include <stdalign.h>
#include <stdint.h>
#include <stdio.h>
#include "narrow_layout_lib.h"

_Static_assert(sizeof(UartFrame) == 8, "UartFrame must be compact 8 bytes");
_Static_assert(alignof(UartFrame) == 2, "UartFrame alignment must be 2 bytes");
_Static_assert(sizeof(SensorSample) == 28, "SensorSample must be compact 28 bytes");
_Static_assert(alignof(SensorSample) == 4, "SensorSample alignment must be 4 bytes");

int main(void) {
    UartFrame f = { .magic = 0xAAu, .flags = 0x05u, .payload = {1u, 2u, 3u, 4u}, .crc = 0u };
    uint16_t crc = uart_checksum(f);
    if (crc != 185u) {
        fprintf(stderr, "unexpected crc=%u\n", (unsigned)crc);
        return 1;
    }
    int64_t rt = narrow_roundtrip(-128, -40, -50000, 0xAAu, 65535u, 100000u);
    int64_t expected = (int64_t)-128 - 40 - 50000 + 170 + 65535 + 100000;
    if (rt != expected) {
        fprintf(stderr, "unexpected rt=%lld expected=%lld\n", (long long)rt, (long long)expected);
        return 2;
    }
    return 0;
}
""",
        encoding="utf-8",
    )
    lib_obj = work / "narrow_layout_lib.o"
    host_bin = work / f"narrow_layout_host{exe_suffix}"
    san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []
    run_cmd(
        [cc, "-std=c23", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-Dmain=fermix_test_main", "-I", str(work), *san_flags, "-c", str(c_path), "-o", str(lib_obj)],
        cwd=root,
        env=env,
    )
    run_cmd(
        [cc, "-std=c23", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-I", str(work), *san_flags, str(host_c), str(lib_obj), "-o", str(host_bin)],
        cwd=root,
        env=env,
    )
    run_cmd([str(host_bin)], cwd=root, env=env)
    print("[PASS] stage1 narrow-int compact layout & C23 ABI host (sizeof(UartFrame)=8B, sizeof(SensorSample)=28B, ASan+UBSan)")

    neg_cases = (
        (
            "narrow_init_i64_to_u8",
            "module n1; fn bad(w: i64) -> u8 { let b: u8 = w; return b; }\n",
        ),
        (
            "narrow_assign_u32_to_u16",
            "module n2; fn bad(w: u32) -> u16 { var v: u16 = 0; v = w; return v; }\n",
        ),
        (
            "narrow_return_i32_to_i8",
            "module n3; fn bad(w: i32) -> i8 { return w; }\n",
        ),
        (
            "narrow_call_i64_to_u16",
            "module n4; fn take_u16(x: u16) -> u16 { return x; } fn bad(w: i64) -> u16 { return take_u16(w); }\n",
        ),
        (
            "narrow_signed_unsigned_i8_to_u8",
            "module n5; fn bad(s: i8) -> u8 { let u: u8 = s; return u; }\n",
        ),
        (
            "narrow_signed_unsigned_u16_to_i16",
            "module n6; fn bad(u: u16) -> i16 { var s: i16 = 0; s = u; return s; }\n",
        ),
        (
            "narrow_lit_u8_256",
            "module n7; fn bad() -> u8 { let b: u8 = 256; return b; }\n",
        ),
        (
            "narrow_lit_u8_neg1",
            "module n8; fn bad() -> u8 { let b: u8 = -1; return b; }\n",
        ),
        (
            "narrow_lit_i8_128",
            "module n9; fn bad() -> i8 { let s: i8 = 128; return s; }\n",
        ),
        (
            "narrow_lit_i8_neg129",
            "module n10; fn bad() -> i8 { let s: i8 = -129; return s; }\n",
        ),
    )
    for name, code in neg_cases:
        fmx_file = work / f"neg_{name}.fmx"
        diag_file = work / f"neg_{name}.diag"
        fmx_file.write_text(code, encoding="utf-8")
        proc = run_cmd(
            [str(stage1), "check", str(fmx_file), str(diag_file)],
            cwd=root,
            env=env,
            expect_success=False,
        )
        diag_text = diag_file.read_text(encoding="utf-8") if diag_file.is_file() else ""
        if proc.returncode == 0 or "E1006" not in diag_text:
            raise RuntimeError(
                f"Negative narrow-int case `{name}` failed: expected non-zero + E1006, "
                f"got rc={proc.returncode}, diag={diag_text!r}"
            )

    pos_file = work / "pos_narrow_explicit_casts.fmx"
    pos_file.write_text(
        """module pos_narrow;
fn take_u8(x: u8) -> u8 { return x; }
fn ok(w: i64, u: u32, s: i32) -> i8 {
    let b: u8 = 0xAA;
    let t: i16 = -40;
    let lo: i8 = -128;
    var v: u16 = u as u16;
    v = (w as u16) + (b as u16);
    let _c: u8 = take_u8(w as u8);
    let _k: i16 = t + (v as i16);
    return (s as i8) + lo;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(pos_file)], cwd=root, env=env)
    print(f"[PASS] stage1 narrow-int E1006 checks ({len(neg_cases)} negative cases + explicit `as` positive verified)")


def verify_unit_enum_and_e3005(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify lightweight C23 unit enum/switch layout and E3005 exhaustive match parity."""
    src = root / "bootstrap/stage1/tests/test_unit_enum_match.fmx"
    lib_prefix = work / "unit_enum_lib"
    run_cmd([str(stage1), "emit", "--lib", str(src), str(lib_prefix)], cwd=root, env=env)
    hdr_path = work / "unit_enum_lib.h"
    c_path = work / "unit_enum_lib.c"
    hdr = hdr_path.read_text(encoding="utf-8")
    c_src = c_path.read_text(encoding="utf-8")

    for tok in (
        "typedef uint32_t MotorState;",
        "MotorState_Idle = 0,",
        "MotorState_Fault = 3",
        "MotorState state;",
        "int64_t motor_state_code(MotorState s);",
        "int64_t controller_power(MotorController ctrl);",
        "int64_t bool_to_weight(bool flag);",
        "int64_t classify_u8(uint8_t cmd);",
        "int64_t classify_i64(int64_t code);",
    ):
        if tok not in hdr:
            raise RuntimeError(f"Expected `{tok}` in Stage-1 unit-enum header, got:\n{hdr}")

    for tok in (
        "switch (s) {",
        "switch (ctrl.state) {",
        "switch ((int)(flag)) {",
        "switch (cmd) {",
        "switch (code) {",
    ):
        if tok not in c_src:
            raise RuntimeError(f"Expected `{tok}` in Stage-1 unit-enum C23 output")

    host_c = work / "unit_enum_host.c"
    host_c.write_text(
        r"""#include <stdalign.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include "unit_enum_lib.h"

_Static_assert(sizeof(MotorState) == 4, "unit enum MotorState must be 4 bytes");
_Static_assert(alignof(MotorState) == 4, "unit enum MotorState alignment must be 4 bytes");
_Static_assert(sizeof(MotorController) == 8, "MotorController with unit enum field must be 8 bytes");
_Static_assert(alignof(MotorController) == 4, "MotorController alignment must be 4 bytes");

int main(void) {
    if (motor_state_code(MotorState_Idle) != 10) return 1;
    if (motor_state_code(MotorState_Fault) != 99) return 2;
    MotorController ctrl = { .state = MotorState_Running, .rpm = 1800u, .flags = 1u };
    if (controller_power(ctrl) != 1800) return 3;
    if (bool_to_weight(true) != 7 || bool_to_weight(false) != 3) return 4;
    if (classify_u8(0u) != 100 || classify_u8(7u) != 999) return 5;
    if (classify_i64(2) != 20 || classify_i64(-5) != -1) return 6;
    return 0;
}
""",
        encoding="utf-8",
    )
    lib_obj = work / "unit_enum_lib.o"
    host_bin = work / f"unit_enum_host{exe_suffix}"
    san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []
    run_cmd(
        [cc, "-std=c23", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-Dmain=fermix_test_main", "-I", str(work), *san_flags, "-c", str(c_path), "-o", str(lib_obj)],
        cwd=root,
        env=env,
    )
    run_cmd(
        [cc, "-std=c23", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-I", str(work), *san_flags, str(host_c), str(lib_obj), "-o", str(host_bin)],
        cwd=root,
        env=env,
    )
    run_cmd([str(host_bin)], cwd=root, env=env)
    print("[PASS] stage1 unit-enum C23 layout & switch host (sizeof(MotorState)=4B, sizeof(MotorController)=8B, ASan+UBSan)")

    neg_cases = (
        (
            "unit_enum_missing_variant",
            """module e3005_u;
enum MotorState { Idle, Armed, Running, Fault }
fn bad(s: MotorState) -> i64 {
    var r: i64 = 0;
    match s {
        MotorState.Idle => { r = 1; }
        MotorState.Armed => { r = 2; }
        MotorState.Running => { r = 3; }
    }
    return r;
}
""",
        ),
        (
            "payload_enum_missing_variant",
            """module e3005_p;
enum Event { Ping, Data(i64), Close(u8) }
fn bad(e: Event) -> i64 {
    var r: i64 = 0;
    match e {
        Event.Ping => { r = 1; }
        Event.Data(v) => { r = v; }
    }
    return r;
}
""",
        ),
        (
            "bool_missing_false",
            """module e3005_bf;
fn bad(b: bool) -> i64 {
    var r: i64 = 0;
    match b {
        true => { r = 1; }
    }
    return r;
}
""",
        ),
        (
            "bool_missing_true",
            """module e3005_bt;
fn bad(b: bool) -> i64 {
    var r: i64 = 0;
    match b {
        false => { r = 0; }
    }
    return r;
}
""",
        ),
        (
            "i64_missing_wildcard",
            """module e3005_i64;
fn bad(x: i64) -> i64 {
    var r: i64 = 0;
    match x {
        0 => { r = 10; }
        1 => { r = 20; }
    }
    return r;
}
""",
        ),
        (
            "u8_missing_wildcard",
            """module e3005_u8;
fn bad(x: u8) -> i64 {
    var r: i64 = 0;
    match x {
        0 => { r = 10; }
        1 => { r = 20; }
    }
    return r;
}
""",
        ),
    )

    for name, code in neg_cases:
        fmx_file = work / f"neg_e3005_{name}.fmx"
        diag_file = work / f"neg_e3005_{name}.diag"
        fmx_file.write_text(code, encoding="utf-8")
        proc = run_cmd(
            [str(stage1), "check", str(fmx_file), str(diag_file)],
            cwd=root,
            env=env,
            expect_success=False,
        )
        diag_text = diag_file.read_text(encoding="utf-8") if diag_file.is_file() else ""
        if proc.returncode == 0 or "E3005" not in diag_text:
            raise RuntimeError(
                f"Negative E3005 case `{name}` failed: expected non-zero + E3005, "
                f"got rc={proc.returncode}, diag={diag_text!r}"
            )

    pos_cases = (
        (
            "exhaustive_unit_enum_no_wildcard",
            """module e3005_pos_u;
enum MotorState { Idle, Armed, Running, Fault }
fn ok(s: MotorState) -> i64 {
    var r: i64 = 0;
    match s {
        MotorState.Idle => { r = 1; }
        MotorState.Armed => { r = 2; }
        MotorState.Running => { r = 3; }
        MotorState.Fault => { r = 4; }
    }
    return r;
}
""",
        ),
        (
            "exhaustive_bool_no_wildcard",
            """module e3005_pos_b;
fn ok(b: bool) -> i64 {
    var r: i64 = 0;
    match b {
        true => { r = 1; }
        false => { r = 0; }
    }
    return r;
}
""",
        ),
    )

    for name, code in pos_cases:
        fmx_file = work / f"pos_e3005_{name}.fmx"
        fmx_file.write_text(code, encoding="utf-8")
        run_cmd([str(stage1), "check", str(fmx_file)], cwd=root, env=env)

    print(
        f"[PASS] stage1 exhaustive match E3005 parity checks "
        f"({len(neg_cases)} negative E3005 + {len(pos_cases)} positive exhaustive verified)"
    )



def _extract_c_fn_body(c_text: str, fn_name: str) -> str:
    marker = f" {fn_name}("
    pos = 0
    while True:
        start = c_text.find(marker, pos)
        if start < 0:
            raise RuntimeError(f"Could not find function definition `{fn_name}` in emitted C")
        close_paren = c_text.find(")", start)
        if close_paren < 0:
            raise RuntimeError(f"Could not find closing paren for `{fn_name}` in emitted C")
        after = close_paren + 1
        while after < len(c_text) and c_text[after] in " \t\r\n":
            after += 1
        if after < len(c_text) and c_text[after] == "{":
            depth = 0
            for idx in range(after, len(c_text)):
                ch = c_text[idx]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return c_text[start : idx + 1]
            raise RuntimeError(f"Unterminated function body for `{fn_name}` in emitted C")
        pos = close_paren + 1


def verify_slice_views_and_bounds_elim(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    src = root / "bootstrap/stage1/tests/test_slice_views.fmx"
    if not src.is_file():
        raise RuntimeError(f"Missing slice views test fixture: {src}")

    lib_prefix = work / "slice_views_lib"
    run_cmd(
        [str(stage1), "emit", "--lib", str(src), str(lib_prefix)],
        cwd=root,
        env=env,
    )
    h_path = work / "slice_views_lib.h"
    c_path = work / "slice_views_lib.c"
    if not h_path.is_file() or not c_path.is_file():
        raise RuntimeError("Stage-1 emit --lib did not produce slice_views_lib.{h,c}")

    h_text = h_path.read_text(encoding="utf-8")
    c_text = c_path.read_text(encoding="utf-8")

    expected_header_sigs = (
        "uint8_t xor_checksum(const uint8_t * FMX_RESTRICT buf_ptr, size_t buf_len);",
        "void transform_xor_inplace(uint8_t * FMX_RESTRICT buf_ptr, size_t buf_len, uint8_t mask);",
        "uint32_t parse_frame_hdr(const uint8_t * FMX_RESTRICT buf_ptr, size_t buf_len);",
        "uint8_t read_at_proven(const uint8_t * FMX_RESTRICT buf_ptr, size_t buf_len, size_t idx);",
        "uint32_t sum_u16_slice(const uint16_t * FMX_RESTRICT vals_ptr, size_t vals_len);",
        "uint8_t read_at_unchecked_dynamic(const uint8_t * FMX_RESTRICT buf_ptr, size_t buf_len, size_t idx);",
        "uint8_t scale_and_sum(uint8_t * FMX_RESTRICT buf_ptr, size_t buf_len, uint8_t mask);",
    )
    for sig in expected_header_sigs:
        if sig not in h_text:
            raise RuntimeError(f"Stage-1 slice header missing expected C23 ABI signature `{sig}`:\n{h_text}")

    proven_fns = (
        "xor_checksum",
        "transform_xor_inplace",
        "parse_frame_hdr",
        "read_at_proven",
        "sum_u16_slice",
        "xor_copy_early_fail",
        "xor_copy_early_return",
        "xor_copy_for_early_return",
        "xor_copy_where_eq",
        "scan_frames_window8",
        "scan_frames_signed_early_window",
    )
    for fn_name in proven_fns:
        body = _extract_c_fn_body(c_text, fn_name)
        if "fmx_idx_check" in body:
            raise RuntimeError(f"Proven slice function `{fn_name}` unexpectedly retained fmx_idx_check:\n{body}")
        for banned in ("memcpy(", "malloc(", "calloc("):
            if banned in body:
                raise RuntimeError(f"Zero-copy slice function `{fn_name}` unexpectedly called `{banned}`:\n{body}")

    unchecked_body = _extract_c_fn_body(c_text, "read_at_unchecked_dynamic")
    if unchecked_body.count("fmx_idx_check(") != 1:
        raise RuntimeError(
            f"Unproven dynamic slice function `read_at_unchecked_dynamic` expected 1 fmx_idx_check, got:\n{unchecked_body}"
        )

    unguarded_body = _extract_c_fn_body(c_text, "xor_copy_unguarded_keeps_check")
    if unguarded_body.count("fmx_idx_check(") != 1:
        raise RuntimeError(
            f"Unguarded slice copy `xor_copy_unguarded_keeps_check` must retain 1 fmx_idx_check on dst[i], got:\n{unguarded_body}"
        )

    for neg_fn in (
        "scan_window_oob_keeps_check",
    ):
        neg_body = _extract_c_fn_body(c_text, neg_fn)
        if neg_body.count("fmx_idx_check(") != 1:
            raise RuntimeError(
                f"Negative control `{neg_fn}` expected 1 fmx_idx_check, got:\n{neg_body}"
            )

    narrow_src = root / "bootstrap/stage1/tests/test_narrow_idx_bce.fmx"
    narrow_c = work / "narrow_idx_bce.c"
    narrow_bin = work / f"narrow_idx_bce{exe_suffix}"
    run_cmd([str(stage1), "emit", str(narrow_src), str(narrow_c)], cwd=root, env=env)
    narrow_c_text = narrow_c.read_text(encoding="utf-8")
    for fn_name in ("lookup_u8_lut_256", "lookup_ring_bitmask_64"):
        body = _extract_c_fn_body(narrow_c_text, fn_name)
        if "fmx_idx_check" in body:
            raise RuntimeError(f"Narrow-index proven function `{fn_name}` unexpectedly retained fmx_idx_check:\n{body}")
    for neg_fn in ("lookup_u16_small_array_checked", "lookup_usize_small_array_checked"):
        neg_body = _extract_c_fn_body(narrow_c_text, neg_fn)
        if neg_body.count("fmx_idx_check(") != 1:
            raise RuntimeError(f"Narrow-index negative control `{neg_fn}` expected 1 fmx_idx_check, got:\n{neg_body}")
    narrow_san = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []
    run_cmd([cc, "-std=c23", "-O2", "-fwrapv", "-Werror", *narrow_san, str(narrow_c), "-o", str(narrow_bin)], cwd=root, env=env)
    run_cmd([str(narrow_bin)], cwd=root, env=env)

    if "(uint64_t)idx >= (uint64_t)len" not in c_text:
        raise RuntimeError("Expected unsigned single-compare fmx_idx_check (`(uint64_t)idx >= (uint64_t)len`) in emitted C")

    host_c = work / "slice_views_host.c"
    host_c.write_text(
        r"""#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include "slice_views_lib.h"

int main(void) {
    const uint8_t ro_frame[4] = {0x12u, 0x34u, 0x56u, 0x78u};
    uint32_t hdr = parse_frame_hdr(ro_frame, sizeof(ro_frame));
    if (hdr != 0x12345678u) {
        fprintf(stderr, "unexpected hdr=0x%08x\n", hdr);
        return 1;
    }
    uint8_t chk = xor_checksum(ro_frame, sizeof(ro_frame));
    if (chk != 0x08u) {
        fprintf(stderr, "unexpected chk=0x%02x\n", chk);
        return 2;
    }
    if (read_at_proven(ro_frame, sizeof(ro_frame), 2u) != 0x56u) {
        fprintf(stderr, "unexpected read_at_proven\n");
        return 3;
    }
    if (read_at_unchecked_dynamic(ro_frame, sizeof(ro_frame), 3u) != 0x78u) {
        fprintf(stderr, "unexpected read_at_unchecked_dynamic\n");
        return 4;
    }
    uint8_t mut_buf[4] = {0x12u, 0x34u, 0x56u, 0x78u};
    transform_xor_inplace(mut_buf, sizeof(mut_buf), 0xFFu);
    if (mut_buf[0] != 0xEDu || mut_buf[1] != 0xCBu || mut_buf[2] != 0xA9u || mut_buf[3] != 0x87u) {
        fprintf(stderr, "unexpected mut_buf after transform_xor_inplace\n");
        return 5;
    }
    uint8_t chk2 = scale_and_sum(mut_buf, sizeof(mut_buf), 0xFFu);
    if (chk2 != 0x08u || mut_buf[0] != 0x12u || mut_buf[3] != 0x78u) {
        fprintf(stderr, "unexpected scale_and_sum result\n");
        return 6;
    }
    const uint16_t u16_vals[4] = {10u, 20u, 300u, 65000u};
    if (sum_u16_slice(u16_vals, 4u) != 65330u) {
        fprintf(stderr, "unexpected sum_u16_slice\n");
        return 7;
    }
    return 0;
}
""",
        encoding="utf-8",
    )
    lib_obj = work / "slice_views_lib.o"
    host_bin = work / f"slice_views_host{exe_suffix}"
    san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []
    run_cmd(
        [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-Dmain=fermix_test_main", "-I", str(work), *san_flags, "-c", str(c_path), "-o", str(lib_obj)],
        cwd=root,
        env=env,
    )
    run_cmd(
        [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-I", str(work), *san_flags, str(host_c), str(lib_obj), "-o", str(host_bin)],
        cwd=root,
        env=env,
    )
    run_cmd([str(host_bin)], cwd=root, env=env)
    print("[PASS] stage1 slice views C23 ABI host & bounds-elimination audit (0 traps on proven, 1 on dynamic, ASan+UBSan)")

    neg_cases = (
        (
            "slice_ro_const_idx_mutate",
            "module s1; fn bad(buf: [u8]) where requires(buf.len >= 1) { buf[0] = 1; }\n",
        ),
        (
            "slice_ro_dyn_idx_mutate",
            "module s2; fn bad(buf: [u8], i: usize) where requires(i < buf.len) { buf[i] = 1; }\n",
        ),
    )
    for name, code in neg_cases:
        fmx_file = work / f"neg_{name}.fmx"
        diag_file = work / f"neg_{name}.diag"
        fmx_file.write_text(code, encoding="utf-8")
        proc = run_cmd(
            [str(stage1), "check", str(fmx_file), str(diag_file)],
            cwd=root,
            env=env,
            expect_success=False,
        )
        diag_text = diag_file.read_text(encoding="utf-8") if diag_file.is_file() else ""
        if proc.returncode == 0 or "E1008" not in diag_text:
            raise RuntimeError(
                f"Negative read-only slice mutation `{name}` failed: expected non-zero + E1008, "
                f"got rc={proc.returncode}, diag={diag_text!r}"
            )
    print(f"[PASS] stage1 read-only slice E1008 checks ({len(neg_cases)} negative cases verified)")


def verify_abi_ssot_rust_parity(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """S4 Dual C + Rust (rustc) ABI Parity CI Gate for AbiModule SSOT."""
    abi_dir = work / "abi_ssot_parity"
    abi_dir.mkdir(parents=True, exist_ok=True)
    rustc = shutil.which("rustc")
    if not rustc:
        if env.get("CI"):
            raise RuntimeError("rustc not found on PATH in CI for dual C+Rust ABI parity gate")
        print("[SKIP] rustc not found on PATH; skipping Rust compilation in dual C+Rust parity gate")
        return

    # 1. test_narrow_int_layout.fmx: C23 .o + Stage-1 bindgen-rust + rustc driver
    narrow_src = root / "bootstrap" / "stage1" / "tests" / "test_narrow_int_layout.fmx"
    narrow_lib_stem = abi_dir / "narrow_lib"
    narrow_rs = abi_dir / "narrow_bindings.rs"
    run_cmd([str(stage1), "emit", "--lib", str(narrow_src), str(narrow_lib_stem)], cwd=root, env=env)
    run_cmd([str(stage1), "bindgen-rust", str(narrow_src), "-o", str(narrow_rs)], cwd=root, env=env)

    narrow_c = abi_dir / "narrow_lib.c"
    narrow_o = abi_dir / "narrow_lib.o"
    run_cmd(
        [cc, *C23_FLAGS, "-Dmain=fermix_test_main", "-c", str(narrow_c), "-o", str(narrow_o)],
        cwd=root,
        env=env,
    )

    if os.name == "nt":
        run_cmd(
            [rustc, "--edition", "2024", "--crate-type", "lib", str(narrow_rs), "-o", str(abi_dir / "libnarrow.rlib")],
            cwd=root,
            env=env,
        )
    else:
        narrow_driver = abi_dir / "narrow_driver.rs"
        narrow_driver.write_text(
            """mod narrow_bindings;
use narrow_bindings::*;

#[forbid(unsafe_code)]
fn main() {
    assert_eq!(std::mem::size_of::<UartFrame>(), 8, "UartFrame size mismatch");
    assert_eq!(std::mem::align_of::<UartFrame>(), 2, "UartFrame align mismatch");
    assert_eq!(std::mem::size_of::<SensorSample>(), 28, "SensorSample size mismatch");
    assert_eq!(std::mem::align_of::<SensorSample>(), 4, "SensorSample align mismatch");

    let frame = UartFrame {
        magic: 0xAA,
        flags: 0x05,
        payload: [1, 2, 3, 4],
        crc: 0,
    };
    assert_eq!(uart_checksum(frame), 185, "uart_checksum mismatch");
    assert_eq!(
        narrow_roundtrip(-128, -40, -50000, 0xAA, 65535, 100000),
        115537,
        "narrow_roundtrip mismatch"
    );
}
""",
            encoding="utf-8",
        )
        narrow_bin = abi_dir / f"narrow_driver{exe_suffix}"
        run_cmd(
            [
                rustc,
                "--edition",
                "2024",
                str(narrow_driver),
                "-C",
                f"link-arg={narrow_o}",
                "-o",
                str(narrow_bin),
            ],
            cwd=root,
            env=env,
        )
        run_cmd([str(narrow_bin)], cwd=root, env=env)
    print(
        "[PASS] stage1 dual C+Rust (rustc) ABI parity: test_narrow_int_layout "
        "(UartFrame 8B/2B, SensorSample 28B/4B, uart_checksum=185, narrow_roundtrip=115537)"
    )

    # 2. test_unit_enum_match.fmx: C23 .o + Stage-1 bindgen-rust + rustc driver
    enum_src = root / "bootstrap" / "stage1" / "tests" / "test_unit_enum_match.fmx"
    enum_lib_stem = abi_dir / "enum_lib"
    enum_rs = abi_dir / "enum_bindings.rs"
    run_cmd([str(stage1), "emit", "--lib", str(enum_src), str(enum_lib_stem)], cwd=root, env=env)
    run_cmd([str(stage1), "bindgen-rust", str(enum_src), "-o", str(enum_rs)], cwd=root, env=env)

    enum_c = abi_dir / "enum_lib.c"
    enum_o = abi_dir / "enum_lib.o"
    run_cmd(
        [cc, *C23_FLAGS, "-Dmain=fermix_test_main", "-c", str(enum_c), "-o", str(enum_o)],
        cwd=root,
        env=env,
    )

    if os.name == "nt":
        run_cmd(
            [rustc, "--edition", "2024", "--crate-type", "lib", str(enum_rs), "-o", str(abi_dir / "libenum.rlib")],
            cwd=root,
            env=env,
        )
    else:
        enum_driver = abi_dir / "enum_driver.rs"
        enum_driver.write_text(
            """mod enum_bindings;
use enum_bindings::*;

#[forbid(unsafe_code)]
fn main() {
    assert_eq!(std::mem::size_of::<MotorState>(), 4, "MotorState size mismatch");
    assert_eq!(std::mem::align_of::<MotorState>(), 4, "MotorState align mismatch");
    assert_eq!(std::mem::size_of::<MotorController>(), 8, "MotorController size mismatch");
    assert_eq!(std::mem::align_of::<MotorController>(), 4, "MotorController align mismatch");

    assert_eq!(motor_state_code(MotorState::Idle), 10);
    assert_eq!(motor_state_code(MotorState::Armed), 20);
    assert_eq!(motor_state_code(MotorState::Running), 30);
    assert_eq!(motor_state_code(MotorState::Fault), 99);

    let ctrl = MotorController {
        state: MotorState::Running,
        rpm: 1800,
        flags: 1,
    };
    assert_eq!(controller_power(ctrl), 1800);
    assert_eq!(bool_to_weight(true), 7);
    assert_eq!(bool_to_weight(false), 3);
    assert_eq!(classify_u8(0), 100);
    assert_eq!(classify_u8(7), 999);
    assert_eq!(classify_i64(2), 20);
    assert_eq!(classify_i64(-5), -1);
}
""",
            encoding="utf-8",
        )
        enum_bin = abi_dir / f"enum_driver{exe_suffix}"
        run_cmd(
            [
                rustc,
                "--edition",
                "2024",
                str(enum_driver),
                "-C",
                f"link-arg={enum_o}",
                "-o",
                str(enum_bin),
            ],
            cwd=root,
            env=env,
        )
        run_cmd([str(enum_bin)], cwd=root, env=env)
    print(
        "[PASS] stage1 dual C+Rust (rustc) ABI parity: test_unit_enum_match "
        "(MotorState 4B/4B, MotorController 8B/4B, motor_state_code & controller_power verified)"
    )

    # 3. examples/resilient_export.fmx: bindgen-rust compiles cleanly with rustc
    res_src = root / LIBRARY_EXAMPLE_REL
    res_rs = abi_dir / "resilient_bindings.rs"
    run_cmd([str(stage1), "bindgen-rust", str(res_src), "-o", str(res_rs)], cwd=root, env=env)
    run_cmd(
        [rustc, "--edition", "2024", "--crate-type", "lib", str(res_rs), "-o", str(abi_dir / "libresilient.rlib")],
        cwd=root,
        env=env,
    )
    print("[PASS] stage1 bindgen-rust resilient_export.fmx compiles cleanly with rustc")

    # 4. Slice [u8] / inout [u8] projection test (export-h + bindgen-rust + rustc)
    slice_fmx = abi_dir / "slice_abi_fixture.fmx"
    slice_fmx.write_text(
        """module slice_abi_fixture;

export "C" fn sum_bytes(data: [u8]) -> u64 {
    return 0;
}

export "C" fn fill_bytes(inout buf: [u8], val: u8) -> i64 {
    return 0;
}
""",
        encoding="utf-8",
    )
    slice_h = abi_dir / "slice_abi_fixture.h"
    slice_rs = abi_dir / "slice_abi_fixture.rs"
    run_cmd([str(stage1), "export-h", str(slice_fmx), "-o", str(slice_h)], cwd=root, env=env)
    run_cmd([str(stage1), "bindgen-rust", str(slice_fmx), "-o", str(slice_rs)], cwd=root, env=env)
    h_text = slice_h.read_text(encoding="utf-8")
    rs_text = slice_rs.read_text(encoding="utf-8")
    if "const uint8_t * FMX_RESTRICT data_ptr, size_t data_len" not in h_text:
        raise RuntimeError(f"Expected read-only slice C header params, got:\n{h_text}")
    if "uint8_t * FMX_RESTRICT buf_ptr, size_t buf_len" not in h_text:
        raise RuntimeError(f"Expected mutable slice C header params, got:\n{h_text}")
    if "data: &[u8]" not in rs_text or "data.as_ptr(), data.len()" not in rs_text:
        raise RuntimeError(f"Expected safe &[u8] wrapper in bindgen-rust, got:\n{rs_text}")
    if "buf: &mut [u8]" not in rs_text or "buf.as_mut_ptr(), buf.len()" not in rs_text:
        raise RuntimeError(f"Expected safe &mut [u8] wrapper in bindgen-rust, got:\n{rs_text}")
    run_cmd(
        [rustc, "--edition", "2024", "--crate-type", "lib", str(slice_rs), "-o", str(abi_dir / "libslice_abi.rlib")],
        cwd=root,
        env=env,
    )
    print("[PASS] stage1 AbiTypeKind::Slice export-h + bindgen-rust (&[u8] / &mut [u8]) compiles cleanly with rustc")



def verify_freestanding_and_c_std(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify Phase 2.1 (--profile=freestanding) and Phase 2.4 (--c-std=c23|c99|c89) + FMX_TRAP + window bounds elim."""
    fs_dir = work / "freestanding_c_std"
    fs_dir.mkdir(parents=True, exist_ok=True)
    fixture = root / "bootstrap/stage1/tests/test_freestanding_c_std.fmx"
    if not fixture.is_file():
        raise RuntimeError(f"Missing freestanding fixture: {fixture}")

    modes = [
        ("fs_c23", ["--profile=freestanding", "--c-std=c23"]),
        ("fs_c99", ["--freestanding", "--c-std=c99"]),
        ("fs_c89", ["--profile", "freestanding", "--c-std", "c89"]),
        ("hosted_c89", ["--profile=hosted", "--c-std=c89"]),
    ]
    for prefix, flags in modes:
        run_cmd(
            [str(stage1), "emit", "--lib", *flags, str(fixture), str(fs_dir / prefix)],
            cwd=root,
            env=env,
        )

    for prefix in ("fs_c23", "fs_c99", "fs_c89"):
        c_text = (fs_dir / f"{prefix}.c").read_text(encoding="utf-8")
        h_text = (fs_dir / f"{prefix}.h").read_text(encoding="utf-8")
        for banned in ("<stdio.h>", "<stdlib.h>", "<string.h>", "fprintf", "abort"):
            if banned in c_text or banned in h_text:
                raise RuntimeError(f"Stage-1 {prefix} unexpectedly contains hosted libc ref `{banned}`")
        if "const uint8_t * FMX_RESTRICT buf, size_t buf_len" not in c_text:
            raise RuntimeError(f"Stage-1 {prefix}.c missing FMX_RESTRICT on read-only slice")
        if "uint8_t * FMX_RESTRICT buf, size_t buf_len" not in c_text:
            raise RuntimeError(f"Stage-1 {prefix}.c missing FMX_RESTRICT on mutable slice")
        for win_fn in ("window_sum_4", "xor_window_4"):
            body = _extract_c_fn_body(c_text, win_fn)
            if "fmx_idx_check" in body or "FMX_TRAP_OOB" in body:
                raise RuntimeError(f"Stage-1 {prefix}.c `{win_fn}` retained bounds trap:\n{body}")

    compile_gates = [
        ("fs_c23", ["-std=c23", "-O2", "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("fs_c99", ["-std=c99", "-pedantic", "-O2", "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("fs_c89", ["-std=c89", "-pedantic", "-O2", "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("hosted_c89", ["-std=c89", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", "-c"]),
    ]
    for prefix, cflags in compile_gates:
        run_cmd(
            [cc, *cflags, str(fs_dir / f"{prefix}.c"), "-o", str(fs_dir / f"{prefix}.o")],
            cwd=root,
            env=env,
        )

    host_c = fs_dir / "host_trap_test.c"
    host_c.write_text(
        """#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>

static jmp_buf g_trap_env;
static int g_last_trap_code = 0;

#define FMX_TRAP(code) do { g_last_trap_code = (int)(code); longjmp(g_trap_env, 1); } while (0)

#include "fs_c89.c"

int main(void) {
    uint8_t buf[8] = {1, 2, 3, 4, 10, 20, 30, 40};
    if (classify_frame(0) != 10u) return 1;
    if (classify_frame(1) != 20u) return 2;
    if (classify_frame(9) != 30u) return 3;
    if (zeroed_header_sum() != 12u) return 4;
    if (window_sum_4(buf, 8) != 110u) return 5;
    xor_window_4(buf, 8, 0xFFu);
    if (buf[0] != 0xFEu || buf[7] != (uint8_t)(40u ^ 0xFFu)) return 6;
    if (checked_add(10u, 20u) != 30u) return 7;
    if (read_byte_checked(buf, 8, 0) != 0xFEu) return 8;

    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) {
        (void)read_byte_checked(buf, 8, 8);
        return 9;
    }
    if (g_last_trap_code != FMX_TRAP_OOB || g_last_trap_code != 1) return 10;

    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) {
        (void)checked_add(1000u, 1u);
        return 11;
    }
    if (g_last_trap_code != FMX_TRAP_CONTRACT || g_last_trap_code != 2) return 12;

    return 0;
}
""",
        encoding="utf-8",
    )
    host_bin = fs_dir / f"host_trap_test{exe_suffix}"
    run_cmd(
        [cc, "-std=c89", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", f"-I{fs_dir}", str(host_c), "-o", str(host_bin)],
        cwd=root,
        env=env,
    )
    run_cmd([str(host_bin)], cwd=root, env=env)
    print("[PASS] stage1 freestanding + C23/C99/C89 compiler gates, FMX_RESTRICT, window bounds elim & FMX_TRAP override (OOB=1, CONTRACT=2)")


def verify_verify_and_audit_profiles(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify Stage-1 `--profile=verify` (`emit-lean` `fmx-lean-v1`) and `--profile=audit`."""
    fixture = root / "bootstrap/stage1/tests/test_verify_and_audit.fmx"
    va_dir = work / "verify_and_audit"
    va_dir.mkdir(parents=True, exist_ok=True)

    # 1. Verify `--profile=verify` and `emit-lean` parity and `fmx-lean-v1` schema.
    lean_prof = va_dir / "stage1_profile.lean"
    lean_cmd = va_dir / "stage1_subcmd.lean"
    run_cmd([str(stage1), "emit", "--profile=verify", str(fixture), str(lean_prof)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-lean", str(fixture), str(lean_cmd)], cwd=root, env=env)
    t_prof = lean_prof.read_text(encoding="utf-8")
    t_cmd = lean_cmd.read_text(encoding="utf-8")
    if t_prof != t_cmd:
        raise RuntimeError("Stage-1 `emit --profile=verify` and `emit-lean` outputs diverged")
    for expected in (
        "-- fermix1 emit-lean schema: fmx-lean-v1",
        "namespace FermixObligation",
        "inductive SensorState where",
        "structure Sample where",
        "theorem obligation_0",
        "#print axioms obligation_0",
        "end FermixObligation",
    ):
        if expected not in t_prof:
            raise RuntimeError(f"Stage-1 emit-lean missing `{expected}`:\n{t_prof}")
    if "\nimport " in t_prof or "sorry" in t_prof:
        raise RuntimeError(f"Stage-1 emit-lean must be zero-import and zero-sorry:\n{t_prof}")

    lean_bin = shutil.which("lean")
    if lean_bin:
        run_cmd([lean_bin, "-D", "warningAsError=true", str(lean_prof)], cwd=root, env=env)

    # 2. Verify `--profile=audit` across C23 / C99 / C89 and live FMX_TRAP_AUDIT (4) checks.
    for tag, std_flag, cc_flags in (
        ("audit_c23", "c23", ["-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("audit_c99", "c99", ["-std=c99", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("audit_c89", "c89", ["-std=c89", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", "-c"]),
    ):
        prefix = va_dir / tag
        run_cmd(
            [str(stage1), "emit", "--lib", "--profile=audit", f"--c-std={std_flag}", str(fixture), str(prefix)],
            cwd=root,
            env=env,
        )
        c_text = (va_dir / f"{tag}.c").read_text(encoding="utf-8")
        for needle in (
            "#define FMX_TRAP_AUDIT 4",
            "audit: null slice pointer for `buf`",
            "audit: invalid enum discriminant for `st`",
            "audit: null pointer for `s`",
            "FMX_TRAP_MSG(FMX_TRAP_AUDIT",
        ):
            if needle not in c_text:
                raise RuntimeError(f"Stage-1 {tag}.c missing audit assertion `{needle}`")
        run_cmd([cc, *cc_flags, str(va_dir / f"{tag}.c"), "-o", str(va_dir / f"{tag}.o")], cwd=root, env=env)

    host_c = va_dir / "host_audit_test.c"
    host_c.write_text(
        """#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>

static jmp_buf g_env;
static int g_code = 0;

#define FMX_TRAP(code) do { g_code = (int)(code); longjmp(g_env, 1); } while (0)

#include "audit_c99.c"

int main(void) {
    uint8_t buf[2] = {3, 4};
    Sample s;
    s.temp_c = 25;
    s.state = SensorState_Active;

    if (add_safe(100u, 200u) != 300u) return 1;
    if (always_valid(50u) != 60u) return 2;
    if (check_state(SensorState_Active, buf, 2) != 27u) return 3;
    if (bump_sample(&s, 10) != 35) return 4;

    g_code = 0;
    if (setjmp(g_env) == 0) {
        (void)check_state((SensorState)99, buf, 2);
        return 10;
    }
    if (g_code != FMX_TRAP_AUDIT || g_code != 4) return 11;

    g_code = 0;
    if (setjmp(g_env) == 0) {
        (void)check_state(SensorState_Idle, NULL, 2);
        return 12;
    }
    if (g_code != FMX_TRAP_AUDIT || g_code != 4) return 13;

    g_code = 0;
    if (setjmp(g_env) == 0) {
        (void)bump_sample(NULL, 5);
        return 14;
    }
    if (g_code != FMX_TRAP_AUDIT || g_code != 4) return 15;

    g_code = 0;
    if (setjmp(g_env) == 0) {
        (void)add_safe(1001u, 1u);
        return 16;
    }
    if (g_code != FMX_TRAP_AUDIT || g_code != 4) return 17;

    return 0;
}
""",
        encoding="utf-8",
    )
    host_bin = va_dir / f"host_audit_test{exe_suffix}"
    run_cmd(
        [cc, "-std=c99", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", f"-I{va_dir}", str(host_c), "-o", str(host_bin)],
        cwd=root,
        env=env,
    )
    run_cmd([str(host_bin)], cwd=root, env=env)
    print("[PASS] stage1 --profile=verify (emit-lean fmx-lean-v1) & --profile=audit (C23/C99/C89 + FMX_TRAP_AUDIT=4)")


def verify_three_state_arith(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify Stage-1 three-state arithmetic (@sat_*, @wrap_*, @checked_*) across C23/C99/C89, Lean, and negative checks."""
    src = root / "bootstrap/stage1/tests/test_three_state_arith.fmx"
    run_cmd([str(stage1), "check", str(src)], cwd=root, env=env)

    # 1. C23 host compile + ASan/UBSan execution (exercises all signed/unsigned overflow traps).
    c23_path = work / "three_state_arith.c"
    exe_path = work / f"three_state_arith{exe_suffix}"
    run_cmd([str(stage1), "emit", str(src), str(c23_path)], cwd=root, env=env)
    san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []
    run_cmd(
        [cc, "-std=c23", "-O1", "-g", "-Wall", "-Wextra", "-Werror", *san_flags, str(c23_path), "-o", str(exe_path)],
        cwd=root,
        env=env,
    )
    run_cmd([str(exe_path)], cwd=root, env=env)

    # 2. Freestanding C99 + C89 strict pedantic compile.
    c99_path = work / "three_state_arith_fs_c99.c"
    obj99 = work / "three_state_arith_fs_c99.o"
    run_cmd(
        [str(stage1), "emit", "--profile=freestanding", "--c-std=c99", str(src), str(c99_path)],
        cwd=root,
        env=env,
    )
    c99_text = c99_path.read_text(encoding="utf-8")
    if "#include <stdio.h>" in c99_text or "FMX_DEF_I_ARITH" not in c99_text:
        raise RuntimeError("Stage-1 freestanding C99 three-state arith output missing helpers or leaked libc header")
    run_cmd(
        [cc, "-std=c99", "-pedantic", "-ffreestanding", "-fno-builtin", "-O2", "-Wall", "-Wextra", "-Werror", "-c", str(c99_path), "-o", str(obj99)],
        cwd=root,
        env=env,
    )

    c89_path = work / "three_state_arith_c89.c"
    obj89 = work / "three_state_arith_c89.o"
    run_cmd(
        [str(stage1), "emit", "--c-std=c89", str(src), str(c89_path)],
        cwd=root,
        env=env,
    )
    run_cmd(
        [cc, "-std=c89", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", "-c", str(c89_path), "-o", str(obj89)],
        cwd=root,
        env=env,
    )

    # 3. `--profile=verify` Lean 4 projection.
    lean_path = work / "three_state_arith.lean"
    run_cmd([str(stage1), "emit", "--profile=verify", str(src), str(lean_path)], cwd=root, env=env)
    lean_text = lean_path.read_text(encoding="utf-8")
    for needle in ("theorem obligation_0", "pwm_boost_u8", "pwm_clamp_u8", "wrap_counter_u8"):
        if needle not in lean_text:
            raise RuntimeError(f"Missing `{needle}` in Stage-1 three-state arith Lean output")
    if "sorry" in lean_text:
        raise RuntimeError("Stage-1 three-state arith Lean output must not contain `sorry`")

    # 4. Negative static checks parity (E1006 / E1007 / E1008 / E1003).
    neg_cases = (
        ("arith_e1006", "E1006", "module na1;\nfn bad(a: bool, b: bool) -> bool { return @sat_add.[bool](a, b); }\n"),
        ("arith_e1007_inout", "E1007", "module na2;\nfn bad(a: u8, b: u8) -> bool { var o: u8 = 0; return @checked_add.[u8](a, b, o); }\n"),
        ("arith_e1007_arity", "E1007", "module na3;\nfn bad(a: u8, b: u8) -> u8 { return @sat_clamp.[u8](a, b); }\n"),
        ("arith_e1008", "E1008", "module na4;\nfn bad(a: u8, b: u8) -> bool { let o: u8 = 0; return @checked_add.[u8](a, b, inout o); }\n"),
        ("arith_e1003", "E1003", "module na5;\nfn bad(a: u8) -> bool { var x: u8 = a; return @checked_add.[u8](x, 1, inout x); }\n"),
        ("arith_e1005_sat_alias", "E1005", "module na6;\nfn bad(a: u8, b: u8) -> u8 { let x = @saturating_add.[u8](a, b); return a; }\n"),
        ("arith_e1005_wrap_alias", "E1005", "module na7;\nfn bad(a: u8, b: u8) -> u8 { let x = @wrapping_add.[u8](a, b); return a; }\n"),
    )
    for cname, code, body in neg_cases:
        nf = work / f"{cname}.fmx"
        nf.write_text(body, encoding="utf-8")
        proc = subprocess.run(
            [str(stage1), "check", str(nf)],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
        )
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if proc.returncode == 0 or code not in combined:
            raise RuntimeError(f"Expected Stage-1 `{code}` for {cname}, got rc={proc.returncode}:\n{combined}")

    print("[PASS] stage1 three-state arithmetic (@sat_*/@wrap_*/@checked_* C23 ASan+UBSan, freestanding C99, C89, Lean verify, E1003/E1006/E1007/E1008)")


def verify_bitfield_mmio_and_bounded_loops(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify Stage-1 compact bitfields, typed MMIO, bounded loops, @no_recursion, header budget metadata, and Lean obligations."""
    src = root / "bootstrap/stage1/tests/test_bitfield_mmio_loops.fmx"
    run_cmd([str(stage1), "check", str(src)], cwd=root, env=env)

    # 1. C23 host compile + ASan/UBSan execution.
    c23_path = work / "p32_host.c"
    exe_path = work / f"p32_host{exe_suffix}"
    run_cmd([str(stage1), "emit", str(src), str(c23_path)], cwd=root, env=env)
    san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []
    run_cmd(
        [cc, "-std=c23", "-O1", "-g", "-Wall", "-Wextra", "-Werror", *san_flags, str(c23_path), "-o", str(exe_path)],
        cwd=root,
        env=env,
    )
    run_cmd([str(exe_path)], cwd=root, env=env)

    # 2. Freestanding C99 `--lib` (checks volatile MMIO, bitfield helpers, and `.h` static budget macros).
    lib_prefix = work / "p32_lib_fs_c99"
    run_cmd(
        [str(stage1), "emit", "--lib", "--profile=freestanding", "--c-std=c99", str(src), str(lib_prefix)],
        cwd=root,
        env=env,
    )
    c99_text = (work / "p32_lib_fs_c99.c").read_text(encoding="utf-8")
    h99_text = (work / "p32_lib_fs_c99.h").read_text(encoding="utf-8")
    for tok in ("fmx_bf_get(", "fmx_bf_set(", "volatile uint32_t *"):
        if tok not in c99_text:
            raise RuntimeError(f"Stage-1 freestanding C99 missing `{tok}`")
    if "#include <stdio.h>" in c99_text:
        raise RuntimeError("Stage-1 freestanding C99 leaked <stdio.h>")
    for tok in (
        "FMX_STATIC_BUDGET(bounded_sum_even)",
        "#define FMX_MAX_LOOP_ITERS_bounded_sum_even 16u",
        "#define FMX_EST_STACK_BYTES_bounded_sum_even ",
        "#define FMX_MAX_LOOP_ITERS_bounded_cap_10 10u",
        "#define FMX_MAX_LOOP_ITERS_status_extract_mode 0u",
    ):
        if tok not in h99_text:
            raise RuntimeError(f"Stage-1 `.h` missing static budget metadata `{tok}`:\n{h99_text}")
    run_cmd(
        [cc, "-std=c99", "-pedantic", "-ffreestanding", "-fno-builtin", "-O2", "-Wall", "-Wextra", "-Werror", "-I", str(work), "-c", str(work / "p32_lib_fs_c99.c"), "-o", str(work / "p32_lib_fs_c99.o")],
        cwd=root,
        env=env,
    )

    # 3. C89 strict pedantic compile.
    c89_path = work / "p32_c89.c"
    run_cmd([str(stage1), "emit", "--c-std=c89", str(src), str(c89_path)], cwd=root, env=env)
    run_cmd(
        [cc, "-std=c89", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", "-c", str(c89_path), "-o", str(work / "p32_c89.o")],
        cwd=root,
        env=env,
    )

    # 4. `--profile=verify` Lean 4 projection (bitfield bounds + loop termination).
    lean_path = work / "p32_verify.lean"
    run_cmd([str(stage1), "emit", "--profile=verify", str(src), str(lean_path)], cwd=root, env=env)
    lean_text = lean_path.read_text(encoding="utf-8")
    for tok in ("status_extract_mode", "bounded_sum_even", "bounded_cap_10", "MotorStatusBits"):
        if tok not in lean_text:
            raise RuntimeError(f"Stage-1 Lean output missing `{tok}`")
    if "sorry" in lean_text:
        raise RuntimeError("Stage-1 Lean output must not contain `sorry`")

    # 5. Negative static checks parity (E1008 RO/WO, E2007 raw(Mem), E3003 bitfield/loop, E3004 @no_recursion).
    neg_cases = (
        ("p32_ro_write", "E1008", "module n1;\n@mmio(0x4000_1000, RO) const SR: u32 = 0;\nfn f() using (Mem) { raw(Mem) { @mmio_write(SR, 1); } }\n"),
        ("p32_wo_read", "E1008", "module n2;\n@mmio(0x4000_1004, WO) const TX: u32 = 0;\nfn f() -> u32 using (Mem) { return raw(Mem) { @mmio_read(TX) }; }\n"),
        ("p32_local_ro", "E1008", "module n3;\nfn f(a: usize) using (Mem) { let r: usize = @mmio.[u32](a, RO); raw(Mem) { @mmio_write.[u32](r, 1); } }\n"),
        ("p32_local_wo", "E1008", "module n4;\nfn f(a: usize) -> u32 using (Mem) { let r: usize = @mmio.[u32](a, WO); return raw(Mem) { @mmio_read.[u32](r) }; }\n"),
        ("p32_no_raw", "E2007", "module n5;\n@mmio(0x4000_1000, RO) const SR: u32 = 0;\nfn f() -> u32 { return @mmio_read(SR); }\n"),
        ("p32_bf_const", "E3003", "module n6;\nfn f(r: u8) -> u8 { return @bf_set.[u8](r, 1, 3, 8); }\n"),
        ("p32_bf_range", "E3003", "module n7;\nfn f(r: u8) -> u8 { return @bf_get.[u8](r, 6, 4); }\n"),
        ("p32_bf_overlap", "E3003", "module n8;\n@bitfield(u8)\nstruct S { @bits(0, 4) a: u8, @bits(3, 4) b: u8 }\n"),
        ("p32_loop_zero", "E3003", "module n9;\nfn f() { loop(max = 0) { break; } }\n"),
        ("p32_rec_direct", "E3004", "module n10;\n@no_recursion\nfn spin(n: i64) -> i64 { if n <= 0 { return 0; } return spin(n - 1); }\n"),
        ("p32_rec_mutual", "E3004", "module n11;\n@no_recursion\nfn ping(n: i64) -> i64 { if n <= 0 { return 0; } return pong(n - 1); }\nfn pong(n: i64) -> i64 { return ping(n); }\n"),
    )
    for cname, code, body in neg_cases:
        nf = work / f"{cname}.fmx"
        nf.write_text(body, encoding="utf-8")
        proc = subprocess.run(
            [str(stage1), "check", str(nf)],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
        )
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if proc.returncode == 0 or code not in combined:
            raise RuntimeError(f"Expected Stage-1 `{code}` for {cname}, got rc={proc.returncode}:\n{combined}")

    print("[PASS] stage1 bitfield/MMIO/loop(max=N)/@no_recursion (C23 ASan+UBSan, freestanding C99+budget .h, C89, Lean verify, 11 negative checks)")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the unified Stage-1 self-hosted Fermix verification suite (zero Rust)."
    )
    parser.add_argument(
        "--stage1",
        required=True,
        type=Path,
        help="Path to the Stage-1 fermix1 compiler binary.",
    )
    parser.add_argument(
        "--cc",
        default=None,
        help="Optional C23 compiler to use (e.g., gcc or clang).",
    )
    return parser.parse_args(argv)



def verify_abi_v1_rc_contracts(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify Stage-1 ABI v1.0 RC contracts: pluggable fermix_trap(uint32_t) & ILP32/LP64 layouts."""
    abi_dir = work / "abi_v1_rc"
    abi_dir.mkdir(parents=True, exist_ok=True)
    fixture = root / "bootstrap/stage1/tests/test_abi_v1_rc_contracts.fmx"
    if not fixture.is_file():
        raise RuntimeError(f"Missing ABI v1.0 RC fixture: {fixture}")

    banned = ("<stdio.h>", "<stdlib.h>", "<string.h>", "fprintf", "abort")
    required_hdr = (
        "void fermix_trap_code(uint32_t trap_code);",
        "#define FMX_TRAP_OOB 1",
        "#define FMX_TRAP_CONTRACT 2",
        "#define FMX_TRAP_UNREACHABLE 3",
        "#define FMX_TRAP_AUDIT 4",
        "#define FMX_TRAP_ARITH 5",
        "size_t offset;",
        "ptrdiff_t delta;",
        "const uint8_t * FMX_RESTRICT data_ptr, size_t data_len",
        "uint8_t * FMX_RESTRICT data_ptr, size_t data_len",
    )

    # 1. Verify export-h --profile=freestanding across C89, C99, C23.
    for std_name in ("c89", "c99", "c23"):
        h_path = abi_dir / f"abi_rc_{std_name}.h"
        run_cmd(
            [
                str(stage1),
                "export-h",
                "--profile=freestanding",
                f"--c-std={std_name}",
                str(fixture),
                "-o",
                str(h_path),
            ],
            cwd=root,
            env=env,
        )
        h_text = h_path.read_text(encoding="utf-8")
        for tok in banned:
            if tok in h_text:
                raise RuntimeError(f"Stage-1 export-h {std_name} leaked hosted libc token `{tok}`")
        for tok in required_hdr:
            if tok not in h_text:
                raise RuntimeError(f"Stage-1 export-h {std_name} missing `{tok}`")

    # 2. Verify bindgen-rust uses usize/isize and usize slice length.
    rs_path = abi_dir / "abi_rc_bindings.rs"
    run_cmd([str(stage1), "bindgen-rust", str(fixture), "-o", str(rs_path)], cwd=root, env=env)
    rs_text = rs_path.read_text(encoding="utf-8")
    for tok in ("pub offset: usize", "pub delta: isize", "data_len: usize"):
        if tok not in rs_text:
            raise RuntimeError(f"Stage-1 bindgen-rust missing `{tok}`")

    # 3. Emit --lib --profile=freestanding C99 & link-time pluggable fermix_trap(uint32_t) test.
    lib_prefix = abi_dir / "abi_rc_lib_c99"
    run_cmd(
        [
            str(stage1),
            "emit",
            "--lib",
            "--profile=freestanding",
            "--c-std=c99",
            str(fixture),
            str(lib_prefix),
        ],
        cwd=root,
        env=env,
    )
    lib_o = abi_dir / "abi_rc_lib_c99.o"
    run_cmd(
        [
            cc,
            "-std=c99",
            "-pedantic",
            "-ffreestanding",
            "-fno-builtin",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-c",
            f"{lib_prefix}.c",
            "-o",
            str(lib_o),
        ],
        cwd=root,
        env=env,
    )

    host_link_c = abi_dir / "host_link_trap.c"
    host_link_c.write_text(
        """#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>
#include "abi_rc_lib_c99.h"

static jmp_buf g_env;
static uint32_t g_trap_code = 0u;

void fermix_trap_code(uint32_t trap_code) {
    g_trap_code = trap_code;
    longjmp(g_env, 1);
}

int main(void) {
    uint8_t buf[4] = {10u, 20u, 30u, 40u};
    PtrWidthSpan span = { 4u, -2, 1u };
    FixedLayoutFrame frame = { 100u, 2u, 3u, 4u, true, {1u, 2u, 3u, 4u} };

    if (abi_slice_sum(buf, 4u) != 100u) return 1;
    if (abi_slice_xor(buf, 4u, 0xFFu) != 4u) return 2;
    if (buf[0] != (uint8_t)(10u ^ 0xFFu)) return 3;
    if (abi_bump_span(&span, 8u) != AbiStatus_Ok || span.offset != 12u || span.count != 2u) return 4;
    if (abi_frame_lane_sum(frame) != 120u) return 5;
    if (abi_contract_guard(50u) != 100u) return 6;

    g_trap_code = 0u;
    if (setjmp(g_env) == 0) {
        (void)abi_checked_index(buf, 4u, 9u);
        return 10;
    }
    if (g_trap_code != (uint32_t)FMX_TRAP_OOB || g_trap_code != 1u) return 11;

    g_trap_code = 0u;
    if (setjmp(g_env) == 0) {
        (void)abi_contract_guard(101u);
        return 12;
    }
    if (g_trap_code != (uint32_t)FMX_TRAP_CONTRACT || g_trap_code != 2u) return 13;

    return 0;
}
""",
        encoding="utf-8",
    )
    host_bin = abi_dir / f"host_link_trap{exe_suffix}"
    run_cmd(
        [
            cc,
            "-std=c99",
            "-pedantic",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            f"-I{abi_dir}",
            str(host_link_c),
            str(lib_o),
            "-o",
            str(host_bin),
        ],
        cwd=root,
        env=env,
    )
    run_cmd([str(host_bin)], cwd=root, env=env)

    # 4. Cross-width ILP32 & LP64 compile-time layout assertions (C99 & C23 freestanding).
    layout_c = abi_dir / "abi_width_asserts.c"
    layout_c.write_text(
        """#include "abi_rc_c99.h"

#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
#define FMX_SA(cond, msg) _Static_assert((cond), msg)
#else
#define FMX_SA_JOIN2(a, b) a##b
#define FMX_SA_JOIN(a, b) FMX_SA_JOIN2(a, b)
#define FMX_SA(cond, msg) typedef char FMX_SA_JOIN(fmx_sa_, __LINE__)[(cond) ? 1 : -1]
#endif

FMX_SA(sizeof(int8_t) == 1 && sizeof(uint8_t) == 1, "8-bit width");
FMX_SA(sizeof(int16_t) == 2 && sizeof(uint16_t) == 2, "16-bit width");
FMX_SA(sizeof(int32_t) == 4 && sizeof(uint32_t) == 4, "32-bit width");
FMX_SA(sizeof(int64_t) == 8 && sizeof(uint64_t) == 8, "64-bit width");
FMX_SA(sizeof(float) == 4 && sizeof(double) == 8, "float width");
FMX_SA(sizeof(bool) == 1, "bool width");
FMX_SA(sizeof(size_t) == sizeof(void *), "size_t == void*");
FMX_SA(sizeof(ptrdiff_t) == sizeof(void *), "ptrdiff_t == void*");

FMX_SA(sizeof(FixedLayoutFrame) == 32, "FixedLayoutFrame size == 32");
FMX_SA(offsetof(FixedLayoutFrame, ts_ns) == 0, "ts_ns offset");
FMX_SA(offsetof(FixedLayoutFrame, seq) == 8, "seq offset");
FMX_SA(offsetof(FixedLayoutFrame, flags) == 12, "flags offset");
FMX_SA(offsetof(FixedLayoutFrame, tag) == 14, "tag offset");
FMX_SA(offsetof(FixedLayoutFrame, active) == 15, "active offset");
FMX_SA(offsetof(FixedLayoutFrame, lanes) == 16, "lanes offset");

FMX_SA(
    (sizeof(void *) == 4 && sizeof(PtrWidthSpan) == 12 &&
     offsetof(PtrWidthSpan, delta) == 4 && offsetof(PtrWidthSpan, count) == 8) ||
    (sizeof(void *) == 8 && sizeof(PtrWidthSpan) == 24 &&
     offsetof(PtrWidthSpan, delta) == 8 && offsetof(PtrWidthSpan, count) == 16),
    "PtrWidthSpan ILP32/LP64 layout"
);
""",
        encoding="utf-8",
    )
    run_cmd(
        [
            cc,
            "-std=c99",
            "-pedantic",
            "-ffreestanding",
            "-fno-builtin",
            "-Wall",
            "-Wextra",
            "-Werror",
            f"-I{abi_dir}",
            "-c",
            str(layout_c),
            "-o",
            str(abi_dir / "abi_width_c99.o"),
        ],
        cwd=root,
        env=env,
    )
    run_cmd(
        [
            cc,
            "-std=c23",
            "-ffreestanding",
            "-fno-builtin",
            "-Wall",
            "-Wextra",
            "-Werror",
            f"-I{abi_dir}",
            "-c",
            str(layout_c),
            "-o",
            str(abi_dir / "abi_width_c23.o"),
        ],
        cwd=root,
        env=env,
    )

    m32_status = "skipped"
    m32_res = subprocess.run(
        [
            cc,
            "-m32",
            "-std=c23",
            "-ffreestanding",
            "-fno-builtin",
            "-Wall",
            "-Wextra",
            "-Werror",
            f"-I{abi_dir}",
            "-c",
            str(layout_c),
            "-o",
            str(abi_dir / "abi_width_ilp32_c23.o"),
        ],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )
    if m32_res.returncode == 0:
        m32_status = "PASS (-m32)"
    elif (
        "unrecognized command-line option" not in m32_res.stderr
        and "gnu/stubs-32.h" not in m32_res.stderr
        and "cannot find" not in m32_res.stderr
    ):
        raise RuntimeError(f"Stage-1 ILP32 (-m32) ABI width gate failed:\n{m32_res.stderr}")

    print(
        f"[PASS] stage1 ABI v1.0 RC (export-h C89/C99/C23, link-time fermix_trap_code(uint32_t), bindgen-rust, LP64 + ILP32={m32_status})"
    )


def verify_generic_containers(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify Stage-1 native generic containers Vec[T], HashMap[K, V], RingBuf[T] (#30)."""
    stdlib_src = root / "bootstrap/stage1/stdlib_generic.fmx"
    stdlib_code = "\n".join(
        line.split("//", 1)[0] for line in stdlib_src.read_text(encoding="utf-8").splitlines()
    )
    for forbidden in ("raw(FFI)", 'extern "C"'):
        if forbidden in stdlib_code:
            raise RuntimeError(
                f"stdlib_generic.fmx must be pure Fermix without {forbidden!r}"
            )

    test_src = root / "bootstrap/stage1/tests/test_generic_containers.fmx"
    out_c = work / "test_generic_containers_audit.c"
    run_cmd([str(stage1), "emit", str(test_src), str(out_c)], cwd=root, env=env, expect_success=True)
    emitted = out_c.read_text(encoding="utf-8")
    for expected in (
        "typedef struct Vec__i64",
        "typedef struct Vec__Point",
        "typedef struct HashMap__i64__i64",
        "typedef struct HashMap__u64__Point",
        "typedef struct RingBuf__u8",
        "Vec__i64_drop",
        "HashMap__i64__i64_drop",
        "RingBuf__u8_drop",
        "Pipeline_drop",
        "fmx_bytes_hash",
        "fmx_bytes_eq",
    ):
        if expected not in emitted:
            raise RuntimeError(f"Expected generic container C23 symbol missing: {expected!r}")

    if os.name != "nt":
        san_bin = work / f"test_generic_containers_san{exe_suffix}"
        run_cmd(
            [
                cc,
                "-std=c23",
                "-O1",
                "-g",
                "-fwrapv",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(out_c),
                "-o",
                str(san_bin),
            ],
            cwd=root,
            env=env,
            expect_success=True,
        )
        proc = run_cmd([str(san_bin)], cwd=root, env=env, expect_success=True)
        if "generic_containers_passed" not in proc.stdout:
            raise RuntimeError(f"Unexpected stdout from ASan+UBSan generic containers test: {proc.stdout!r}")

    neg_cases: tuple[tuple[str, str, str], ...] = (
        (
            "generic_vec_shallow_copy",
            "E1002",
            (
                "module neg_gc1;\n"
                "struct Vec[T] { data: *var T, len: i64, cap: i64 }\n"
                "impl[T] Drop for Vec[T] { fn drop(sink self: Vec[T]) {} }\n"
                "fn vec_new[T]() -> Vec[T] { return Vec.[T].{ data: @null_ptr.[T](), len: 0, cap: 0 }; }\n"
                "fn bad() { let v = vec_new.[i64](); let v2 = v; }\n"
            ),
        ),
        (
            "generic_hashmap_use_after_sink",
            "E1002",
            (
                "module neg_gc2;\n"
                "struct HashMap[K, V] { keys: *var K, values: *var V, len: i64 }\n"
                "impl[K, V] Drop for HashMap[K, V] { fn drop(sink self: HashMap[K, V]) {} }\n"
                "fn eat(sink m: HashMap[i64, i64]) {}\n"
                "fn bad() { let m: HashMap[i64, i64] = HashMap.[i64, i64].{ keys: @null_ptr.[i64](), values: @null_ptr.[i64](), len: 0 }; eat(sink m); let n: i64 = m.len; }\n"
            ),
        ),
        (
            "generic_vec_non_send_spawn",
            "E5001",
            (
                "module neg_gc3;\n"
                "struct Vec[T] { data: *var T, len: i64, cap: i64 }\n"
                "impl[T] Drop for Vec[T] { fn drop(sink self: Vec[T]) {} }\n"
                "fn worker(v: Vec[i64]) {}\n"
                "fn spawn(f: fn(Vec[i64]), arg: Vec[i64]) using (Spawn) {}\n"
                "fn bad() using (Spawn) { let v: Vec[i64] = Vec.[i64].{ data: @null_ptr.[i64](), len: 0, cap: 0 }; spawn(worker, sink v); }\n"
            ),
        ),
        (
            "generic_heap_alloc_outside_raw_mem",
            "E2007",
            (
                "module neg_gc4;\n"
                "fn bad() using (Mem) { let p: *var i64 = @heap_alloc.[i64](4); }\n"
            ),
        ),
    )
    for cname, expected_code, csrc in neg_cases:
        cfmx = work / f"neg_gc_{cname}.fmx"
        cdiag = work / f"neg_gc_{cname}.diag"
        cfmx.write_text(csrc, encoding="utf-8")
        proc = run_cmd([str(stage1), "check", str(cfmx), str(cdiag)], cwd=root, env=env, expect_success=False)
        if proc.returncode == 0:
            raise RuntimeError(f"Generic container negative case {cname} unexpectedly passed check")
        ctext = cdiag.read_text(encoding="utf-8") if cdiag.is_file() else ""
        if expected_code not in ctext:
            raise RuntimeError(f"Generic container negative case {cname}: expected {expected_code}, got: {ctext!r}")
    print(f"[PASS] stage1 generic containers Vec/HashMap/RingBuf (#30, {len(neg_cases)} negative safety checks)")


def verify_json_diagnostics_and_hints(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
) -> None:
    """Verify #52 O4 (`--format=json`) and O5 (targeted cross-language `hint:` diagnostics)."""
    # 1. Clean file emits empty JSON array `[]` and exits 0.
    clean_proc = run_cmd(
        [str(stage1), "check", "--format=json", "examples/hello.fmx"],
        cwd=root,
        env=env,
        expect_success=True,
    )
    clean_parsed = json.loads(clean_proc.stdout)
    if clean_parsed != []:
        raise RuntimeError(f"Expected empty JSON array for clean file, got: {clean_parsed!r}")

    # 2. Existing negative checker fixture emits valid JSON with all 6 codes + line/col/function.
    neg_proc = run_cmd(
        [str(stage1), "check", "--format=json", NEGATIVE_CHECKER_REL],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if neg_proc.returncode == 0:
        raise RuntimeError("Expected non-zero exit for test_checker.fmx in --format=json mode")
    neg_items = json.loads(neg_proc.stdout)
    if not isinstance(neg_items, list) or not neg_items:
        raise RuntimeError(f"Expected non-empty JSON diagnostic list, got: {neg_items!r}")
    required_keys = {"file", "severity", "line", "col", "end_col", "code", "function", "message", "hint"}
    for item in neg_items:
        if not isinstance(item, dict) or not required_keys.issubset(item.keys()):
            raise RuntimeError(f"JSON diagnostic missing required keys: {item!r}")
        if not isinstance(item["line"], int) or item["line"] < 1:
            raise RuntimeError(f"Invalid line in JSON diagnostic: {item!r}")
        if not isinstance(item["col"], int) or item["col"] < 1:
            raise RuntimeError(f"Invalid col in JSON diagnostic: {item!r}")
    seen_codes = {item["code"] for item in neg_items}
    missing_codes = [c for c in EXPECTED_DIAG_CODES if c not in seen_codes]
    if missing_codes:
        raise RuntimeError(f"JSON diagnostics missing codes {missing_codes}; got {seen_codes}")

    # 3. Cross-language slips emit targeted `hint:` in both text and JSON modes.
    slips_fmx = work / "neg_o5_slips.fmx"
    slips_fmx.write_text(
        "module neg_o5_slips;\n"
        "fn bad_param(mut y: i64, raw: i64) -> i64 {\n"
        "    return y;\n"
        "}\n"
        "fn bad_body() -> i64 {\n"
        "    let mut x: i64 = 1;\n"
        "    let raw: i64 = 2;\n"
        "    let imm: i64 = 3;\n"
        "    imm = 4;\n"
        "    unsafe {\n"
        "        x = 5;\n"
        "    }\n"
        "    return x;\n"
        "}\n",
        encoding="utf-8",
    )
    slips_txt = work / "neg_o5_slips.txt"
    run_cmd(
        [str(stage1), "check", str(slips_fmx), str(slips_txt)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    txt_out = slips_txt.read_text(encoding="utf-8")
    for needle in ("hint:", "var", "inout", "reserved keyword", "raw(Mem)"):
        if needle not in txt_out:
            raise RuntimeError(f"Text diagnostics missing expected hint fragment `{needle}`:\n{txt_out}")

    slips_json_file = work / "neg_o5_slips.json"
    jproc = run_cmd(
        [str(stage1), "check", "--format", "json", str(slips_fmx), str(slips_json_file)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if jproc.returncode == 0:
        raise RuntimeError("Expected non-zero exit for O5 slips fixture")
    jitems = json.loads(slips_json_file.read_text(encoding="utf-8"))
    if len(jitems) < 5:
        raise RuntimeError(f"Expected >= 5 diagnostics for O5 slips fixture, got {len(jitems)}: {jitems!r}")
    hints_joined = "\n".join(str(it.get("hint") or "") for it in jitems)
    for needle in ("var", "inout", "reserved", "raw(Mem)"):
        if needle not in hints_joined:
            raise RuntimeError(f"JSON hints missing expected fragment `{needle}`:\n{hints_joined}")
    print(f"[PASS] stage1 --format=json & targeted hint: diagnostics (#52 O4/O5, {len(jitems)} hints verified)")


def verify_triple_check(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify same-IR golden triple-check (#68): BitVec/bv_decide, loop invariants, slice .len, and audit traps."""
    fixture = root / "bootstrap/stage1/tests/test_verify_triple_check.fmx"
    tc_dir = work / "triple_check"
    tc_dir.mkdir(parents=True, exist_ok=True)
    san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []

    # (a) Stage-1 C23 compilation + ASan/UBSan execution (default and --profile=audit).
    for profile_tag, extra in (("default", []), ("audit", ["--profile=audit"])):
        out_c = tc_dir / f"triple_{profile_tag}.c"
        out_bin = tc_dir / f"triple_{profile_tag}{exe_suffix}"
        run_cmd([str(stage1), "emit", *extra, str(fixture), str(out_c)], cwd=root, env=env)
        run_cmd([cc, *C23_FLAGS, *san_flags, str(out_c), "-o", str(out_bin)], cwd=root, env=env)
        run_cmd([str(out_bin)], cwd=root, env=env)

    # Also verify --lib --profile=audit compiles cleanly across C23 / C99 / C89.
    for tag, std_flag, cc_flags in (
        ("tc_c23", "c23", ["-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("tc_c99", "c99", ["-std=c99", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("tc_c89", "c89", ["-std=c89", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", "-c"]),
    ):
        prefix = tc_dir / tag
        run_cmd(
            [str(stage1), "emit", "--lib", "--profile=audit", f"--c-std={std_flag}", str(fixture), str(prefix)],
            cwd=root,
            env=env,
        )
        c_text = (tc_dir / f"{tag}.c").read_text(encoding="utf-8")
        if "audit: loop invariant violated" not in c_text:
            raise RuntimeError(f"Stage-1 {tag}.c missing loop invariant audit trap")
        run_cmd([cc, *cc_flags, str(tc_dir / f"{tag}.c"), "-o", str(tc_dir / f"{tag}.o")], cwd=root, env=env)

    # (b) Stage-1 emit-lean deterministic fmx-lean-v1 theorem output (BitVec, invariant, slice .len, zero sorry).
    lean_prof = tc_dir / "triple_profile.lean"
    lean_cmd = tc_dir / "triple_subcmd.lean"
    run_cmd([str(stage1), "emit", "--profile=verify", str(fixture), str(lean_prof)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-lean", str(fixture), str(lean_cmd)], cwd=root, env=env)
    t_prof = lean_prof.read_text(encoding="utf-8")
    t_cmd = lean_cmd.read_text(encoding="utf-8")
    if t_prof != t_cmd:
        raise RuntimeError("Stage-1 `emit --profile=verify` and `emit-lean` diverged on triple-check fixture")
    for expected in (
        "-- fermix1 emit-lean schema: fmx-lean-v1",
        "import Std.Tactic.BVDecide",
        "namespace FermixObligation",
        "(head : BitVec 64)",
        "def ring_next_slot (head : BitVec 64) : BitVec 64 :=",
        "&&& (63 : BitVec 64)",
        "(ring_next_slot (head)) < (64 : BitVec 64)",
        "def pte_flags (desc : BitVec 64) : BitVec 64 :=",
        "desc >>> (12 : BitVec 64)",
        "bv_decide",
        "(buf_len : Nat)",
        "(Int.ofNat buf_len)",
        "-- loop invariant (entry)",
        "-- loop invariant (preservation)",
        "omega",
        "#print axioms obligation_0",
        "#print axioms obligation_7",
        "end FermixObligation",
    ):
        if expected not in t_prof:
            raise RuntimeError(f"Stage-1 triple-check emit-lean missing `{expected}`:\n{t_prof}")
    if "sorry" in t_prof:
        raise RuntimeError(f"Stage-1 triple-check emit-lean must contain zero sorry:\n{t_prof}")

    lean_bin = shutil.which("lean")
    lean_status = "skipped (lean not on PATH)"
    if lean_bin:
        lproc = run_cmd([lean_bin, "-D", "warningAsError=true", str(lean_prof)], cwd=root, env=env)
        if "sorryAx" in lproc.stdout or "sorryAx" in lproc.stderr:
            raise RuntimeError(f"Lean proof unexpectedly depends on sorryAx:\n{lproc.stdout}")
        lean_status = "PASS (lean -D warningAsError=true)"

    # (c) Negative contract & loop-invariant violation rejection (runtime --profile=audit + Lean).
    neg_fmx = tc_dir / "neg_bad_invariant.fmx"
    neg_fmx.write_text(
        """module neg_bad_invariant;

export "C" fn bad_inv_loop(buf: [u8], limit: u64) -> u64
where requires(limit <= buf.len)
{
    var i: u64 = 0;
    var acc: u64 = 0;
    while i < limit invariant(i < 2) {
        acc = @wrap_add.[u64](acc, buf[i] as u64);
        i = i + 1;
    }
    return acc;
}
""",
        encoding="utf-8",
    )
    neg_prefix = tc_dir / "neg_bad_inv"
    run_cmd(
        [str(stage1), "emit", "--lib", "--profile=audit", "--c-std=c99", str(neg_fmx), str(neg_prefix)],
        cwd=root,
        env=env,
    )
    neg_host = tc_dir / "host_neg_triple.c"
    neg_host.write_text(
        """#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>

static jmp_buf g_env;
static int g_code = 0;

#define FMX_TRAP(code) do { g_code = (int)(code); longjmp(g_env, 1); } while (0)

#include "neg_bad_inv.c"

int main(void) {
    uint8_t buf[4] = {10, 20, 30, 40};

    // Valid call: limit=1 keeps i < 2 on entry (0 < 2) and after step (1 < 2).
    if (bad_inv_loop(buf, 4, 1) != 10u) return 1;

    // Violation 1: requires(limit <= buf.len) fails for limit=5 > 4 -> FMX_TRAP_AUDIT (4).
    g_code = 0;
    if (setjmp(g_env) == 0) {
        (void)bad_inv_loop(buf, 4, 5);
        return 2;
    }
    if (g_code != FMX_TRAP_AUDIT || g_code != 4) return 3;

    // Violation 2: loop invariant(i < 2) fails after second iteration (i becomes 2) -> FMX_TRAP_AUDIT (4).
    g_code = 0;
    if (setjmp(g_env) == 0) {
        (void)bad_inv_loop(buf, 4, 3);
        return 4;
    }
    if (g_code != FMX_TRAP_AUDIT || g_code != 4) return 5;

    return 0;
}
""",
        encoding="utf-8",
    )
    neg_bin = tc_dir / f"host_neg_triple{exe_suffix}"
    run_cmd(
        [cc, "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", *san_flags, f"-I{tc_dir}", str(neg_host), "-o", str(neg_bin)],
        cwd=root,
        env=env,
    )
    run_cmd([str(neg_bin)], cwd=root, env=env)

    if lean_bin:
        neg_lean = tc_dir / "neg_bad_inv.lean"
        run_cmd([str(stage1), "emit-lean", str(neg_fmx), str(neg_lean)], cwd=root, env=env)
        neg_lproc = run_cmd([lean_bin, "-D", "warningAsError=true", str(neg_lean)], cwd=root, env=env, expect_success=False)
        if neg_lproc.returncode == 0:
            raise RuntimeError("Lean unexpectedly accepted invalid loop invariant in negative triple-check fixture")

    print(
        f"[PASS] stage1 same-IR golden triple-check (#68: BitVec/bv_decide + loop invariant + slice .len + audit traps, lean={lean_status})"
    )


def _find_lean_bin() -> str | None:
    lean_bin = shutil.which("lean")
    if lean_bin:
        return lean_bin
    elan_lean = Path.home() / ".elan" / "bin" / ("lean.exe" if os.name == "nt" else "lean")
    if elan_lean.is_file():
        return str(elan_lean)
    return None


def verify_lean_code_extraction(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify Stage-1 real Lean 4 code extraction (`def`), contract-to-def binding, and explicit TCB boundary."""
    fixture = root / "bootstrap/stage1/tests/test_lean_code_extraction.fmx"
    ex_dir = work / "lean_code_extraction"
    ex_dir.mkdir(parents=True, exist_ok=True)
    san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []

    # 1. C23 + ASan/UBSan runtime check
    out_c = ex_dir / "extract.c"
    out_bin = ex_dir / f"extract{exe_suffix}"
    run_cmd([str(stage1), "emit", str(fixture), str(out_c)], cwd=root, env=env)
    run_cmd([cc, *C23_FLAGS, *san_flags, str(out_c), "-o", str(out_bin)], cwd=root, env=env)
    run_cmd([str(out_bin)], cwd=root, env=env)

    # 2. `--profile=verify` and `emit-lean` byte-for-byte parity + structural assertions
    lean_prof = ex_dir / "extract_profile.lean"
    lean_cmd = ex_dir / "extract_subcmd.lean"
    run_cmd([str(stage1), "emit", "--profile=verify", str(fixture), str(lean_prof)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-lean", str(fixture), str(lean_cmd)], cwd=root, env=env)
    t_prof = lean_prof.read_text(encoding="utf-8")
    t_cmd = lean_cmd.read_text(encoding="utf-8")
    if t_prof != t_cmd:
        raise RuntimeError("Stage-1 `emit --profile=verify` and `emit-lean` diverged on code-extraction fixture")

    for expected in (
        "-- fermix1 emit-lean schema: fmx-lean-v1",
        "import Std.Tactic.BVDecide",
        "namespace FermixObligation",
        "inductive PowerMode where",
        "structure Vec2 where",
        "structure BoundingBox where",
        "def mode_budget (m : PowerMode) : Int :=",
        "def clamp_range (x : Int) (lo : Int) (hi : Int) : Int :=",
        "def scaled_power (m : PowerMode) (load : Int) : Int :=",
        "def make_clamped_vec (x : Int) (y : Int) : Vec2 :=",
        "def box_right_edge (b : BoundingBox) : Int :=",
        "def in_unit_range (x : Int) : Bool :=",
        "def pack_u8_pair (hi : BitVec 64) (lo : BitVec 64) : BitVec 64 :=",
        "(mode_budget (m)) >= 10",
        "(clamp_range (x.toInt) (lo.toInt) (hi.toInt)) >= lo.toInt",
        "(scaled_power (m) (load.toInt)) >= 10",
        "(make_clamped_vec (x.toInt) (y.toInt)).x >= 0",
        "(box_right_edge (b)) >= b.origin.x",
        "(in_unit_range (x.toInt)) = true",
        "(pack_u8_pair (hi) (lo)) <= (65535 : BitVec 64)",
        "-- loop invariant (entry)",
        "-- loop invariant (preservation)",
        '-- [TCB Boundary: extern "C" FFI declaration]',
        "opaque hw_read_temp_raw (channel : Int) : Int",
        "-- [TCB Axiom: explicit contract assumed at FFI/hardware boundary]",
        "axiom hw_read_temp_raw_spec_0",
        "-- [TCB Boundary: effectful FFI/raw/hardware function]",
        "opaque hw_sample_reg (addr : Int) : Int",
        "#print axioms obligation_13",
        "end FermixObligation",
    ):
        if expected not in t_prof:
            raise RuntimeError(f"Stage-1 lean code extraction missing `{expected}`:\n{t_prof}")
    if "sorry" in t_prof:
        raise RuntimeError(f"Stage-1 lean code extraction must contain zero sorry:\n{t_prof}")

    # 3. Real Lean 4 kernel typecheck + axiom audit + negative broken-contract rejection
    lean_bin = _find_lean_bin()
    lean_status = "skipped (lean not found)"
    if lean_bin:
        lproc = run_cmd([lean_bin, "-D", "warningAsError=true", str(lean_prof)], cwd=root, env=env)
        combined = (lproc.stdout or "") + "\n" + (lproc.stderr or "")
        if "sorryAx" in combined:
            raise RuntimeError(f"Lean code-extraction proof unexpectedly depends on sorryAx:\n{combined}")
        if "hw_read_temp_raw_spec_0" in combined:
            raise RuntimeError(f"Pure theorems must not be polluted by TCB axiom:\n{combined}")

        # Negative test: broken `ensures` on multi-branch extracted `def` MUST be rejected by Lean 4
        neg_fmx = ex_dir / "neg_broken_def_contract.fmx"
        neg_fmx.write_text(
            """module neg_broken_def_contract;

export "C" fn bad_branch(x: i32) -> i32
where ensures(result <= 50)
{
    if x > 0 {
        let big: i32 = 100;
        return big;
    } else {
        return 10;
    }
}
""",
            encoding="utf-8",
        )
        neg_lean = ex_dir / "neg_broken_def_contract.lean"
        run_cmd([str(stage1), "emit-lean", str(neg_fmx), str(neg_lean)], cwd=root, env=env)
        neg_lproc = run_cmd([lean_bin, "-D", "warningAsError=true", str(neg_lean)], cwd=root, env=env, expect_success=False)
        if neg_lproc.returncode == 0:
            raise RuntimeError("Lean unexpectedly accepted false ensures contract on extracted multi-branch def")
        lean_status = "PASS (lean -D warningAsError=true + negative rejection + zero TCB pollution)"

    print(f"[PASS] stage1 real Lean 4 code extraction (`def` + contract binding + TCB boundary, lean={lean_status})")


def verify_native_asm_and_bare_metal(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify native @asm under raw(Asm), @section/@align/@interrupt, and @atomic_* (#32)."""
    bm_dir = work / "native_asm_bare_metal"
    bm_dir.mkdir(parents=True, exist_ok=True)

    test_src = root / "bootstrap/stage1/tests/test_native_asm_and_bare_metal.fmx"
    out_c = bm_dir / "test_native_asm_and_bare_metal.c"
    run_cmd([str(stage1), "emit", str(test_src), str(out_c)], cwd=root, env=env, expect_success=True)
    emitted = out_c.read_text(encoding="utf-8")

    for expected in (
        '__asm__ __volatile__("nop");',
        '__asm__ __volatile__("pause");',
        '__asm__ __volatile__("add %1, %0"',
        '__asm__ __volatile__("rdtsc"',
        '__attribute__((section(".text.boot")))',
        "__attribute__((aligned(64)))",
        "__attribute__((aligned(32)))",
        "__attribute__((aligned(16)))",
        "FMX_INTERRUPT",
        "__atomic_thread_fence(__ATOMIC_SEQ_CST)",
        "__atomic_store_n(",
        "__ATOMIC_RELEASE",
        "__atomic_fetch_add(",
        "__ATOMIC_ACQ_REL",
        "__atomic_load_n(",
        "__ATOMIC_ACQUIRE",
    ):
        if expected not in emitted:
            raise RuntimeError(f"Expected bare-metal/asm C23 lowering missing: {expected!r}")

    # Compile & run positive runtime test (ASan+UBSan on POSIX, strict C23 on Windows).
    san_flags = (
        ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
        if os.name != "nt"
        else []
    )
    run_bin = bm_dir / f"test_native_asm_and_bare_metal{exe_suffix}"
    run_cmd(
        [
            cc,
            "-std=c23",
            "-O1",
            "-g",
            "-fwrapv",
            *san_flags,
            "-Wall",
            "-Wextra",
            "-Werror",
            str(out_c),
            "-o",
            str(run_bin),
        ],
        cwd=root,
        env=env,
        expect_success=True,
    )
    proc = run_cmd([str(run_bin)], cwd=root, env=env, expect_success=True)
    if "native_asm_and_bare_metal_passed" not in proc.stdout:
        raise RuntimeError(f"Unexpected stdout from native asm/bare-metal test: {proc.stdout!r}")

    # Freestanding C99 & C89 syntax + codegen check (-ffreestanding -c).
    fs_fmx = bm_dir / "freestanding_asm_atomic.fmx"
    fs_fmx.write_text(
        """module freestanding_asm_atomic;

@align(64)
pub struct CpuSlot {
    ticks: u64,
    flags: u64,
}

@section(".text.boot")
@align(16)
export "C" fn fs_boot_tick(inout slot: CpuSlot, delta: u64) -> u64 using (Asm) {
    var acc: u64 = slot.ticks;
    raw(Asm) {
        @asm("nop");
        @asm("add %1, %0", inout("+r", acc), in("r", delta), clobber("cc"));
    }
    @atomic_fence(SeqCst);
    @atomic_store(@ptr_mut(slot.ticks), acc, Release);
    let prev: u64 = @atomic_fetch_add(@ptr_mut(slot.flags), 1, AcqRel);
    return @atomic_load(@ptr_of(slot.ticks), Acquire) + prev;
}

@interrupt
export "C" fn fs_irq_stub() using (Asm) {
    raw(Asm) {
        @asm("nop");
    }
}
""",
        encoding="utf-8",
    )
    for c_std in ("c99", "c89"):
        fs_c = bm_dir / f"fs_asm_{c_std}.c"
        run_cmd(
            [
                str(stage1),
                "emit",
                "--profile=freestanding",
                f"--c-std={c_std}",
                str(fs_fmx),
                str(fs_c),
            ],
            cwd=root,
            env=env,
            expect_success=True,
        )
        run_cmd(
            [
                cc,
                f"-std={c_std}",
                "-pedantic",
                "-ffreestanding",
                "-fno-builtin",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-c",
                str(fs_c),
                "-o",
                str(bm_dir / f"fs_asm_{c_std}.o"),
            ],
            cwd=root,
            env=env,
            expect_success=True,
        )

    # Negative checker tests for @asm, raw(Asm), out() immutability, @align, and @atomic_*.
    neg_cases: tuple[tuple[str, str, str], ...] = (
        (
            "asm_outside_raw",
            "E2007",
            (
                "module neg_asm1;\n"
                "fn bad() using (Asm) {\n"
                '    @asm("nop");\n'
                "}\n"
            ),
        ),
        (
            "raw_asm_without_using",
            "E2007",
            (
                "module neg_asm2;\n"
                "fn bad() {\n"
                "    raw(Asm) {\n"
                '        @asm("nop");\n'
                "    }\n"
                "}\n"
            ),
        ),
        (
            "asm_out_immutable_let",
            "E1008",
            (
                "module neg_asm3;\n"
                "fn bad() using (Asm) {\n"
                "    let dst: u64 = 0;\n"
                "    raw(Asm) {\n"
                '        @asm("xor %0, %0", out("=r", dst));\n'
                "    }\n"
                "}\n"
            ),
        ),
        (
            "align_not_power_of_two",
            "E3003",
            (
                "module neg_align1;\n"
                "@align(3)\n"
                "struct BadAlign { x: u64 }\n"
            ),
        ),
        (
            "atomic_invalid_order",
            "E1006",
            (
                "module neg_atomic1;\n"
                "fn bad() {\n"
                "    @atomic_fence(BogusOrder);\n"
                "}\n"
            ),
        ),
    )
    for name, expected_code, code in neg_cases:
        nf = bm_dir / f"{name}.fmx"
        df = bm_dir / f"{name}.diag"
        nf.write_text(code, encoding="utf-8")
        res = run_cmd(
            [str(stage1), "check", str(nf), str(df)],
            cwd=root,
            env=env,
            expect_success=False,
        )
        if res.returncode == 0:
            raise RuntimeError(f"Expected {expected_code} rejection for {name}, got exit 0")
        diag = df.read_text(encoding="utf-8") if df.is_file() else (res.stdout + res.stderr)
        if expected_code not in diag:
            raise RuntimeError(f"Expected {expected_code} for {name}, got:\n{diag}")

    print("[PASS] stage1 native @asm under raw(Asm), @section/@align/@interrupt, and @atomic_* (#32)")


def verify_syntax_expressiveness_e2_e4(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify SPEC #35 P1: E2 non-escaping stack closures, E4 capability aliases, and type aliases."""
    ex_dir = work / "syntax_e2_e4"
    ex_dir.mkdir(parents=True, exist_ok=True)

    test_src = root / "bootstrap/stage1/tests/test_syntax_expressiveness_e2_e4.fmx"
    out_c = ex_dir / "test_syntax_expressiveness_e2_e4.c"
    run_cmd([str(stage1), "emit", str(test_src), str(out_c)], cwd=root, env=env, expect_success=True)
    emitted = out_c.read_text(encoding="utf-8")

    for expected in (
        "typedef uint64_t PhysAddr;",
        "typedef struct { FmxClosureFn fn; void *env; } FmxClosure;",
        "__fmx_cl_",
        "__fmx_cenv_",
        "FmxClosure",
    ):
        if expected not in emitted:
            raise RuntimeError(f"Expected E2/E4 C23 lowering missing: {expected!r}")

    san_flags = (
        ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
        if os.name != "nt"
        else []
    )
    run_bin = ex_dir / f"test_syntax_expressiveness_e2_e4{exe_suffix}"
    run_cmd(
        [
            cc,
            "-std=c23",
            "-O1",
            "-g",
            "-fwrapv",
            *san_flags,
            "-Wall",
            "-Wextra",
            "-Werror",
            str(out_c),
            "-o",
            str(run_bin),
        ],
        cwd=root,
        env=env,
        expect_success=True,
    )
    proc = run_cmd([str(run_bin)], cwd=root, env=env, expect_success=True)
    if "syntax_expressiveness_e2_e4_passed" not in proc.stdout:
        raise RuntimeError(f"Unexpected stdout from E2/E4 test: {proc.stdout!r}")

    # Freestanding C99 (with capturing closures) & C89 (zero-capture closure + type/cap aliases)
    fs_c99_fmx = ex_dir / "fs_e2_e4_c99.fmx"
    fs_c99_fmx.write_text(
        "module fs_e2_e4_c99;\n"
        "type PhysAddr = u64;\n"
        "type BareMetal = using(Mem, Asm);\n"
        "fn apply(x: i64, f: fn(i64) -> i64) -> i64 { return f(x); }\n"
        'export "C" fn fs_entry(a: PhysAddr, bias: i64) -> i64 using (BareMetal) {\n'
        '    raw(Mem, Asm) { @asm("nop"); }\n'
        "    return apply((a as i64), fn(v: i64) -> i64 => v + bias);\n"
        "}\n",
        encoding="utf-8",
    )
    fs_c99_c = ex_dir / "fs_e2_e4_c99.c"
    run_cmd(
        [str(stage1), "emit", "--profile=freestanding", "--c-std=c99", str(fs_c99_fmx), str(fs_c99_c)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    run_cmd(
        [cc, "-std=c99", "-ffreestanding", "-O2", "-Wall", "-Wextra", "-Werror", "-c", str(fs_c99_c), "-o", str(ex_dir / "fs_e2_e4_c99.o")],
        cwd=root,
        env=env,
        expect_success=True,
    )

    fs_c89_fmx = ex_dir / "fs_e2_e4_c89.fmx"
    fs_c89_fmx.write_text(
        "module fs_e2_e4_c89;\n"
        "type PhysAddr = u64;\n"
        "type BareMetal = using(Mem, Asm);\n"
        "fn apply(x: i64, f: fn(i64) -> i64) -> i64 { return f(x); }\n"
        'export "C" fn fs_entry89(a: PhysAddr) -> i64 using (BareMetal) {\n'
        '    raw(Mem, Asm) { @asm("nop"); }\n'
        "    return apply((a as i64), fn(v: i64) -> i64 => v + 1);\n"
        "}\n",
        encoding="utf-8",
    )
    fs_c89_c = ex_dir / "fs_e2_e4_c89.c"
    run_cmd(
        [str(stage1), "emit", "--profile=freestanding", "--c-std=c89", str(fs_c89_fmx), str(fs_c89_c)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    run_cmd(
        [cc, "-std=c89", "-ffreestanding", "-O2", "-Wall", "-Wextra", "-Werror", "-c", str(fs_c89_c), "-o", str(ex_dir / "fs_e2_e4_c89.o")],
        cwd=root,
        env=env,
        expect_success=True,
    )

    # Negative checker tests for E2 non-escaping closures (E1004) and E4 capability alias enforcement (E2007)
    neg_cases: tuple[tuple[str, str, str], ...] = (
        (
            "closure_return_lit",
            "E1004",
            (
                "module neg_cl1;\n"
                "fn bad() {\n"
                "    return fn(x: i64) -> i64 => x + 1;\n"
                "}\n"
            ),
        ),
        (
            "closure_return_type",
            "E1004",
            (
                "module neg_cl2;\n"
                "fn bad(f: fn(i64) -> i64) -> fn(i64) -> i64 {\n"
                "    return f;\n"
                "}\n"
            ),
        ),
        (
            "closure_struct_field",
            "E1004",
            (
                "module neg_cl3;\n"
                "struct BadHolder { cb: fn(i64) -> i64 }\n"
            ),
        ),
        (
            "cap_alias_missing_asm",
            "E2007",
            (
                "module neg_cap1;\n"
                "type OnlyMem = using(Mem);\n"
                "fn bad() using (OnlyMem) {\n"
                '    raw(Asm) { @asm("nop"); }\n'
                "}\n"
            ),
        ),
        (
            "cap_alias_propagation_missing",
            "E2007",
            (
                "module neg_cap2;\n"
                "type BareMetal = using(Mem, Asm);\n"
                "type OnlyMem = using(Mem);\n"
                'fn need_bm() using (BareMetal) { raw(Asm) { @asm("nop"); } }\n'
                "fn caller() using (OnlyMem) { need_bm(); }\n"
            ),
        ),
    )
    for name, expected_code, code in neg_cases:
        nf = ex_dir / f"{name}.fmx"
        df = ex_dir / f"{name}.diag"
        nf.write_text(code, encoding="utf-8")
        res = run_cmd(
            [str(stage1), "check", str(nf), str(df)],
            cwd=root,
            env=env,
            expect_success=False,
        )
        if res.returncode == 0:
            raise RuntimeError(f"Expected {expected_code} rejection for {name}, got exit 0")
        diag = df.read_text(encoding="utf-8") if df.is_file() else (res.stdout + res.stderr)
        if expected_code not in diag:
            raise RuntimeError(f"Expected {expected_code} for {name}, got:\n{diag}")

    print("[PASS] stage1 syntax expressiveness: E2 non-escaping stack closures, E4 capability aliases & type aliases (#35)")


def verify_cli_ux_bitmask_bce_and_comptime_fuel(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    # 1. Global & subcommand --help / -h / help -> exit 0 with usage text on stdout
    for cmd in (
        [str(stage1), "--help"],
        [str(stage1), "-h"],
        [str(stage1), "help"],
        [str(stage1), "help", "emit"],
        [str(stage1), "emit", "--help"],
        [str(stage1), "check", "--help"],
        [str(stage1), "build", "--help"],
        [str(stage1), "run", "--help"],
        [str(stage1), "test", "--help"],
        [str(stage1), "export-h", "--help"],
        [str(stage1), "bindgen-rust", "--help"],
        [str(stage1), "cache", "--help"],
        [str(stage1), "version", "--help"],
        [str(stage1), "emit-lean", "--help"],
    ):
        proc = run_cmd(cmd, cwd=root, env=env, expect_success=True)
        if "Usage:" not in proc.stdout:
            raise RuntimeError(f"Expected 'Usage:' in stdout for {cmd}: {proc.stdout!r}")
    help_all = run_cmd([str(stage1), "--help"], cwd=root, env=env, expect_success=True).stdout
    if "--comptime-fuel" not in help_all:
        raise RuntimeError(f"Expected '--comptime-fuel' in global --help output:\n{help_all}")

    # 2. Missing args, unknown global flags, unknown subcommands, and non-.fmx 2-arg calls -> exit 2 + stderr hint
    bad_global_cases = (
        [str(stage1)],
        [str(stage1), "--bogus-flag"],
        [str(stage1), "unknown-subcmd"],
        [str(stage1), "foo", "bar"],
        [str(stage1), "help", "unknown-subcmd"],
    )
    for cmd in bad_global_cases:
        proc = run_cmd(cmd, cwd=root, env=env, expect_success=False)
        if proc.returncode != 2:
            raise RuntimeError(f"Expected exit 2 for {cmd}, got {proc.returncode}")
        if "Run 'fermix --help' for usage." not in proc.stderr:
            raise RuntimeError(f"Expected usage hint on stderr for {cmd}, got: {proc.stderr!r}")

    # 3. Subcommand unknown flag rejection -> exit 2 + stderr error
    hello_src = str(root / "examples" / "hello.fmx")
    bad_sub_cases = (
        [str(stage1), "check", "--bogus", hello_src],
        [str(stage1), "emit", "--bogus", hello_src, str(work / "ignored.c")],
        [str(stage1), "build", "--bogus", hello_src, "-o", str(work / "ignored_bin")],
        [str(stage1), "run", "--bogus", hello_src],
        [str(stage1), "test", "--bogus", hello_src],
        [str(stage1), "export-h", "--bogus", hello_src],
        [str(stage1), "bindgen-rust", "--bogus", hello_src],
        [str(stage1), "cache", "--bogus"],
        [str(stage1), "version", "--bogus"],
        [str(stage1), "emit-lean", "--bogus", hello_src, str(work / "ignored.lean")],
    )
    for cmd in bad_sub_cases:
        proc = run_cmd(cmd, cwd=root, env=env, expect_success=False)
        if proc.returncode != 2:
            raise RuntimeError(f"Expected exit 2 for unknown flag {cmd}, got {proc.returncode}")
        if "error:" not in proc.stderr:
            raise RuntimeError(f"Expected stderr diagnostic for {cmd}, got: {proc.stderr!r}")

    # 4. `cache status --format=json` returns valid JSON
    cache_env = dict(env)
    cache_env["FERMIX_CACHE_DIR"] = str(work / "cli_cache_dir")
    cproc = run_cmd(
        [str(stage1), "cache", "status", "--format=json"],
        cwd=root,
        env=cache_env,
        expect_success=True,
    )
    cdata = json.loads(cproc.stdout)
    if (
        cdata.get("dir") != str(work / "cli_cache_dir")
        or cdata.get("entries") != 0
        or cdata.get("exists") is not False
    ):
        raise RuntimeError(f"Unexpected JSON from `cache status --format=json`: {cdata!r}")

    # 5. Relaxed pure-expression bitmask BCE: `buf[(i + 13) & 255]` eliminates `fmx_idx_check`,
    #    while out-of-range mask, lower-precedence `|`, and impure call retain `fmx_idx_check`.
    bce_dir = work / "bitmask_bce"
    bce_dir.mkdir(parents=True, exist_ok=True)
    bce_clean = bce_dir / "pure_mask.fmx"
    bce_clean_c = bce_dir / "pure_mask.c"
    bce_clean_bin = bce_dir / f"pure_mask{exe_suffix}"
    bce_clean.write_text(
        "module pure_mask;\n\n"
        "fn ring_sum(i: i64) -> i64 {\n"
        "    var buf: [u8; 256] = [0; 256];\n"
        "    buf[(i + 13) & 255] = 7 as u8;\n"
        "    buf[255 & (i + 29)] = 11 as u8;\n"
        "    buf[((i ^ 5) + 1) & 0xff] = 19 as u8;\n"
        "    let a: i64 = buf[(i + 13) & 255] as i64;\n"
        "    let b: i64 = buf[255 & (i + 29)] as i64;\n"
        "    let c: i64 = buf[((i ^ 5) + 1) & 0xff] as i64;\n"
        "    return a + b + c;\n"
        "}\n\n"
        "fn main() -> i32 {\n"
        "    if ring_sum(42) != 37 { return 1; }\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit", str(bce_clean), str(bce_clean_c)], cwd=root, env=env, expect_success=True)
    emitted_c = bce_clean_c.read_text(encoding="utf-8")
    # Only the static inline helper definition may contain `fmx_idx_check`; zero call sites in `ring_sum`.
    fn_idx = emitted_c.find("ring_sum(")
    if fn_idx < 0:
        raise RuntimeError("Missing ring_sum in emitted C for bitmask BCE test")
    if "fmx_idx_check(" in emitted_c[fn_idx:]:
        raise RuntimeError(
            "Expected zero fmx_idx_check calls in pure bitmask BCE function:\n"
            + emitted_c[fn_idx:]
        )
    run_cmd([cc, *C23_FLAGS, str(bce_clean_c), "-o", str(bce_clean_bin)], cwd=root, env=env, expect_success=True)
    run_cmd([str(bce_clean_bin)], cwd=root, env=env, expect_success=True)

    bce_guard = bce_dir / "guarded_mask.fmx"
    bce_guard_c = bce_dir / "guarded_mask.c"
    bce_guard.write_text(
        "module guarded_mask;\n\n"
        "fn next_idx(x: i64) -> i64 { return x + 1; }\n\n"
        "fn must_check(i: i64) -> u8 {\n"
        "    var buf: [u8; 256] = [0; 256];\n"
        "    let a: u8 = buf[(i + 13) & 256];\n"
        "    let b: u8 = buf[i & 255 | 1];\n"
        "    let c: u8 = buf[next_idx(i) & 255];\n"
        "    return a + b + c;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit", str(bce_guard), str(bce_guard_c)], cwd=root, env=env, expect_success=True)
    guard_c = bce_guard_c.read_text(encoding="utf-8")
    m_idx = guard_c.find("must_check(")
    if guard_c[m_idx:].count("fmx_idx_check(") != 3:
        raise RuntimeError(
            "Expected all 3 non-eligible bitmask expressions to keep fmx_idx_check:\n"
            + guard_c[m_idx:]
        )

    # 5b. Slice bitmask BCE (`where requires(arr.len == 256)` / `>= 256`) inline and across `let` bindings,
    #     plus fixed-size array function parameters `[u8; 256]` and `inout [u8; 256]`.
    slice_bce = bce_dir / "slice_let_bce.fmx"
    slice_bce_c = bce_dir / "slice_let_bce.c"
    slice_bce_bin = bce_dir / f"slice_let_bce{exe_suffix}"
    slice_bce.write_text(
        "module slice_let_bce;\n\n"
        "fn sum_inline(arr: [u8], base: usize, i: usize) -> u8\n"
        "    where requires(arr.len == 256)\n"
        "{\n"
        "    return arr[(base + i + 13) & 255];\n"
        "}\n\n"
        "fn sum_let(arr: [u8], base: usize, i: usize) -> u8\n"
        "    where requires(arr.len >= 256)\n"
        "{\n"
        "    let idx: usize = (base + i + 13) & 255;\n"
        "    return arr[idx];\n"
        "}\n\n"
        "fn sum_let_chained(arr: [u8], base: usize, i: usize) -> u8\n"
        "    where requires(arr.len >= 256)\n"
        "{\n"
        "    let m: usize = (base + i + 13) & 255;\n"
        "    let idx: usize = m;\n"
        "    return arr[idx];\n"
        "}\n\n"
        "fn sum_fixed(arr: [u8; 256], n: usize) -> u64 {\n"
        "    var acc: u64 = 0;\n"
        "    var i: usize = 0;\n"
        "    while i < n && i < 256 {\n"
        "        acc = acc + (arr[i] as u64);\n"
        "        i = i + 1;\n"
        "    }\n"
        "    return acc;\n"
        "}\n\n"
        "fn bump_fixed(inout arr: [u8; 256], idx: usize, delta: u8) {\n"
        "    let safe_idx: usize = idx & 255;\n"
        "    arr[safe_idx] = arr[safe_idx] + delta;\n"
        "}\n\n"
        "fn main() -> i32 {\n"
        "    var buf: [u8; 256] = [0; 256];\n"
        "    buf[0] = 10;\n"
        "    buf[1] = 20;\n"
        "    buf[17] = 42;\n"
        "    bump_fixed(inout buf, 1, 5);\n"
        "    if sum_fixed(buf, 2) != 35 { return 1; }\n"
        "    if sum_inline(buf, 1, 3) != 42 { return 2; }\n"
        "    if sum_let(buf, 1, 3) != 42 { return 3; }\n"
        "    if sum_let_chained(buf, 1, 3) != 42 { return 4; }\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(slice_bce)], cwd=root, env=env, expect_success=True)
    run_cmd([str(stage1), "emit", str(slice_bce), str(slice_bce_c)], cwd=root, env=env, expect_success=True)
    slice_c_text = slice_bce_c.read_text(encoding="utf-8")
    si_idx = slice_c_text.find("sum_inline(")
    if si_idx < 0 or "const uint8_t arr[256]" not in slice_c_text or "uint8_t arr[256]" not in slice_c_text:
        raise RuntimeError("Missing expected slice BCE or fixed-array param C signatures:\n" + slice_c_text)
    sf_idx = slice_c_text.find("sum_fixed(")
    if "fmx_idx_check(" in slice_c_text[si_idx:sf_idx]:
        raise RuntimeError(
            "Expected zero fmx_idx_check calls in slice inline/let bitmask BCE functions:\n"
            + slice_c_text[si_idx:sf_idx]
        )
    run_cmd([cc, *C23_FLAGS, str(slice_bce_c), "-o", str(slice_bce_bin)], cwd=root, env=env, expect_success=True)
    run_cmd([str(slice_bce_bin)], cwd=root, env=env, expect_success=True)

    # 5c. Check-phase F-Core validation rejects unsupported/malformed expressions before GCC
    neg_expr_cases = [
        (
            "neg_pipe_closure.fmx",
            "module neg_pipe_closure;\n"
            "fn apply(x: i64, f: fn(i64) -> i64) -> i64 { return f(x); }\n"
            "fn main() -> i32 { return apply(4, |a| a * 2) as i32; }\n",
            "E1007",
        ),
        (
            "neg_malformed_closure.fmx",
            "module neg_malformed_closure;\n"
            "fn main() -> i32 { let f = fn(a) => a * 2; return 0; }\n",
            "E1007",
        ),
        (
            "neg_malformed_struct.fmx",
            "module neg_malformed_struct;\n"
            "struct Point { x: i64, y: i64 }\n"
            "fn main() -> i32 { let p: Point = Point { 10, 20 }; return p.x as i32; }\n",
            "E1007",
        ),
        (
            "neg_zero_array_param.fmx",
            "module neg_zero_array_param;\n"
            "fn bad(arr: [u8; 0]) -> i32 { return 0; }\n"
            "fn main() -> i32 { return 0; }\n",
            "E1006",
        ),
        (
            "neg_slice_capture.fmx",
            "module neg_slice_capture;\n"
            "fn apply(x: i64, f: fn(i64) -> i64) -> i64 { return f(x); }\n"
            "fn bad(arr: [u8]) -> i64 { return apply(1, fn(a: i64) -> i64 => (arr[0] as i64) + a); }\n",
            "E1004",
        ),
    ]
    for fname, fsrc, expected_code in neg_expr_cases:
        nf = bce_dir / fname
        nf.write_text(fsrc, encoding="utf-8")
        res_neg = run_cmd([str(stage1), "check", str(nf)], cwd=root, env=env, expect_success=False)
        combined = (res_neg.stdout or "") + (res_neg.stderr or "")
        if expected_code not in combined:
            raise RuntimeError(f"Expected {expected_code} for {fname}, got: {combined!r}")

    # 6. Comptime fuel budget: default succeeds, low `--comptime-fuel` emits E0401 (text + JSON + emit),
    #    invalid non-positive values exit 2.
    fuel_src = bce_dir / "fuel_budget.fmx"
    fuel_src.write_text(
        "module fuel_budget;\n"
        "const SUM: i64 = 1 + 2 + 3 + 4 + 5;\n"
        "fn main() -> i32 { return SUM as i32; }\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(fuel_src)], cwd=root, env=env, expect_success=True)
    low_txt = run_cmd(
        [str(stage1), "check", "--comptime-fuel=2", str(fuel_src)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if low_txt.returncode != 1 or "E0401" not in (low_txt.stdout + low_txt.stderr):
        raise RuntimeError(f"Expected exit 1 + E0401 for low fuel text check: {low_txt.returncode} {low_txt.stdout!r}")
    low_json = run_cmd(
        [str(stage1), "check", "--format=json", "--comptime-fuel", "2", str(fuel_src)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if low_json.returncode != 1:
        raise RuntimeError(f"Expected exit 1 for low fuel json check, got {low_json.returncode}")
    jdiags = json.loads(low_json.stdout)
    if not jdiags or jdiags[0].get("code") != "E0401":
        raise RuntimeError(f"Expected E0401 in JSON diagnostics, got: {jdiags!r}")
    low_emit = run_cmd(
        [str(stage1), "emit", "--comptime-fuel=2", str(fuel_src), str(bce_dir / "fuel_out.c")],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if low_emit.returncode != 1 or "E0401" not in low_emit.stderr:
        raise RuntimeError(f"Expected exit 1 + E0401 on stderr for low fuel emit: {low_emit.returncode} {low_emit.stderr!r}")
    for bad_fuel in ("--comptime-fuel=0", "--comptime-fuel=-5", "--comptime-fuel=abc"):
        bf = run_cmd([str(stage1), "check", bad_fuel, str(fuel_src)], cwd=root, env=env, expect_success=False)
        if bf.returncode != 2 or "positive integer" not in bf.stderr:
            raise RuntimeError(f"Expected exit 2 + positive integer error for {bad_fuel}, got {bf.returncode} {bf.stderr!r}")

    print("[PASS] stage1 CLI UX (--help/version/flag validation/cache JSON), pure bitmask BCE, and --comptime-fuel")


def verify_core_ir_lowering(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
) -> None:
    """Verify F-Core IR orthogonal primitives, desugaring, tautological assert elimination, and TCB isolation."""
    fixture = root / "bootstrap/stage1/tests/test_core_ir_lowering.fmx"
    raw_out = work / "core_ir_raw.fcore"
    opt_out1 = work / "core_ir_opt1.fcore"
    opt_out2 = work / "core_ir_opt2.fcore"

    run_cmd([str(stage1), "emit-core", "--no-opt", str(fixture), str(raw_out)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-core", str(fixture), str(opt_out1)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-core", str(fixture), str(opt_out2)], cwd=root, env=env)

    raw_text = raw_out.read_text(encoding="utf-8")
    opt_text = opt_out1.read_text(encoding="utf-8")
    if opt_text != opt_out2.read_text(encoding="utf-8"):
        raise RuntimeError("F-Core IR dump is not deterministic across repeated invocations")

    # Verify all 9 orthogonal primitives and reserved abi_mode header appear
    for token in (
        "; F-Core IR v1 (orthogonal primitives <= 10)",
        "abi_mode=static",
        "CORE_LET",
        "CORE_BRANCH ",
        "tag_eq(",
        "is_err(",
        "CORE_BIND[err]",
        "CORE_BOUNDED_LOOP[max=16]",
        "CORE_BOUNDED_LOOP[max=unbounded]",
        "CORE_VALUE",
        "CORE_INOUT[borrow]",
        "CORE_INOUT[assign]",
        "CORE_INOUT[compound]",
        "CORE_DROP[defer]",
        "CORE_DROP[auto]",
        "CORE_ASSERT[contract,unknown] (x >= 0)",
        "CORE_ASSERT[overflow,unknown]",
        "CORE_TAGGED_RET[plain]",
        "CORE_TAGGED_RET[ok]",
        "CORE_TAGGED_RET[err]",
        "CORE_EFFECT_CALL[Mem]",
        "CORE_EFFECT_CALL[FFI]",
    ):
        if token not in opt_text:
            raise RuntimeError(f"Missing expected F-Core IR primitive `{token}` in emit-core output")

    # Verify tautological CORE_ASSERT(2 + 3 == 5) and proven fixed-array CORE_ASSERT[bounds,unknown] (1)
    # existed pre-opt and were eliminated post-opt
    if "CORE_ASSERT[contract,unknown] (2 + 3 == 5)" not in raw_text:
        raise RuntimeError("Expected pre-opt raw F-Core IR to contain tautological contract assert")
    if "CORE_ASSERT[contract,unknown] (2 + 3 == 5)" in opt_text:
        raise RuntimeError("Tautological CORE_ASSERT (2 + 3 == 5) was not eliminated by optimizer pass")
    if "CORE_ASSERT[bounds,unknown] (1)" not in raw_text:
        raise RuntimeError("Expected pre-opt raw F-Core IR to contain fixed-array bounds assert (1)")
    if "CORE_ASSERT[bounds,unknown] (1)" in opt_text:
        raise RuntimeError("Proven fixed-array CORE_ASSERT[bounds,unknown] (1) was not eliminated by optimizer pass")
    if "eliminated_asserts=2" not in opt_text:
        raise RuntimeError("Expected `eliminated_asserts=2` in optimized F-Core IR stats")
    if "CORE_LET folded = const_i64(14)" not in opt_text:
        raise RuntimeError("Expected constant-folded `folded = const_i64(14)` in optimized F-Core IR")

    # Verify TCB boundary isolation in tcb_boundary vs pure functions
    if "fn tcb_boundary(effects=Mem|FFI)" not in opt_text:
        raise RuntimeError("Expected `tcb_boundary(effects=Mem|FFI)` in F-Core IR dump")
    if "fn control_and_match(effects=none)" not in opt_text:
        raise RuntimeError("Expected pure function `control_and_match(effects=none)` in F-Core IR dump")

    for forbidden in ("CORE_BRANCH[if]", "CORE_BRANCH[match]", "CORE_BRANCH[catch]"):
        if forbidden in opt_text or forbidden in raw_text:
            raise RuntimeError(f"Legacy non-flattened branch tag `{forbidden}` still present in F-Core IR output")
    print("[PASS] stage1 F-Core IR: 10 orthogonal primitives, flattened CORE_BRANCH + CORE_BIND, tautological assert elimination & TCB isolation")



def verify_flagship_demos_triple_check(
    stage1: Path,
    root: Path,
    env: dict[str, str],
) -> None:
    """Run full 3-track verification on flagship demos + golden verification fixtures (#68)."""
    script = root / "scripts" / "verify-lean-triple-check.py"
    run_cmd([sys.executable, str(script), "--compiler", str(stage1)], cwd=root, env=env)
    print("[PASS] flagship verify demos + golden fixtures triple-check (Tracks A, B, C)")



def verify_os_primitives_p1_and_lib_headers(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify P1 bare-metal OS primitives (#77) and `emit --lib` header fixes."""
    p1_dir = work / "os_primitives_p1"
    p1_dir.mkdir(parents=True, exist_ok=True)

    # 1. Standalone executable (C23, C99, C89)
    src_p1 = root / "bootstrap/stage1/tests/test_os_primitives_p1.fmx"
    run_cmd([str(stage1), "check", str(src_p1)], cwd=root, env=env)
    for c_std in ("c23", "c99", "c89"):
        out_c = p1_dir / f"test_p1_{c_std}.c"
        out_bin = p1_dir / f"test_p1_{c_std}{exe_suffix}"
        run_cmd([str(stage1), "emit", f"--c-std={c_std}", str(src_p1), str(out_c)], cwd=root, env=env)
        cflags = [cc, f"-std={c_std}", "-O2", "-Wall", "-Wextra", str(out_c), "-o", str(out_bin)]
        if c_std != "c89":
            cflags.insert(4, "-Werror")
        run_cmd(cflags, cwd=root, env=env)
        res = run_cmd([str(out_bin)], cwd=root, env=env)
        if "os_primitives_p1_passed" not in res.stdout:
            raise RuntimeError(f"test_os_primitives_p1 ({c_std}) unexpected stdout: {res.stdout!r}")

    # 2. `emit --lib` header + C23 host linking (`FmxClosure`, `type` aliases, `@packed`, `extern "C" static`)
    lib_src = root / "bootstrap/stage1/tests/test_os_primitives_p1_lib.fmx"
    lib_prefix = p1_dir / "p1_lib"
    run_cmd([str(stage1), "check", str(lib_src)], cwd=root, env=env)
    run_cmd([str(stage1), "emit", "--lib", str(lib_src), str(lib_prefix)], cwd=root, env=env)
    lib_h = p1_dir / "p1_lib.h"
    lib_c = p1_dir / "p1_lib.c"
    h_text = lib_h.read_text(encoding="utf-8")
    for expected in (
        "typedef void (*FmxClosureFn)(void);",
        "typedef struct { FmxClosureFn fn; void *env; } FmxClosure;",
        "typedef uint64_t PhysAddr;",
        "typedef uint8_t ScratchBytes[8];",
        "typedef FmxClosure TransformFn;",
        "typedef PackedDesc* PackedDescPtr;",
        "FMX_PACKED",
        "extern uint64_t g_lib_ticks;",
    ):
        if expected not in h_text:
            raise RuntimeError(f"p1_lib.h missing expected declaration: {expected!r}")

    host_c = p1_dir / "p1_host.c"
    host_c.write_text(
        r"""#include <stdalign.h>
#include <stdint.h>
#include <stdio.h>
#include "p1_lib.h"

_Static_assert(sizeof(PackedDesc) == 11, "PackedDesc must be 11 bytes");
_Static_assert(alignof(PackedDesc) == 1, "PackedDesc align must be 1");
_Static_assert(offsetof(PackedDesc, addr) == 1, "PackedDesc.addr offset must be 1");
_Static_assert(offsetof(PackedDesc, flags) == 9, "PackedDesc.flags offset must be 9");

uint8_t __test_kernel_start[16] = {0};
uint32_t g_ext_hw_reg = 0;

static int64_t double_cb(void *env, int64_t x) {
    (void)env;
    return x * 2;
}

int main(void) {
    if (lib_packed_layout_ok() != 0) return 1;
    if (lib_touch_statics(21u) != 42u) return 2;
    if (g_ext_hw_reg != 21u || g_lib_ticks != 21u) return 3;
    if (lib_run_lifted_closure(10, 32) != 42) return 4;
    TransformFn cb = { (FmxClosureFn)double_cb, NULL };
    if (lib_apply_direct_cb(21, cb) != 42) return 5;
    PackedDesc d = { 0x7Fu, (PhysAddr)0x1000u, 0x0003u };
    uint16_t old_f = lib_update_desc_flags(&d, 0x00AAu);
    if (old_f != 0x0003u || d.flags != 0x00AAu) return 6;
    PackedDescPtr dp = lib_identity_ptr(&d);
    if (dp != &d) return 7;
    printf("p1_lib_host_passed\n");
    return 0;
}
""",
        encoding="utf-8",
    )
    host_bin = p1_dir / f"p1_host{exe_suffix}"
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", f"-I{p1_dir}", str(lib_c), str(host_c), "-o", str(host_bin)], cwd=root, env=env)
    host_res = run_cmd([str(host_bin)], cwd=root, env=env)
    if "p1_lib_host_passed" not in host_res.stdout:
        raise RuntimeError(f"p1_host unexpected stdout: {host_res.stdout!r}")

    # 3. Negative diagnostics: `static var` outside `raw(Mem)` -> E2007; `@packed(1)` -> E1006
    bad_sv = p1_dir / "bad_static_var.fmx"
    bad_sv.write_text(
        "module bad_static_var;\nstatic var g_val: u64 = 0;\nfn pure_bad() -> u64 { return g_val; }\n",
        encoding="utf-8",
    )
    sv_res = subprocess.run([str(stage1), "check", str(bad_sv)], cwd=str(root), env=env, capture_output=True, text=True)
    if sv_res.returncode == 0 or "E2007" not in (sv_res.stdout + sv_res.stderr):
        raise RuntimeError(f"expected E2007 for static var outside raw(Mem), got rc={sv_res.returncode}: {sv_res.stderr!r}")

    bad_pk = p1_dir / "bad_packed.fmx"
    bad_pk.write_text(
        "module bad_packed;\n@packed(1)\nstruct Bad { a: u8 }\n",
        encoding="utf-8",
    )
    pk_res = subprocess.run([str(stage1), "check", str(bad_pk)], cwd=str(root), env=env, capture_output=True, text=True)
    if pk_res.returncode == 0 or "E1006" not in (pk_res.stdout + pk_res.stderr):
        raise RuntimeError(f"expected E1006 for @packed(1), got rc={pk_res.returncode}: {pk_res.stderr!r}")

    print("[PASS] stage1 P1 bare-metal OS primitives (static var, extern static, @packed, @offset_of, @alignof) & --lib header fixes")


def verify_naked_global_asm_and_imm(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify #77 P1b + P2a: @naked, @global_asm, multiline \\\\ asm literals, and @asm 'i'/'N' immediates."""
    d = work / "naked_global_asm_imm"
    d.mkdir(parents=True, exist_ok=True)

    # 1. Positive check + freestanding C emit
    src_fmx = root / "bootstrap/stage1/tests/test_naked_global_asm_imm.fmx"
    run_cmd([str(stage1), "check", str(src_fmx)], cwd=root, env=env, expect_success=True)
    out_c = d / "test_naked_global_asm_imm.c"
    run_cmd(
        [str(stage1), "emit", "--profile=freestanding", str(src_fmx), str(out_c)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    emitted = out_c.read_text(encoding="utf-8")
    for expected in (
        "#define FMX_NAKED __attribute__((naked))",
        "FMX_NAKED void fmx_context_switch(",
        "FMX_MAYBE_UNUSED uint64_t* old_rsp",
        '__asm__ __volatile__("mov %rsp, (%rdi)\\nmov %rsi, %rsp\\nret");',
        '__asm__(".text\\n.globl fmx_gasm_nop_stub\\nfmx_gasm_nop_stub:\\nnop\\nret");',
        '__asm__(".text\\n.globl fmx_gasm_raw_stub\\nfmx_gasm_raw_stub:\\nret\\n");',
        '__asm__(".text\\n.globl fmx_gasm_comptime_stub\\nfmx_gasm_comptime_stub:\\nnop\\nret");',
        '"N"(128)',
        '"N"(33)',
        '"i"(19), "i"(4)',
        '"i"(3221225600)',
    ):
        if expected not in emitted:
            raise RuntimeError(f"Expected P1b/P2a lowering missing: {expected!r}")

    # 2. On x86_64 hosts, verify GCC -c compilation across C23 (-O2) and C99 (-O0)
    #    plus an end-to-end runtime execution test on POSIX x86_64.
    arch = platform.machine().lower()
    if arch in ("x86_64", "amd64"):
        obj_c23 = d / "test_p1b_c23.o"
        obj_c99 = d / "test_p1b_c99.o"
        run_cmd(
            [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-c", str(out_c), "-o", str(obj_c23)],
            cwd=root,
            env=env,
        )
        run_cmd(
            [cc, "-std=c99", "-O0", "-Wall", "-Wextra", "-Werror", "-c", str(out_c), "-o", str(obj_c99)],
            cwd=root,
            env=env,
        )
        if os.name != "nt":
            exec_fmx = d / "exec_p1b.fmx"
            exec_fmx.write_text(
                r"""module exec_p1b;

const BASE_IMM: i64 = 30;
const EXTRA_IMM: i64 = 12;

@global_asm(
    \\.text
    \\.globl fmx_gasm_ret_7
    \\fmx_gasm_ret_7:
    \\mov $7, %eax
    \\ret
);

extern "C" fn fmx_gasm_ret_7() -> i32;

@naked
export "C" fn fmx_naked_ret_35() -> i32 using (Asm) {
    raw(Asm) {
        @asm(
            \\mov $35, %eax
            \\ret
        );
    }
}

fn add_imm(x: i64) -> i64 using (Asm) {
    var acc: i64 = x;
    raw(Asm) {
        @asm(
            \\add %1, %0
            \\add %2, %0
            ,
            inout("+r", acc),
            in("i", BASE_IMM),
            in("i", EXTRA_IMM)
        );
    }
    return acc;
}

fn main() -> i32 using (FFI, Asm) {
    let a: i32 = fmx_gasm_ret_7();
    let b: i32 = fmx_naked_ret_35();
    if a + b != 42 {
        return 1;
    }
    if add_imm(100) != 142 {
        return 2;
    }
    @print("p1b_p2a_exec_passed");
    return 0;
}
""",
                encoding="utf-8",
            )
            exec_c = d / "exec_p1b.c"
            exec_bin = d / f"exec_p1b{exe_suffix}"
            run_cmd([str(stage1), "check", str(exec_fmx)], cwd=root, env=env, expect_success=True)
            run_cmd([str(stage1), "emit", str(exec_fmx), str(exec_c)], cwd=root, env=env, expect_success=True)
            run_cmd(
                [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(exec_c), "-o", str(exec_bin)],
                cwd=root,
                env=env,
            )
            exec_res = run_cmd([str(exec_bin)], cwd=root, env=env)
            if "p1b_p2a_exec_passed" not in exec_res.stdout:
                raise RuntimeError(f"exec_p1b unexpected stdout: {exec_res.stdout!r}")

    # 3. Negative `fermix1 check` diagnostics (including line-numbered checks)
    neg_cases: list[tuple[str, str, str]] = [
        (
            "bad_naked_no_using.fmx",
            "module bad1;\n@naked\nfn f() {\n    raw(Asm) { @asm(\"ret\"); }\n}\n",
            "E2007",
        ),
        (
            "bad_naked_local_var.fmx",
            "module bad2;\n@naked\nfn f() using (Asm) {\n    var x: i64 = 1;\n    raw(Asm) { @asm(\"ret\"); }\n}\n",
            "E1006",
        ),
        (
            "bad_naked_return.fmx",
            "module bad3;\n@naked\nfn f() -> i64 using (Asm) {\n    raw(Asm) { @asm(\"ret\"); }\n    return 0;\n}\n",
            "E1006",
        ),
        (
            "bad_naked_empty.fmx",
            "module bad4;\n@naked\nfn f() using (Asm) {\n}\n",
            "E1006",
        ),
        (
            "bad_naked_arg.fmx",
            "module bad5;\n@naked(1)\nfn f() using (Asm) {\n    raw(Asm) { @asm(\"ret\"); }\n}\n",
            "E1006",
        ),
        (
            "bad_naked_struct.fmx",
            "module bad6;\n@naked\nstruct S { x: u8 }\n",
            "E1006",
        ),
        (
            "bad_global_asm_in_fn.fmx",
            "module bad7;\nfn f() using (Asm) {\n    raw(Asm) { @global_asm(\"nop\"); }\n}\n",
            "E1006",
        ),
        (
            "bad_global_asm_operands.fmx",
            "module bad8;\n@global_asm(\"nop\", clobber(\"memory\"));\n",
            "E1006",
        ),
        (
            "bad_imm_runtime.fmx",
            "module bad9;\nfn f(x: u8) using (Asm) {\n    raw(Asm) { @asm(\"nop\", in(\"i\", x)); }\n}\n",
            "E1006",
        ),
        (
            "bad_imm_n_range.fmx",
            "module bad10;\nconst COM1: u16 = 0x3F8;\nfn f(v: u8) using (Asm) {\n    raw(Asm) { @asm(\"outb %0, %1\", in(\"a\", v), in(\"N\", COM1)); }\n}\n",
            "E3003",
        ),
        (
            "bad_imm_out.fmx",
            "module bad11;\nfn f() using (Asm) {\n    var x: i64 = 0;\n    raw(Asm) { @asm(\"nop\", out(\"i\", x)); }\n}\n",
            "E1006",
        ),
    ]
    for fname, body, expected_code in neg_cases:
        nf = d / fname
        nf.write_text(body, encoding="utf-8")
        res = subprocess.run([str(stage1), "check", str(nf)], cwd=str(root), env=env, capture_output=True, text=True)
        combined = res.stdout + res.stderr
        if res.returncode == 0 or expected_code not in combined:
            raise RuntimeError(f"{fname}: expected {expected_code}, got rc={res.returncode}: {combined!r}")
        if fname in ("bad_naked_local_var.fmx", "bad_naked_return.fmx") and "line " not in combined:
            raise RuntimeError(f"{fname}: expected line-numbered diagnostic, got: {combined!r}")

    print("[PASS] stage1 #77 P1b+P2a (@naked, @global_asm, multiline \\\\ asm literals, @asm 'i'/'N' immediates)")


def verify_issue83_p0_p1_contracts(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify #83 P0/P1 contracts: let _xxx FMX_MAYBE_UNUSED, E2002, export C resilient guard, --static, and type inference."""
    d = work / "issue83_contracts"
    d.mkdir(parents=True, exist_ok=True)

    # 1. P0-1: `let _xxx` / `var _xxx` emit `FMX_MAYBE_UNUSED` under `-Werror=unused-variable` (incl. `?` unwrap).
    p_under = d / "p0_underscore_unused.fmx"
    p_under.write_text(
        """module p0_underscore_unused;

fn may_fail(x: i64) -> i64 ! i32 {
    if x < 0 {
        fail 1;
    }
    return x + 1;
}

fn check_bindings(x: i64) -> i64 ! i32 {
    let _first: i64 = may_fail(x)?;
    var _second: i64 = 10;
    let _inferred = 99;
    return 42;
}

fn main() -> i32 {
    let r: i64 = check_bindings(5) catch _ => 0;
    if r == 42 {
        return 0;
    }
    return 1;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(p_under)], cwd=root, env=env)
    run_cmd([str(stage1), "run", "--no-cache", str(p_under)], cwd=root, env=env)

    # 2. P0-2: Unhandled fallible `T ! E` call must trigger `E2002` in `check`.
    p_e2002_bad = d / "p0_e2002_bad.fmx"
    p_e2002_bad.write_text(
        """module p0_e2002_bad;

fn inner(x: i64) -> i64 ! i32 {
    if x < 0 {
        fail 1;
    }
    return x;
}

fn outer(x: i64) -> i64 ! i32 {
    return inner(x);
}
""",
        encoding="utf-8",
    )
    r_e2002 = subprocess.run(
        [str(stage1), "check", str(p_e2002_bad)],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )
    out_e2002 = (r_e2002.stdout or "") + (r_e2002.stderr or "")
    if r_e2002.returncode == 0 or "E2002" not in out_e2002:
        raise RuntimeError(f"Expected E2002 diagnostic for unhandled fallible call, got rc={r_e2002.returncode}: {out_e2002!r}")

    # 3. P0-3: `export "C"` by-value `resilient struct` rejected with `E4001`; `inout` allowed.
    p_res_bad = d / "p0_resilient_bad.fmx"
    p_res_bad.write_text(
        """module p0_resilient_bad;

resilient struct OpaqueCfg {
    version: u64,
}

export "C" fn bad_by_val(cfg: OpaqueCfg) -> u64 {
    return cfg.version;
}
""",
        encoding="utf-8",
    )
    r_res = subprocess.run(
        [str(stage1), "check", str(p_res_bad)],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )
    out_res = (r_res.stdout or "") + (r_res.stderr or "")
    if r_res.returncode == 0 or "E4001" not in out_res or "resilient" not in out_res:
        raise RuntimeError(f"Expected E4001 resilient ABI diagnostic, got rc={r_res.returncode}: {out_res!r}")

    p_res_ok = d / "p0_resilient_ok.fmx"
    p_res_ok.write_text(
        """module p0_resilient_ok;

resilient struct OpaqueCfg {
    version: u64,
}

export "C" fn good_by_inout(inout cfg: OpaqueCfg) -> u64 {
    return cfg.version;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(p_res_ok)], cwd=root, env=env)

    # 4. P1-1: `fermix1 build --static` CLI flag + static ELF link on Linux.
    r_help = subprocess.run(
        [str(stage1), "help", "build"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    if "--static" not in (r_help.stdout or ""):
        raise RuntimeError("Expected --static option in `fermix1 help build` output")

    if sys.platform.startswith("linux"):
        p_stat = d / "p1_static_hello.fmx"
        p_stat.write_text(
            """module p1_static_hello;

fn main() -> i32 {
    return 0;
}
""",
            encoding="utf-8",
        )
        out_stat = d / f"p1_static_hello{exe_suffix}"
        run_cmd([str(stage1), "build", "--static", "--no-cache", str(p_stat), "-o", str(out_stat)], cwd=root, env=env)
        run_cmd([str(out_stat)], cwd=root, env=env)

    # 5. P1-2: Local `let i = 0`, closure parameter, and `@sat_*`/`@wrap_*`/`@checked_*` type inference.
    p_infer = d / "p1_type_infer.fmx"
    p_infer.write_text(
        """module p1_type_infer;

fn apply_i64(x: i64, f: fn(i64) -> i64) -> i64 {
    return f(x);
}

fn main() -> i32 {
    let i = 0;
    let a: u64 = 10;
    let b: u64 = 20;
    let s: u64 = @sat_add(a, b);
    let w: u64 = @wrap_add(a, b);
    var c: u64 = 0;
    let ok: bool = @checked_add(a, b, inout c);
    let r: i64 = apply_i64(5, fn(x) => x + 1);
    if i == 0 && s == 30 && w == 30 && ok && c == 30 && r == 6 {
        return 0;
    }
    return 1;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(p_infer)], cwd=root, env=env)
    run_cmd([str(stage1), "run", "--no-cache", str(p_infer)], cwd=root, env=env)

    print("[PASS] stage1 #83 P0/P1 contracts (let _xxx, E2002, export C resilient guard, --static, type inference)")




def verify_issue77_p2b_p3_primitives(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify #77 P2b/P3 primitives: errdefer, ms_abi/efiapi, @embed_bytes, @used/@weak/@link_name."""
    d = work / "issue77_p2b_p3"
    d.mkdir(parents=True, exist_ok=True)
    src_fmx = root / "bootstrap/stage1/tests/test_issue77_p2b_p3.fmx"

    # 1. Clean check
    run_cmd([str(stage1), "check", str(src_fmx)], cwd=root, env=env)

    # 2. Emit C23 and inspect emitted macros/attributes/static const uint8_t
    out_c23 = d / "test_issue77_p2b_p3.c"
    run_cmd([str(stage1), "emit", str(src_fmx), str(out_c23)], cwd=root, env=env)
    c_text = out_c23.read_text(encoding="utf-8")
    for expected in [
        "#define FMX_MS_ABI __attribute__((ms_abi))",
        "#define FMX_USED __attribute__((used))",
        "#define FMX_WEAK __attribute__((weak))",
        "#define FMX_LINK_NAME(sym) __asm__(sym)",
        "FMX_MS_ABI int64_t ms_abi_helper(",
        "FMX_MS_ABI int64_t ms_abi_exported(",
        "FMX_MS_ABI int64_t efi_entry_stub(",
        "FMX_USED const uint8_t EMBED_FIXTURE[] = { 70, 77, 88, 0, 222, 173, 190, 239 };",
        "FMX_WEAK int64_t weak_hook_fn(",
        'FMX_LINK_NAME("fmx_custom_linked_fn")',
        'FMX_LINK_NAME("fmx_custom_linked_var")',
    ]:
        if expected not in c_text:
            raise RuntimeError(f"#77 P2b/P3 emitted C missing expected snippet: {expected}")

    # 3. Compile & run C23 with -Wall -Wextra -Werror
    exe = d / f"test_issue77_p2b_p3{exe_suffix}"
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(out_c23), "-o", str(exe)], cwd=root, env=env)
    run_cmd([str(exe)], cwd=root, env=env)

    # 4. Verify linker symbols via nm if available
    nm_bin = shutil.which("nm")
    if nm_bin:
        nm_proc = subprocess.run([nm_bin, str(exe)], cwd=root, env=env, capture_output=True, text=True, check=True)
        nm_out = nm_proc.stdout
        for sym in ["fmx_custom_linked_fn", "fmx_custom_linked_var", "weak_hook_fn", "g_weak_counter", "EMBED_FIXTURE"]:
            if sym not in nm_out:
                raise RuntimeError(f"#77 P2b/P3 nm output missing symbol `{sym}`")

    # 5. Verify C99, C89, and freestanding compilation
    cstd_bin = d / "cstd_fixture.bin"
    cstd_bin.write_bytes(b"\xDE\xAD\xBE\xEF")
    cstd_fmx = d / "cstd_attrs.fmx"
    cstd_fmx.write_text(
        """module cstd_attrs;
@calling_conv("ms_abi")
fn ms_helper(a: i64, b: i64) -> i64 { return a + b; }
@calling_conv("ms_abi")
export "C" fn ms_export(x: i64) -> i64 { return x * 2; }
export "efiapi" fn efi_export(x: i64) -> i64 { return x + 1; }
extern "efiapi" fn efi_ext(x: i64) -> i64;
@used
const EMBED_CSTD: [u8] = @embed_bytes("cstd_fixture.bin");
@weak
fn weak_cstd_fn(x: i64) -> i64 { return x; }
@used
@link_name("fmx_cstd_sym")
fn linked_cstd_fn(x: i64) -> i64 { return ms_helper(x, weak_cstd_fn(x)) + (EMBED_CSTD[0] as i64); }
""",
        encoding="utf-8",
    )
    for c_std in ("c99", "c89"):
        out_std = d / f"test_issue77_{c_std}.c"
        run_cmd([str(stage1), "emit", f"--c-std={c_std}", str(cstd_fmx), str(out_std)], cwd=root, env=env)
        obj_std = d / f"test_issue77_{c_std}.o"
        run_cmd([cc, f"-std={c_std}", "-Wall", "-Wextra", "-Werror", "-c", str(out_std), "-o", str(obj_std)], cwd=root, env=env)

    out_fs = d / "test_issue77_fs.c"
    run_cmd([str(stage1), "emit", "--profile=freestanding", str(src_fmx), str(out_fs)], cwd=root, env=env)
    obj_fs = d / "test_issue77_fs.o"
    run_cmd([cc, "-std=c23", "-ffreestanding", "-Wall", "-Wextra", "-Werror", "-c", str(out_fs), "-o", str(obj_fs)], cwd=root, env=env)

    # 6. Verify `extern "efiapi" fn`, `@calling_conv("ms_abi") extern "C" fn`, and `@link_name` on extern fn
    ext_fmx = d / "ext_abi_link.fmx"
    ext_fmx.write_text(
        """module ext_abi_link;
@calling_conv("ms_abi")
extern "C" fn ext_ms_add(a: i64, b: i64) -> i64;
extern "efiapi" fn ext_efi_xor(a: i64, b: i64) -> i64;
@link_name("c_real_mul")
extern "C" fn fmx_mul_alias(a: i64, b: i64) -> i64;

fn main() -> i32 using (FFI) {
    if ext_ms_add(10, 32) != 42 { return 1; }
    if ext_efi_xor(0xAA, 0x55) != 0xFF { return 2; }
    if fmx_mul_alias(6, 7) != 42 { return 3; }
    return 0;
}
""",
        encoding="utf-8",
    )
    ext_c_helper = d / "ext_helper.c"
    ext_c_helper.write_text(
        """#include <stdint.h>
__attribute__((ms_abi)) int64_t ext_ms_add(int64_t a, int64_t b) { return a + b; }
__attribute__((ms_abi)) int64_t ext_efi_xor(int64_t a, int64_t b) { return a ^ b; }
int64_t c_real_mul(int64_t a, int64_t b) { return a * b; }
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(ext_fmx)], cwd=root, env=env)
    ext_out_c = d / "ext_abi_link.c"
    run_cmd([str(stage1), "emit", str(ext_fmx), str(ext_out_c)], cwd=root, env=env)
    ext_exe = d / f"ext_abi_link{exe_suffix}"
    run_cmd([cc, "-std=c23", "-Wall", "-Wextra", "-Werror", str(ext_out_c), str(ext_c_helper), "-o", str(ext_exe)], cwd=root, env=env)
    run_cmd([str(ext_exe)], cwd=root, env=env)

    # 7. Negative diagnostics (all must fail with line-numbered diagnostics)
    neg_cases = [
        ("neg_errdefer_nonfallible.fmx", "module n1;\nfn f() -> i64 {\n    errdefer { let x: i64 = 1; }\n    return 0;\n}\n", "E1006"),
        ("neg_unknown_cc.fmx", 'module n2;\n@calling_conv("bogus_abi")\nfn f() -> i64 { return 0; }\n', "E1006"),
        ("neg_embed_traversal.fmx", 'module n3;\nconst B: [u8] = @embed_bytes("../escape.bin");\nfn main() -> i32 { return 0; }\n', "E3004"),
        ("neg_embed_abs.fmx", 'module n4;\nconst B: [u8] = @embed_bytes("/etc/passwd");\nfn main() -> i32 { return 0; }\n', "E3004"),
        ("neg_embed_missing.fmx", 'module n5;\nconst B: [u8] = @embed_bytes("definitely_missing_77.bin");\nfn main() -> i32 { return 0; }\n', "E3004"),
        ("neg_used_args.fmx", "module n6;\n@used(1)\nfn f() -> i64 { return 0; }\n", "E1006"),
        ("neg_weak_args.fmx", "module n7;\n@weak(1)\nfn f() -> i64 { return 0; }\n", "E1006"),
        ("neg_link_name_empty.fmx", 'module n8;\n@link_name("")\nfn f() -> i64 { return 0; }\n', "E1006"),
    ]
    for fname, code, code_id in neg_cases:
        nf = d / fname
        nf.write_text(code, encoding="utf-8")
        proc = subprocess.run([str(stage1), "check", str(nf)], cwd=root, env=env, capture_output=True, text=True)
        out_all = proc.stdout + proc.stderr
        if proc.returncode == 0 or code_id not in out_all or "line " not in out_all:
            raise RuntimeError(f"Expected {code_id} line-numbered failure for {fname}, got rc={proc.returncode}: {out_all}")

    # Also verify emit-c rejects traversal and missing file
    for fname in ("neg_embed_traversal.fmx", "neg_embed_missing.fmx"):
        nf = d / fname
        proc = subprocess.run([str(stage1), "emit", str(nf), str(d / "should_fail.c")], cwd=root, env=env, capture_output=True, text=True)
        out_all = proc.stdout + proc.stderr
        if proc.returncode == 0 or "E3004" not in out_all:
            raise RuntimeError(f"Expected emit-c E3004 failure for {fname}, got rc={proc.returncode}: {out_all}")

    print("[PASS] stage1 #77 P2b/P3 primitives (errdefer, ms_abi/efiapi, @embed_bytes, @used/@weak/@link_name, 8 negative checks)")



def verify_issue89_ergonomics(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify #89 Stage-1 ergonomics: tagged enums (tuple/struct variants + E3005),
    range/slice/array for-loops with BCE proof propagation, struct shorthand, and tuples."""
    d = work / "issue89_ergonomics"
    d.mkdir(parents=True, exist_ok=True)
    src = root / "bootstrap/stage1/tests/test_issue89_ergonomics.fmx"

    # 1. Static check must pass cleanly
    run_cmd([str(stage1), "check", str(src)], cwd=root, env=env)

    # 2. Emit C23 and inspect tagged union, tuple typedefs, and BCE elimination
    out_c = d / "test_issue89_ergonomics.c"
    run_cmd([str(stage1), "emit", str(src), str(out_c)], cwd=root, env=env)
    c_text = out_c.read_text(encoding="utf-8")

    for snippet in (
        "enum Event_Tag",
        "enum Input_Tag",
        "struct { int32_t x; int32_t y; } Mouse;",
        "typedef struct FmxTuple_i64_i64",
        "typedef struct FmxTuple_i32_i32_bool",
    ):
        if snippet not in c_text:
            raise RuntimeError(f"Missing expected C23 construct `{snippet}` in {out_c}")

    # BCE trap-count audit: every proven for-loop function must emit 0 `fmx_idx_check` traps
    for fn_name in (
        "sum_slice_range_bce",
        "sum_slice_indexed_bce",
        "sum_slice_item_bce",
        "sum_array_inclusive_bce",
        "sum_array_indexed_bce",
    ):
        marker = f"{fn_name}("
        idx = c_text.find(marker)
        if idx < 0:
            raise RuntimeError(f"Could not locate `{fn_name}` in emitted C")
        # Find the function body `{ ... }` (skip prototype ending with `;`)
        semi = c_text.find(";", idx)
        brace = c_text.find("{", idx)
        while semi >= 0 and (brace < 0 or semi < brace):
            idx = c_text.find(marker, semi + 1)
            if idx < 0:
                raise RuntimeError(f"Could not locate definition of `{fn_name}` in emitted C")
            semi = c_text.find(";", idx)
            brace = c_text.find("{", idx)
        depth = 0
        end_pos = brace
        while end_pos < len(c_text):
            ch = c_text[end_pos]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    break
            end_pos += 1
        fn_body = c_text[brace : end_pos + 1]
        if "fmx_idx_check" in fn_body:
            raise RuntimeError(f"Expected 0 runtime bounds checks in `{fn_name}`, found fmx_idx_check:\n{fn_body}")

    # 3. Compile with strict C23 warnings + ASan/UBSan and execute
    exe = d / f"test_issue89_ergonomics{exe_suffix}"
    c_flags = [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror"]
    if os.name != "nt":
        c_flags += ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
    run_cmd(c_flags + [str(out_c), "-o", str(exe)], cwd=root, env=env)
    run_cmd([str(exe)], cwd=root, env=env)

    # 4. Negative diagnostics: E3005 non-exhaustive match on tagged enums + E1008 immutable tuple destructure
    neg_cases = [
        (
            "neg_e3005_missing_struct_variant.fmx",
            "module n1;\nenum Input { Mouse { x: i32, y: i32 }, Quit }\n"
            "fn f(inp: Input) -> i64 {\n    return match inp {\n        Input::Quit => 0,\n    };\n}\n",
            "E3005",
        ),
        (
            "neg_e3005_missing_unit_variant.fmx",
            "module n2;\nenum Input { Mouse { x: i32, y: i32 }, Quit }\n"
            "fn f(inp: Input) -> i64 {\n    return match inp {\n        Input::Mouse { x, y } => (x + y) as i64,\n    };\n}\n",
            "E3005",
        ),
        (
            "neg_e3005_missing_tuple_variant.fmx",
            "module n3;\nenum Event { Key(u32), Pair(i64, i64), None }\n"
            "fn f(ev: Event) -> i64 {\n    return match ev {\n        Event::Key(k) => k as i64,\n        Event::None => 0,\n    };\n}\n",
            "E3005",
        ),
        (
            "neg_e1008_tuple_let_mut.fmx",
            "module n4;\nfn f() -> i64 {\n    let (a, b) = (1, 2);\n    a = 3;\n    return a + b;\n}\n",
            "E1008",
        ),
    ]
    for fname, code, code_id in neg_cases:
        nf = d / fname
        nf.write_text(code, encoding="utf-8")
        proc = subprocess.run([str(stage1), "check", str(nf)], cwd=root, env=env, capture_output=True, text=True)
        out_all = proc.stdout + proc.stderr
        if proc.returncode == 0 or code_id not in out_all or "line " not in out_all:
            raise RuntimeError(f"Expected {code_id} line-numbered failure for {fname}, got rc={proc.returncode}: {out_all}")

    print("[PASS] stage1 #89 ergonomics (tagged enum struct/tuple match + E3005, for-loop BCE=0 traps, shorthand, tuples, ASan+UBSan)")


def verify_issue93_slice_bulk_bce(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify #93: safe bulk slice intrinsics (@copy_slice, @move_slice, @fill_slice)
    and dominated interval-guard BCE (runtime, OOB/overflow traps, BCE audit, freestanding C23/C99/C89, checker E1007/E1008)."""
    d = work / "issue93_slice_bulk_bce"
    d.mkdir(parents=True, exist_ok=True)
    src = root / "bootstrap/stage1/tests/test_issue93_slice_bulk_bce.fmx"

    # 1. Static check must pass cleanly
    run_cmd([str(stage1), "check", str(src)], cwd=root, env=env)

    # 2. Emit C23 and run BCE trap-count audit
    out_c = d / "test_issue93_slice_bulk_bce.c"
    run_cmd([str(stage1), "emit", str(src), str(out_c)], cwd=root, env=env)
    c_text = out_c.read_text(encoding="utf-8")

    for guarded_fn in (
        "sum_interval_if_bce",
        "sum_interval_comm_bce",
        "sum_interval_split_bce",
        "sum_interval_early_ret_bce",
        "sum_interval_early_break_bce",
        "sum_interval_while_bce",
    ):
        fn_body = _extract_c_fn_body(c_text, guarded_fn)
        if "fmx_idx_check" in fn_body:
            raise RuntimeError(
                f"Expected 0 runtime bounds checks in `{guarded_fn}`, found fmx_idx_check:\n{fn_body}"
            )

    for unguarded_fn in (
        "sum_interval_unguarded_keeps_check",
        "sum_interval_mutated_base_keeps_check",
        "sum_interval_mutated_n_keeps_check",
        "sum_interval_wrong_slice_keeps_check",
    ):
        fn_body = _extract_c_fn_body(c_text, unguarded_fn)
        if "fmx_idx_check" not in fn_body:
            raise RuntimeError(
                f"Expected >= 1 runtime bounds check in `{unguarded_fn}`, found none:\n{fn_body}"
            )

    # 3. Compile with strict C23 warnings + ASan/UBSan and execute positive runtime tests
    exe = d / f"test_issue93_slice_bulk_bce{exe_suffix}"
    c_flags = [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror"]
    if os.name != "nt":
        c_flags += ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
    run_cmd(c_flags + [str(out_c), "-o", str(exe)], cwd=root, env=env)
    run_cmd([str(exe)], cwd=root, env=env)

    # 4. Freestanding C23/C99/C89 compilation test + zero hosted libc headers
    fs_modes = [
        ("fs93_c23", ["--profile=freestanding", "--c-std=c23"], ["-std=c23", "-O2", "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("fs93_c99", ["--profile=freestanding", "--c-std=c99"], ["-std=c99", "-pedantic", "-O2", "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("fs93_c89", ["--profile=freestanding", "--c-std=c89"], ["-std=c89", "-pedantic", "-O2", "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror", "-c"]),
    ]
    for prefix, emit_flags, cc_flags in fs_modes:
        run_cmd([str(stage1), "emit", "--lib", *emit_flags, str(src), str(d / prefix)], cwd=root, env=env)
        fc_text = (d / f"{prefix}.c").read_text(encoding="utf-8")
        fh_text = (d / f"{prefix}.h").read_text(encoding="utf-8")
        for banned in ("<stdio.h>", "<stdlib.h>", "<string.h>", "fprintf", "abort"):
            if banned in fc_text or banned in fh_text:
                raise RuntimeError(f"Stage-1 {prefix} unexpectedly contains hosted libc ref `{banned}`")
        run_cmd([cc, *cc_flags, str(d / f"{prefix}.c"), "-o", str(d / f"{prefix}.o")], cwd=root, env=env)

    # 5. Runtime OOB & integer overflow trap test via FMX_TRAP override + setjmp/longjmp
    trap_c = d / "trap_test_issue93.c"
    trap_c.write_text(
        """#include <limits.h>
#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>

static jmp_buf g_trap_env;
static int g_last_trap_code = 0;

#define FMX_TRAP(code) do { g_last_trap_code = (int)(code); longjmp(g_trap_env, 1); } while (0)
#define main fermix_issue93_unused_main
#include "fs93_c89.c"
#undef main

int main(void) {
    uint8_t dst[8] = {0, 0, 0, 0, 0, 0, 0, 0};
    uint8_t src[8] = {1, 2, 3, 4, 5, 6, 7, 8};

    /* 1. @copy_slice OOB dst_off */
    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_copy_u8(dst, 8, 9, src, 8, 0, 1); return 1; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 2;

    /* 2. @copy_slice OOB length */
    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_copy_u8(dst, 8, 5, src, 8, 0, 4); return 3; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 4;

    /* 3. @copy_slice negative offset */
    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_copy_u8(dst, 8, -1, src, 8, 0, 2); return 5; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 6;

    /* 4. @copy_slice dst_off + len overflow (INT64_MAX) */
    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_copy_u8(dst, 8, 4, src, 8, 0, INT64_MAX); return 7; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 8;

    /* 5. @move_slice OOB + overflow */
    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_move_u8(dst, 8, 2, 4, 5); return 9; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 10;

    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_move_u8(dst, 8, INT64_MAX, 0, 1); return 11; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 12;

    /* 6. @fill_slice OOB + negative + overflow */
    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_fill_u8(dst, 8, 6, 3, 0xAAu); return 13; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 14;

    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_fill_u8(dst, 8, 0, -2, 0xAAu); return 15; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 16;

    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_fill_u8(dst, 8, 1, INT64_MAX, 0xAAu); return 17; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 18;

    return 0;
}
""",
        encoding="utf-8",
    )
    trap_bin = d / f"trap_test_issue93{exe_suffix}"
    run_cmd(
        [cc, "-std=c89", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", f"-I{d}", str(trap_c), "-o", str(trap_bin)],
        cwd=root,
        env=env,
    )
    run_cmd([str(trap_bin)], cwd=root, env=env)

    # 6. Negative checker diagnostics (E1007 arity / missing inout, E1008 read-only / immutable dst)
    neg_cases = [
        (
            "neg_e1007_copy_arity.fmx",
            "module n1;\nfn f(inout dst: [u8], src: [u8]) {\n    @copy_slice(inout dst, 0, src, 0);\n}\n",
            "E1007",
        ),
        (
            "neg_e1007_fill_arity.fmx",
            "module n2;\nfn f(inout dst: [u8]) {\n    @fill_slice(inout dst, 0, 4);\n}\n",
            "E1007",
        ),
        (
            "neg_e1007_missing_inout.fmx",
            "module n3;\nfn f(inout dst: [u8], src: [u8]) {\n    @copy_slice(dst, 0, src, 0, 4);\n}\n",
            "E1007",
        ),
        (
            "neg_e1007_fill_missing_inout.fmx",
            "module n4;\nfn f(inout dst: [u8]) {\n    @fill_slice(dst, 0, 4, 0);\n}\n",
            "E1007",
        ),
        (
            "neg_e1008_readonly_copy.fmx",
            "module n5;\nfn f(dst: [u8], src: [u8]) {\n    @copy_slice(inout dst, 0, src, 0, 4);\n}\n",
            "E1008",
        ),
        (
            "neg_e1008_readonly_move.fmx",
            "module n6;\nfn f(dst: [u8]) {\n    @move_slice(inout dst, 0, dst, 2, 4);\n}\n",
            "E1008",
        ),
        (
            "neg_e1008_readonly_fill.fmx",
            "module n7;\nfn f(dst: [u8]) {\n    @fill_slice(inout dst, 0, 4, 1);\n}\n",
            "E1008",
        ),
        (
            "neg_e1008_let_arr_fill.fmx",
            "module n8;\nfn f() {\n    let arr: [u8; 8] = zeroed();\n    @fill_slice(inout arr, 0, 4, 1);\n}\n",
            "E1008",
        ),
    ]
    for fname, code, code_id in neg_cases:
        nf = d / fname
        nf.write_text(code, encoding="utf-8")
        proc = subprocess.run([str(stage1), "check", str(nf)], cwd=root, env=env, capture_output=True, text=True)
        out_all = proc.stdout + proc.stderr
        if proc.returncode == 0 or code_id not in out_all or "line " not in out_all:
            raise RuntimeError(
                f"Expected {code_id} line-numbered failure for {fname}, got rc={proc.returncode}: {out_all}"
            )

    print(
        "[PASS] stage1 #93 bulk slice intrinsics (@copy_slice/@move_slice/@fill_slice + OOB/overflow traps + freestanding C23/C99/C89) & dominated interval BCE (0 traps guarded, >=1 unguarded/mutated)"
    )


def verify_issue85_fcore_resilient_ghost(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify #85: unified F-Core interval/BCE IR, resilient module ABI header, and ghost/observe erasure + JSON contracts."""
    out_dir = work / "issue85"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Unified F-Core Phase 2/3 BCE & emit-lean sharing interval/BCE records
    fcore_src = root / "bootstrap/stage1/tests/test_fcore_p2_p3_unified.fmx"
    fcore_ir = out_dir / "unified.fcore"
    fcore_c = out_dir / "unified.c"
    fcore_lean = out_dir / "unified.lean"
    run_cmd([str(stage1), "emit-core", str(fcore_src), str(fcore_ir)], cwd=root, env=env)
    ir_txt = fcore_ir.read_text(encoding="utf-8")
    for needle in (
        "intervals=",
        "contracts=",
        "; bce_proof[fn=sum_fixed_and_mask, kind=min_len, slice=buf, len=4",
        "; bce_proof[fn=sum_fixed_and_mask, kind=bitmask, base=idx, len=3",
        "; bce_proof[fn=sum_loop_and_interval, kind=idx_lt, slice=buf, base=i",
    ):
        if needle not in ir_txt:
            raise RuntimeError(f"Expected `{needle}` in #85 unified F-Core dump:\n{ir_txt}")

    run_cmd([str(stage1), "emit", str(fcore_src), str(fcore_c)], cwd=root, env=env)
    c_txt = fcore_c.read_text(encoding="utf-8")
    if c_txt.count("fmx_idx_check(") > 1:
        raise RuntimeError(f"Expected 0 runtime fmx_idx_check calls in unified BCE C23 output")
    fcore_bin = out_dir / f"unified{exe_suffix}"
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(fcore_c), "-o", str(fcore_bin)], cwd=root, env=env)
    run_cmd([str(fcore_bin)], cwd=root, env=env)

    run_cmd([str(stage1), "emit-lean", str(fcore_src), str(fcore_lean)], cwd=root, env=env)
    lean_txt = fcore_lean.read_text(encoding="utf-8")
    for needle in (
        "-- fcore_bce_proof: fn=sum_fixed_and_mask kind=min_len slice=buf len=4",
        "-- fcore_bce_proof: fn=sum_fixed_and_mask kind=bitmask base=idx len=3",
        "-- fcore_bce_proof: fn=sum_loop_and_interval kind=idx_lt slice=buf base=i",
    ):
        if needle not in lean_txt:
            raise RuntimeError(f"Expected unified `{needle}` in emit-lean output")

    # 2. Explicit Resilient Module ABI Header (`export module ... abi("1.0") resilient;`)
    res_src = root / "bootstrap/stage1/tests/test_resilient_module_abi.fmx"
    res_h = out_dir / "ledger.h"
    res_rs = out_dir / "ledger.rs"
    res_ir = out_dir / "ledger.fcore"
    run_cmd([str(stage1), "export-h", str(res_src), "-o", str(res_h)], cwd=root, env=env)
    h_txt = res_h.read_text(encoding="utf-8")
    for needle in (
        "FERMIX_VWT_MAGIC UINT32_C(0x464D5831)",
        "typedef struct fermix_vwt_t {",
        "typedef struct LedgerAccount LedgerAccount;",
        "typedef struct AuditEntry AuditEntry;",
        "typedef struct FixedPoint {",
    ):
        if needle not in h_txt:
            raise RuntimeError(f"Missing `{needle}` in resilient module C header:\n{h_txt}")
    if "secret_pin" in h_txt or "internal_hash" in h_txt:
        raise RuntimeError("Private fields of default-resilient structs leaked into public header")

    run_cmd([str(stage1), "bindgen-rust", str(res_src), "-o", str(res_rs)], cwd=root, env=env)
    rs_txt = res_rs.read_text(encoding="utf-8")
    if "pub struct LedgerAccount" not in rs_txt or "pub struct FixedPoint" not in rs_txt:
        raise RuntimeError("Resilient module bindgen-rust missing expected structs")

    run_cmd([str(stage1), "emit-core", str(res_src), str(res_ir)], cwd=root, env=env)
    if "abi_mode=resilient" not in res_ir.read_text(encoding="utf-8"):
        raise RuntimeError("Expected `abi_mode=resilient` in F-Core IR for resilient module")

    # Negative check: passing default-resilient struct by value across export "C" must fail with E4001
    res_bad = out_dir / "resilient_mod_bad.fmx"
    res_bad.write_text(
        'export module bad_mod abi("1.0") resilient;\n'
        'pub struct SecretBox { pub id: u64, internal: u32 }\n'
        'export "C" fn bad_by_val(b: SecretBox) -> u64 { return b.id; }\n',
        encoding="utf-8",
    )
    proc_e4001 = subprocess.run([str(stage1), "check", str(res_bad)], cwd=root, env=env, capture_output=True, text=True)
    if proc_e4001.returncode == 0 or "E4001" not in (proc_e4001.stdout + proc_e4001.stderr):
        raise RuntimeError(f"Expected E4001 for default-resilient struct by value, got rc={proc_e4001.returncode}")

    # 3. Ghost / Observe 0-byte C23 erasure, Lean 4 emission, E4002 purity guard, & `--json-contracts`
    ghost_src = root / "bootstrap/stage1/tests/test_ghost_observe_contracts.fmx"
    ghost_c = out_dir / "ghost.c"
    ghost_lean = out_dir / "ghost.lean"
    run_cmd([str(stage1), "emit", str(ghost_src), str(ghost_c)], cwd=root, env=env)
    gc_txt = ghost_c.read_text(encoding="utf-8")
    for forbidden in ("double_bound", "ghost_sentinel_var", "observe", "ghost"):
        if forbidden in gc_txt:
            raise RuntimeError(f"Ghost/observe symbol `{forbidden}` leaked into C23 output (violates 0-byte erasure)")

    run_cmd([str(stage1), "emit-lean", str(ghost_src), str(ghost_lean)], cwd=root, env=env)
    gl_txt = ghost_lean.read_text(encoding="utf-8")
    for needle in ("-- ghost fn (erased in C23): double_bound", "def double_bound", "-- ghost observe", "-- ghost assert"):
        if needle not in gl_txt:
            raise RuntimeError(f"Expected `{needle}` in emit-lean output for ghost/observe")

    # Structured JSON contracts (proven case)
    proc_ok = run_cmd([str(stage1), "check", "--json-contracts", str(ghost_src)], cwd=root, env=env)
    data_ok = json.loads(proc_ok.stdout)
    if data_ok.get("status") != "verified" or data_ok["summary"]["proven"] < 4 or data_ok["summary"]["errors"] != 0:
        raise RuntimeError(f"Unexpected verified JSON contracts output: {data_ok}")

    # Structured JSON contracts (counterexample witness case)
    cex_src = out_dir / "cex_contracts.fmx"
    cex_src.write_text(
        "module cex_contracts;\n"
        "fn needs_pos(x: i64, y: u8) -> i64 where static requires(x >= 10), static requires(y < 50) {\n"
        "    observe x > 100;\n"
        "    return x + (y as i64);\n"
        "}\n",
        encoding="utf-8",
    )
    proc_cex = run_cmd([str(stage1), "check", "--json-contracts", str(cex_src)], cwd=root, env=env)
    data_cex = json.loads(proc_cex.stdout)
    if data_cex.get("status") != "unverified" or data_cex["summary"]["unknown"] < 3:
        raise RuntimeError(f"Expected unverified JSON contracts with witnesses: {data_cex}")
    cex_list = [c.get("counterexample") for c in data_cex["contracts"]]
    if any(w is None or "var" not in w or "value" not in w for w in cex_list):
        raise RuntimeError(f"Missing concrete counterexample witnesses in JSON contracts: {data_cex}")

    # Negative check: ghost runtime mutation & FFI call must fail with E4002
    ghost_bad = out_dir / "ghost_bad.fmx"
    ghost_bad.write_text(
        'module ghost_bad;\n'
        'extern "C" fn puts(s: str) -> i32;\n'
        'ghost fn bad_ffi(x: i64) -> i64 { let _r: i32 = puts("x"); return x; }\n'
        'fn bad_mut(x: i64) -> i64 { var c: i64 = x; ghost { c = 1; } return c; }\n',
        encoding="utf-8",
    )
    proc_e4002 = subprocess.run([str(stage1), "check", str(ghost_bad)], cwd=root, env=env, capture_output=True, text=True)
    if proc_e4002.returncode == 0 or "E4002" not in (proc_e4002.stdout + proc_e4002.stderr):
        raise RuntimeError(f"Expected E4002 for ghost mutation/FFI call, got rc={proc_e4002.returncode}")

    print("[PASS] stage1 #85 unified F-Core BCE/Lean IR, resilient module ABI header, ghost/observe 0-byte erasure & JSON contract witnesses")


def verify_issue96_polish(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify #96: all 8 Stage-1 ergonomics, BCE, C23 codegen, and diagnostics polish items."""
    src = root / "bootstrap/stage1/tests/test_issue96_polish.fmx"
    # 1. Semantic check passes cleanly
    run_cmd([str(stage1), "check", str(src)], cwd=root, env=env, expect_success=True)

    # 2. Emit C23 and audit emitted code (Items 1, 2, 3, 4, 5)
    c_out = work / "test_issue96_polish.c"
    run_cmd([str(stage1), "emit", str(src), str(c_out)], cwd=root, env=env, expect_success=True)
    c_code = c_out.read_text(encoding="utf-8")

    # Item 1: 0-trap BCE audit for `for i in 0..MAX_ENTITIES` and `for i in 0..USIZE_SLOTS`
    for fn_name in ("init_world_const_bce", "fill_tags_usize_const"):
        idx = c_code.find(f" {fn_name}(")
        if idx < 0:
            raise RuntimeError(f"Expected `{fn_name}` in emitted C for #96")
        fn_end = c_code.find("\n}\n", idx)
        fn_body = c_code[idx:fn_end] if fn_end > idx else c_code[idx:]
        if "fmx_idx_check(" in fn_body:
            raise RuntimeError(
                f"Expected 0 fmx_idx_check calls in `{fn_name}` (const-bound BCE), got:\n{fn_body}"
            )

    # Item 2: `for (size_t i = 0; i < USIZE_SLOTS; i++)` and `for (size_t i = 0; i < n; i++)`
    if "for (size_t i = 0; i < USIZE_SLOTS; i++)" not in c_code:
        raise RuntimeError("Expected `for (size_t i = 0; i < USIZE_SLOTS; i++)` for #96 Item 2")
    if "for (size_t i = 0; i < n; i++)" not in c_code:
        raise RuntimeError("Expected `for (size_t i = 0; i < n; i++)` for #96 Item 2")

    # Item 4: `FMX_MAYBE_UNUSED` on `_`-prefixed closure parameters
    if "FMX_MAYBE_UNUSED int32_t _y" not in c_code or "FMX_MAYBE_UNUSED int32_t _ignored" not in c_code:
        raise RuntimeError("Expected `FMX_MAYBE_UNUSED` on `_`-prefixed closure parameters for #96 Item 4")

    # Item 5: Expression-position `if ... else ...` lowered to C ternary
    if " ? (" not in c_code or ") : (" not in c_code:
        raise RuntimeError("Expected C23 ternary expression for #96 Item 5")

    # Compile with strict GCC `-std=c23 -Wall -Wextra -Werror` (catches sign-compare & unused-parameter)
    exe_out = work / f"test_issue96_polish{exe_suffix}"
    run_cmd(
        [cc, "-std=c23", "-Wall", "-Wextra", "-Werror", "-O2", str(c_out), "-o", str(exe_out)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    run_cmd([str(exe_out)], cwd=root, env=env, expect_success=True)

    # Item 5 negative check: incomplete expression-position `if` without `else` rejected with E1006
    bad_if = work / "neg_issue96_bad_if_expr.fmx"
    bad_if.write_text(
        "module neg_issue96_bad_if_expr;\n"
        "fn f(x: i32) -> i32 {\n"
        "    let a: i32 = if x > 0 { 1 };\n"
        "    return a;\n"
        "}\n",
        encoding="utf-8",
    )
    bad_if_proc = run_cmd(
        [str(stage1), "check", "--format=json", str(bad_if)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if bad_if_proc.returncode == 0:
        raise RuntimeError("Expected non-zero exit for incomplete expression-position `if`")
    bad_if_items = json.loads(bad_if_proc.stdout)
    if not any(it.get("code") == "E1006" for it in bad_if_items):
        raise RuntimeError(f"Expected E1006 for incomplete if-expr, got: {bad_if_items!r}")

    # Items 6, 7, 8: JSON `severity` + `end_col`, E3005 missing variant names in `hint`, and text `^^^` caret
    bad_match = work / "neg_issue96_e3005.fmx"
    bad_match.write_text(
        "module neg_issue96_e3005;\n"
        "enum Mode { A, B, C }\n"
        "fn classify(m: Mode) -> i32 {\n"
        "    match m {\n"
        "        Mode.A => return 1,\n"
        "    }\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    jproc = run_cmd(
        [str(stage1), "check", "--format=json", str(bad_match)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if jproc.returncode == 0:
        raise RuntimeError("Expected non-zero exit for non-exhaustive match E3005 fixture")
    jitems = json.loads(jproc.stdout)
    e3005_items = [it for it in jitems if it.get("code") == "E3005"]
    if not e3005_items:
        raise RuntimeError(f"Expected E3005 in JSON diagnostics, got: {jitems!r}")
    e0 = e3005_items[0]
    if e0.get("severity") != "error":
        raise RuntimeError(f"Expected severity='error' in JSON diag, got: {e0!r}")
    if not isinstance(e0.get("end_col"), int) or e0["end_col"] <= e0["col"]:
        raise RuntimeError(f"Expected integer end_col > col in JSON diag, got: {e0!r}")
    # `match` starts at col 5, length 5 -> end_col == 10
    if e0["col"] != 5 or e0["end_col"] != 10:
        raise RuntimeError(f"Expected col=5, end_col=10 for `match`, got: {e0!r}")
    hint = e0.get("hint") or ""
    if "Mode.B" not in hint or "Mode.C" not in hint:
        raise RuntimeError(f"Expected missing variants Mode.B and Mode.C in E3005 hint, got: {hint!r}")
    if "^^^" in jproc.stdout:
        raise RuntimeError("JSON diagnostic output must remain compact without text caret snippet")

    # Item 8: Default text mode renders source line + `^^^^^` caret aligned to col..end_col
    txt_diag = work / "neg_issue96_e3005.diag"
    tproc = run_cmd(
        [str(stage1), "check", str(bad_match), str(txt_diag)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if tproc.returncode == 0:
        raise RuntimeError("Expected non-zero exit in text mode for E3005 fixture")
    ttext = txt_diag.read_text(encoding="utf-8") if txt_diag.is_file() else (tproc.stdout + tproc.stderr)
    if "4 |     match m {" not in ttext or "  |     ^^^^^" not in ttext:
        raise RuntimeError(f"Expected source snippet and `^^^^^` caret in text diag, got:\n{ttext}")
    if "hint: add missing arm(s): Mode.B, Mode.C (or wildcard _)" not in ttext:
        raise RuntimeError(f"Expected concrete E3005 hint in text diag, got:\n{ttext}")

    print("[PASS] stage1 #96 polish (const-bound BCE=0 traps, usize for-var, tri-state field/index infer, closure _param, if-expr, JSON severity/end_col, E3005 hint, text ^^^ caret)")


def verify_stage1_safety_diagnostics(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
) -> None:
    """Verify Stage-1 safety diagnostics E1001, E1004, E1009, E2005, E3001, E3002 (text + JSON)."""
    sdir = work / "stage1_safety_diags"
    sdir.mkdir(parents=True, exist_ok=True)

    neg_cases: tuple[tuple[str, str, str], ...] = (
        ("e1001_struct_bare_ref", "E1001", "module t;\nstruct Bad { r: &i64 }\n"),
        ("e1001_struct_inout_field", "E1001", "module t;\nstruct Bad { r: inout i64 }\n"),
        ("e1001_struct_nested_slice_ref", "E1001", "module t;\nstruct Bad { s: [&i64] }\n"),
        ("e1001_enum_payload_ref", "E1001", "module t;\nenum Bad { Ref(&i64), Empty }\n"),
        ("e1004_fn_return_inout_ty", "E1004", "module t;\nfn bad(inout x: i64) -> inout i64 { return x; }\n"),
        ("e1004_return_inout_borrow", "E1004", "module t;\nfn bad(var x: i64) -> i64 { return inout x; }\n"),
        ("e1004_let_inout_borrow", "E1004", "module t;\nfn bad(var x: i64) { let r = inout x; }\n"),
        ("e1004_assign_inout_borrow", "E1004", "module t;\nfn bad(var x: i64, var y: i64) { x = inout y; }\n"),
        ("e1004_sink_inout_param", "E1004", "module t;\nfn consume(sink v: i64) {}\nfn bad(inout x: i64) { consume(sink x); }\n"),
        (
            "e1004_subscript_projection_let",
            "E1004",
            "module t;\nstruct Boxed { v: i64 }\nsubscript slot(inout b: Boxed) -> inout i64 { yield inout b.v; }\nfn bad(var b: Boxed) { let r = slot(inout b); }\n",
        ),
        (
            "e1004_subscript_projection_return",
            "E1004",
            "module t;\nstruct Boxed { v: i64 }\nsubscript slot(inout b: Boxed) -> inout i64 { yield inout b.v; }\nfn bad(var b: Boxed) -> i64 { return slot(inout b); }\n",
        ),
        ("e1009_yield_outside_subscript", "E1009", "module t;\nfn bad(x: i64) -> i64 { yield x; }\n"),
        ("e1009_subscript_missing_yield", "E1009", "module t;\nsubscript bad(x: i64) -> i64 { let y: i64 = x + 1; }\n"),
        ("e1009_inout_subscript_plain_yield", "E1009", "module t;\nsubscript bad(inout x: i64) -> inout i64 { yield x; }\n"),
        ("e1009_immut_subscript_yield_inout", "E1009", "module t;\nsubscript bad(x: i64) -> i64 { yield inout x; }\n"),
        ("e2005_must_use_fn", "E2005", "module t;\n@must_use\nfn make_id() -> i64 { return 1; }\nfn bad() { make_id(); }\n"),
        ("e2005_must_use_struct_ret", "E2005", "module t;\n@must_use\nstruct Token { id: i64 }\nfn mint() -> Token { return Token.{ id: 1 }; }\nfn bad() { mint(); }\n"),
        ("e2005_must_use_struct_lit", "E2005", "module t;\n@must_use\nstruct Token { id: i64 }\nfn bad() { Token.{ id: 1 }; }\n"),
        ("e3001_read_uninit_buf", "E3001", "module t;\nfn bad() -> i64 {\n    var b: UninitBuf[i64, 4] = uninit_buf();\n    return buf_read(b, 0);\n}\n"),
        ("e3001_read_partial_unwritten_idx", "E3001", "module t;\nfn bad() -> i64 {\n    var b: UninitBuf[i64, 4] = uninit_buf();\n    buf_write(b, 0, 42);\n    return buf_read(b, 1);\n}\n"),
        ("e3001_index_uninit_buf", "E3001", "module t;\nfn bad() -> i64 {\n    var b: UninitBuf[i64, 4] = uninit_buf();\n    return b[0];\n}\n"),
        ("e3001_branch_partial_init", "E3001", "module t;\nfn bad(cond: bool) -> i64 {\n    var b: UninitBuf[i64, 2] = uninit_buf();\n    if cond { buf_fill(b, 1); }\n    return buf_read(b, 0);\n}\n"),
        ("e3002_freeze_uninit_buf", "E3002", "module t;\nfn bad() {\n    var b: UninitBuf[i64, 2] = uninit_buf();\n    let _s = buf_freeze(b);\n}\n"),
        ("e3002_freeze_partial_buf", "E3002", "module t;\nfn bad() {\n    var b: UninitBuf[i64, 2] = uninit_buf();\n    buf_write(b, 0, 10);\n    let _s = buf_freeze(b);\n}\n"),
    )

    for name, expected_code, code in neg_cases:
        nf = sdir / f"{name}.fmx"
        df = sdir / f"{name}.diag"
        nf.write_text(code, encoding="utf-8")

        tproc = run_cmd([str(stage1), "check", str(nf), str(df)], cwd=root, env=env, expect_success=False)
        if tproc.returncode == 0:
            raise RuntimeError(f"Expected non-zero exit in text mode for {name}")
        ttext = df.read_text(encoding="utf-8") if df.is_file() else (tproc.stdout + tproc.stderr)
        if expected_code not in ttext:
            raise RuntimeError(f"Expected {expected_code} in text diag for {name}, got:\n{ttext}")

        jproc = run_cmd([str(stage1), "check", "--format=json", str(nf)], cwd=root, env=env, expect_success=False)
        if jproc.returncode == 0:
            raise RuntimeError(f"Expected non-zero exit in JSON mode for {name}")
        arr = json.loads(jproc.stdout)
        matches = [d for d in arr if d.get("code") == expected_code]
        if not matches:
            raise RuntimeError(f"Expected {expected_code} in JSON diag for {name}, got: {arr!r}")
        d0 = matches[0]
        if d0.get("severity") != "error":
            raise RuntimeError(f"Expected severity=error for {name}, got: {d0!r}")
        if not isinstance(d0.get("end_col"), int) or d0["end_col"] <= d0.get("col", 0):
            raise RuntimeError(f"Expected end_col > col for {name}, got: {d0!r}")

    pos_cases: tuple[tuple[str, str], ...] = (
        ("pos_owned_struct_and_bitand_len", "module t;\nconst M: i64 = 7;\nstruct Good { data: [u8; M & 3], ptr: *i64 }\nenum Ok { Val(i64), Empty }\n"),
        ("pos_valid_subscripts", "module t;\nstruct Boxed { v: i64 }\nsubscript get(b: Boxed) -> i64 { yield b.v; }\nsubscript get_mut(inout b: Boxed) -> inout i64 { yield inout b.v; }\nfn ok(b: Boxed) -> i64 { let x: i64 = get(b); return x; }\n"),
        ("pos_must_use_consumed", "module t;\n@must_use\nfn make_id() -> i64 { return 1; }\nfn ok() -> i64 { let x: i64 = make_id(); return make_id() + x; }\n"),
        ("pos_uninit_buf_elementwise_init", "module t;\nfn ok() -> i64 {\n    var b: UninitBuf[i64, 2] = uninit_buf();\n    buf_write(b, 0, 10);\n    let a: i64 = buf_read(b, 0);\n    b[1] = 20;\n    let c: i64 = b[1];\n    let _s = buf_freeze(b);\n    return a + c;\n}\n"),
        ("pos_uninit_buf_both_branches_fill", "module t;\nfn ok(cond: bool) -> i64 {\n    var b: UninitBuf[i64, 2] = uninit_buf();\n    if cond { buf_fill(b, 1); } else { buf_fill(b, 2); }\n    let _s = buf_freeze(b);\n    return buf_read(b, 0);\n}\n"),
        ("pos_sink_inout_reinit_in_place", "module t;\nstruct Widget { id: i64 }\nfn destroy_in_place(inout w: Widget) {\n    let owned: Widget = sink w;\n    w = Widget.{ id: 0 };\n}\n"),
    )
    for name, code in pos_cases:
        pf = sdir / f"{name}.fmx"
        pf.write_text(code, encoding="utf-8")
        run_cmd([str(stage1), "check", str(pf)], cwd=root, env=env, expect_success=True)

    print(f"[PASS] stage1 safety diagnostics ({len(neg_cases)} negative text+JSON + {len(pos_cases)} positive cases for E1001/E1004/E1009/E2005/E3001/E3002)")



def verify_defer_stmt_builtins(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify single-stmt and block defer/errdefer with @print, @assert, locals, and control flow."""
    ddir = work / "defer_stmt_builtins"
    ddir.mkdir(parents=True, exist_ok=True)

    fmx_path = ddir / "defer_builtins.fmx"
    fmx_path.write_text(
        """module defer_builtins;

fn test_defer_lifo() {
    defer @print("single", 42);
    defer { @print("block", 42); }
    defer {
        let x: i64 = 40;
        if x > 0 {
            @print("compound", x + 2);
        }
    }
    defer @assert(true);
    defer { @assert(true); }
    @print("body", 1);
}

fn may_fail(should_fail: bool) -> i64 ! i32 {
    errdefer @print("err_single", 99);
    errdefer { @print("err_block", 88); }
    defer @assert(true);
    defer { @assert(true); }
    if should_fail {
        fail 7;
    }
    return 10;
}

fn main() -> i32 {
    test_defer_lifo();
    let ok_val: i64 = may_fail(false) catch -1;
    @print("ok_path", ok_val);
    let err_val: i64 = may_fail(true) catch -1;
    @print("err_path", err_val);
    return 0;
}
""",
        encoding="utf-8",
    )

    run_cmd([str(stage1), "check", str(fmx_path)], cwd=root, env=env, expect_success=True)

    c_path = ddir / "defer_builtins.c"
    bin_path = ddir / f"defer_builtins{exe_suffix}"
    run_cmd([str(stage1), str(fmx_path), str(c_path)], cwd=root, env=env, expect_success=True)

    c_text = c_path.read_text(encoding="utf-8")
    if "print(" in c_text.replace("fprintf(", "").replace("printf(", "").replace("__fmx_print_", ""):
        raise RuntimeError("Generated C still contains bare `print(` call from broken defer lowering")

    run_cmd(
        [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(c_path), "-o", str(bin_path)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    proc = run_cmd([str(bin_path)], cwd=root, env=env, expect_success=True)
    expected_lines = [
        "body = 1",
        "compound = 42",
        "block = 42",
        "single = 42",
        "ok_path = 10",
        "err_block = 88",
        "err_single = 99",
        "err_path = -1",
    ]
    actual_lines = [ln.strip() for ln in proc.stdout.strip().splitlines() if ln.strip()]
    if actual_lines != expected_lines:
        raise RuntimeError(
            f"Unexpected defer/errdefer output:\n  expected: {expected_lines!r}\n  actual:   {actual_lines!r}"
        )

    # Also verify a failing `defer @assert(false);` actually traps at runtime.
    trap_fmx = ddir / "defer_assert_trap.fmx"
    trap_fmx.write_text(
        """module defer_assert_trap;

fn main() -> i32 {
    defer @assert(false);
    return 0;
}
""",
        encoding="utf-8",
    )
    trap_c = ddir / "defer_assert_trap.c"
    trap_bin = ddir / f"defer_assert_trap{exe_suffix}"
    run_cmd([str(stage1), str(trap_fmx), str(trap_c)], cwd=root, env=env, expect_success=True)
    run_cmd(
        [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(trap_c), "-o", str(trap_bin)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    trap_proc = run_cmd([str(trap_bin)], cwd=root, env=env, expect_success=False)
    if trap_proc.returncode == 0:
        raise RuntimeError("Expected `defer @assert(false);` to trap with non-zero exit code")

    print("[PASS] defer/errdefer statement-builtin & compound-block lowering (LIFO @print, @assert, let/if, ok/err paths)")



def _tv_collect_ops(node: dict) -> set[str]:
    ops: set[str] = set()
    op = node.get("op")
    if isinstance(op, str):
        ops.add(op)
    for key in ("s1", "s2", "body", "tBranch", "fBranch", "t", "e"):
        child = node.get(key)
        if isinstance(child, dict):
            ops.update(_tv_collect_ops(child))
    return ops


def verify_emit_tv_witness(stage1: Path, root: Path, work: Path, env: dict[str, str]) -> None:
    """Verify `fermix1 emit-tv` emits valid `fmx-tv-v1` JSON with defer-free lowered Core IR."""
    tv_dir = work / "emit_tv_reg"
    tv_dir.mkdir(parents=True, exist_ok=True)
    fmx_path = tv_dir / "tv_sample.fmx"
    json_path = tv_dir / "tv_sample.json"
    fmx_path.write_text(
        """module tv_sample;
fn main() -> i32 {
    defer @print(42);
    errdefer @print(99);
    @print(1);
    return 0;
}
""",
        encoding="utf-8",
    )

    run_cmd([str(stage1), "emit-tv", str(fmx_path), str(json_path)], cwd=root, env=env, expect_success=True)
    witness = json.loads(json_path.read_text(encoding="utf-8"))
    if witness.get("schema") != "fmx-tv-v1":
        raise RuntimeError(f"emit-tv schema mismatch: {witness.get('schema')!r}")
    if witness.get("name") != "main":
        raise RuntimeError(f"emit-tv function name mismatch: {witness.get('name')!r}")

    surf_ops = _tv_collect_ops(witness["surface"])
    low_ops = _tv_collect_ops(witness["lowered"])
    if "defer" not in surf_ops or "errdefer" not in surf_ops or "builtinPrint" not in surf_ops:
        raise RuntimeError(f"emit-tv surface IR missing expected ops: {sorted(surf_ops)}")
    forbidden = low_ops & {"defer", "errdefer", "block"}
    if forbidden:
        raise RuntimeError(f"emit-tv lowered IR is not defer-free: {sorted(forbidden)}")
    if "builtinPrint" not in low_ops or "retOk" not in low_ops:
        raise RuntimeError(f"emit-tv lowered IR missing builtinPrint/retOk: {sorted(low_ops)}")

    # Also verify stdout mode when <output.json> is omitted
    stdout_proc = run_cmd([str(stage1), "emit-tv", str(fmx_path)], cwd=root, env=env, expect_success=True)
    stdout_witness = json.loads(stdout_proc.stdout)
    if stdout_witness != witness:
        raise RuntimeError("emit-tv stdout witness differs from file-output witness")

    # Verify `--mode=drop` (`fmx-tv-v2`)
    drop_fmx = tv_dir / "tv_drop.fmx"
    drop_json = tv_dir / "tv_drop.json"
    drop_fmx.write_text(
        """module tv_drop;
fn main() -> i32 {
    var x: i64 = 10;
    var y: i64 = 20;
    if true {
        sink x;
    } else {
        sink y;
    }
    x = 30;
    return 0;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit-tv", "--mode=drop", str(drop_fmx), str(drop_json)], cwd=root, env=env, expect_success=True)
    drop_w = json.loads(drop_json.read_text(encoding="utf-8"))
    if drop_w.get("schema") != "fmx-tv-v2" or drop_w.get("kind") != "drop" or drop_w.get("name") != "main":
        raise RuntimeError(f"emit-tv --mode=drop header mismatch: {drop_w}")
    drop_surf_ops = _tv_collect_ops(drop_w["surface"])
    drop_low_ops = _tv_collect_ops(drop_w["lowered"])
    if not {"varDecl", "sinkMove", "overwrite", "branch"}.issubset(drop_surf_ops):
        raise RuntimeError(f"emit-tv --mode=drop surface missing ops: {sorted(drop_surf_ops)}")
    if not {"flagSet", "flagClear", "ifFlagDrop", "branch"}.issubset(drop_low_ops):
        raise RuntimeError(f"emit-tv --mode=drop lowered missing ops: {sorted(drop_low_ops)}")
    if drop_low_ops & {"varDecl", "sinkMove", "overwrite"}:
        raise RuntimeError(f"emit-tv --mode=drop lowered leaked surface ops: {sorted(drop_low_ops)}")

    # Verify `--mode=bce` (`fmx-tv-v2`)
    bce_fmx = tv_dir / "tv_bce.fmx"
    bce_json = tv_dir / "tv_bce.json"
    bce_fmx.write_text(
        """module tv_bce;
fn main() -> i32 {
    let arr: [i64; 8] = [0; 8];
    let bound: i64 = 5;
    let len: i64 = 8;
    if bound <= len {
        for i in 0..bound {
            let v: i64 = arr[i];
        }
    }
    let ok_v: i64 = arr[3];
    let oob_v: i64 = arr[9];
    return 0;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit-tv", "--mode=bce", str(bce_fmx), str(bce_json)], cwd=root, env=env, expect_success=True)
    bce_w = json.loads(bce_json.read_text(encoding="utf-8"))
    if bce_w.get("schema") != "fmx-tv-v2" or bce_w.get("kind") != "bce" or bce_w.get("name") != "main":
        raise RuntimeError(f"emit-tv --mode=bce header mismatch: {bce_w}")
    bce_surf_ops = _tv_collect_ops(bce_w["surface"])
    bce_low_ops = _tv_collect_ops(bce_w["lowered"])
    if not {"guardedLoop", "checkedIdx"}.issubset(bce_surf_ops):
        raise RuntimeError(f"emit-tv --mode=bce surface missing ops: {sorted(bce_surf_ops)}")
    if not {"guardedUncheckedLoop", "uncheckedIdx", "checkedIdx"}.issubset(bce_low_ops):
        raise RuntimeError(f"emit-tv --mode=bce lowered missing ops: {sorted(bce_low_ops)}")
    if "guardedLoop" in bce_low_ops:
        raise RuntimeError("emit-tv --mode=bce lowered leaked surface-only guardedLoop")

    # Verify `--mode=cfg` (`fmx-tv-v3`, F3) on stress/18_hir_cfg_dataflow.fmx & G6 UninitBuf fixture
    cfg_18_json = tv_dir / "tv_cfg_18.json"
    run_cmd(
        [str(stage1), "emit-tv", "--mode=cfg", str(root / "tests" / "stress" / "18_hir_cfg_dataflow.fmx"), str(cfg_18_json)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    cfg_18 = json.loads(cfg_18_json.read_text(encoding="utf-8"))
    if cfg_18.get("schema") != "fmx-tv-v3" or cfg_18.get("kind") != "cfg":
        raise RuntimeError(f"emit-tv --mode=cfg header mismatch: {cfg_18.get('schema')!r}/{cfg_18.get('kind')!r}")
    cfg_fns = {fn["name"]: fn for fn in cfg_18.get("functions", [])}
    for req_fn in ("early_return_sink_ok", "branch_reinit_ok", "match_early_return_sink_ok", "loop_reinit_ok", "loop_break_after_sink_ok"):
        if req_fn not in cfg_fns:
            raise RuntimeError(f"emit-tv --mode=cfg missing function {req_fn!r}")

    def _verify_v3_cfg(w: dict) -> None:
        valid_terms = {"jump", "branch", "switch", "return", "break", "continue", "unreachable"}
        init_rank = {0: 0, 3: 1, 2: 2, 1: 3}
        for fn in w["functions"]:
            syms = fn["symbols"]
            blks = {b["id"]: b for b in fn["blocks"]}
            for b in fn["blocks"]:
                if b["terminator"] not in valid_terms:
                    raise RuntimeError(f"emit-tv --mode=cfg invalid terminator: {b}")
                if b["reachable"]:
                    mv = list(b["moveIn"])
                    ini = list(b["initIn"])
                    for op in b["ops"]:
                        ok, sid = op["op"], op["sym"]
                        if ok == "decl":
                            mv[sid] = 1
                            ini[sid] = 1 if (syms[sid]["isUninitBuf"] and syms[sid]["bufLen"] > 0) else 3
                        elif ok == "move":
                            if (mv[sid] & 2) == 0:
                                mv[sid] = 2
                        elif ok == "assign":
                            mv[sid] = 1
                        elif ok == "buf_fill":
                            ini[sid] = 3
                    if mv != b["moveOut"] or ini != b["initOut"]:
                        raise RuntimeError(f"emit-tv --mode=cfg block step mismatch in {fn['name']} bb {b['id']}")
                    for succ in b["succs"]:
                        sb = blks[succ]
                        if not sb["reachable"]:
                            raise RuntimeError(f"emit-tv --mode=cfg live edge to unreachable bb {succ}")
                        for i in range(len(syms)):
                            if (b["moveOut"][i] | sb["moveIn"][i]) != sb["moveIn"][i]:
                                raise RuntimeError(f"emit-tv --mode=cfg move edge violation {fn['name']} {b['id']}->{succ}")
                            if init_rank[b["initOut"][i]] > init_rank[sb["initIn"][i]]:
                                raise RuntimeError(f"emit-tv --mode=cfg init edge violation {fn['name']} {b['id']}->{succ}")
                else:
                    if any(b["moveIn"]) or any(b["moveOut"]) or any(b["initIn"]) or any(b["initOut"]):
                        raise RuntimeError(f"emit-tv --mode=cfg non-zero state in unreachable bb {b['id']}")

    _verify_v3_cfg(cfg_18)

    # Also verify `--mode=cfg` on a G6 UninitBuf early-return fixture
    cfg_buf_fmx = tv_dir / "tv_cfg_buf.fmx"
    cfg_buf_json = tv_dir / "tv_cfg_buf.json"
    cfg_buf_fmx.write_text(
        """module tv_cfg_buf;
fn ok(cond: bool) -> i64 {
    var b: UninitBuf[i64, 2] = uninit_buf();
    if cond {
        return 0;
    } else {
        buf_fill(b, 7);
    }
    let _s = buf_freeze(b);
    return buf_read(b, 0);
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit-tv", "--mode=cfg", str(cfg_buf_fmx), str(cfg_buf_json)], cwd=root, env=env, expect_success=True)
    cfg_buf = json.loads(cfg_buf_json.read_text(encoding="utf-8"))
    _verify_v3_cfg(cfg_buf)
    buf_syms = [s for s in cfg_buf["functions"][0]["symbols"] if s["isUninitBuf"]]
    if len(buf_syms) != 1 or buf_syms[0]["bufLen"] != 2:
        raise RuntimeError(f"emit-tv --mode=cfg UninitBuf symbol metadata mismatch: {buf_syms}")

    # Verify `--mode=core-ir` (`fmx-tv-v3`, F1) covering match_enum, try_catch, closure_env, monomorph
    core_ir_fmx = tv_dir / "tv_core_ir.fmx"
    core_ir_json = tv_dir / "tv_core_ir.json"
    core_ir_fmx.write_text(
        """module tv_core_ir;
enum Opt {
    None,
    Some(i64),
}
fn id[T](x: T) -> T {
    return x;
}
fn may_fail(v: i64) -> i64!i32 {
    if v < 0 {
        fail 1;
    }
    return v + 1;
}
fn apply_fn(f: fn(i64) -> i64, x: i64) -> i64 {
    return f(x);
}
fn demo(opt: Opt, v: i64) -> i64!i32 {
    errdefer @print(99);
    let base: i64 = match opt {
        Opt.None => 0,
        Opt.Some(n) => n,
    };
    let caught: i64 = may_fail(v) catch 0;
    let prop: i64 = may_fail(caught)?;
    let offset: i64 = 10;
    let bumped: i64 = apply_fn(fn(a: i64) -> i64 { return a + offset; }, prop);
    let kept: i64 = id.[i64](base + bumped);
    return kept;
}
fn main() -> i32 {
    let r: i64 = demo(Opt.Some(5), 3) catch 0;
    @assert(r == 20);
    return 0;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit-tv", "--mode=core-ir", str(core_ir_fmx), str(core_ir_json)], cwd=root, env=env, expect_success=True)
    core_w = json.loads(core_ir_json.read_text(encoding="utf-8"))
    if core_w.get("schema") != "fmx-tv-v3" or core_w.get("kind") != "core-ir":
        raise RuntimeError(f"emit-tv --mode=core-ir header mismatch: {core_w.get('schema')!r}/{core_w.get('kind')!r}")
    core_by_mangled = {fn["mangledName"]: fn for fn in core_w.get("functions", [])}
    if "demo" not in core_by_mangled or "id__i64" not in core_by_mangled:
        raise RuntimeError(f"emit-tv --mode=core-ir missing expected functions: {sorted(core_by_mangled)}")
    demo_steps = {s["pass"]: s for s in core_by_mangled["demo"]["loweringSteps"]}
    if not {"match_enum", "try_catch", "closure_env", "monomorph"}.issubset(demo_steps):
        raise RuntimeError(f"emit-tv --mode=core-ir demo missing lowering passes: {sorted(demo_steps)}")
    if not demo_steps["match_enum"]["exhaustive"] or demo_steps["match_enum"]["variantCount"] != 2:
        raise RuntimeError(f"emit-tv --mode=core-ir match_enum mismatch: {demo_steps['match_enum']}")
    if demo_steps["closure_env"]["escaping"] or demo_steps["closure_env"]["capturedSyms"] != ["offset"]:
        raise RuntimeError(f"emit-tv --mode=core-ir closure_env mismatch: {demo_steps['closure_env']}")
    if demo_steps["monomorph"]["instanceName"] != "id__i64" or not core_by_mangled["id__i64"]["isGenericInstance"]:
        raise RuntimeError(f"emit-tv --mode=core-ir monomorph mismatch: {demo_steps['monomorph']}")

    # Verify `--mode=c23-refinement` (`fmx-tv-v3`, F2) structurally + negative mutations
    c23_fmx = tv_dir / "tv_c23_refinement.fmx"
    c23_json = tv_dir / "tv_c23_refinement.json"
    c23_fmx.write_text(
        """module tv_c23_refinement;
fn sum_and_load(buf: Slice[u8], a: i64, b: i64) -> i64 {
    let x: i64 = a + b;
    let y: u16 = @load_u16_le(buf, 0);
    let z: u8 = buf[0];
    return x + (y as i64) + (z as i64);
}
fn main() -> i32 {
    var arr: [u8; 16] = [0; 16];
    var dst: [u8; 16] = [0; 16];
    @copy_8(inout dst, 0, arr, 0);
    let r: i64 = sum_and_load(arr, 10, 20);
    @assert(r == 30);
    return 0;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit-tv", "--mode=c23-refinement", str(c23_fmx), str(c23_json)], cwd=root, env=env, expect_success=True)
    c23_w = json.loads(c23_json.read_text(encoding="utf-8"))

    def _verify_v3_c23(w: dict) -> None:
        if w.get("schema") != "fmx-tv-v3" or w.get("kind") != "c23-refinement":
            raise RuntimeError(f"emit-tv --mode=c23-refinement header mismatch: {w.get('schema')!r}/{w.get('kind')!r}")
        flags = w.get("compilerFlags", [])
        if "-std=c23" not in flags or "-fwrapv" not in flags:
            raise RuntimeError(f"emit-tv --mode=c23-refinement missing required compilerFlags: {flags!r}")
        fns = w.get("functions", [])
        if not fns:
            raise RuntimeError("emit-tv --mode=c23-refinement missing functions")
        for fn in fns:
            if fn.get("wrapvEnabled") is not True:
                raise RuntimeError(f"emit-tv --mode=c23-refinement wrapvEnabled != true in {fn.get('name')}")
            for k in ("rawUnalignedDerefCount", "signedOverflowUbCount", "uninitReadCount", "danglingEscapeCount"):
                if fn.get(k) != 0:
                    raise RuntimeError(f"emit-tv --mode=c23-refinement {k} != 0 in {fn.get('name')}")
            slots = {}
            for sf in fn.get("stackFrames", []):
                if sf.get("sizeBytes", 0) <= 0 or sf.get("alignBytes") not in (1, 2, 4, 8, 16):
                    raise RuntimeError(f"emit-tv --mode=c23-refinement invalid stackFrame: {sf}")
                if sf.get("initBeforeRead") is not True or sf.get("escapesFrame") is not False:
                    raise RuntimeError(f"emit-tv --mode=c23-refinement unsafe stackFrame: {sf}")
                slots[sf["slot"]] = sf
            for op in fn.get("ops", []):
                okind = op.get("kind")
                if okind == "arith_wrapv":
                    if op.get("signedWrapDefined") is not True or not op.get("coreOp") or not op.get("c23Expr"):
                        raise RuntimeError(f"emit-tv --mode=c23-refinement invalid arith_wrapv: {op}")
                elif okind == "memcpy_fixed":
                    if op.get("widthBytes") not in (2, 4, 8, 16) or op.get("alignedRequired") is not False or op.get("boundsGuarded") is not True or op.get("nonOverlapping") is not True:
                        raise RuntimeError(f"emit-tv --mode=c23-refinement invalid memcpy_fixed: {op}")
                elif okind == "bounds_access":
                    if op.get("checkedOrElided") is not True or op.get("oobTraps") is not True:
                        raise RuntimeError(f"emit-tv --mode=c23-refinement invalid bounds_access: {op}")
                elif okind == "stack_read":
                    if op.get("slot") not in slots or op.get("initialized") is not True:
                        raise RuntimeError(f"emit-tv --mode=c23-refinement invalid stack_read: {op}")
                else:
                    raise RuntimeError(f"emit-tv --mode=c23-refinement unknown op kind: {op}")

    _verify_v3_c23(c23_w)
    c23_by_name = {fn["name"]: fn for fn in c23_w["functions"]}
    if "sum_and_load" not in c23_by_name or "main" not in c23_by_name:
        raise RuntimeError(f"emit-tv --mode=c23-refinement missing expected functions: {sorted(c23_by_name)}")
    sal_ops = {op["kind"] for op in c23_by_name["sum_and_load"]["ops"]}
    if not {"arith_wrapv", "memcpy_fixed", "bounds_access", "stack_read"}.issubset(sal_ops):
        raise RuntimeError(f"emit-tv --mode=c23-refinement sum_and_load missing ops: {sorted(sal_ops)}")

    # Negative mutations on c23-refinement witness must be rejected
    import copy as _copy
    neg_c23_1 = _copy.deepcopy(c23_w)
    neg_c23_1["compilerFlags"].remove("-fwrapv")
    neg_c23_2 = _copy.deepcopy(c23_w)
    neg_c23_2["functions"][0]["rawUnalignedDerefCount"] = 1
    neg_c23_3 = _copy.deepcopy(c23_w)
    neg_c23_3["functions"][0]["stackFrames"][0]["escapesFrame"] = True
    for idx_n, neg_w in enumerate((neg_c23_1, neg_c23_2, neg_c23_3), 1):
        try:
            _verify_v3_c23(neg_w)
        except RuntimeError:
            pass
        else:
            raise RuntimeError(f"emit-tv --mode=c23-refinement negative mutation #{idx_n} unexpectedly passed")

    # Verify unknown mode rejected
    bad_mode = run_cmd([str(stage1), "emit-tv", "--mode=bogus", str(fmx_path)], cwd=root, env=env, expect_success=False)
    if bad_mode.returncode != 2:
        raise RuntimeError(f"emit-tv --mode=bogus expected rc=2, got {bad_mode.returncode}")

    # Regression check: legacy raw-token `emit_simple_stmt_inline` bypass must stay retired
    stage1_src_dir = root / "bootstrap" / "stage1" / "src"
    for fmx_src in sorted(stage1_src_dir.glob("*.fmx")):
        if "emit_simple_stmt_inline" in fmx_src.read_text(encoding="utf-8"):
            raise RuntimeError(f"retired emit_simple_stmt_inline bypass reappeared in {fmx_src.name}")

    print("[PASS] emit-tv fmx-tv-v1/v2/v3 (defer/drop/bce/cfg/core-ir/c23-refinement) JSON witness emission & retired token bypass guard")


def verify_hir_cfg_g6(stage1: Path, root: Path, work: Path, env: dict[str, str]) -> None:
    """Verify Issue #34 G6: Stage-1 Typed HIR + Explicit CFG Worklist Dataflow (positive + negative)."""
    g6_dir = work / "hir_cfg_g6"
    g6_dir.mkdir(parents=True, exist_ok=True)

    pos_cases = (
        (
            "g6_pos_early_return_sink",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn ok(cond: bool) -> i64 { let x: G = G.{ id: 7 }; if cond { eat(sink x); return 1; } return x.id; }\n",
        ),
        (
            "g6_pos_loop_reinit",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn ok() -> i64 { var x: G = G.{ id: 1 }; var i: i64 = 0; while i < 3 { eat(sink x); x = G.{ id: i + 2 }; i += 1; } return x.id; }\n",
        ),
        (
            "g6_pos_loop_break_after_sink",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn ok() { var x: G = G.{ id: 1 }; var i: i64 = 0; while i < 3 { eat(sink x); break; } }\n",
        ),
        (
            "g6_pos_uninit_buf_early_return",
            "module t; fn ok(cond: bool) -> i64 { var b: UninitBuf[i64, 2] = uninit_buf(); "
            "if cond { return 0; } else { buf_fill(b, 7); } let _s = buf_freeze(b); return buf_read(b, 0); }\n",
        ),
        (
            "g6_pos_uninit_buf_both_elem_write",
            "module t; fn ok(cond: bool) -> i64 { var b: UninitBuf[i64, 2] = uninit_buf(); "
            "if cond { buf_write(b, 0, 1); } else { buf_write(b, 0, 2); } return buf_read(b, 0); }\n",
        ),
        (
            "g6_pos_lexical_shadow_sink",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn ok() -> i64 { let x: G = G.{ id: 1 }; { let x: G = G.{ id: 2 }; eat(sink x); } return x.id; }\n",
        ),
        (
            "g6_pos_match_early_return_sink",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn ok(flag: bool) -> i64 { let x: G = G.{ id: 5 }; match flag { true => { eat(sink x); return 0; } false => {} } return x.id; }\n",
        ),
    )

    for name, code in pos_cases:
        fmx = g6_dir / f"{name}.fmx"
        diag = g6_dir / f"{name}.diag"
        fmx.write_text(code, encoding="utf-8")
        proc = run_cmd([str(stage1), "check", str(fmx), str(diag)], cwd=root, env=env, expect_success=False)
        if proc.returncode != 0:
            diag_txt = diag.read_text(encoding="utf-8") if diag.is_file() else ""
            raise RuntimeError(f"G6 positive case `{name}` unexpectedly failed:\n{diag_txt}")

    neg_cases = (
        (
            "g6_neg_if_branch_join_sink",
            "E1002",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn bad(cond: bool) -> i64 { let x: G = G.{ id: 7 }; if cond { eat(sink x); } return x.id; }\n",
        ),
        (
            "g6_neg_match_arm_join_sink",
            "E1002",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn bad(flag: bool) -> i64 { let x: G = G.{ id: 5 }; match flag { true => { eat(sink x); } false => {} } return x.id; }\n",
        ),
        (
            "g6_neg_loop_continue_sink",
            "E1002",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn bad(flag: bool) { var x: G = G.{ id: 1 }; var i: i64 = 0; while i < 3 { if flag { eat(sink x); continue; } i += 1; } }\n",
        ),
        (
            "g6_neg_loop_break_use_after",
            "E1002",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn bad() -> i64 { var x: G = G.{ id: 1 }; var i: i64 = 0; while i < 3 { eat(sink x); break; } return x.id; }\n",
        ),
        (
            "g6_neg_uninit_buf_partial_branch",
            "E3001",
            "module t; fn bad(cond: bool) -> i64 { var b: UninitBuf[i64, 2] = uninit_buf(); "
            "if cond { buf_write(b, 0, 1); } else { buf_write(b, 1, 2); } return buf_read(b, 0); }\n",
        ),
        (
            "g6_neg_uninit_buf_loop_0_iters",
            "E3002",
            "module t; fn bad(n: i64) { var b: UninitBuf[i64, 2] = uninit_buf(); var i: i64 = 0; "
            "while i < n { buf_fill(b, 1); i += 1; } let _s = buf_freeze(b); }\n",
        ),
        (
            "g6_neg_inferred_field_non_send",
            "E5001",
            "module t; struct BoxPtr { p: *u8 } fn bad(b: BoxPtr) using (Spawn) { let ptr = b.p; spawn(worker, ptr); }\n",
        ),
        (
            "g6_neg_inferred_array_idx_non_send",
            "E5001",
            "module t; fn bad(ptrs: [*u8; 4]) using (Spawn) { let p = ptrs[0]; spawn(worker, p); }\n",
        ),
        (
            "g6_neg_inferred_cast_non_send",
            "E5001",
            "module t; fn bad(addr: i64) using (Spawn) { let p = addr as *u8; spawn(worker, p); }\n",
        ),
        (
            "g6_neg_inferred_field_drop_copy",
            "E1002",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } "
            "struct Holder { g: G } fn bad(h: Holder) { let x = h.g; let y = x; }\n",
        ),
    )

    for name, expected_code, code in neg_cases:
        fmx = g6_dir / f"{name}.fmx"
        diag = g6_dir / f"{name}.diag"
        fmx.write_text(code, encoding="utf-8")
        proc = run_cmd([str(stage1), "check", str(fmx), str(diag)], cwd=root, env=env, expect_success=False)
        diag_txt = diag.read_text(encoding="utf-8") if diag.is_file() else ""
        if proc.returncode == 0 or expected_code not in diag_txt:
            raise RuntimeError(
                f"G6 negative case `{name}` expected `{expected_code}`, got exit={proc.returncode}:\n{diag_txt}"
            )

    print(
        f"[PASS] stage1 #34 G6 Typed HIR + CFG basic-block dataflow "
        f"({len(pos_cases)} positive + {len(neg_cases)} negative cases verified)"
    )


def verify_flatten_audit_120(stage1: Path, root: Path, work: Path, env: dict[str, str]) -> None:
    """Verify #120 Z2 `@flatten` 5-blocker compile-time audit (`E6001`) and `emit-tv --mode=flatten-audit`."""
    fdir = work / "flatten_audit_120"
    fdir.mkdir(parents=True, exist_ok=True)

    pos_cases = (
        (
            "flatten_pos_pure_struct_and_bce",
            (
                "module t;\n"
                "frozen struct Acc { pub v: i64 }\n"
                "@flatten fn step(inout a: Acc, x: i64) -> i64 { a.v = a.v + x; return a.v; }\n"
                "@flatten export \"C\" fn sum_guarded(buf: [u8], base: usize, n: usize) -> u64 {\n"
                "    var acc: u64 = 0;\n"
                "    if base <= buf.len && n <= buf.len - base {\n"
                "        for i in 0..n { acc += buf[base + i] as u64; }\n"
                "    }\n"
                "    return acc;\n"
                "}\n"
                "@flatten fn fixed_mask(arr: [i64; 4], idx: i64) -> i64 {\n"
                "    ghost assert idx >= 0;\n"
                "    return arr[idx & 3];\n"
                "}\n"
            ),
        ),
    )

    for name, code in pos_cases:
        fmx = fdir / f"{name}.fmx"
        diag = fdir / f"{name}.diag"
        wit = fdir / f"{name}.json"
        fmx.write_text(code, encoding="utf-8")
        run_cmd([str(stage1), "check", str(fmx), str(diag)], cwd=root, env=env)
        run_cmd([str(stage1), "emit-tv", "--mode=flatten-audit", str(fmx), str(wit)], cwd=root, env=env)
        data = json.loads(wit.read_text(encoding="utf-8"))
        if data.get("schema") != "fmx-tv-v3" or data.get("kind") != "flatten-audit":
            raise RuntimeError(f"flatten-audit positive `{name}` unexpected schema/kind: {data}")
        for fn in data.get("functions", []):
            if not fn.get("flattenAnnotated"):
                raise RuntimeError(f"flatten-audit positive `{name}` expected flattenAnnotated=true: {fn}")
            if (
                fn.get("escapeMax") != "NoEscape"
                or fn.get("aliasingDisjoint") is not True
                or fn.get("indirectCallCount") != 0
                or fn.get("topIntervalCount") != 0
                or fn.get("residualAssertCount") != 0
                or fn.get("effectMask") != 0
            ):
                raise RuntimeError(f"flatten-audit positive `{name}` unexpected blocker in witness: {fn}")

    neg_cases = (
        (
            "flatten_neg_blocker1_escape",
            "E6001",
            "module t; @flatten fn bad_esc(x: i64) -> *i64 using (Mem) { return raw(Mem) { @ptr_of(x) }; }\n",
            lambda fn: fn["escapeMax"] in ("ArgEscape", "GlobalEscape"),
        ),
        (
            "flatten_neg_blocker2_aliasing",
            "E6001",
            "module t; @flatten fn bad_alias(p: *i64) -> i64 { return *p; }\n",
            lambda fn: fn["aliasingDisjoint"] is False,
        ),
        (
            "flatten_neg_blocker3_indirect_call",
            "E6001",
            "module t; @flatten fn bad_indir(f: fn(i64) -> i64, x: i64) -> i64 { return f(x); }\n",
            lambda fn: fn["indirectCallCount"] >= 1,
        ),
        (
            "flatten_neg_blocker4_unguarded_slice",
            "E6001",
            "module t; @flatten fn bad_slice(buf: [u8], k: usize) -> u8 { return buf[k]; }\n",
            lambda fn: fn["topIntervalCount"] >= 1,
        ),
        (
            "flatten_neg_blocker4_wrap_index",
            "E6001",
            "module t; @flatten fn bad_wrap(buf: [u8], a: usize, b: usize) -> u8 { let idx: usize = @wrap_add.[usize](a, b); if idx < buf.len { return buf[idx]; } return 0; }\n",
            lambda fn: fn["topIntervalCount"] >= 1,
        ),
        (
            "flatten_neg_blocker5_effect_ffi",
            "E6001",
            "module t; extern \"C\" fn ext_ping() -> i64; @flatten fn bad_ffi() -> i64 using (FFI) { return ext_ping(); }\n",
            lambda fn: fn["effectMask"] != 0,
        ),
        (
            "flatten_neg_blocker5_residual_assert",
            "E6001",
            "module t; @flatten fn bad_assert(x: i64) -> i64 { @assert(x > 0); return x; }\n",
            lambda fn: fn["residualAssertCount"] >= 1,
        ),
        (
            "flatten_neg_attr_on_struct",
            "E1006",
            "module t; @flatten struct NotAFn { x: i64 }\n",
            None,
        ),
        (
            "flatten_neg_attr_with_arg",
            "E1006",
            "module t; @flatten(1) fn bad_arg() -> i64 { return 0; }\n",
            None,
        ),
    )

    for name, expected_code, code, witness_pred in neg_cases:
        fmx = fdir / f"{name}.fmx"
        diag = fdir / f"{name}.diag"
        fmx.write_text(code, encoding="utf-8")
        proc = run_cmd([str(stage1), "check", str(fmx), str(diag)], cwd=root, env=env, expect_success=False)
        diag_txt = diag.read_text(encoding="utf-8") if diag.is_file() else ""
        if proc.returncode == 0 or expected_code not in diag_txt:
            raise RuntimeError(
                f"flatten-audit negative `{name}` expected `{expected_code}`, got exit={proc.returncode}:\n{diag_txt}"
            )
        if witness_pred is not None:
            wit = fdir / f"{name}.json"
            run_cmd([str(stage1), "emit-tv", "--mode=flatten-audit", str(fmx), str(wit)], cwd=root, env=env)
            data = json.loads(wit.read_text(encoding="utf-8"))
            fns = data.get("functions", [])
            if not fns or not witness_pred(fns[0]):
                raise RuntimeError(f"flatten-audit witness predicate failed for `{name}`: {data}")

    print(
        f"[PASS] stage1 #120 Z2 @flatten 5-blocker audit + emit-tv --mode=flatten-audit "
        f"({len(pos_cases)} positive + {len(neg_cases)} negative cases verified)"
    )


def verify_in_readonly_borrow_124(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify #124 A1: explicit `in` read-only borrow, MVS aliasing, C23 zero-copy, and @flatten >64B audit."""
    fdir = work / "in_borrow_124"
    fdir.mkdir(parents=True, exist_ok=True)

    # 1. Positive E2E test: valid `in` borrow, forwarding `in -> in`, shared aliasing `in x, in x`,
    #    `@flatten` with >64B struct via `in` (and <=64B by value), and C23 `const ... * FMX_RESTRICT`.
    pos_fmx = fdir / "pos_in_borrow.fmx"
    pos_c = fdir / "pos_in_borrow.c"
    pos_exe = fdir / f"pos_in_borrow{exe_suffix}"
    pos_fmx.write_text(
        "module pos_in_borrow;\n"
        "struct BigBuf { pub data: [u8; 128], pub tag: i64 }\n"
        "struct SmallPair { pub a: i64, pub b: i64 }\n"
        "@flatten fn read_at(in b: BigBuf, idx: usize) -> i64 {\n"
        "    return (b.data[idx & 127] as i64) + b.tag;\n"
        "}\n"
        "@flatten fn sum_two(in x: BigBuf, in y: BigBuf, i: usize) -> i64 {\n"
        "    return read_at(in x, i) + read_at(in y, i + 1);\n"
        "}\n"
        "@flatten fn small_byval(s: SmallPair) -> i64 { return s.a + s.b; }\n"
        "fn main() -> i32 {\n"
        "    var buf: BigBuf = BigBuf.{ data: [0; 128], tag: 10 };\n"
        "    buf.data[0] = 5;\n"
        "    buf.data[1] = 7;\n"
        "    let v: i64 = sum_two(in buf, in buf, 0);\n"
        "    @assert(v == 32);\n"
        "    let sp: SmallPair = SmallPair.{ a: 3, b: 4 };\n"
        "    @assert(small_byval(sp) == 7);\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit", str(pos_fmx), str(pos_c)], cwd=root, env=env)
    c_src = pos_c.read_text(encoding="utf-8")
    if "const BigBuf * FMX_RESTRICT" not in c_src:
        raise RuntimeError(f"Expected `const BigBuf * FMX_RESTRICT` in C23 output of {pos_fmx}")
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined", str(pos_c), "-o", str(pos_exe)], cwd=root, env=env)
    run_cmd([str(pos_exe)], cwd=root, env=env)

    # 2. Negative tests
    neg_cases = [
        (
            "in_neg_reassign_param",
            "module t; struct S { pub x: i64 } fn f(in s: S) -> i64 { s = S.{ x: 1 }; return s.x; }\n",
            "E1008",
        ),
        (
            "in_neg_mutate_field",
            "module t; struct S { pub x: i64 } fn f(in s: S) -> i64 { s.x = 2; return s.x; }\n",
            "E1008",
        ),
        (
            "in_neg_mutate_index",
            "module t; struct B { pub arr: [i64; 4] } fn f(in b: B) -> i64 { b.arr[0] = 9; return b.arr[0]; }\n",
            "E1008",
        ),
        (
            "in_neg_forward_to_inout",
            "module t; struct S { pub x: i64 } fn mut_s(inout s: S) -> void { s.x = 1; } fn f(in s: S) -> void { mut_s(inout s); }\n",
            "E1008",
        ),
        (
            "in_neg_mvs_inout_in_conflict",
            "module t; struct S { pub x: i64 } fn g(inout a: S, in b: S) -> i64 { a.x = b.x; return a.x; } fn main() -> i32 { var s: S = S.{ x: 1 }; return g(inout s, in s) as i32; }\n",
            "E1003",
        ),
        (
            "in_neg_mvs_in_inout_conflict",
            "module t; struct S { pub x: i64 } fn g(in a: S, inout b: S) -> i64 { b.x = a.x; return b.x; } fn main() -> i32 { var s: S = S.{ x: 1 }; return g(in s, inout s) as i32; }\n",
            "E1003",
        ),
        (
            "in_neg_missing_call_in",
            "module t; struct S { pub x: i64 } fn f(in s: S) -> i64 { return s.x; } fn main() -> i32 { let s: S = S.{ x: 1 }; return f(s) as i32; }\n",
            "E1007",
        ),
        (
            "in_neg_unexpected_call_in",
            "module t; struct S { pub x: i64 } fn f(s: S) -> i64 { return s.x; } fn main() -> i32 { let s: S = S.{ x: 1 }; return f(in s) as i32; }\n",
            "E1007",
        ),
        (
            "flatten_neg_large_struct_byval",
            "module t; struct Big { pub data: [u8; 128] } @flatten fn bad(b: Big) -> u8 { return b.data[0]; }\n",
            "E6001",
        ),
        (
            "flatten_neg_large_array_byval",
            "module t; @flatten fn bad_arr(a: [u64; 16]) -> u64 { return a[0]; }\n",
            "E6001",
        ),
    ]

    for name, src, expected_code in neg_cases:
        fmx = fdir / f"{name}.fmx"
        fmx.write_text(src, encoding="utf-8")
        proc = subprocess.run(
            [str(stage1), "check", str(fmx)],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        diag_txt = (proc.stderr or "") + (proc.stdout or "")
        if proc.returncode == 0 or expected_code not in diag_txt:
            raise RuntimeError(
                f"in-borrow negative `{name}` expected `{expected_code}`, got exit={proc.returncode}:\n{diag_txt}"
            )

    print(f"[PASS] stage1 #124 A1 `in` read-only borrow + @flatten >64B audit (1 positive + {len(neg_cases)} negative cases verified)")



def verify_slice_views_and_flat_branch_124(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify #124 A2 (non-escaping slice views + sub-slicing) & A3 Step 1 (flattened CORE_BRANCH + CORE_BIND)."""
    fdir = work / "slice_views_flat_branch_124"
    fdir.mkdir(parents=True, exist_ok=True)

    # 1. Positive E2E: `in [u8]` / `inout [u8]`, zero-copy sub-slicing from `[u8; N]` and `[u8]`,
    #    local slice views, and `@flatten` cursor-BCE (0 traps).
    pos_fmx = fdir / "pos_slice_views.fmx"
    pos_c = fdir / "pos_slice_views.c"
    pos_exe = fdir / f"pos_slice_views{exe_suffix}"
    pos_fmx.write_text(
        "module pos_slice_views;\n"
        "@flatten fn sum_in(in s: [u8]) -> u64 {\n"
        "    var acc: u64 = 0;\n"
        "    var i: usize = 0;\n"
        "    while i < s.len { acc = acc + (s[i] as u64); i += 1; }\n"
        "    return acc;\n"
        "}\n"
        "@flatten fn xor_mut(inout dst: [u8], in src: [u8], k: u8) -> usize {\n"
        "    var p: usize = 0;\n"
        "    while p + 4 <= dst.len && p + 4 <= src.len {\n"
        "        dst[p] = src[p] ^ k;\n"
        "        dst[p + 1] = src[p + 1] ^ k;\n"
        "        dst[p + 2] = src[p + 2] ^ k;\n"
        "        dst[p + 3] = src[p + 3] ^ k;\n"
        "        p += 4;\n"
        "    }\n"
        "    return p;\n"
        "}\n"
        "fn main() -> i32 {\n"
        "    var a: [u8; 32] = [0; 32];\n"
        "    var b: [u8; 32] = [0; 32];\n"
        "    for i in 0..16 { a[i] = (i + 1) as u8; }\n"
        "    let n: usize = xor_mut(inout b[4..12], in a[0..8], 0xFF);\n"
        "    @assert(n == 8);\n"
        "    @assert(b[4] == (1 ^ 0xFF));\n"
        "    let v: [u8] = a[0..8];\n"
        "    let sub: [u8] = v[2..6];\n"
        "    @assert(sum_in(in sub) == (3 + 4 + 5 + 6));\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit", str(pos_fmx), str(pos_c)], cwd=root, env=env)
    c_src = pos_c.read_text(encoding="utf-8")
    if "const uint8_t * FMX_RESTRICT s, size_t s_len" not in c_src:
        raise RuntimeError(f"Expected zero-copy `const uint8_t * FMX_RESTRICT s, size_t s_len` in {pos_c}")
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined", str(pos_c), "-o", str(pos_exe)], cwd=root, env=env)
    run_cmd([str(pos_exe)], cwd=root, env=env)

    # 2. Negative tests: `in [u8]` element mutation (`E1008`), mutable view from immutable binding (`E1008`),
    #    and slice view escape via return type / return sub-slice / struct field (`E1004`).
    neg_cases = [
        (
            "slice_in_elem_write_e1008",
            "module t; fn bad(in s: [u8]) { if s.len > 0 { s[0] = 1; } }\n",
            "E1008",
        ),
        (
            "slice_var_view_of_in_e1008",
            "module t; fn bad(in s: [u8]) { var m: [u8] = s[0..2]; m[0] = 1; }\n",
            "E1008",
        ),
        (
            "slice_return_type_escape_e1004",
            "module t; fn bad() -> [u8] { var a: [u8; 4] = [1, 2, 3, 4]; return a[0..2]; }\n",
            "E1004",
        ),
        (
            "slice_return_subslice_escape_e1004",
            "module t; fn bad() -> i64 { var a: [u8; 4] = [1, 2, 3, 4]; return a[0..2]; }\n",
            "E1004",
        ),
        (
            "slice_struct_field_escape_e1004",
            "module t; struct Holder { pub view: [u8] }\n",
            "E1004",
        ),
    ]
    for name, code, expected_code in neg_cases:
        nf = fdir / f"{name}.fmx"
        nf.write_text(code, encoding="utf-8")
        proc = subprocess.run([str(stage1), "check", str(nf)], cwd=root, env=env, capture_output=True, text=True)
        out_all = proc.stdout + proc.stderr
        if proc.returncode == 0 or expected_code not in out_all:
            raise RuntimeError(f"Expected {expected_code} for {name}, got rc={proc.returncode} output={out_all!r}")

    # 3. Flattened CORE_BRANCH + CORE_BIND verification on payload-enum `match` and `catch =>`
    flat_fmx = fdir / "flat_branch.fmx"
    flat_core = fdir / "flat_branch.fcore"
    flat_fmx.write_text(
        "module flat_branch;\n"
        "enum Ev { Empty, Val(i64) }\n"
        "fn may_fail(x: i64) -> i64 ! i64 { if x < 0 { fail 9; } return x; }\n"
        "fn test_all(ev: Ev, x: i64) -> i64 {\n"
        "    var acc: i64 = may_fail(x) catch e => e;\n"
        "    match ev {\n"
        "        Ev.Empty => { acc += 1; }\n"
        "        Ev.Val(v) => { acc += v; }\n"
        "    }\n"
        "    return acc;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit-core", str(flat_fmx), str(flat_core)], cwd=root, env=env)
    core_txt = flat_core.read_text(encoding="utf-8")
    for tok in ("CORE_BRANCH ", "CORE_BIND[payload] v", "CORE_BIND[err] e", "tag_eq(", "is_err("):
        if tok not in core_txt:
            raise RuntimeError(f"Expected `{tok}` in flattened F-Core dump, got:\n{core_txt}")
    for bad in ("CORE_BRANCH[if]", "CORE_BRANCH[match]", "CORE_BRANCH[catch]"):
        if bad in core_txt:
            raise RuntimeError(f"Unexpected legacy `{bad}` in flattened F-Core dump")

    print("[PASS] stage1 #124 A2+A3: non-escaping slice views, sub-slicing BCE, E1008/E1004, and flattened CORE_BRANCH + CORE_BIND")



def verify_wave12_early_exit_const_idx_and_fcore_funnel(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify Wave 12: early-exit post-dominating constant-index BCE in `@flatten` Pass 2 + `#124` A3 F-Core funnel guard."""
    fdir = work / "wave12_early_exit_fcore"
    fdir.mkdir(parents=True, exist_ok=True)

    # 1. Positive: early-exit guards (`pkt.len < 12`, `12 > pkt.len`, `pkt.len <= 11`) discharge `pkt[0]`..`pkt[11]`
    pos_fmx = fdir / "pos_early_exit_const_idx.fmx"
    pos_tv = fdir / "pos_early_exit_const_idx.tv.json"
    pos_c = fdir / "pos_early_exit_const_idx.c"
    pos_exe = fdir / f"pos_early_exit_const_idx{exe_suffix}"
    pos_fmx.write_text(
        "module pos_early_exit_const_idx;\n"
        "enum Tag { Empty, Val(u64) }\n"
        "@flatten\n"
        "export \"C\" fn dns_lt_guard(in pkt: [u8]) -> u64 {\n"
        "    if pkt.len < 12 { return 0; }\n"
        "    return ((pkt[0] as u64) << 8) | (pkt[11] as u64);\n"
        "}\n"
        "@flatten\n"
        "export \"C\" fn dns_gt_swapped_guard(in pkt: [u8]) -> u64 {\n"
        "    if 12 > pkt.len { return 0; }\n"
        "    return ((pkt[0] as u64) << 8) | (pkt[11] as u64);\n"
        "}\n"
        "@flatten\n"
        "export \"C\" fn dns_le_guard(in pkt: [u8]) -> u64 {\n"
        "    if pkt.len <= 11 { return 0; }\n"
        "    return ((pkt[0] as u64) << 8) | (pkt[11] as u64);\n"
        "}\n"
        "fn fcore_match_probe(t: Tag, flag: bool) -> u64 {\n"
        "    let base: u64 = match t {\n"
        "        Tag.Empty => 10,\n"
        "        Tag.Val(v) => v,\n"
        "    };\n"
        "    let bonus: u64 = match flag {\n"
        "        true => 5,\n"
        "        false => 0,\n"
        "    };\n"
        "    return base + bonus;\n"
        "}\n"
        "fn main() -> i32 {\n"
        "    var hdr: [u8; 16] = [0; 16];\n"
        "    hdr[0] = 0xAB;\n"
        "    hdr[11] = 0xCD;\n"
        "    @assert(dns_lt_guard(in hdr[0..16]) == 0xABCD);\n"
        "    @assert(dns_lt_guard(in hdr[0..11]) == 0);\n"
        "    @assert(dns_gt_swapped_guard(in hdr[0..16]) == 0xABCD);\n"
        "    @assert(dns_gt_swapped_guard(in hdr[0..11]) == 0);\n"
        "    @assert(dns_le_guard(in hdr[0..16]) == 0xABCD);\n"
        "    @assert(dns_le_guard(in hdr[0..11]) == 0);\n"
        "    @assert(fcore_match_probe(Tag.Val(37), true) == 42);\n"
        "    @assert(fcore_match_probe(Tag.Empty, false) == 10);\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(pos_fmx)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-tv", "--mode=flatten-audit", str(pos_fmx), str(pos_tv)], cwd=root, env=env)
    tv_data = json.loads(pos_tv.read_text(encoding="utf-8"))
    for fname in ("dns_lt_guard", "dns_gt_swapped_guard", "dns_le_guard"):
        ff = next(f for f in tv_data["functions"] if f["name"] == fname)
        if not ff["flattenAnnotated"] or ff["topIntervalCount"] != 0 or ff["residualAssertCount"] != 0:
            raise RuntimeError(f"Expected clean flatten-audit for {fname}, got: {ff}")
    run_cmd([str(stage1), "emit", str(pos_fmx), str(pos_c)], cwd=root, env=env)
    c_text = pos_c.read_text(encoding="utf-8")
    for fname in ("dns_lt_guard", "dns_gt_swapped_guard", "dns_le_guard"):
        idx = c_text.find(f" {fname}(")
        if idx < 0:
            raise RuntimeError(f"Function {fname} not found in emitted C23")
        fn_end = c_text.find("\n}\n", idx)
        body_c = c_text[idx:fn_end]
        for forbidden in ("fmx_idx_check(", "fermix_trap(", "fermix_trap_code("):
            if forbidden in body_c:
                raise RuntimeError(f"Forbidden trap/check {forbidden} emitted in @flatten {fname}")
    run_cmd(
        [cc, "-std=c23", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror",
         str(pos_c), str(root / "crates/fermix-std/runtime/fermix_std.c"),
         "-I", str(root / "crates/fermix-std/runtime"), "-o", str(pos_exe)],
        cwd=root,
        env=env,
    )
    run_cmd([str(pos_exe)], cwd=root, env=env)

    # 2. Negative cases: out-of-range constant index (`pkt[12]` after `pkt.len < 12`) & unguarded `pkt[0]` MUST fail with E6001
    neg_cases = [
        (
            "neg_early_exit_oob_12.fmx",
            "module neg_early_exit_oob_12;\n"
            "@flatten\n"
            "fn bad_oob(in pkt: [u8]) -> u64 {\n"
            "    if pkt.len < 12 { return 0; }\n"
            "    return pkt[12] as u64;\n"
            "}\n",
        ),
        (
            "neg_unguarded_const_0.fmx",
            "module neg_unguarded_const_0;\n"
            "@flatten\n"
            "fn bad_unguarded(in pkt: [u8]) -> u64 {\n"
            "    return pkt[0] as u64;\n"
            "}\n",
        ),
    ]
    for fname, code in neg_cases:
        nf = fdir / fname
        nf.write_text(code, encoding="utf-8")
        res = subprocess.run(
            [str(stage1), "check", str(nf)],
            cwd=root,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        combined = (res.stdout or "") + (res.stderr or "")
        if res.returncode == 0 or "E6001" not in combined:
            raise RuntimeError(
                f"Expected E6001 rejection for {fname}, got rc={res.returncode}: {combined}"
            )

    # 3. #124 A3 F-Core single-funnel regression guard: retired scanners stay gone
    emit_c23_src = (root / "bootstrap/stage1/src/emit_c23.fmx").read_text(encoding="utf-8")
    emit_expr_src = (root / "bootstrap/stage1/src/emit_expr.fmx").read_text(encoding="utf-8")
    for retired in (
        "fn match_uses_payload_enum(",
        "fn match_uses_bool_pat(",
        "fn collect_where_slice_bounds(",
        "fn collect_cond_slice_bounds(",
        "fn collect_negated_early_exit_bounds(",
        "fn emit_one_lifted_closure(",
    ):
        if retired in emit_c23_src:
            raise RuntimeError(f"Retired #124 A3 scanner reappeared in emit_c23.fmx: {retired}")
    for retired in (
        "fn is_pure_bitmask_idx_expr(",
        "fn skip_closure_expr_end(",
    ):
        if retired in emit_expr_src:
            raise RuntimeError(f"Retired #124 A3 scanner reappeared in emit_expr.fmx: {retired}")
    print("[OK] verify_wave12_early_exit_const_idx_and_fcore_funnel passed")




def verify_wave15_strict_ll2_and_backdoor_rejection(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
) -> None:
    """Wave 15 negative regression tests for strict LL(2) syntax lock, legacy backdoor removal, @aligned, and B5 main FFI."""
    d = work / "wave15_ll2_lock"
    d.mkdir(parents=True, exist_ok=True)
    cases = [
        (
            "neg_dotless_struct_lit.fmx",
            "module w15_1;\nstruct Point { x: i64, y: i64 }\n"
            "fn f() -> Point {\n    return Point { x: 1, y: 2 };\n}\n",
            "E1005",
            "Type.{ ... }",
        ),
        (
            "neg_double_colon_path.fmx",
            "module w15_2;\nenum Mode { A, B }\n"
            "fn f() -> Mode {\n    return Mode::A;\n}\n",
            "E1005",
            "Enum.Variant",
        ),
        (
            "neg_dotless_struct_variant.fmx",
            "module w15_3;\nenum Input { Mouse { x: i32, y: i32 }, Quit }\n"
            "fn f() -> Input {\n    return Input.Mouse { x: 1, y: 2 };\n}\n",
            "E1005",
            "Enum.Variant.{ ... }",
        ),
        (
            "neg_legacy_star_mut.fmx",
            "module w15_4;\nfn f(p: *mut i64) -> i64 {\n    return 0;\n}\n",
            "E1005",
            "*var T",
        ),
        (
            "neg_legacy_star_const.fmx",
            "module w15_5;\nfn f(p: *const i64) -> i64 {\n    return 0;\n}\n",
            "E1005",
            "*T",
        ),
        (
            "neg_legacy_slice_mut.fmx",
            "module w15_6;\nfn f(s: []mut u8) -> i64 {\n    return 0;\n}\n",
            "E1005",
            "Slice[var T]",
        ),
        (
            "neg_legacy_bracket_mut_slice.fmx",
            "module w15_7;\nfn f(s: [mut] u8) -> i64 {\n    return 0;\n}\n",
            "E1005",
            "Slice[var T]",
        ),
        (
            "neg_legacy_zig_slice.fmx",
            "module w15_8;\nfn f(s: []u8) -> i64 {\n    return 0;\n}\n",
            "E1005",
            "Slice[T]",
        ),
        (
            "neg_legacy_aligned_attr.fmx",
            "module w15_9;\n@aligned(32)\nstruct Block { x: u32 }\n",
            "E1006",
            "@align(N)",
        ),
        (
            "neg_b5_main_implicit_ffi.fmx",
            "module w15_10;\nextern \"C\" fn c_ext_fn() -> i32;\n"
            "fn main() -> i32 {\n    return c_ext_fn();\n}\n",
            "E2004",
            "using (FFI)",
        ),
        (
            "neg_b5_main_raw_ffi.fmx",
            "module w15_11;\nfn main() -> i32 {\n    raw(FFI) { }\n    return 0;\n}\n",
            "E2007",
            "using (FFI)",
        ),
    ]
    for fname, code, expected_code, expected_hint in cases:
        f = d / fname
        f.write_text(code, encoding="utf-8")
        proc = subprocess.run(
            [str(stage1), "check", "--format=json", str(f)],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            raise RuntimeError(f"Wave 15 negative case {fname} unexpectedly passed check!")
        items = json.loads(proc.stdout)
        matched = False
        for it in items:
            if it.get("code") == expected_code and (
                expected_hint in (it.get("message") or "")
                or expected_hint in (it.get("hint") or "")
            ):
                matched = True
                break
        if not matched:
            raise RuntimeError(
                f"Wave 15 negative case {fname} expected {expected_code} with `{expected_hint}`, got: {items!r}"
            )
    print(f"[PASS] wave15 strict LL(2), legacy backdoor, @aligned, and B5 main FFI rejection ({len(cases)}/{len(cases)} negative diagnostics)")


def verify_wave15_bugs_7_8_9_10(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    # Bug #7: `errdefer` inside `fn ... -> () ! E` with `return ();`, `fail E`, and `?`
    bug7_src = """module bug7_unit_errdefer;

struct FrameStats {
    ok_runs: i32,
    err_cleanups: i32,
}

enum DecodeError {
    BadFrame,
    Truncated,
}

fn run_all_tests(inout stats: FrameStats, should_fail: bool) -> () ! DecodeError {
    errdefer {
        stats.err_cleanups += 1;
    }
    if should_fail {
        fail DecodeError.BadFrame;
    }
    stats.ok_runs += 1;
    return ();
}

fn run_wrapper(inout stats: FrameStats, should_fail: bool) -> i32 ! DecodeError {
    run_all_tests(inout stats, should_fail)?;
    return 1;
}

fn main() -> i32 {
    var st: FrameStats = FrameStats.{ ok_runs: 0, err_cleanups: 0 };
    let r1: i32 = run_wrapper(inout st, false) catch 0;
    let r2: i32 = run_wrapper(inout st, true) catch 0;
    if r1 != 1 || r2 != 0 || st.ok_runs != 1 || st.err_cleanups != 1 {
        return 1;
    }
    @print("bug7_unit_errdefer_ok", st.err_cleanups);
    return 0;
}
"""
    bug7_fmx = work / "bug7_unit_errdefer.fmx"
    bug7_c = work / "bug7_unit_errdefer.c"
    bug7_bin = work / f"bug7_unit_errdefer{exe_suffix}"
    bug7_fmx.write_text(bug7_src, encoding="utf-8")
    run_cmd([str(stage1), "check", str(bug7_fmx)], cwd=root, env=env, expect_success=True)
    run_cmd([str(stage1), str(bug7_fmx), str(bug7_c)], cwd=root, env=env, expect_success=True)
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(bug7_c), "-o", str(bug7_bin)], cwd=root, env=env, expect_success=True)
    proc7 = run_cmd([str(bug7_bin)], cwd=root, env=env, expect_success=True)
    if "bug7_unit_errdefer_ok" not in proc7.stdout:
        raise RuntimeError(f"Bug #7 runtime check failed: {proc7.stdout!r}")
    print("[PASS] wave15 bug #7 unit-Ok fallible `-> () ! E` with errdefer")

    # Bug #8 (negative): `@flatten` MUST reject unproven unsigned underflow `pkt.data[total_len - 1]`
    bug8_neg_src = """module bug8_flatten_underflow_neg;

struct Packet {
    length: usize,
    data: [u8; 64],
}

@flatten
fn last_byte_bad(in pkt: Packet, total_len: usize) -> u8 {
    if total_len > pkt.length || total_len > 64 {
        return 0;
    }
    return pkt.data[total_len - 1];
}
"""
    bug8_neg = work / "bug8_flatten_underflow_neg.fmx"
    bug8_neg.write_text(bug8_neg_src, encoding="utf-8")
    proc8_neg = subprocess.run(
        [str(stage1), "check", "--format=json", str(bug8_neg)],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )
    if proc8_neg.returncode == 0:
        raise RuntimeError("Bug #8 negative `@flatten` unsigned underflow unexpectedly passed check!")
    items8 = json.loads(proc8_neg.stdout)
    if not any(it.get("code") == "E6001" for it in items8):
        raise RuntimeError(f"Bug #8 negative case expected E6001, got: {items8!r}")
    print("[PASS] wave15 bug #8 negative `@flatten` unsigned underflow rejected (E6001)")

    # Bug #8 (positive) + Enhancement #9 (positive): guarded `total_len - 1` + const-folded `idx & (CAP - 1)` and `((1 << 10) - 1)`
    bug89_pos_src = """module bug89_flatten_pos;

const CAP: usize = 1024;

struct Packet {
    length: usize,
    data: [u8; 64],
}

@flatten
fn last_byte_good(in pkt: Packet, total_len: usize) -> u8 {
    if total_len < 1 || total_len > pkt.length || total_len > 64 {
        return 0;
    }
    return pkt.data[total_len - 1];
}

@flatten
fn ring_push(inout buf: [u32; CAP], idx: usize, v: u32) -> u32 {
    buf[idx & (CAP - 1)] = v;
    return buf[idx & ((1 << 10) - 1)];
}

fn main() -> i32 {
    var pkt: Packet = Packet.{ length: 4, data: [0; 64] };
    pkt.data[0] = 11;
    pkt.data[2] = 42;
    let b0: u8 = last_byte_good(in pkt, 0);
    let b3: u8 = last_byte_good(in pkt, 3);
    var ring: [u32; CAP] = [0; CAP];
    let rv: u32 = ring_push(inout ring, 1029, 777);
    if b0 != 0 || b3 != 42 || rv != 777 || ring[5] != 777 {
        return 1;
    }
    @print("bug89_flatten_const_bitmask_ok", rv);
    return 0;
}
"""
    bug89_fmx = work / "bug89_flatten_pos.fmx"
    bug89_c = work / "bug89_flatten_pos.c"
    bug89_bin = work / f"bug89_flatten_pos{exe_suffix}"
    bug89_fmx.write_text(bug89_pos_src, encoding="utf-8")
    run_cmd([str(stage1), "check", str(bug89_fmx)], cwd=root, env=env, expect_success=True)
    run_cmd([str(stage1), str(bug89_fmx), str(bug89_c)], cwd=root, env=env, expect_success=True)
    c_text = bug89_c.read_text(encoding="utf-8")
    ring_fn_start = c_text.find("ring_push(")
    ring_fn_end = c_text.find("}", ring_fn_start)
    if ring_fn_start < 0 or "fmx_idx_check" in c_text[ring_fn_start:ring_fn_end]:
        raise RuntimeError("Enhancement #9: expected zero fmx_idx_check inside ring_push C23 output!")
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(bug89_c), "-o", str(bug89_bin)], cwd=root, env=env, expect_success=True)
    proc89 = run_cmd([str(bug89_bin)], cwd=root, env=env, expect_success=True)
    if "bug89_flatten_const_bitmask_ok" not in proc89.stdout:
        raise RuntimeError(f"Bug #8/#9 runtime check failed: {proc89.stdout!r}")
    print("[PASS] wave15 bug #8 positive guarded `@flatten` + enhancement #9 const-folded bitmask BCE")

    # Bug #10 (positive): loop-local match pattern binding moved on every iteration MUST PASS
    bug10_pos_src = """module bug10_loop_pat_move_pos;

struct Frame {
    seq: i32,
}

enum Step {
    Done(Frame),
    Empty,
}

fn deliver(sink f: Frame) -> i32 {
    return f.seq;
}

fn main() -> i32 {
    var count: i32 = 3;
    var acc: i32 = 0;
    while count > 0 {
        let step: Step = Step.Done(Frame.{ seq: count });
        match step {
            Step.Done(f) => {
                acc += deliver(sink f);
            },
            Step.Empty => {},
        }
        count -= 1;
    }
    if acc != 6 {
        return 1;
    }
    @print("bug10_loop_pat_ok", acc);
    return 0;
}
"""
    bug10_pos = work / "bug10_loop_pat_move_pos.fmx"
    bug10_pos_c = work / "bug10_loop_pat_move_pos.c"
    bug10_pos_bin = work / f"bug10_loop_pat_move_pos{exe_suffix}"
    bug10_pos.write_text(bug10_pos_src, encoding="utf-8")
    run_cmd([str(stage1), "check", str(bug10_pos)], cwd=root, env=env, expect_success=True)
    run_cmd([str(stage1), str(bug10_pos), str(bug10_pos_c)], cwd=root, env=env, expect_success=True)
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(bug10_pos_c), "-o", str(bug10_pos_bin)], cwd=root, env=env, expect_success=True)
    proc10 = run_cmd([str(bug10_pos_bin)], cwd=root, env=env, expect_success=True)
    if "bug10_loop_pat_ok" not in proc10.stdout:
        raise RuntimeError(f"Bug #10 runtime check failed: {proc10.stdout!r}")

    # Bug #10 (negative 1 & 2): outer var moved in loop + double-move of pattern binding in same arm MUST fail with E1002
    bug10_neg_cases = [
        (
            "bug10_neg_outer_loop_move.fmx",
            "module bug10_neg1;\nstruct Frame { seq: i32 }\n"
            "fn deliver(sink f: Frame) -> i32 { return f.seq; }\n"
            "fn bad_outer() -> i32 {\n    let outer: Frame = Frame.{ seq: 1 };\n"
            "    var n: i32 = 2;\n    while n > 0 {\n        let _ = deliver(sink outer);\n        n -= 1;\n    }\n    return 0;\n}\n",
        ),
        (
            "bug10_neg_double_pat_move.fmx",
            "module bug10_neg2;\nstruct Frame { seq: i32 }\nenum Step { Done(Frame), Empty }\n"
            "fn deliver(sink f: Frame) -> i32 { return f.seq; }\n"
            "fn bad_double(step: Step) -> i32 {\n    match step {\n"
            "        Step.Done(f) => {\n            let a: i32 = deliver(sink f);\n            let b: i32 = deliver(sink f);\n            return a + b;\n        },\n"
            "        Step.Empty => { return 0; },\n    }\n}\n",
        ),
    ]
    for fname, code in bug10_neg_cases:
        nf = work / fname
        nf.write_text(code, encoding="utf-8")
        pr = subprocess.run(
            [str(stage1), "check", "--format=json", str(nf)],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
        )
        if pr.returncode == 0 or not any(it.get("code") == "E1002" for it in json.loads(pr.stdout)):
            raise RuntimeError(f"Bug #10 negative case {fname} expected E1002, got rc={pr.returncode}, out={pr.stdout!r}")
    print("[PASS] wave15 bug #10 loop-local match pattern move (pos + 2 E1002 neg checks)")

def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    root = Path(__file__).resolve().parents[3]
    stage1 = args.stage1.resolve()
    if not stage1.is_file():
        print(f"error: Stage-1 binary not found: {stage1}", file=sys.stderr)
        return 1

    try:
        cc = resolve_c_compiler(args.cc)
        env = os.environ.copy()
        env["CC"] = cc
        exe_suffix = ".exe" if os.name == "nt" else ""

        with tempfile.TemporaryDirectory(prefix="fermix_stage1_verify_") as tmp:
            work = Path(tmp)
            verify_version(stage1, root, env)
            verify_clean_checks(stage1, root, env)
            verify_negative_checks(stage1, root, work, env)
            verify_emit_compile_run(stage1, cc, root, work, env, exe_suffix)
            verify_library_export(stage1, cc, root, work, env)
            verify_inout_inplace_and_e1008(stage1, cc, root, work, env, exe_suffix)
            verify_safety_p0_g1_g2_g4(stage1, cc, root, work, env, exe_suffix)
            verify_narrow_int_layout_and_e1006(stage1, cc, root, work, env, exe_suffix)
            verify_unit_enum_and_e3005(stage1, cc, root, work, env, exe_suffix)
            verify_slice_views_and_bounds_elim(stage1, cc, root, work, env, exe_suffix)
            verify_abi_ssot_rust_parity(stage1, cc, root, work, env, exe_suffix)
            verify_freestanding_and_c_std(stage1, cc, root, work, env, exe_suffix)
            verify_verify_and_audit_profiles(stage1, cc, root, work, env, exe_suffix)
            verify_triple_check(stage1, cc, root, work, env, exe_suffix)
            verify_lean_code_extraction(stage1, cc, root, work, env, exe_suffix)
            verify_flagship_demos_triple_check(stage1, root, env)
            verify_three_state_arith(stage1, cc, root, work, env, exe_suffix)
            verify_bitfield_mmio_and_bounded_loops(stage1, cc, root, work, env, exe_suffix)
            verify_abi_v1_rc_contracts(stage1, cc, root, work, env, exe_suffix)
            verify_generic_containers(stage1, cc, root, work, env, exe_suffix)
            verify_native_asm_and_bare_metal(stage1, cc, root, work, env, exe_suffix)
            verify_os_primitives_p1_and_lib_headers(stage1, cc, root, work, env, exe_suffix)
            verify_naked_global_asm_and_imm(stage1, cc, root, work, env, exe_suffix)
            verify_syntax_expressiveness_e2_e4(stage1, cc, root, work, env, exe_suffix)
            verify_core_ir_lowering(stage1, root, work, env)
            verify_json_diagnostics_and_hints(stage1, root, work, env)
            verify_cli_ux_bitmask_bce_and_comptime_fuel(stage1, cc, root, work, env, exe_suffix)
            verify_issue83_p0_p1_contracts(stage1, cc, root, work, env, exe_suffix)
            verify_issue77_p2b_p3_primitives(stage1, cc, root, work, env, exe_suffix)
            verify_issue89_ergonomics(stage1, cc, root, work, env, exe_suffix)
            verify_issue93_slice_bulk_bce(stage1, cc, root, work, env, exe_suffix)
            verify_issue85_fcore_resilient_ghost(stage1, cc, root, work, env, exe_suffix)
            verify_issue96_polish(stage1, cc, root, work, env, exe_suffix)
            verify_stage1_safety_diagnostics(stage1, root, work, env)
            verify_hir_cfg_g6(stage1, root, work, env)
            verify_defer_stmt_builtins(stage1, cc, root, work, env, exe_suffix)
            verify_emit_tv_witness(stage1, root, work, env)
            verify_flatten_audit_120(stage1, root, work, env)
            verify_in_readonly_borrow_124(stage1, cc, root, work, env, exe_suffix)
            verify_slice_views_and_flat_branch_124(stage1, cc, root, work, env, exe_suffix)
            verify_cursor_flatten_sync_and_expr_if_match(stage1, cc, root, work, env, exe_suffix)
            verify_dynamic_subslice_flatten_audit(stage1, cc, root, work, env, exe_suffix)
            verify_wave12_early_exit_const_idx_and_fcore_funnel(stage1, cc, root, work, env, exe_suffix)
            verify_wave15_strict_ll2_and_backdoor_rejection(stage1, root, work, env)
            verify_wave15_bugs_7_8_9_10(stage1, cc, root, work, env, exe_suffix)
            verify_stage1_build(stage1, root, work, env, exe_suffix)

        print("UNIFIED STAGE-1 SELF-HOSTED VERIFICATION SUITE PASSED")
        return 0
    except (OSError, RuntimeError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
