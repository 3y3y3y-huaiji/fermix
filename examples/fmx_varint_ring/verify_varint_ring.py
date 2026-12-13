#!/usr/bin/env python3
"""End-to-end dual-host verification for pure-Fermix Protobuf Varint + ZigZag Ring Buffer.

Verifies:
  1. `fermix check`, `fermix build --lib --release`, `fermix export-h`, `fermix bindgen-rust`
  2. C23 host (-std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-omit-frame-pointer,
     executed with ASAN_OPTIONS=detect_leaks=1)
  3. Zero-`unsafe` Rust host (`#![forbid(unsafe_code)]`) using `FermixResult::into_result()`
  4. >= 12 boundary & malformed input test cases:
     1. 0, 1, -1 ZigZag roundtrip
     2. i64::MIN (-9223372036854775808) ZigZag roundtrip
     3. i64::MAX (9223372036854775807) ZigZag roundtrip
     4. u64::MAX (18446744073709551615) 10-byte Varint roundtrip
     5. Overlong >10-byte Varint (11+ bytes with MSB set -> Overlong)
     6. 10th-byte overflow (10th byte > 0x01 -> Overflow)
     7. Truncated Varint (MSB set at end of stream -> Truncated, plus streaming completion)
     8. Empty ring pop/decode -> Empty
     9. Full ring push -> Full
    10. Multi-wraparound push/pop cycles across CAP=64 boundary
    11. Mixed multi-value stream encode/decode across wraparound boundary
    12. u32 / u8 boundary values (127, 128, 16383, 16384, u32::MAX, u32 5th-byte overflow)
  5. Throughput benchmark (ops/sec and MB/s for Varint+ZigZag encode/decode in ring buffer)
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VARINT_FMX = Path(__file__).resolve().parent / "varint_ring.fmx"


def find_fermix_bin() -> Path:
    candidates: list[Path] = []
    cargo_target = os.environ.get("CARGO_TARGET_DIR")
    if cargo_target:
        ct = Path(cargo_target)
        candidates.extend([ct / "debug" / "fermix", ct / "release" / "fermix"])
    candidates.extend([ROOT / "target" / "debug" / "fermix", ROOT / "target" / "release" / "fermix"])
    for cand in candidates:
        if cand.exists():
            return cand
    return candidates[0]


def run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> str:
    res = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(
            f"Command failed ({res.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        )
    return res.stdout.strip()


def main() -> int:
    fermix_bin = find_fermix_bin()
    if not fermix_bin.exists():
        print(f"Building Stage-0 fermix at {fermix_bin}...")
        run(["cargo", "build", "--bin", "fermix"], cwd=ROOT)

    cc = os.environ.get("CC", shutil.which("gcc") or "cc")
    env = os.environ.copy()
    env["CC"] = cc
    env["ASAN_OPTIONS"] = "detect_leaks=1"

    with tempfile.TemporaryDirectory(prefix="fmx_varint_ring_verify_") as td:
        work = Path(td)
        fmx_src = work / "varint_ring.fmx"
        shutil.copy2(VARINT_FMX, fmx_src)
        env["LD_LIBRARY_PATH"] = f"{work}:{env.get('LD_LIBRARY_PATH', '')}"

        # 1. Check, export C23 header, generate Rust bindings, build .so
        check_out = run([str(fermix_bin), "check", str(fmx_src)], cwd=work, env=env)
        h_path = work / "fmx_varint_ring.h"
        rs_path = work / "fmx_varint_ring.rs"
        so_path = work / "libfmx_varint_ring.so"
        run([str(fermix_bin), "export-h", str(fmx_src), "-o", str(h_path)], cwd=work, env=env)
        run([str(fermix_bin), "bindgen-rust", str(fmx_src), "-o", str(rs_path)], cwd=work, env=env)
        run(
            [str(fermix_bin), "build", "--lib", "--release", str(fmx_src), "-o", str(so_path)],
            cwd=work,
            env=env,
        )
        print(f"[check] {check_out}")
        print(f"[build] libfmx_varint_ring.so ({so_path.stat().st_size} bytes), fmx_varint_ring.h, fmx_varint_ring.rs OK")

        # 2. Build & run C23 host (-std=c23 -Wall -Wextra -Werror -fsanitize=address,undefined)
        host_c = work / "host_c.c"
        host_c.write_text(r"""
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <inttypes.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <time.h>
#include "fmx_varint_ring.h"

static double now_sec(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

static void check_zigzag_i64(VarintRing *r, int64_t val, uint64_t expected_len) {
    auto enc = varint_encode_i64(r, val);
    assert(enc.tag == 0 && enc.payload.ok == expected_len);
    auto dec = varint_decode_i64(r);
    assert(dec.tag == 0 && dec.payload.ok == val);
    assert(ring_len(*r) == 0);
}

static void check_u64(VarintRing *r, uint64_t val, uint64_t expected_len) {
    auto enc = varint_encode_u64(r, val);
    assert(enc.tag == 0 && enc.payload.ok == expected_len);
    auto dec = varint_decode_u64(r);
    assert(dec.tag == 0 && dec.payload.ok == val);
    assert(ring_len(*r) == 0);
}

static void check_u32(VarintRing *r, uint32_t val, uint64_t expected_len) {
    auto enc = varint_encode_u32(r, val);
    assert(enc.tag == 0 && enc.payload.ok == expected_len);
    auto dec = varint_decode_u32(r);
    assert(dec.tag == 0 && dec.payload.ok == val);
    assert(ring_len(*r) == 0);
}

int main(void) {
    VarintRing r = ring_new();
    assert(ring_len(r) == 0 && ring_free(r) == 64);

    // 1. 0, 1, -1 ZigZag roundtrip
    assert(zigzag_encode_i64(0) == 0ULL);
    assert(zigzag_encode_i64(-1) == 1ULL);
    assert(zigzag_encode_i64(1) == 2ULL);
    check_zigzag_i64(&r, 0, 1);
    check_zigzag_i64(&r, 1, 1);
    check_zigzag_i64(&r, -1, 1);

    // 2. i64::MIN (-9223372036854775808) ZigZag roundtrip
    assert(zigzag_encode_i64(INT64_MIN) == UINT64_MAX);
    check_zigzag_i64(&r, INT64_MIN, 10);

    // 3. i64::MAX (9223372036854775807) ZigZag roundtrip
    assert(zigzag_encode_i64(INT64_MAX) == UINT64_MAX - 1ULL);
    check_zigzag_i64(&r, INT64_MAX, 10);

    // 4. u64::MAX 10-byte Varint roundtrip + wire byte verification
    auto enc_max = varint_encode_u64(&r, UINT64_MAX);
    assert(enc_max.tag == 0 && enc_max.payload.ok == 10);
    for (uint64_t i = 0; i < 9; i++) {
        auto pk = ring_peek_at(r, i);
        assert(pk.tag == 0 && pk.payload.ok == 0xFF);
    }
    auto pk9 = ring_peek_at(r, 9);
    assert(pk9.tag == 0 && pk9.payload.ok == 0x01);
    auto dec_max = varint_decode_u64(&r);
    assert(dec_max.tag == 0 && dec_max.payload.ok == UINT64_MAX);
    assert(ring_len(r) == 0);

    // 5. Overlong >10-byte Varint (11 bytes with MSB set -> Overlong)
    ring_clear(&r);
    for (int i = 0; i < 11; i++) {
        auto p = ring_push_byte(&r, 0x80);
        assert(p.tag == 0);
    }
    auto ovl = varint_decode_u64(&r);
    assert(ovl.tag == 1 && ovl.payload.err.tag == CodecErr_Overlong);

    // 6. 10th-byte overflow (10th byte > 0x01 -> Overflow)
    ring_clear(&r);
    for (int i = 0; i < 9; i++) {
        assert(ring_push_byte(&r, 0xFF).tag == 0);
    }
    assert(ring_push_byte(&r, 0x02).tag == 0);
    auto ovf = varint_decode_u64(&r);
    assert(ovf.tag == 1 && ovf.payload.err.tag == CodecErr_Overflow);

    // 7. Truncated Varint (MSB set at end of stream -> Truncated, then complete it)
    ring_clear(&r);
    assert(ring_push_byte(&r, 0xAC).tag == 0);
    auto tr = varint_decode_u64(&r);
    assert(tr.tag == 1 && tr.payload.err.tag == CodecErr_Truncated);
    assert(ring_len(r) == 1); // transactional: byte still in ring
    assert(ring_push_byte(&r, 0x02).tag == 0);
    auto ok_300 = varint_decode_u64(&r);
    assert(ok_300.tag == 0 && ok_300.payload.ok == 300ULL);

    // 8. Empty ring pop/decode -> Empty
    ring_clear(&r);
    assert(ring_pop_byte(&r).tag == 1 && ring_pop_byte(&r).payload.err.tag == CodecErr_Empty);
    assert(varint_decode_u64(&r).tag == 1 && varint_decode_u64(&r).payload.err.tag == CodecErr_Empty);
    assert(varint_decode_i64(&r).tag == 1 && varint_decode_i64(&r).payload.err.tag == CodecErr_Empty);
    assert(varint_decode_u32(&r).tag == 1 && varint_decode_u32(&r).payload.err.tag == CodecErr_Empty);

    // 9. Full ring push -> Full
    ring_clear(&r);
    for (uint64_t i = 0; i < 64; i++) {
        auto pb = ring_push_byte(&r, (uint8_t)i);
        assert(pb.tag == 0 && pb.payload.ok == i + 1);
    }
    assert(ring_free(r) == 0);
    auto full_b = ring_push_byte(&r, 0x99);
    assert(full_b.tag == 1 && full_b.payload.err.tag == CodecErr_Full);
    // Partial varint encode when ring has < needed free bytes -> Full without corrupting ring
    for (int i = 0; i < 5; i++) {
        assert(ring_pop_byte(&r).tag == 0);
    }
    assert(ring_free(r) == 5);
    auto full_v = varint_encode_u64(&r, UINT64_MAX); // needs 10 bytes
    assert(full_v.tag == 1 && full_v.payload.err.tag == CodecErr_Full);
    assert(ring_len(r) == 59);

    // 10. Multi-wraparound push/pop cycles across CAP=64 boundary
    ring_clear(&r);
    for (uint64_t cycle = 0; cycle < 500; cycle++) {
        uint64_t v = (cycle * 0x9E3779B97F4A7C15ULL) ^ (cycle << 13);
        int64_t s = (cycle % 2 == 0) ? (int64_t)(v >> 1) : -(int64_t)(v >> 1);
        check_u64(&r, v, varint_encoded_len_u64(v));
        check_zigzag_i64(&r, s, varint_encoded_len_u64(zigzag_encode_i64(s)));
    }

    // 11. Mixed multi-value stream encode/decode across wraparound boundary
    ring_clear(&r);
    // Advance head/tail to offset 53 so next writes wrap across index 64 -> 0
    for (int i = 0; i < 53; i++) {
        assert(ring_push_byte(&r, 0xAA).tag == 0);
        assert(ring_pop_byte(&r).tag == 0);
    }
    assert(r.head == 53 && r.tail == 53 && ring_len(r) == 0);
    assert(varint_encode_u64(&r, UINT64_MAX).tag == 0);        // 10B (wraps 53..63 -> 0..63)
    assert(varint_encode_i64(&r, INT64_MIN).tag == 0);         // 10B
    assert(varint_encode_u32(&r, UINT32_MAX).tag == 0);        // 5B
    assert(varint_encode_i64(&r, -4242424242LL).tag == 0);     // 5B
    assert(ring_push_byte(&r, 0x5A).tag == 0);                 // 1B
    assert(ring_len(r) == 31);

    assert(varint_decode_u64(&r).payload.ok == UINT64_MAX);
    assert(varint_decode_i64(&r).payload.ok == INT64_MIN);
    assert(varint_decode_u32(&r).payload.ok == UINT32_MAX);
    assert(varint_decode_i64(&r).payload.ok == -4242424242LL);
    assert(ring_pop_byte(&r).payload.ok == 0x5A);
    assert(ring_len(r) == 0);

    // 12. u32 / u8 boundary values (127, 128, 16383, 16384, u32::MAX, u32 overflow)
    check_u32(&r, 0U, 1);
    check_u32(&r, 127U, 1);
    check_u32(&r, 128U, 2);
    check_u32(&r, 16383U, 2);
    check_u32(&r, 16384U, 3);
    check_u32(&r, UINT32_MAX, 5);
    // u32 5th byte > 0x0F -> Overflow
    ring_clear(&r);
    for (int i = 0; i < 4; i++) assert(ring_push_byte(&r, 0xFF).tag == 0);
    assert(ring_push_byte(&r, 0x10).tag == 0);
    auto u32_ovf = varint_decode_u32(&r);
    assert(u32_ovf.tag == 1 && u32_ovf.payload.err.tag == CodecErr_Overflow);

    // 13. Throughput benchmark: 500,000 Varint+ZigZag i64 encode+decode ops
    ring_clear(&r);
    const uint64_t iters = 500000ULL;
    uint64_t total_bytes = 0;
    uint64_t sink = 0;
    double t0 = now_sec();
    for (uint64_t i = 0; i < iters; i++) {
        int64_t v = (int64_t)((i * 2654435761ULL) ^ (i << 17));
        if (i & 1ULL) v = -v;
        auto e = varint_encode_i64(&r, v);
        total_bytes += e.payload.ok;
        auto d = varint_decode_i64(&r);
        sink += (uint64_t)d.payload.ok;
    }
    double dt = now_sec() - t0;
    assert(sink != 0);
    double ops_per_sec = (double)iters / dt;
    double mb_per_sec = ((double)total_bytes / (1024.0 * 1024.0)) / dt;

    printf("C23 (ASan+UBSan) PASS | 12+ boundary & malformed tests OK | %.2f M ops/s | %.1f MB/s (wire)\n",
           ops_per_sec / 1e6, mb_per_sec);
    return 0;
}
""")
        host_c_bin = work / "host_c"
        run(
            [
                cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror",
                "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                str(host_c), f"-L{work}", "-lfmx_varint_ring", f"-Wl,-rpath,{work}",
                "-o", str(host_c_bin),
            ],
            cwd=work,
            env=env,
        )
        out_c = run([str(host_c_bin)], cwd=work, env=env)
        print(f"[C23]   {out_c}")

        # 3. Build & run zero-`unsafe` Rust host (`#![forbid(unsafe_code)]`)
        rlib = work / "libfmx_varint_ring_rs.rlib"
        run(
            [
                "rustc", "--edition", "2024", "--crate-type", "rlib", "-O",
                str(rs_path), "-L", str(work), "-l", "dylib=fmx_varint_ring",
                "-o", str(rlib),
            ],
            cwd=work,
            env=env,
        )
        host_rs = work / "host_rs.rs"
        host_rs.write_text(r"""
#![forbid(unsafe_code)]
extern crate fmx_varint_ring;

use fmx_varint_ring::{
    CodecErr, VarintRing, ring_clear, ring_free, ring_len, ring_new, ring_peek_at,
    ring_pop_byte, ring_push_byte, varint_decode_i64, varint_decode_u32, varint_decode_u64,
    varint_encode_i64, varint_encode_u32, varint_encode_u64, varint_encoded_len_u64,
    zigzag_decode_i64, zigzag_encode_i64,
};
use std::time::Instant;

fn check_zigzag_i64(r: &mut VarintRing, val: i64, expected_len: u64) {
    let enc = varint_encode_i64(r, val).into_result().map_err(CodecErr::from);
    assert_eq!(enc, Ok(expected_len));
    let dec = varint_decode_i64(r).into_result().map_err(CodecErr::from);
    assert_eq!(dec, Ok(val));
    assert_eq!(ring_len(*r), 0);
}

fn check_u64(r: &mut VarintRing, val: u64, expected_len: u64) {
    let enc = varint_encode_u64(r, val).into_result().map_err(CodecErr::from);
    assert_eq!(enc, Ok(expected_len));
    let dec = varint_decode_u64(r).into_result().map_err(CodecErr::from);
    assert_eq!(dec, Ok(val));
    assert_eq!(ring_len(*r), 0);
}

fn check_u32(r: &mut VarintRing, val: u32, expected_len: u64) {
    let enc = varint_encode_u32(r, val).into_result().map_err(CodecErr::from);
    assert_eq!(enc, Ok(expected_len));
    let dec = varint_decode_u32(r).into_result().map_err(CodecErr::from);
    assert_eq!(dec, Ok(val));
    assert_eq!(ring_len(*r), 0);
}

fn main() {
    let mut r = ring_new();
    assert_eq!(ring_len(r), 0);
    assert_eq!(ring_free(r), 64);

    // 1. 0, 1, -1 ZigZag roundtrip
    assert_eq!(zigzag_encode_i64(0), 0);
    assert_eq!(zigzag_encode_i64(-1), 1);
    assert_eq!(zigzag_encode_i64(1), 2);
    assert_eq!(zigzag_decode_i64(1), -1);
    check_zigzag_i64(&mut r, 0, 1);
    check_zigzag_i64(&mut r, 1, 1);
    check_zigzag_i64(&mut r, -1, 1);

    // 2. i64::MIN (-9223372036854775808) ZigZag roundtrip
    assert_eq!(zigzag_encode_i64(i64::MIN), u64::MAX);
    check_zigzag_i64(&mut r, i64::MIN, 10);

    // 3. i64::MAX (9223372036854775807) ZigZag roundtrip
    assert_eq!(zigzag_encode_i64(i64::MAX), u64::MAX - 1);
    check_zigzag_i64(&mut r, i64::MAX, 10);

    // 4. u64::MAX 10-byte Varint roundtrip
    assert_eq!(varint_encode_u64(&mut r, u64::MAX).into_result().map_err(CodecErr::from).unwrap(), 10);
    for i in 0..9 {
        assert_eq!(ring_peek_at(r, i).into_result().map_err(CodecErr::from).unwrap(), 0xFF);
    }
    assert_eq!(ring_peek_at(r, 9).into_result().map_err(CodecErr::from).unwrap(), 0x01);
    assert_eq!(varint_decode_u64(&mut r).into_result().map_err(CodecErr::from).unwrap(), u64::MAX);
    assert_eq!(ring_len(r), 0);

    // 5. Overlong >10-byte Varint -> CodecErr::Overlong
    ring_clear(&mut r);
    for _ in 0..11 {
        ring_push_byte(&mut r, 0x80).into_result().map_err(CodecErr::from).unwrap();
    }
    let ovl = varint_decode_u64(&mut r).into_result().map_err(CodecErr::from);
    assert_eq!(ovl, Err(CodecErr::Overlong));

    // 6. 10th-byte overflow (0x02 > 0x01) -> CodecErr::Overflow
    ring_clear(&mut r);
    for _ in 0..9 {
        ring_push_byte(&mut r, 0xFF).into_result().map_err(CodecErr::from).unwrap();
    }
    ring_push_byte(&mut r, 0x02).into_result().map_err(CodecErr::from).unwrap();
    let ovf = varint_decode_u64(&mut r).into_result().map_err(CodecErr::from);
    assert_eq!(ovf, Err(CodecErr::Overflow));

    // 7. Truncated Varint -> CodecErr::Truncated, then complete stream
    ring_clear(&mut r);
    ring_push_byte(&mut r, 0xAC).into_result().map_err(CodecErr::from).unwrap();
    let tr = varint_decode_u64(&mut r).into_result().map_err(CodecErr::from);
    assert_eq!(tr, Err(CodecErr::Truncated));
    ring_push_byte(&mut r, 0x02).into_result().map_err(CodecErr::from).unwrap();
    assert_eq!(varint_decode_u64(&mut r).into_result().map_err(CodecErr::from).unwrap(), 300);

    // 8. Empty ring pop/decode -> CodecErr::Empty
    ring_clear(&mut r);
    assert_eq!(ring_pop_byte(&mut r).into_result().map_err(CodecErr::from), Err(CodecErr::Empty));
    assert_eq!(varint_decode_u64(&mut r).into_result().map_err(CodecErr::from), Err(CodecErr::Empty));
    assert_eq!(varint_decode_i64(&mut r).into_result().map_err(CodecErr::from), Err(CodecErr::Empty));
    assert_eq!(varint_decode_u32(&mut r).into_result().map_err(CodecErr::from), Err(CodecErr::Empty));

    // 9. Full ring push -> CodecErr::Full
    ring_clear(&mut r);
    for i in 0..64u8 {
        assert_eq!(ring_push_byte(&mut r, i).into_result().map_err(CodecErr::from).unwrap(), (i as u64) + 1);
    }
    assert_eq!(ring_push_byte(&mut r, 0x99).into_result().map_err(CodecErr::from), Err(CodecErr::Full));
    for _ in 0..5 {
        ring_pop_byte(&mut r).into_result().map_err(CodecErr::from).unwrap();
    }
    assert_eq!(varint_encode_u64(&mut r, u64::MAX).into_result().map_err(CodecErr::from), Err(CodecErr::Full));
    assert_eq!(ring_len(r), 59);

    // 10. Multi-wraparound push/pop cycles
    ring_clear(&mut r);
    for cycle in 0..500u64 {
        let v = cycle.wrapping_mul(0x9E37_79B9_7F4A_7C15) ^ (cycle << 13);
        let s = if cycle % 2 == 0 { (v >> 1) as i64 } else { -((v >> 1) as i64) };
        check_u64(&mut r, v, varint_encoded_len_u64(v));
        check_zigzag_i64(&mut r, s, varint_encoded_len_u64(zigzag_encode_i64(s)));
    }

    // 11. Mixed multi-value stream across wraparound boundary
    ring_clear(&mut r);
    for _ in 0..53 {
        ring_push_byte(&mut r, 0xAA).into_result().map_err(CodecErr::from).unwrap();
        ring_pop_byte(&mut r).into_result().map_err(CodecErr::from).unwrap();
    }
    assert_eq!(r.head, 53);
    assert_eq!(r.tail, 53);
    varint_encode_u64(&mut r, u64::MAX).into_result().map_err(CodecErr::from).unwrap();
    varint_encode_i64(&mut r, i64::MIN).into_result().map_err(CodecErr::from).unwrap();
    varint_encode_u32(&mut r, u32::MAX).into_result().map_err(CodecErr::from).unwrap();
    varint_encode_i64(&mut r, -4242424242).into_result().map_err(CodecErr::from).unwrap();
    ring_push_byte(&mut r, 0x5A).into_result().map_err(CodecErr::from).unwrap();
    assert_eq!(ring_len(r), 31);

    assert_eq!(varint_decode_u64(&mut r).into_result().map_err(CodecErr::from).unwrap(), u64::MAX);
    assert_eq!(varint_decode_i64(&mut r).into_result().map_err(CodecErr::from).unwrap(), i64::MIN);
    assert_eq!(varint_decode_u32(&mut r).into_result().map_err(CodecErr::from).unwrap(), u32::MAX);
    assert_eq!(varint_decode_i64(&mut r).into_result().map_err(CodecErr::from).unwrap(), -4242424242);
    assert_eq!(ring_pop_byte(&mut r).into_result().map_err(CodecErr::from).unwrap(), 0x5A);
    assert_eq!(ring_len(r), 0);

    // 12. u32 / u8 boundary values
    check_u32(&mut r, 0, 1);
    check_u32(&mut r, 127, 1);
    check_u32(&mut r, 128, 2);
    check_u32(&mut r, 16383, 2);
    check_u32(&mut r, 16384, 3);
    check_u32(&mut r, u32::MAX, 5);
    ring_clear(&mut r);
    for _ in 0..4 {
        ring_push_byte(&mut r, 0xFF).into_result().map_err(CodecErr::from).unwrap();
    }
    ring_push_byte(&mut r, 0x10).into_result().map_err(CodecErr::from).unwrap();
    assert_eq!(varint_decode_u32(&mut r).into_result().map_err(CodecErr::from), Err(CodecErr::Overflow));

    // 13. Throughput benchmark: 1,000,000 Varint+ZigZag i64 encode+decode ops
    ring_clear(&mut r);
    let iters = 1_000_000u64;
    let mut total_bytes = 0u64;
    let mut sink = 0u64;
    let t0 = Instant::now();
    for i in 0..iters {
        let mut v = ((i.wrapping_mul(2654435761)) ^ (i << 17)) as i64;
        if (i & 1) != 0 {
            v = -v;
        }
        let n = varint_encode_i64(&mut r, v).into_result().map_err(CodecErr::from).unwrap();
        total_bytes += n;
        let d = varint_decode_i64(&mut r).into_result().map_err(CodecErr::from).unwrap();
        sink = sink.wrapping_add(d as u64);
    }
    let dt = t0.elapsed().as_secs_f64();
    assert_ne!(sink, 0);
    let ops_per_sec = iters as f64 / dt;
    let mb_per_sec = (total_bytes as f64 / (1024.0 * 1024.0)) / dt;

    println!(
        "Rust #![forbid(unsafe_code)] PASS | 12+ boundary & malformed tests OK | {:.2} M ops/s | {:.1} MB/s (wire)",
        ops_per_sec / 1e6,
        mb_per_sec
    );
}
""")
        host_rs_bin = work / "host_rs"
        run(
            [
                "rustc", "--edition", "2024", "-O", str(host_rs),
                "--extern", f"fmx_varint_ring={rlib}", "-L", str(work),
                "-l", "dylib=fmx_varint_ring", "-C", f"link-arg=-Wl,-rpath,{work}",
                "-o", str(host_rs_bin),
            ],
            cwd=work,
            env=env,
        )
        out_rs = run([str(host_rs_bin)], cwd=work, env=env)
        print(f"[Rust]  {out_rs}")
        print("VARINT RING DUAL-HOST VERIFICATION (C23 ASan+UBSan + Rust #![forbid(unsafe_code)]) PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
