#!/usr/bin/env python3
"""End-to-end dual-host verification for pure-Fermix Redis RESP2 protocol parser.

Verifies:
  1. Zero `raw(FFI)` / zero `extern "C"` static check on `resp.fmx`
  2. `fermix check`, `fermix build --lib --release`, `fermix export-h`, `fermix bindgen-rust`
  3. C23 host (-std=c23 -O2 -fsanitize=address,undefined -fno-omit-frame-pointer -Wall -Wextra -Werror)
     against valid RESP2 commands, nested arrays, streaming half-packets, and malformed/adversarial inputs
  4. Zero-`unsafe` Rust host (`#![forbid(unsafe_code)]`) using auto-generated safe bindings
     against the same full valid + malformed/adversarial test suite
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESP_FMX = Path(__file__).resolve().parent / "resp.fmx"


def find_fermix_bin() -> Path:
    candidates: list[Path] = []
    cargo_target = os.environ.get("CARGO_TARGET_DIR")
    if cargo_target:
        candidates.append(Path(cargo_target) / "release" / "fermix")
        candidates.append(Path(cargo_target) / "debug" / "fermix")
    candidates.append(ROOT / "target" / "release" / "fermix")
    candidates.append(ROOT / "target" / "debug" / "fermix")
    for cand in candidates:
        if cand.is_file():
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
    # 0. Static purity check: zero raw(FFI) / zero extern "C" in resp.fmx
    resp_src = RESP_FMX.read_text()
    assert "raw(FFI)" not in resp_src or resp_src.count("raw(FFI)") == resp_src.count("//") * 0 + len(
        re.findall(r"//.*raw\(FFI\)", resp_src)
    ), "resp.fmx must contain zero raw(FFI) blocks outside comments"
    non_comment_lines = "\n".join(
        line for line in resp_src.splitlines() if not line.lstrip().startswith("//")
    )
    assert "raw(FFI)" not in non_comment_lines, "resp.fmx must not contain raw(FFI)"
    assert 'extern "C"' not in non_comment_lines, 'resp.fmx must not contain extern "C"'

    fermix_bin = find_fermix_bin()
    if not fermix_bin.exists():
        print(f"Building Stage-0 fermix at {fermix_bin}...")
        run(["cargo", "build", "--release", "--bin", "fermix"], cwd=ROOT)
        fermix_bin = find_fermix_bin()

    cc = os.environ.get("CC", shutil.which("gcc") or "cc")
    env = os.environ.copy()
    env["CC"] = cc

    with tempfile.TemporaryDirectory(prefix="fmx_resp_verify_") as td:
        work = Path(td)
        fmx_src = work / "resp.fmx"
        shutil.copy2(RESP_FMX, fmx_src)
        env["LD_LIBRARY_PATH"] = f"{work}:{env.get('LD_LIBRARY_PATH', '')}"

        # 1. Check, build .so, export C23 header, and generate safe Rust bindings
        run([str(fermix_bin), "check", str(fmx_src)], cwd=work, env=env)
        so_path = work / "libfmx_resp.so"
        run(
            [str(fermix_bin), "build", "--lib", "--release", str(fmx_src), "-o", str(so_path)],
            cwd=work,
            env=env,
        )
        run([str(fermix_bin), "export-h", str(fmx_src), "-o", str(work / "fmx_resp.h")], cwd=work, env=env)
        run([str(fermix_bin), "bindgen-rust", str(fmx_src), "-o", str(work / "fmx_resp.rs")], cwd=work, env=env)

        hdr_text = (work / "fmx_resp.h").read_text()
        m = re.search(r"(fermix_v1__fmx_resp__RespParser_vwt__[a-f0-9]+)", hdr_text)
        assert m, "VWT symbol for RespParser not found in fmx_resp.h"
        vwt_sym = m.group(1)

        # 2. Build & run C23 host with -std=c23 -O2 -fsanitize=address,undefined -Wall -Wextra -Werror
        host_c = work / "host_c.c"
        host_c.write_text(f"""\
#include <assert.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "fmx_resp.h"

enum {{
    KIND_ERR = 0,
    KIND_SIMPLE_STR = 1,
    KIND_ERROR = 2,
    KIND_INTEGER = 3,
    KIND_BULK_STR = 4,
    KIND_NULL_BULK = 5,
    KIND_ARRAY = 6,
    KIND_NULL_ARRAY = 7
}};

enum {{
    ERR_OK = 0,
    ERR_INCOMPLETE = 1,
    ERR_INVALID_PREFIX = 2,
    ERR_INVALID_LENGTH = 3,
    ERR_INVALID_INTEGER = 4,
    ERR_MISSING_CRLF = 5,
    ERR_NESTING_TOO_DEEP = 6
}};

static RespParser *alloc_parser(const FermixValueWitnessTable *vwt) {{
    size_t align = vwt->align < 8 ? 8 : vwt->align;
    size_t size = vwt->size;
    size_t rem = size % align;
    if (rem != 0) {{
        size += (align - rem);
    }}
    RespParser *p = (RespParser *)aligned_alloc(align, size);
    assert(p != NULL);
    vwt->init_default(p);
    resp_parser_reset(p);
    return p;
}}

static void free_parser(const FermixValueWitnessTable *vwt, RespParser *p) {{
    vwt->destroy(p);
    free(p);
}}

static void feed_bytes(RespParser *p, const char *data, size_t len) {{
    for (size_t i = 0; i < len; i++) {{
        int64_t ok = resp_parser_feed_byte(p, (unsigned char)data[i]);
        assert(ok == 1);
    }}
}}

static void assert_slice_eq(RespParser *p, int64_t offset, int64_t len, const char *expected) {{
    size_t elen = strlen(expected);
    assert((size_t)len == elen);
    for (size_t i = 0; i < elen; i++) {{
        int64_t b = resp_parser_get_byte(p, offset + (int64_t)i);
        assert(b == (unsigned char)expected[i]);
    }}
}}

static void assert_parse_err(const FermixValueWitnessTable *vwt, const char *input, int64_t expected_err) {{
    RespParser *p = alloc_parser(vwt);
    feed_bytes(p, input, strlen(input));
    RespTokenInfo r = resp_parser_parse_frame(p);
    assert(r.kind == KIND_ERR);
    assert(r.err_code == expected_err);
    assert(resp_parser_cursor(p) == 0);
    assert(resp_parser_frames_parsed(p) == 0);
    free_parser(vwt, p);
}}

int main(void) {{
    const FermixValueWitnessTable *vwt = {vwt_sym}();
    assert(vwt != NULL && vwt->magic == FERMIX_VWT_MAGIC);
    int valid_passed = 0;
    int malformed_passed = 0;

    // 1. SET key value
    {{
        RespParser *p = alloc_parser(vwt);
        const char *msg = "*3\\r\\n$3\\r\\nSET\\r\\n$3\\r\\nkey\\r\\n$5\\r\\nvalue\\r\\n";
        feed_bytes(p, msg, strlen(msg));
        RespTokenInfo r = resp_parser_parse_frame(p);
        assert(r.err_code == ERR_OK && r.kind == KIND_ARRAY && r.int_val == 3);
        assert(resp_parser_token_count(p) == 4);
        RespTokenInfo t1 = resp_parser_get_token(p, 1);
        RespTokenInfo t2 = resp_parser_get_token(p, 2);
        RespTokenInfo t3 = resp_parser_get_token(p, 3);
        assert(t1.kind == KIND_BULK_STR && t2.kind == KIND_BULK_STR && t3.kind == KIND_BULK_STR);
        assert_slice_eq(p, t1.offset, t1.len, "SET");
        assert_slice_eq(p, t2.offset, t2.len, "key");
        assert_slice_eq(p, t3.offset, t3.len, "value");
        assert(resp_parser_cursor(p) == (int64_t)strlen(msg));
        assert(resp_parser_frames_parsed(p) == 1);
        free_parser(vwt, p);
        valid_passed++;
    }}

    // 2. GET key
    {{
        RespParser *p = alloc_parser(vwt);
        const char *msg = "*2\\r\\n$3\\r\\nGET\\r\\n$3\\r\\nkey\\r\\n";
        feed_bytes(p, msg, strlen(msg));
        RespTokenInfo r = resp_parser_parse_frame(p);
        assert(r.err_code == ERR_OK && r.kind == KIND_ARRAY && r.int_val == 2);
        assert(resp_parser_token_count(p) == 3);
        assert_slice_eq(p, resp_parser_get_token(p, 1).offset, resp_parser_get_token(p, 1).len, "GET");
        assert_slice_eq(p, resp_parser_get_token(p, 2).offset, resp_parser_get_token(p, 2).len, "key");
        free_parser(vwt, p);
        valid_passed++;
    }}

    // 3. MSET k1 v1 k2 v2
    {{
        RespParser *p = alloc_parser(vwt);
        const char *msg = "*5\\r\\n$4\\r\\nMSET\\r\\n$2\\r\\nk1\\r\\n$2\\r\\nv1\\r\\n$2\\r\\nk2\\r\\n$2\\r\\nv2\\r\\n";
        feed_bytes(p, msg, strlen(msg));
        RespTokenInfo r = resp_parser_parse_frame(p);
        assert(r.err_code == ERR_OK && r.kind == KIND_ARRAY && r.int_val == 5);
        assert(resp_parser_token_count(p) == 6);
        const char *expected[5] = {{"MSET", "k1", "v1", "k2", "v2"}};
        for (int i = 0; i < 5; i++) {{
            RespTokenInfo tk = resp_parser_get_token(p, i + 1);
            assert(tk.kind == KIND_BULK_STR && tk.depth == 1);
            assert_slice_eq(p, tk.offset, tk.len, expected[i]);
        }}
        free_parser(vwt, p);
        valid_passed++;
    }}

    // 4. +OK CRLF
    {{
        RespParser *p = alloc_parser(vwt);
        feed_bytes(p, "+OK\\r\\n", 5);
        RespTokenInfo r = resp_parser_parse_frame(p);
        assert(r.err_code == ERR_OK && r.kind == KIND_SIMPLE_STR);
        assert_slice_eq(p, r.offset, r.len, "OK");
        free_parser(vwt, p);
        valid_passed++;
    }}

    // 5. -ERR unknown CRLF
    {{
        RespParser *p = alloc_parser(vwt);
        const char *msg = "-ERR unknown\\r\\n";
        feed_bytes(p, msg, strlen(msg));
        RespTokenInfo r = resp_parser_parse_frame(p);
        assert(r.err_code == ERR_OK && r.kind == KIND_ERROR);
        assert_slice_eq(p, r.offset, r.len, "ERR unknown");
        free_parser(vwt, p);
        valid_passed++;
    }}

    // 6. :1000 CRLF
    {{
        RespParser *p = alloc_parser(vwt);
        feed_bytes(p, ":1000\\r\\n", 7);
        RespTokenInfo r = resp_parser_parse_frame(p);
        assert(r.err_code == ERR_OK && r.kind == KIND_INTEGER && r.int_val == 1000);
        free_parser(vwt, p);
        valid_passed++;
    }}

    // 7. :-42 CRLF
    {{
        RespParser *p = alloc_parser(vwt);
        feed_bytes(p, ":-42\\r\\n", 6);
        RespTokenInfo r = resp_parser_parse_frame(p);
        assert(r.err_code == ERR_OK && r.kind == KIND_INTEGER && r.int_val == -42);
        free_parser(vwt, p);
        valid_passed++;
    }}

    // 8. Null Bulk String ($-1) & Null Array (*-1)
    {{
        RespParser *p = alloc_parser(vwt);
        feed_bytes(p, "$-1\\r\\n*-1\\r\\n", 10);
        RespTokenInfo r1 = resp_parser_parse_frame(p);
        assert(r1.err_code == ERR_OK && r1.kind == KIND_NULL_BULK && r1.int_val == -1);
        RespTokenInfo r2 = resp_parser_parse_frame(p);
        assert(r2.err_code == ERR_OK && r2.kind == KIND_NULL_ARRAY && r2.int_val == -1);
        assert(resp_parser_frames_parsed(p) == 2);
        free_parser(vwt, p);
        valid_passed++;
    }}

    // 9. Nested array: [[1, +hi], bar]
    {{
        RespParser *p = alloc_parser(vwt);
        const char *msg = "*2\\r\\n*2\\r\\n:1\\r\\n+hi\\r\\n$3\\r\\nbar\\r\\n";
        feed_bytes(p, msg, strlen(msg));
        RespTokenInfo r = resp_parser_parse_frame(p);
        assert(r.err_code == ERR_OK && r.kind == KIND_ARRAY && r.int_val == 2);
        assert(resp_parser_token_count(p) == 5);
        RespTokenInfo t0 = resp_parser_get_token(p, 0);
        RespTokenInfo t1 = resp_parser_get_token(p, 1);
        RespTokenInfo t2 = resp_parser_get_token(p, 2);
        RespTokenInfo t3 = resp_parser_get_token(p, 3);
        RespTokenInfo t4 = resp_parser_get_token(p, 4);
        assert(t0.kind == KIND_ARRAY && t0.int_val == 2 && t0.depth == 0);
        assert(t1.kind == KIND_ARRAY && t1.int_val == 2 && t1.depth == 1);
        assert(t2.kind == KIND_INTEGER && t2.int_val == 1 && t2.depth == 2);
        assert(t3.kind == KIND_SIMPLE_STR && t3.depth == 2);
        assert_slice_eq(p, t3.offset, t3.len, "hi");
        assert(t4.kind == KIND_BULK_STR && t4.depth == 1);
        assert_slice_eq(p, t4.offset, t4.len, "bar");
        free_parser(vwt, p);
        valid_passed++;
    }}

    // 10. Streaming half-packet reassembly
    {{
        RespParser *p = alloc_parser(vwt);
        const char *part1 = "*2\\r\\n$3\\r\\nGE";
        const char *part2 = "T\\r\\n$3\\r\\nkey\\r\\n";
        feed_bytes(p, part1, strlen(part1));
        RespTokenInfo r1 = resp_parser_parse_frame(p);
        assert(r1.kind == KIND_ERR && r1.err_code == ERR_INCOMPLETE);
        assert(resp_parser_cursor(p) == 0);
        feed_bytes(p, part2, strlen(part2));
        RespTokenInfo r2 = resp_parser_parse_frame(p);
        assert(r2.err_code == ERR_OK && r2.kind == KIND_ARRAY && r2.int_val == 2);
        assert_slice_eq(p, resp_parser_get_token(p, 1).offset, resp_parser_get_token(p, 1).len, "GET");
        assert_slice_eq(p, resp_parser_get_token(p, 2).offset, resp_parser_get_token(p, 2).len, "key");
        free_parser(vwt, p);
        valid_passed++;
    }}

    // Malformed / adversarial test vectors (must all return deterministic ParseErr)
    assert_parse_err(vwt, "", ERR_INCOMPLETE); malformed_passed++;
    assert_parse_err(vwt, "+OK", ERR_INCOMPLETE); malformed_passed++;
    assert_parse_err(vwt, "+OK\\r", ERR_INCOMPLETE); malformed_passed++;
    assert_parse_err(vwt, "*2\\r\\n$3\\r\\nGET\\r\\n", ERR_INCOMPLETE); malformed_passed++;
    assert_parse_err(vwt, "$5\\r\\nabc", ERR_INCOMPLETE); malformed_passed++;
    assert_parse_err(vwt, "$5\\r\\nabcde\\r", ERR_INCOMPLETE); malformed_passed++;
    assert_parse_err(vwt, "?foo\\r\\n", ERR_INVALID_PREFIX); malformed_passed++;
    assert_parse_err(vwt, "$-2\\r\\n", ERR_INVALID_LENGTH); malformed_passed++;
    assert_parse_err(vwt, "*-5\\r\\n", ERR_INVALID_LENGTH); malformed_passed++;
    assert_parse_err(vwt, ":abc\\r\\n", ERR_INVALID_INTEGER); malformed_passed++;
    assert_parse_err(vwt, ":-\\r\\n", ERR_INVALID_INTEGER); malformed_passed++;
    assert_parse_err(vwt, ":99999999999999999999999\\r\\n", ERR_INVALID_INTEGER); malformed_passed++;
    assert_parse_err(vwt, "$abc\\r\\n", ERR_INVALID_LENGTH); malformed_passed++;
    assert_parse_err(vwt, "*xyz\\r\\n", ERR_INVALID_LENGTH); malformed_passed++;
    assert_parse_err(vwt, "+OK\\n", ERR_MISSING_CRLF); malformed_passed++;
    assert_parse_err(vwt, "+OK\\rX", ERR_MISSING_CRLF); malformed_passed++;
    assert_parse_err(vwt, "$3\\r\\nabcXX", ERR_MISSING_CRLF); malformed_passed++;
    {{
        // Nesting too deep (18 nested arrays > max depth 16)
        RespParser *p = alloc_parser(vwt);
        for (int i = 0; i < 18; i++) {{
            feed_bytes(p, "*1\\r\\n", 4);
        }}
        feed_bytes(p, ":1\\r\\n", 4);
        RespTokenInfo r = resp_parser_parse_frame(p);
        assert(r.kind == KIND_ERR && r.err_code == ERR_NESTING_TOO_DEEP);
        free_parser(vwt, p);
        malformed_passed++;
    }}

    printf("C23 ASan+UBSan PASS: %d valid + %d malformed/adversarial vectors (vwt.size=%zuB)\\n",
           valid_passed, malformed_passed, vwt->size);
    return 0;
}}
""")
        host_c_bin = work / "host_c"
        run(
            [
                cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror",
                "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                str(host_c), f"-L{work}", "-lfmx_resp", f"-Wl,-rpath,{work}",
                "-o", str(host_c_bin),
            ],
            cwd=work,
            env=env,
        )
        out_c = run([str(host_c_bin)], cwd=work, env=env)
        print(f"[C23]  {out_c}")

        # 3. Build & run zero-`unsafe` Rust host (`#![forbid(unsafe_code)]`)
        rlib = work / "libfmx_resp_rs.rlib"
        run(
            [
                "rustc", "--edition", "2024", "--crate-type", "rlib", "-O",
                str(work / "fmx_resp.rs"), "-L", str(work), "-l", "dylib=fmx_resp",
                "-o", str(rlib),
            ],
            cwd=work,
            env=env,
        )
        host_rs = work / "host_rs.rs"
        host_rs.write_text("""\
#![forbid(unsafe_code)]
extern crate fmx_resp;
use fmx_resp::{
    RespParser, resp_parser_cursor, resp_parser_feed_byte, resp_parser_frames_parsed,
    resp_parser_get_byte, resp_parser_get_token, resp_parser_parse_frame, resp_parser_reset,
    resp_parser_token_count,
};

const KIND_ERR: i64 = 0;
const KIND_SIMPLE_STR: i64 = 1;
const KIND_ERROR: i64 = 2;
const KIND_INTEGER: i64 = 3;
const KIND_BULK_STR: i64 = 4;
const KIND_NULL_BULK: i64 = 5;
const KIND_ARRAY: i64 = 6;
const KIND_NULL_ARRAY: i64 = 7;

const ERR_OK: i64 = 0;
const ERR_INCOMPLETE: i64 = 1;
const ERR_INVALID_PREFIX: i64 = 2;
const ERR_INVALID_LENGTH: i64 = 3;
const ERR_INVALID_INTEGER: i64 = 4;
const ERR_MISSING_CRLF: i64 = 5;
const ERR_NESTING_TOO_DEEP: i64 = 6;

fn feed(p: &mut RespParser, data: &[u8]) {
    for &b in data {
        assert_eq!(resp_parser_feed_byte(p, b as i64), 1);
    }
}

fn read_slice(p: &mut RespParser, offset: i64, len: i64) -> String {
    let mut bytes = Vec::with_capacity(len as usize);
    for i in 0..len {
        let b = resp_parser_get_byte(p, offset + i);
        assert!(b >= 0 && b <= 255);
        bytes.push(b as u8);
    }
    String::from_utf8(bytes).expect("valid utf-8")
}

fn assert_err(input: &[u8], expected_err: i64) {
    let mut p = RespParser::new();
    resp_parser_reset(&mut p);
    feed(&mut p, input);
    let r = resp_parser_parse_frame(&mut p);
    assert_eq!(r.kind, KIND_ERR);
    assert_eq!(r.err_code, expected_err);
    assert_eq!(resp_parser_cursor(&mut p), 0);
    assert_eq!(resp_parser_frames_parsed(&mut p), 0);
}

fn main() {
    let mut valid_passed = 0usize;
    let mut malformed_passed = 0usize;
    let runtime_size;

    // 1. SET key value
    {
        let mut p = RespParser::new();
        runtime_size = p.runtime_size();
        resp_parser_reset(&mut p);
        feed(&mut p, b"*3\\r\\n$3\\r\\nSET\\r\\n$3\\r\\nkey\\r\\n$5\\r\\nvalue\\r\\n");
        let r = resp_parser_parse_frame(&mut p);
        assert_eq!((r.err_code, r.kind, r.int_val), (ERR_OK, KIND_ARRAY, 3));
        let t1 = resp_parser_get_token(&mut p, 1);
        let t2 = resp_parser_get_token(&mut p, 2);
        let t3 = resp_parser_get_token(&mut p, 3);
        assert_eq!(read_slice(&mut p, t1.offset, t1.len), "SET");
        assert_eq!(read_slice(&mut p, t2.offset, t2.len), "key");
        assert_eq!(read_slice(&mut p, t3.offset, t3.len), "value");
        valid_passed += 1;
    }

    // 2. GET key
    {
        let mut p = RespParser::new();
        resp_parser_reset(&mut p);
        feed(&mut p, b"*2\\r\\n$3\\r\\nGET\\r\\n$3\\r\\nkey\\r\\n");
        let r = resp_parser_parse_frame(&mut p);
        assert_eq!((r.err_code, r.kind, r.int_val), (ERR_OK, KIND_ARRAY, 2));
        let t1 = resp_parser_get_token(&mut p, 1);
        let t2 = resp_parser_get_token(&mut p, 2);
        assert_eq!(read_slice(&mut p, t1.offset, t1.len), "GET");
        assert_eq!(read_slice(&mut p, t2.offset, t2.len), "key");
        valid_passed += 1;
    }

    // 3. MSET k1 v1 k2 v2
    {
        let mut p = RespParser::new();
        resp_parser_reset(&mut p);
        feed(&mut p, b"*5\\r\\n$4\\r\\nMSET\\r\\n$2\\r\\nk1\\r\\n$2\\r\\nv1\\r\\n$2\\r\\nk2\\r\\n$2\\r\\nv2\\r\\n");
        let r = resp_parser_parse_frame(&mut p);
        assert_eq!((r.err_code, r.kind, r.int_val), (ERR_OK, KIND_ARRAY, 5));
        let expected = ["MSET", "k1", "v1", "k2", "v2"];
        for (i, exp) in expected.iter().enumerate() {
            let tk = resp_parser_get_token(&mut p, (i + 1) as i64);
            assert_eq!(tk.kind, KIND_BULK_STR);
            assert_eq!(read_slice(&mut p, tk.offset, tk.len), *exp);
        }
        valid_passed += 1;
    }

    // 4. +OK, -ERR unknown, :1000, :-42, $-1, *-1
    {
        let mut p = RespParser::new();
        resp_parser_reset(&mut p);
        feed(&mut p, b"+OK\\r\\n-ERR unknown\\r\\n:1000\\r\\n:-42\\r\\n$-1\\r\\n*-1\\r\\n");

        let r1 = resp_parser_parse_frame(&mut p);
        assert_eq!((r1.err_code, r1.kind), (ERR_OK, KIND_SIMPLE_STR));
        assert_eq!(read_slice(&mut p, r1.offset, r1.len), "OK");
        valid_passed += 1;

        let r2 = resp_parser_parse_frame(&mut p);
        assert_eq!((r2.err_code, r2.kind), (ERR_OK, KIND_ERROR));
        assert_eq!(read_slice(&mut p, r2.offset, r2.len), "ERR unknown");
        valid_passed += 1;

        let r3 = resp_parser_parse_frame(&mut p);
        assert_eq!((r3.err_code, r3.kind, r3.int_val), (ERR_OK, KIND_INTEGER, 1000));
        valid_passed += 1;

        let r4 = resp_parser_parse_frame(&mut p);
        assert_eq!((r4.err_code, r4.kind, r4.int_val), (ERR_OK, KIND_INTEGER, -42));
        valid_passed += 1;

        let r5 = resp_parser_parse_frame(&mut p);
        assert_eq!((r5.err_code, r5.kind, r5.int_val), (ERR_OK, KIND_NULL_BULK, -1));
        let r6 = resp_parser_parse_frame(&mut p);
        assert_eq!((r6.err_code, r6.kind, r6.int_val), (ERR_OK, KIND_NULL_ARRAY, -1));
        assert_eq!(resp_parser_frames_parsed(&mut p), 6);
        valid_passed += 1;
    }

    // 5. Nested array: [[1, +hi], bar]
    {
        let mut p = RespParser::new();
        resp_parser_reset(&mut p);
        feed(&mut p, b"*2\\r\\n*2\\r\\n:1\\r\\n+hi\\r\\n$3\\r\\nbar\\r\\n");
        let r = resp_parser_parse_frame(&mut p);
        assert_eq!((r.err_code, r.kind, r.int_val), (ERR_OK, KIND_ARRAY, 2));
        assert_eq!(resp_parser_token_count(&mut p), 5);
        assert_eq!(resp_parser_get_token(&mut p, 1).kind, KIND_ARRAY);
        assert_eq!(resp_parser_get_token(&mut p, 2).int_val, 1);
        let t3 = resp_parser_get_token(&mut p, 3);
        assert_eq!(read_slice(&mut p, t3.offset, t3.len), "hi");
        let t4 = resp_parser_get_token(&mut p, 4);
        assert_eq!(read_slice(&mut p, t4.offset, t4.len), "bar");
        valid_passed += 1;
    }

    // 6. Half-packet streaming retry
    {
        let mut p = RespParser::new();
        resp_parser_reset(&mut p);
        feed(&mut p, b"$5\\r\\nhe");
        let r1 = resp_parser_parse_frame(&mut p);
        assert_eq!((r1.kind, r1.err_code), (KIND_ERR, ERR_INCOMPLETE));
        feed(&mut p, b"llo\\r\\n");
        let r2 = resp_parser_parse_frame(&mut p);
        assert_eq!((r2.err_code, r2.kind), (ERR_OK, KIND_BULK_STR));
        assert_eq!(read_slice(&mut p, r2.offset, r2.len), "hello");
        valid_passed += 1;
    }

    // Malformed / adversarial vectors
    let bad_cases: &[(&[u8], i64)] = &[
        (b"", ERR_INCOMPLETE),
        (b"+OK", ERR_INCOMPLETE),
        (b"+OK\\r", ERR_INCOMPLETE),
        (b"*2\\r\\n$3\\r\\nGET\\r\\n", ERR_INCOMPLETE),
        (b"$5\\r\\nabc", ERR_INCOMPLETE),
        (b"$5\\r\\nabcde\\r", ERR_INCOMPLETE),
        (b"?foo\\r\\n", ERR_INVALID_PREFIX),
        (b"$-2\\r\\n", ERR_INVALID_LENGTH),
        (b"*-5\\r\\n", ERR_INVALID_LENGTH),
        (b":abc\\r\\n", ERR_INVALID_INTEGER),
        (b":-\\r\\n", ERR_INVALID_INTEGER),
        (b":99999999999999999999999\\r\\n", ERR_INVALID_INTEGER),
        (b"$abc\\r\\n", ERR_INVALID_LENGTH),
        (b"*xyz\\r\\n", ERR_INVALID_LENGTH),
        (b"+OK\\n", ERR_MISSING_CRLF),
        (b"+OK\\rX", ERR_MISSING_CRLF),
        (b"$3\\r\\nabcXX", ERR_MISSING_CRLF),
    ];
    for &(input, expected_err) in bad_cases {
        assert_err(input, expected_err);
        malformed_passed += 1;
    }
    // Deep nesting (> 16)
    {
        let mut deep = Vec::new();
        for _ in 0..18 {
            deep.extend_from_slice(b"*1\\r\\n");
        }
        deep.extend_from_slice(b":1\\r\\n");
        assert_err(&deep, ERR_NESTING_TOO_DEEP);
        malformed_passed += 1;
    }

    println!(
        "Rust #![forbid(unsafe_code)] PASS: {} valid + {} malformed/adversarial vectors (vwt.size={}B)",
        valid_passed, malformed_passed, runtime_size
    );
}
""")
        host_rs_bin = work / "host_rs"
        run(
            [
                "rustc", "--edition", "2024", "-O", str(host_rs),
                "--extern", f"fmx_resp={rlib}", "-L", str(work),
                "-l", "dylib=fmx_resp", "-C", f"link-arg=-Wl,-rpath,{work}",
                "-o", str(host_rs_bin),
            ],
            cwd=work,
            env=env,
        )
        out_rs = run([str(host_rs_bin)], cwd=work, env=env)
        print(f"[Rust] {out_rs}")

        assert "PASS:" in out_c and "PASS:" in out_rs
        print("RESP2 DUAL-HOST (C23 ASan+UBSan + Rust #![forbid(unsafe_code)]) VERIFICATION PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
