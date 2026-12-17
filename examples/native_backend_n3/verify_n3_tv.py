#!/usr/bin/env python3
"""End-to-end verifier for Issue #121 Milestone N3 (Backend Translation Validation + Lean 4 Proofs)."""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
N1_DIR = ROOT / "backends" / "native" / "tests" / "fixtures"
N3_DIR = ROOT / "examples" / "native_backend_n3"

TV_SRC = N3_DIR / "fmx_tv_backend.fmx"
LEAN_SRC = Path(os.environ.get("FERMIX_FORMAL_DIR", str(ROOT.parent / "fermix-formal"))) / "FermixFormal" / "BackendTV.lean"

REQUIRED_LEAN_THEOREMS = [
    "rtl_const_fold_add",
    "rtl_const_fold_sub",
    "rtl_const_fold_mul",
    "rtl_alg_add_zero",
    "rtl_alg_sub_self",
    "rtl_alg_mul_one",
    "rtl_alg_mul_zero",
    "regalloc_injective_sound",
    "mach_self_mov_elim_sound",
    "mach_redundant_pair_elim_sound",
    "lea_rr_fusion_sound",
    "lea_ri_fusion_sound",
    "shl_pow2_sound",
    "loop_inversion_sound",
    "tail_rec_loop_sound",
    "leaf_omit_fp_sound",
]

TEST_FILES = [
    ("test_loop_sum.fmx", ["sum_to", "main"]),
    ("test_fib_multi.fmx", ["weighted_add", "fib", "main"]),
    ("test_spill_stress.fmx", ["mix6", "main"]),
]

EXPECTED_PIPELINE = ["CoreIR", "RTL", "LTL", "Linear", "Mach", "Asm"]
EXPECTED_PASSES = [
    ("CoreIR->RTL", "CoreIR", "RTL"),
    ("RTL->RTL_Opt", "RTL", "RTL_Opt"),
    ("RTL->LTL", "RTL", "LTL"),
    ("LTL->Linear", "LTL", "Linear"),
    ("Linear->Mach", "Linear", "Mach"),
    ("Mach->Mach_Opt", "Mach", "Mach_Opt"),
    ("Mach->Asm", "Mach", "Asm"),
]


def run_cmd(cmd, *, input_text=None):
    res = subprocess.run(
        cmd,
        cwd=str(ROOT),
        input=input_text,
        text=True,
        capture_output=True,
    )
    if res.returncode != 0:
        raise RuntimeError(
            f"Command failed ({res.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        )
    return res


def validate_rtl_rewrite(rw):
    rule = rw.get("rule")
    lhs = rw.get("lhs")
    rhs = rw.get("rhs")
    res = rw.get("result")
    cert = rw.get("cert", "")
    assert cert, f"Empty cert in rewrite: {rw}"
    if rule == "const_fold_add":
        assert lhs + rhs == res, f"Invalid const_fold_add: {rw}"
    elif rule == "const_fold_sub":
        assert lhs - rhs == res, f"Invalid const_fold_sub: {rw}"
    elif rule == "const_fold_mul":
        assert lhs * rhs == res, f"Invalid const_fold_mul: {rw}"
    elif rule == "const_fold_neg":
        assert -lhs == res, f"Invalid const_fold_neg: {rw}"
    elif rule == "alg_add_zero":
        assert rhs == 0 and res == lhs, f"Invalid alg_add_zero: {rw}"
    elif rule == "alg_sub_zero":
        assert rhs == 0 and res == lhs, f"Invalid alg_sub_zero: {rw}"
    elif rule == "alg_sub_self":
        assert lhs == rhs and res == 0, f"Invalid alg_sub_self: {rw}"
    elif rule == "alg_mul_one":
        assert rhs == 1 and res == lhs, f"Invalid alg_mul_one: {rw}"
    elif rule == "alg_mul_zero":
        assert rhs == 0 and res == 0, f"Invalid alg_mul_zero: {rw}"
    elif rule in ("self_mov_elim", "const_prop_mov", "dce_pure_def"):
        pass
    else:
        raise AssertionError(f"Unknown RTL rewrite rule: {rw}")


def validate_regalloc(regalloc, fn_name):
    assert regalloc["k_regs"] == 3, f"{fn_name}: expected k_regs=3"
    assert regalloc["injection_verified"] is True, f"{fn_name}: injection_verified is False"

    alloc_map = regalloc["alloc_map"]
    live_entries = [e for e in alloc_map if e["live_end"] >= 0]

    for e in live_entries:
        if e["kind"] == "preg":
            assert 0 <= e["preg_idx"] < 3, f"{fn_name}: bad preg_idx {e}"
            assert e["spill_slot"] == -1, f"{fn_name}: preg has spill_slot {e}"
        elif e["kind"] == "spill_slot":
            assert e["spill_slot"] >= 0, f"{fn_name}: bad spill_slot {e}"
            assert e["preg_idx"] == -1, f"{fn_name}: spill has preg_idx {e}"
        else:
            raise AssertionError(f"{fn_name}: live vreg has invalid kind: {e}")

    # Pairwise overlap check: no two simultaneously live vregs share a preg or spill slot
    for i in range(len(live_entries)):
        u = live_entries[i]
        for j in range(i + 1, len(live_entries)):
            v = live_entries[j]
            overlap = u["live_start"] <= v["live_end"] and v["live_start"] <= u["live_end"]
            if overlap:
                if u["kind"] == "preg" and v["kind"] == "preg":
                    assert u["preg_idx"] != v["preg_idx"], (
                        f"{fn_name}: overlapping live vregs {u['vreg']} and {v['vreg']} "
                        f"share preg {u['loc']}"
                    )
                if u["kind"] == "spill_slot" and v["kind"] == "spill_slot":
                    assert u["spill_slot"] != v["spill_slot"], (
                        f"{fn_name}: overlapping live vregs {u['vreg']} and {v['vreg']} "
                        f"share spill_slot {u['spill_slot']}"
                    )


def validate_witness(data, expected_fns, label):
    assert data.get("schema") == "fmx-tv-backend-v1", f"{label}: bad schema {data.get('schema')}"
    assert data.get("pipeline") == EXPECTED_PIPELINE, f"{label}: bad pipeline {data.get('pipeline')}"

    fns = data.get("functions", [])
    fn_names = [f["name"] for f in fns]
    assert fn_names == expected_fns, f"{label}: expected functions {expected_fns}, got {fn_names}"

    total_rtl_rw = 0
    total_mach_rw = 0
    total_spills = 0

    for fn in fns:
        passes = fn["passes"]
        assert len(passes) == len(EXPECTED_PASSES), f"{fn['name']}: expected {len(EXPECTED_PASSES)} passes"
        for idx, (p, (pname, pfrom, pto)) in enumerate(zip(passes, EXPECTED_PASSES)):
            assert p["pass"] == pname, f"{fn['name']}: pass {idx} name {p['pass']} != {pname}"
            assert p["from"] == pfrom and p["to"] == pto
            assert p["before_count"] >= 0 and p["after_count"] >= 0
            if idx > 0:
                prev_after = passes[idx - 1]["after_count"]
                assert p["before_count"] == prev_after, (
                    f"{fn['name']}: count discontinuity at {pname}: "
                    f"prev_after={prev_after}, before={p['before_count']}"
                )

            if pname == "RTL->RTL_Opt":
                for rw in p["rewrites"]:
                    validate_rtl_rewrite(rw)
                    total_rtl_rw += 1
            elif pname == "RTL->LTL":
                validate_regalloc(p["regalloc"], fn["name"])
                total_spills += p["regalloc"]["n_spills"]
            elif pname == "Mach->Mach_Opt":
                for rw in p["rewrites"]:
                    assert rw["rule"] in ("mach_self_mov_elim", "mach_redundant_pair_elim")
                    assert rw.get("cert")
                    total_mach_rw += 1

    return total_rtl_rw, total_mach_rw, total_spills


def main():
    with tempfile.TemporaryDirectory(prefix="n3_tv_") as tmp:
        tmp_path = Path(tmp)
        tv_bin = tmp_path / "fmx_tv_backend"

        print("[1/4] Building fmx_tv_backend.fmx with fermix1 build...")
        run_cmd(["fermix1", "build", str(TV_SRC), "-o", str(tv_bin)])

        print("[2/4] Running emit-core + fmx_tv_backend on N1 test suite...")
        for fname, expected_fns in TEST_FILES:
            src_fmx = N1_DIR / fname
            fcore_out = tmp_path / (fname + ".fcore")
            run_cmd(["fermix1", "emit-core", str(src_fmx), str(fcore_out)])
            fcore_text = fcore_out.read_text(encoding="utf-8")
            tv_res = run_cmd([str(tv_bin)], input_text=fcore_text)
            witness = json.loads(tv_res.stdout)
            rtl_rw, mach_rw, spills = validate_witness(witness, expected_fns, fname)
            print(
                f"  PASS {fname}: fns={expected_fns}, rtl_rewrites={rtl_rw}, "
                f"mach_rewrites={mach_rw}, spills={spills}"
            )
            if fname == "test_spill_stress.fmx":
                assert spills > 0, "Expected test_spill_stress.fmx to exercise register spilling"
                mix6_rtl_rws = witness["functions"][0]["passes"][1]["rewrites"]
                assert any(
                    rw["rule"] == "const_fold_sub" and rw["cert"] == "2 - 1 = 1"
                    for rw in mix6_rtl_rws
                ), "Expected const_fold_sub certificate '2 - 1 = 1' in mix6"

        print("[3/4] Testing algebraic identity & constant-folding certificates on synthetic F-Core...")
        synthetic_fcore = """
fn alg_identities(effects=none) {
  CORE_LET z = const_i64(0)
  CORE_LET one = const_i64(1)
  CORE_LET c1 = const_i64(6)
  CORE_LET c2 = const_i64(7)
  CORE_LET cf_add = expr(c1 + c2)
  CORE_LET cf_mul = expr(c1 * c2)
  CORE_LET a1 = expr(x + z)
  CORE_LET a2 = expr(x - x)
  CORE_LET a3 = expr(x * one)
  CORE_LET a4 = expr(x * z)
  CORE_TAGGED_RET[plain] expr(cf_add + cf_mul + a1 + a2 + a3 + a4)
}
"""
        syn_res = run_cmd([str(tv_bin)], input_text=synthetic_fcore)
        syn_witness = json.loads(syn_res.stdout)
        validate_witness(syn_witness, ["alg_identities"], "synthetic_fcore")
        syn_rules = {rw["rule"] for rw in syn_witness["functions"][0]["passes"][1]["rewrites"]}
        required_rules = {
            "const_fold_add",
            "const_fold_mul",
            "alg_add_zero",
            "alg_sub_self",
            "alg_mul_one",
            "alg_mul_zero",
        }
        missing = required_rules - syn_rules
        assert not missing, f"Missing rewrite certificates in synthetic test: {missing}"
        print(f"  PASS synthetic_fcore: verified rules {sorted(required_rules)}")

        print("[4/4] Verifying Lean 4 soundness proofs (BackendTV.lean)...")
        lean_text = LEAN_SRC.read_text(encoding="utf-8")
        code_only = "\n".join(line.split("--", 1)[0] for line in lean_text.splitlines())
        assert not re.search(r"\bsorry\b", code_only), "BackendTV.lean must not contain 'sorry'"
        missing_theorems = [
            thm
            for thm in REQUIRED_LEAN_THEOREMS
            if not re.search(rf"\btheorem\s+{re.escape(thm)}\b", code_only)
        ]
        assert not missing_theorems, (
            f"BackendTV.lean is missing required theorems: {missing_theorems}"
        )
        lean_res = run_cmd(["lean", str(LEAN_SRC)])
        assert lean_res.stdout.strip() == "" and lean_res.stderr.strip() == "", (
            f"Unexpected Lean output/warnings:\nSTDOUT:{lean_res.stdout}\nSTDERR:{lean_res.stderr}"
        )
        print(
            f"  PASS BackendTV.lean: {len(REQUIRED_LEAN_THEOREMS)} theorems verified, "
            "zero errors, zero warnings, zero sorry"
        )

    print("ALL N3 TRANSLATION VALIDATION CHECKS PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
