#!/usr/bin/env python3
"""End-to-end dual-host verification for pure-Fermix Standard LZ4 Block Codec.

Verifies:
  1. `fermix check`, `fermix build --lib --release`, `fermix export-h`, `fermix bindgen-rust`
  2. C23 host (-std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-omit-frame-pointer)
  3. Zero-`unsafe` Rust host (`#![forbid(unsafe_code)]`) via auto-generated `bindgen-rust` bindings
  4. Test vectors:
     - Empty input, 1-byte and short (< 12B) inputs, boundary lengths (extended 255 length bytes)
     - Overlapping RLE matches (`offset < match_len`)
     - Hand-crafted standard LZ4 wire-format block decode check
     - Highly repetitive structured logs (compression ratio > 2x)
     - Pseudo-random incompressible data (round-trip within `lz4_compress_bound`)
     - 9 maliciously corrupted / truncated / undersized streams returning `CodecErr` with zero crash / zero ASan+UBSan error
  5. Compression ratio and MB/s throughput benchmarks for both compress and decompress
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LZ4_FMX = Path(__file__).resolve().parent / "lz4.fmx"


def find_fermix_bin() -> Path:
    candidates: list[Path] = []
    cargo_target = os.environ.get("CARGO_TARGET_DIR")
    if cargo_target:
        ct = Path(cargo_target)
        candidates.extend([ct / "release" / "fermix", ct / "debug" / "fermix"])
    candidates.extend([ROOT / "target" / "release" / "fermix", ROOT / "target" / "debug" / "fermix"])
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
        run(["cargo", "build", "--release", "--bin", "fermix"], cwd=ROOT)

    cc = os.environ.get("CC", shutil.which("gcc") or "cc")
    env = os.environ.copy()
    env["CC"] = cc

    with tempfile.TemporaryDirectory(prefix="fmx_lz4_verify_") as td:
        work = Path(td)
        fmx_src = work / "lz4.fmx"
        shutil.copy2(LZ4_FMX, fmx_src)
        env["LD_LIBRARY_PATH"] = f"{work}:{env.get('LD_LIBRARY_PATH', '')}"

        # 1. Check, build .so, export C23 header, generate Rust bindings
        run([str(fermix_bin), "check", str(fmx_src)], cwd=work, env=env)
        so_path = work / "libfmx_lz4.so"
        run(
            [str(fermix_bin), "build", "--lib", "--release", str(fmx_src), "-o", str(so_path)],
            cwd=work,
            env=env,
        )
        run([str(fermix_bin), "export-h", str(fmx_src), "-o", str(work / "fmx_lz4.h")], cwd=work, env=env)
        run([str(fermix_bin), "bindgen-rust", str(fmx_src), "-o", str(work / "fmx_lz4.rs")], cwd=work, env=env)
        print(f"[build] libfmx_lz4.so ({so_path.stat().st_size} bytes), fmx_lz4.h, fmx_lz4.rs OK")

        # 2. Build & run C23 host with ASan + UBSan
        host_c = work / "host_c.c"
        host_c.write_text(r"""
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "fmx_lz4.h"

static double now_sec(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

static int64_t *bytes_to_i64(const uint8_t *buf, size_t len) {
    size_t alloc_len = len > 0 ? len : 1;
    int64_t *out = (int64_t *)calloc(alloc_len, sizeof(int64_t));
    assert(out != NULL);
    for (size_t i = 0; i < len; i++) {
        out[i] = (int64_t)buf[i];
    }
    return out;
}

static int64_t verify_roundtrip(const char *label, const uint8_t *data, size_t len, double min_ratio) {
    int64_t *src_buf = bytes_to_i64(data, len);
    int64_t bound = lz4_compress_bound((int64_t)len);
    size_t comp_cap = (size_t)(bound > 0 ? bound : 1);
    int64_t *comp_buf = (int64_t *)calloc(comp_cap, sizeof(int64_t));
    size_t dec_cap = len > 0 ? len : 1;
    int64_t *dec_buf = (int64_t *)calloc(dec_cap, sizeof(int64_t));
    assert(comp_buf != NULL && dec_buf != NULL);

    fermix_slice_i64_t src_sl = { .ptr = src_buf, .len = len };
    fermix_slice_i64_t comp_sl = { .ptr = comp_buf, .len = comp_cap };
    Lz4Outcome co = lz4_compress(src_sl, (int64_t)len, &comp_sl, (int64_t)comp_cap);
    assert(co.is_ok == 1 && co.err_code == 0);
    assert(co.bytes <= bound);

    fermix_slice_i64_t c_in = { .ptr = comp_buf, .len = (size_t)co.bytes };
    fermix_slice_i64_t dec_sl = { .ptr = dec_buf, .len = dec_cap };
    Lz4Outcome do_res = lz4_decompress(c_in, co.bytes, &dec_sl, (int64_t)len);
    assert(do_res.is_ok == 1 && do_res.err_code == 0);
    assert((size_t)do_res.bytes == len);

    for (size_t i = 0; i < len; i++) {
        assert(dec_buf[i] == src_buf[i]);
    }

    if (min_ratio > 0.0 && co.bytes > 0) {
        double ratio = (double)len / (double)co.bytes;
        assert(ratio >= min_ratio);
    }

    (void)label;
    free(src_buf);
    free(comp_buf);
    free(dec_buf);
    return co.bytes;
}

static void expect_decompress_err(const uint8_t *bad, size_t bad_len, size_t dst_cap, int64_t expected_err) {
    int64_t *src_buf = bytes_to_i64(bad, bad_len);
    size_t alloc_dst = dst_cap > 0 ? dst_cap : 1;
    int64_t *dst_buf = (int64_t *)calloc(alloc_dst, sizeof(int64_t));
    assert(dst_buf != NULL);

    fermix_slice_i64_t src_sl = { .ptr = src_buf, .len = bad_len };
    fermix_slice_i64_t dst_sl = { .ptr = dst_buf, .len = dst_cap };
    Lz4Outcome res = lz4_decompress(src_sl, (int64_t)bad_len, &dst_sl, (int64_t)dst_cap);
    assert(res.is_ok == 0);
    assert(res.err_code == expected_err);

    free(src_buf);
    free(dst_buf);
}

int main(void) {
    // 1. Empty, single byte, short (< 12 bytes), and boundary lengths
    verify_roundtrip("empty", (const uint8_t *)"", 0, 0.0);
    verify_roundtrip("1-byte", (const uint8_t *)"X", 1, 0.0);
    verify_roundtrip("short-6", (const uint8_t *)"Hello!", 6, 0.0);
    verify_roundtrip("short-11", (const uint8_t *)"0123456789A", 11, 0.0);
    verify_roundtrip("exact-12", (const uint8_t *)"0123456789AB", 12, 0.0);

    // 2. Overlapping RLE match (offset = 1 < match_len)
    uint8_t rle[4096];
    memset(rle, 'A', sizeof(rle));
    int64_t rle_comp = verify_roundtrip("rle-4k", rle, sizeof(rle), 100.0);
    assert(rle_comp < 40);

    // 3. Hand-crafted standard LZ4 wire-format vector:
    //    token=0x40 (4 lits, 4-byte match), lits="abcd", offset=4 (0x04,0x00),
    //    final token=0x50 (5 lits, 0 match), lits="xyzw!" -> "abcdabcdxyzw!"
    const uint8_t wire[] = { 0x40, 'a', 'b', 'c', 'd', 0x04, 0x00, 0x50, 'x', 'y', 'z', 'w', '!' };
    int64_t *wire_in = bytes_to_i64(wire, sizeof(wire));
    int64_t wire_out[32] = {0};
    fermix_slice_i64_t w_in = { .ptr = wire_in, .len = sizeof(wire) };
    fermix_slice_i64_t w_out = { .ptr = wire_out, .len = 32 };
    Lz4Outcome wo = lz4_decompress(w_in, (int64_t)sizeof(wire), &w_out, 32);
    assert(wo.is_ok == 1 && wo.bytes == 13);
    const char *expected_wire = "abcdabcdxyzw!";
    for (int i = 0; i < 13; i++) {
        assert(wire_out[i] == (int64_t)(uint8_t)expected_wire[i]);
    }
    free(wire_in);

    // 4. Repetitive structured logs (64 KiB, verify > 2x compression ratio)
    const size_t log_size = 65536;
    uint8_t *logs = (uint8_t *)malloc(log_size);
    assert(logs != NULL);
    const char *tpl = "{\"ts\":\"2026-12-13T22:30:00Z\",\"svc\":\"fermix-lz4\",\"lvl\":\"INFO\",\"msg\":\"block compressed ok\",\"seq\":%04zu}\n";
    size_t pos = 0;
    size_t seq = 0;
    while (pos < log_size) {
        char line[160];
        int n = snprintf(line, sizeof(line), tpl, seq++);
        size_t take = (size_t)n;
        if (pos + take > log_size) take = log_size - pos;
        memcpy(logs + pos, line, take);
        pos += take;
    }
    int64_t log_comp = verify_roundtrip("structured-logs-64k", logs, log_size, 2.0);
    double log_ratio = (double)log_size / (double)log_comp;

    // 5. Pseudo-random incompressible data (64 KiB, xorshift64*)
    const size_t rand_size = 65536;
    uint8_t *rnd = (uint8_t *)malloc(rand_size);
    assert(rnd != NULL);
    uint64_t state = 0x2545F4914F6CDD1DULL;
    for (size_t i = 0; i < rand_size; i++) {
        state ^= state >> 12;
        state ^= state << 25;
        state ^= state >> 27;
        rnd[i] = (uint8_t)((state * 0x2545F4914F6CDD1DULL) >> 56);
    }
    int64_t rand_comp = verify_roundtrip("random-64k", rnd, rand_size, 0.0);
    double rand_ratio = (double)rand_size / (double)rand_comp;

    // 6. Maliciously corrupted / truncated / undersized streams (all must return CodecErr cleanly)
    // err_code: 1 = OutputTooSmall, 2 = TruncatedInput, 3 = InvalidOffset, 4 = CorruptMatch
    const uint8_t bad_zero_off[]    = { 0x40, 'a', 'b', 'c', 'd', 0x00, 0x00, 0x50, '1', '2', '3', '4', '5' };
    const uint8_t bad_oob_off[]     = { 0x40, 'a', 'b', 'c', 'd', 0x05, 0x00, 0x50, '1', '2', '3', '4', '5' };
    const uint8_t bad_trunc_litl[]  = { 0xF0, 0xFF, 0xFF };
    const uint8_t bad_trunc_lit[]   = { 0x50, 'a', 'b' };
    const uint8_t bad_trunc_off[]   = { 0x40, 'a', 'b', 'c', 'd', 0x01 };
    const uint8_t bad_trunc_ml[]    = { 0x4F, 'a', 'b', 'c', 'd', 0x01, 0x00, 0xFF };
    const uint8_t bad_end_match[]   = { 0x40, 'a', 'b', 'c', 'd', 0x01, 0x00 };
    const uint8_t bad_final_ml[]    = { 0x41, 'a', 'b', 'c', 'd' };

    expect_decompress_err(bad_zero_off,   sizeof(bad_zero_off),   64, 3); // InvalidOffset
    expect_decompress_err(bad_oob_off,    sizeof(bad_oob_off),    64, 3); // InvalidOffset
    expect_decompress_err(bad_trunc_litl, sizeof(bad_trunc_litl), 64, 2); // TruncatedInput
    expect_decompress_err(bad_trunc_lit,  sizeof(bad_trunc_lit),  64, 2); // TruncatedInput
    expect_decompress_err(bad_trunc_off,  sizeof(bad_trunc_off),  64, 2); // TruncatedInput
    expect_decompress_err(bad_trunc_ml,   sizeof(bad_trunc_ml),   64, 2); // TruncatedInput
    expect_decompress_err(bad_end_match,  sizeof(bad_end_match),  64, 4); // CorruptMatch
    expect_decompress_err(bad_final_ml,   sizeof(bad_final_ml),   64, 4); // CorruptMatch
    expect_decompress_err(wire,           sizeof(wire),            8, 1); // OutputTooSmall (needs 13)

    // Compress OutputTooSmall check
    int64_t *tiny_src = bytes_to_i64((const uint8_t *)"Hello, Fermix LZ4!", 18);
    int64_t tiny_dst[4] = {0};
    fermix_slice_i64_t ts_sl = { .ptr = tiny_src, .len = 18 };
    fermix_slice_i64_t td_sl = { .ptr = tiny_dst, .len = 4 };
    Lz4Outcome tiny_co = lz4_compress(ts_sl, 18, &td_sl, 4);
    assert(tiny_co.is_ok == 0 && tiny_co.err_code == 1);
    free(tiny_src);

    // 7. Throughput benchmark (64 KiB structured logs x 50 iters)
    const int iters = 50;
    int64_t *b_src = bytes_to_i64(logs, log_size);
    size_t b_cap = (size_t)lz4_compress_bound((int64_t)log_size);
    int64_t *b_comp = (int64_t *)calloc(b_cap, sizeof(int64_t));
    int64_t *b_dec = (int64_t *)calloc(log_size, sizeof(int64_t));
    fermix_slice_i64_t bs = { .ptr = b_src, .len = log_size };
    fermix_slice_i64_t bc = { .ptr = b_comp, .len = b_cap };
    fermix_slice_i64_t bd = { .ptr = b_dec, .len = log_size };

    double t0 = now_sec();
    int64_t last_c = 0;
    for (int i = 0; i < iters; i++) {
        Lz4Outcome o = lz4_compress(bs, (int64_t)log_size, &bc, (int64_t)b_cap);
        assert(o.is_ok == 1);
        last_c = o.bytes;
    }
    double t1 = now_sec();

    fermix_slice_i64_t bc_in = { .ptr = b_comp, .len = (size_t)last_c };
    double t2 = now_sec();
    for (int i = 0; i < iters; i++) {
        Lz4Outcome o = lz4_decompress(bc_in, last_c, &bd, (int64_t)log_size);
        assert(o.is_ok == 1 && (size_t)o.bytes == log_size);
    }
    double t3 = now_sec();

    double total_mb = ((double)log_size * (double)iters) / (1024.0 * 1024.0);
    double comp_mbps = total_mb / (t1 - t0);
    double dec_mbps = total_mb / (t3 - t2);

    printf("C23 (ASan+UBSan) PASS | logs: %zuB -> %" PRId64 "B (%.2fx) | rand: %zuB -> %" PRId64 "B (%.2fx) | RLE: 4096B -> %" PRId64 "B | compress: %.1f MB/s | decompress: %.1f MB/s\n",
           log_size, log_comp, log_ratio, rand_size, rand_comp, rand_ratio, rle_comp, comp_mbps, dec_mbps);

    free(b_src);
    free(b_comp);
    free(b_dec);
    free(logs);
    free(rnd);
    return 0;
}
""")
        host_c_bin = work / "host_c"
        run(
            [
                cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror",
                "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                str(host_c), f"-L{work}", "-lfmx_lz4", f"-Wl,-rpath,{work}",
                "-o", str(host_c_bin),
            ],
            cwd=work,
            env=env,
        )
        out_c = run([str(host_c_bin)], cwd=work, env=env)
        print(f"[C23]  {out_c}")

        # 3. Build & run zero-`unsafe` Rust host (`#![forbid(unsafe_code)]`)
        rlib = work / "libfmx_lz4_rs.rlib"
        run(
            [
                "rustc", "--edition", "2024", "--crate-type", "rlib", "-O",
                str(work / "fmx_lz4.rs"), "-L", str(work), "-l", "dylib=fmx_lz4",
                "-o", str(rlib),
            ],
            cwd=work,
            env=env,
        )
        host_rs = work / "host_rs.rs"
        host_rs.write_text(r"""
#![forbid(unsafe_code)]
extern crate fmx_lz4;

use fmx_lz4::{FermixSlice, lz4_compress, lz4_compress_bound, lz4_decompress};
use std::time::Instant;

fn to_i64_vec(data: &[u8]) -> Vec<i64> {
    data.iter().map(|&b| b as i64).collect()
}

fn roundtrip(data: &[u8], min_ratio: f64) -> i64 {
    let src_vec = to_i64_vec(data);
    let bound = lz4_compress_bound(data.len() as i64);
    let mut comp_vec = vec![0i64; (bound.max(1)) as usize];
    let mut dec_vec = vec![0i64; data.len().max(1)];

    let src_sl = FermixSlice { ptr: src_vec.as_ptr(), len: src_vec.len() };
    let mut comp_sl = FermixSlice { ptr: comp_vec.as_mut_ptr() as *const i64, len: comp_vec.len() };
    let co = lz4_compress(src_sl, data.len() as i64, &mut comp_sl, comp_vec.len() as i64);
    assert_eq!(co.is_ok, 1, "compress failed: {:?}", co);
    assert!(co.bytes <= bound);

    let comp_in = FermixSlice { ptr: comp_vec.as_ptr(), len: co.bytes as usize };
    let mut dec_sl = FermixSlice { ptr: dec_vec.as_mut_ptr() as *const i64, len: dec_vec.len() };
    let do_res = lz4_decompress(comp_in, co.bytes, &mut dec_sl, data.len() as i64);
    assert_eq!(do_res.is_ok, 1, "decompress failed: {:?}", do_res);
    assert_eq!(do_res.bytes as usize, data.len());
    assert_eq!(&dec_vec[..data.len()], &src_vec[..]);

    if min_ratio > 0.0 && co.bytes > 0 {
        let ratio = data.len() as f64 / co.bytes as f64;
        assert!(ratio >= min_ratio, "ratio {ratio:.2} < {min_ratio:.2}");
    }
    co.bytes
}

fn expect_err(bad: &[u8], dst_cap: usize, expected_code: i64) {
    let src_vec = to_i64_vec(bad);
    let mut dst_vec = vec![0i64; dst_cap.max(1)];
    let src_sl = FermixSlice { ptr: src_vec.as_ptr(), len: src_vec.len() };
    let mut dst_sl = FermixSlice { ptr: dst_vec.as_mut_ptr() as *const i64, len: dst_cap };
    let res = lz4_decompress(src_sl, bad.len() as i64, &mut dst_sl, dst_cap as i64);
    assert_eq!(res.is_ok, 0, "expected error for {:?}", bad);
    assert_eq!(res.err_code, expected_code, "wrong err_code: {:?}", res);
}

fn main() {
    // 1. Edge cases
    roundtrip(b"", 0.0);
    roundtrip(b"Z", 0.0);
    roundtrip(b"Hello!", 0.0);
    roundtrip(b"0123456789A", 0.0);
    roundtrip(b"0123456789AB", 0.0);

    // 2. RLE overlapping match
    let rle = vec![b'A'; 4096];
    let rle_c = roundtrip(&rle, 100.0);

    // 3. Structured logs (64 KiB)
    let mut logs = Vec::with_capacity(65536);
    let mut seq = 0usize;
    while logs.len() < 65536 {
        let line = format!(
            "{{\"ts\":\"2026-12-13T22:30:00Z\",\"svc\":\"fermix-lz4\",\"lvl\":\"INFO\",\"msg\":\"block compressed ok\",\"seq\":{:04}}}\n",
            seq
        );
        seq += 1;
        let rem = 65536 - logs.len();
        logs.extend_from_slice(&line.as_bytes()[..rem.min(line.len())]);
    }
    let log_c = roundtrip(&logs, 2.0);

    // 4. Pseudo-random incompressible data (64 KiB)
    let mut rnd = Vec::with_capacity(65536);
    let mut state: u64 = 0x2545_F491_4F6C_DD1D;
    for _ in 0..65536 {
        state ^= state >> 12;
        state ^= state << 25;
        state ^= state >> 27;
        rnd.push((state.wrapping_mul(0x2545_F491_4F6C_DD1D) >> 56) as u8);
    }
    let rnd_c = roundtrip(&rnd, 0.0);

    // 5. Malicious corrupted streams
    expect_err(&[0x40, b'a', b'b', b'c', b'd', 0x00, 0x00, 0x50, b'1', b'2', b'3', b'4', b'5'], 64, 3);
    expect_err(&[0x40, b'a', b'b', b'c', b'd', 0x05, 0x00, 0x50, b'1', b'2', b'3', b'4', b'5'], 64, 3);
    expect_err(&[0xF0, 0xFF, 0xFF], 64, 2);
    expect_err(&[0x50, b'a', b'b'], 64, 2);
    expect_err(&[0x40, b'a', b'b', b'c', b'd', 0x01], 64, 2);
    expect_err(&[0x4F, b'a', b'b', b'c', b'd', 0x01, 0x00, 0xFF], 64, 2);
    expect_err(&[0x40, b'a', b'b', b'c', b'd', 0x01, 0x00], 64, 4);
    expect_err(&[0x41, b'a', b'b', b'c', b'd'], 64, 4);
    expect_err(&[0x40, b'a', b'b', b'c', b'd', 0x04, 0x00, 0x50, b'x', b'y', b'z', b'w', b'!'], 8, 1);

    // 6. Throughput benchmark (64 KiB structured logs x 200 iters)
    let iters = 200usize;
    let src_vec = to_i64_vec(&logs);
    let bound = lz4_compress_bound(logs.len() as i64) as usize;
    let mut comp_vec = vec![0i64; bound];
    let mut dec_vec = vec![0i64; logs.len()];
    let src_sl = FermixSlice { ptr: src_vec.as_ptr(), len: src_vec.len() };
    let mut comp_sl = FermixSlice { ptr: comp_vec.as_mut_ptr() as *const i64, len: comp_vec.len() };
    let mut dec_sl = FermixSlice { ptr: dec_vec.as_mut_ptr() as *const i64, len: dec_vec.len() };

    let t0 = Instant::now();
    let mut last_c = 0i64;
    for _ in 0..iters {
        let o = lz4_compress(src_sl, logs.len() as i64, &mut comp_sl, bound as i64);
        assert_eq!(o.is_ok, 1);
        last_c = o.bytes;
    }
    let dt_c = t0.elapsed().as_secs_f64();

    let comp_in = FermixSlice { ptr: comp_vec.as_ptr(), len: last_c as usize };
    let t1 = Instant::now();
    for _ in 0..iters {
        let o = lz4_decompress(comp_in, last_c, &mut dec_sl, logs.len() as i64);
        assert_eq!(o.is_ok, 1);
        assert_eq!(o.bytes as usize, logs.len());
    }
    let dt_d = t1.elapsed().as_secs_f64();

    let total_mb = (logs.len() * iters) as f64 / (1024.0 * 1024.0);
    println!(
        "Rust #![forbid(unsafe_code)] PASS | logs: {}B -> {}B ({:.2}x) | rand: {}B -> {}B ({:.2}x) | RLE: 4096B -> {}B | compress: {:.1} MB/s | decompress: {:.1} MB/s",
        logs.len(),
        log_c,
        logs.len() as f64 / log_c as f64,
        rnd.len(),
        rnd_c,
        rnd.len() as f64 / rnd_c as f64,
        rle_c,
        total_mb / dt_c,
        total_mb / dt_d
    );
}
""")
        host_rs_bin = work / "host_rs"
        run(
            [
                "rustc", "--edition", "2024", "-O", str(host_rs),
                "--extern", f"fmx_lz4={rlib}", "-L", str(work),
                "-l", "dylib=fmx_lz4", "-C", f"link-arg=-Wl,-rpath,{work}",
                "-o", str(host_rs_bin),
            ],
            cwd=work,
            env=env,
        )
        out_rs = run([str(host_rs_bin)], cwd=work, env=env)
        print(f"[Rust] {out_rs}")
        print("LZ4 BLOCK CODEC DUAL-HOST VERIFICATION (C23 ASan+UBSan + Rust #![forbid(unsafe_code)]) PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
