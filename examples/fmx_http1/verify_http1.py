#!/usr/bin/env python3
"""End-to-end dual-host verification for pure-Fermix Adversarial HTTP/1.1 Parser.

Verifies:
  1. Zero `raw(FFI)`, `using(FFI)`, `extern "C"`, or `as *void` in `fmx_http1.fmx`
  2. `fermix check`, `fermix export-h`, `fermix bindgen-rust`, `fermix build --lib --emit-c`
  3. C23 host (-std=c23 -O1 -Wall -Wextra -Werror -fsanitize=address,undefined)
     with `ASAN_OPTIONS=detect_leaks=1` verifying VWT `destroy` cascades `Drop`
     on `SafeString` + `VecI64` inside `resilient struct HttpRequest` with 0 bytes leaked
  4. Zero-`unsafe` Rust host (`#![forbid(unsafe_code)]`) using `FermixResult::into_result()`
     and `HttpRequest` RAII wrapper
  5. 5 valid HTTP/1.1 & HTTP/1.0 requests + 18 adversarial/malformed HTTP/1.1 inputs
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
FMX_SRC = Path(__file__).resolve().parent / "fmx_http1.fmx"
STD_C = ROOT / "crates" / "fermix-std" / "runtime" / "fermix_std.c"
STD_INC = ROOT / "crates" / "fermix-std" / "runtime"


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


def assert_pure_fermix_business_code(path: Path) -> None:
    src = "\n".join(line for line in path.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("//"))
    forbidden = [
        ("raw(FFI)", re.compile(r"\braw\s*\(\s*FFI\s*\)")),
        ("using(FFI)", re.compile(r"\busing\s*\(\s*FFI\s*\)")),
        ('extern "C"', re.compile(r'\bextern\s+"C"')),
        ("as *void", re.compile(r"\bas\s+\*void\b")),
    ]
    for label, pat in forbidden:
        if pat.search(src):
            raise AssertionError(f"Business code {path} must not contain `{label}`")


def extract_vwt_symbol(header_text: str) -> str:
    m = re.search(
        r"const\s+fermix_vwt_t\*\s+(fermix_v1__fmx_http1__HttpRequest_vwt__[0-9a-f]+)\s*\(\s*void\s*\)",
        header_text,
    )
    if not m:
        raise RuntimeError("Could not locate HttpRequest VWT symbol in generated fmx_http1.h")
    return m.group(1)


def main() -> int:
    assert_pure_fermix_business_code(FMX_SRC)
    fermix_bin = find_fermix_bin()
    if not fermix_bin.exists():
        raise FileNotFoundError(f"fermix binary not found at {fermix_bin}")

    cc = os.environ.get("CC", shutil.which("gcc") or "gcc")
    env = os.environ.copy()
    env["CC"] = cc

    with tempfile.TemporaryDirectory(prefix="fmx_http1_verify_") as td:
        work = Path(td)
        env["LD_LIBRARY_PATH"] = f"{work}:{env.get('LD_LIBRARY_PATH', '')}"

        # 1. Check, export-h, bindgen-rust, emit-c
        run([str(fermix_bin), "check", str(FMX_SRC)], cwd=ROOT, env=env)
        h_path = work / "fmx_http1.h"
        rs_path = work / "fmx_http1.rs"
        c_path = work / "fmx_http1.c"
        run([str(fermix_bin), "export-h", str(FMX_SRC), "-o", str(h_path)], cwd=ROOT, env=env)
        run([str(fermix_bin), "bindgen-rust", str(FMX_SRC), "-o", str(rs_path)], cwd=ROOT, env=env)
        c_src = run([str(fermix_bin), "build", "--lib", "--emit-c", str(FMX_SRC)], cwd=ROOT, env=env)
        c_path.write_text(c_src + "\n", encoding="utf-8")

        vwt_sym = extract_vwt_symbol(h_path.read_text(encoding="utf-8"))
        print(f"[build] check, export-h, bindgen-rust, emit-c OK (VWT={vwt_sym})")

        # 2. Build ASan+UBSan shared library + C23 host
        so_asan = work / "libfmx_http1_asan.so"
        run(
            [
                cc, "-std=c23", "-O1", "-shared", "-fPIC",
                "-Wall", "-Wextra", "-Werror",
                "-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-g",
                f"-I{STD_INC}", str(c_path), str(STD_C),
                "-lpthread", "-o", str(so_asan),
            ],
            cwd=work,
            env=env,
        )

        host_c = work / "host_c.c"
        host_c_src = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "fmx_http1.h"

static HttpRequest *alloc_req(const fermix_vwt_t *vwt) {
    assert(vwt != NULL);
    assert(vwt->magic == FERMIX_VWT_MAGIC);
    assert((vwt->flags & 1u) != 0u);
    size_t align = vwt->align < 16 ? 16 : vwt->align;
    size_t size = ((vwt->stride + align - 1) / align) * align;
    HttpRequest *req = (HttpRequest *)aligned_alloc(align, size);
    assert(req != NULL);
    vwt->init_default(req);
    return req;
}

static void free_req(const fermix_vwt_t *vwt, HttpRequest *req) {
    vwt->destroy(req);
    free(req);
}

static void expect_ok(
    const fermix_vwt_t *vwt,
    const char *raw,
    size_t len,
    uint32_t expected_method,
    uint32_t expected_minor,
    int64_t expected_headers,
    int64_t expected_body_len,
    const char *expected_target
) {
    HttpRequest *req = alloc_req(vwt);
    fermix_slice_u8_t sl = { .ptr = (uint8_t *)(uintptr_t)raw, .len = len };
    auto res = http_parse_request(sl, req);
    assert(res.tag == 0);
    assert(res.payload.ok.method_code == expected_method);
    assert(res.payload.ok.version_minor == expected_minor);
    assert(res.payload.ok.header_count == expected_headers);
    assert(res.payload.ok.body_len == expected_body_len);
    assert((size_t)res.payload.ok.target_len == strlen(expected_target));
    assert(memcmp(raw + res.payload.ok.target_start, expected_target, (size_t)res.payload.ok.target_len) == 0);

    auto mres = http_request_method(req);
    assert(mres.tag == 0);
    assert(mres.payload.ok.tag == expected_method);
    assert(http_request_header_count(req) == expected_headers);
    assert(http_request_diag_len(req) > 0);

    free_req(vwt, req);
}

static void expect_err(
    const fermix_vwt_t *vwt,
    const char *label,
    const char *raw,
    size_t len,
    uint32_t expected_err_tag
) {
    HttpRequest *req = alloc_req(vwt);
    fermix_slice_u8_t sl = { .ptr = (uint8_t *)(uintptr_t)raw, .len = len };
    auto res = http_parse_request(sl, req);
    if (res.tag != 1 || res.payload.err.tag != expected_err_tag) {
        fprintf(stderr, "FAIL [%s]: got tag=%u err=%u, expected err=%u\n",
                label, res.tag, res.payload.err.tag, expected_err_tag);
        abort();
    }
    free_req(vwt, req);
}

int main(void) {
    const fermix_vwt_t *vwt = __VWT_SYM__();

    // --- 5 Valid HTTP/1.1 & HTTP/1.0 requests ---
    const char *v_get = "GET /index.html HTTP/1.1\r\nHost: example.com\r\nUser-Agent: fmx/1.0\r\n\r\n";
    expect_ok(vwt, v_get, strlen(v_get), HttpMethod_Get, 1, 2, 0, "/index.html");

    const char *v_post = "POST /api/v1/items HTTP/1.1\r\nHost: api.local\r\nContent-Length: 11\r\n\r\nhello=world";
    expect_ok(vwt, v_post, strlen(v_post), HttpMethod_Post, 1, 2, 11, "/api/v1/items");

    const char *v_put = "PUT /res/42 HTTP/1.0\r\nContent-Length: 4\r\n\r\nabcd";
    expect_ok(vwt, v_put, strlen(v_put), HttpMethod_Put, 0, 1, 4, "/res/42");

    const char *v_del = "DELETE /res/42 HTTP/1.1\r\nHost: api.local\r\n\r\n";
    expect_ok(vwt, v_del, strlen(v_del), HttpMethod_Delete, 1, 1, 0, "/res/42");

    const char *v_head = "HEAD /health HTTP/1.1\r\nHost: api.local\r\n\r\n";
    expect_ok(vwt, v_head, strlen(v_head), HttpMethod_Head, 1, 1, 0, "/health");

    // Verify header spans on v_get
    HttpRequest *sreq = alloc_req(vwt);
    fermix_slice_u8_t ssl = { .ptr = (uint8_t *)(uintptr_t)v_get, .len = strlen(v_get) };
    auto sres = http_parse_request(ssl, sreq);
    assert(sres.tag == 0);
    int64_t h0_ns = http_request_header_span(sreq, 0, 0);
    int64_t h0_nl = http_request_header_span(sreq, 0, 1);
    int64_t h0_vs = http_request_header_span(sreq, 0, 2);
    int64_t h0_vl = http_request_header_span(sreq, 0, 3);
    assert(h0_nl == 4 && memcmp(v_get + h0_ns, "Host", 4) == 0);
    assert(h0_vl == 11 && memcmp(v_get + h0_vs, "example.com", 11) == 0);
    free_req(vwt, sreq);

    // --- 18 Adversarial & Malformed HTTP/1.1 inputs ---
    // 1. Request smuggling: Content-Length + Transfer-Encoding: chunked
    const char *a1 = "POST /submit HTTP/1.1\r\nHost: a\r\nContent-Length: 5\r\nTransfer-Encoding: chunked\r\n\r\nhello";
    expect_err(vwt, "smuggling-cl-te", a1, strlen(a1), HttpErr_RequestSmuggling);

    // 2. Request smuggling reverse order: TE chunked + Content-Length
    const char *a2 = "POST /submit HTTP/1.1\r\nTransfer-Encoding: CHUNKED\r\nContent-Length: 5\r\n\r\nhello";
    expect_err(vwt, "smuggling-te-cl", a2, strlen(a2), HttpErr_RequestSmuggling);

    // 3. Duplicate conflicting Content-Length headers
    const char *a3 = "POST /submit HTTP/1.1\r\nContent-Length: 5\r\nContent-Length: 10\r\n\r\nhello";
    expect_err(vwt, "duplicate-cl", a3, strlen(a3), HttpErr_DuplicateContentLength);

    // 4. Oversized header (> 4096 bytes)
    char a4[4300];
    memcpy(a4, "GET / HTTP/1.1\r\nX-Big: ", 23);
    memset(a4 + 23, 'A', 4150);
    memcpy(a4 + 23 + 4150, "\r\n\r\n", 4);
    expect_err(vwt, "oversized-header", a4, 23 + 4150 + 4, HttpErr_HeaderTooLarge);

    // 5. Too many headers (> 64)
    char a5[2048];
    size_t p5 = 0;
    memcpy(a5 + p5, "GET / HTTP/1.1\r\n", 16);
    p5 += 16;
    for (int i = 0; i < 65; i++) {
        memcpy(a5 + p5, "X-H: 1\r\n", 8);
        p5 += 8;
    }
    memcpy(a5 + p5, "\r\n", 2);
    p5 += 2;
    expect_err(vwt, "too-many-headers", a5, p5, HttpErr_TooManyHeaders);

    // 6. Bare \n instead of \r\n
    const char *a6 = "GET / HTTP/1.1\nHost: a\r\n\r\n";
    expect_err(vwt, "bare-lf", a6, strlen(a6), HttpErr_InvalidCrlf);

    // 7. Bare \r without \n
    const char *a7 = "GET / HTTP/1.1\rHost: a\r\n\r\n";
    expect_err(vwt, "bare-cr", a7, strlen(a7), HttpErr_InvalidCrlf);

    // 8. Malformed HTTP method (lowercase / unknown)
    const char *a8 = "get / HTTP/1.1\r\n\r\n";
    expect_err(vwt, "lowercase-method", a8, strlen(a8), HttpErr_InvalidMethod);

    const char *a8b = "TRACE / HTTP/1.1\r\n\r\n";
    expect_err(vwt, "unknown-method", a8b, strlen(a8b), HttpErr_InvalidMethod);

    // 9. Malformed HTTP version (HTTP/2.0, HTTP/0.9, missing version)
    const char *a9a = "GET / HTTP/2.0\r\n\r\n";
    expect_err(vwt, "version-2.0", a9a, strlen(a9a), HttpErr_InvalidVersion);

    const char *a9b = "GET / HTTP/0.9\r\n\r\n";
    expect_err(vwt, "version-0.9", a9b, strlen(a9b), HttpErr_InvalidVersion);

    const char *a9c = "GET /\r\n\r\n";
    expect_err(vwt, "missing-version", a9c, strlen(a9c), HttpErr_InvalidVersion);

    // 10. Request target missing leading '/' or containing control chars
    const char *a10a = "GET index.html HTTP/1.1\r\n\r\n";
    expect_err(vwt, "target-no-slash", a10a, strlen(a10a), HttpErr_InvalidTarget);

    const char *a10b = "GET /bad\x07path HTTP/1.1\r\n\r\n";
    expect_err(vwt, "target-ctrl-char", a10b, strlen(a10b), HttpErr_InvalidTarget);

    // 11. Negative Content-Length
    const char *a11 = "POST /a HTTP/1.1\r\nContent-Length: -5\r\n\r\n";
    expect_err(vwt, "negative-cl", a11, strlen(a11), HttpErr_NegativeContentLength);

    // 12. Non-numeric / overflow Content-Length
    const char *a12a = "POST /a HTTP/1.1\r\nContent-Length: 12abc\r\n\r\n";
    expect_err(vwt, "nonnum-cl", a12a, strlen(a12a), HttpErr_InvalidContentLength);

    const char *a12b = "POST /a HTTP/1.1\r\nContent-Length: 999999999999999999999\r\n\r\n";
    expect_err(vwt, "overflow-cl", a12b, strlen(a12b), HttpErr_InvalidContentLength);

    // 13. Truncated request line (no \r\n)
    const char *a13 = "GET /index.html HTTP/1.1";
    expect_err(vwt, "truncated-req-line", a13, strlen(a13), HttpErr_TruncatedRequest);

    // 14. Truncated headers (missing \r\n\r\n)
    const char *a14 = "GET / HTTP/1.1\r\nHost: example.com\r\n";
    expect_err(vwt, "truncated-headers", a14, strlen(a14), HttpErr_TruncatedRequest);

    // 15. Truncated body (fewer bytes than Content-Length)
    const char *a15 = "POST /upload HTTP/1.1\r\nContent-Length: 10\r\n\r\nhello";
    expect_err(vwt, "truncated-body", a15, strlen(a15), HttpErr_TruncatedBody);

    // 16. Missing colon / empty header name
    const char *a16a = "GET / HTTP/1.1\r\nBadHeaderNoColon\r\n\r\n";
    expect_err(vwt, "missing-colon", a16a, strlen(a16a), HttpErr_MalformedHeader);

    const char *a16b = "GET / HTTP/1.1\r\n: value\r\n\r\n";
    expect_err(vwt, "empty-header-name", a16b, strlen(a16b), HttpErr_MalformedHeader);

    // 17. Null byte in request line or header
    const char a17[] = "GET /a\0b HTTP/1.1\r\n\r\n";
    expect_err(vwt, "null-byte-req", a17, sizeof(a17) - 1, HttpErr_NullByte);

    // 18. Empty input
    expect_err(vwt, "empty-input", "", 0, HttpErr_EmptyInput);

    printf("C23 (ASan+UBSan+LSan) PASS | 5 valid + 24 adversarial checks | VWT destroy 0 bytes leaked\n");
    return 0;
}
""".replace("__VWT_SYM__", vwt_sym)
        host_c.write_text(host_c_src, encoding="utf-8")

        host_c_bin = work / "host_c"
        run(
            [
                cc, "-std=c23", "-O1", "-Wall", "-Wextra", "-Werror",
                "-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-g",
                str(host_c), str(so_asan), f"-Wl,-rpath,{work}",
                "-o", str(host_c_bin),
            ],
            cwd=work,
            env=env,
        )
        c_env = env.copy()
        c_env["ASAN_OPTIONS"] = "detect_leaks=1"
        out_c = run([str(host_c_bin)], cwd=work, env=c_env)
        print(f"[C23]   {out_c}")

        # 3. Build normal .so + zero-`unsafe` Rust host (`#![forbid(unsafe_code)]`)
        so_rel = work / "libfmx_http1.so"
        run(
            [
                cc, "-std=c23", "-O2", "-shared", "-fPIC",
                f"-I{STD_INC}", str(c_path), str(STD_C),
                "-lpthread", "-o", str(so_rel),
            ],
            cwd=work,
            env=env,
        )
        rlib = work / "libfmx_http1_rs.rlib"
        run(
            [
                "rustc", "--edition", "2024", "--crate-type", "rlib", "-O",
                str(rs_path), "-L", str(work), "-l", "dylib=fmx_http1",
                "-o", str(rlib),
            ],
            cwd=work,
            env=env,
        )

        host_rs = work / "host_rs.rs"
        host_rs.write_text(r"""
#![forbid(unsafe_code)]
extern crate fmx_http1;

use fmx_http1::{
    FermixSlice, HttpErr, HttpMethod, HttpRequest,
    http_parse_request, http_request_diag_len, http_request_header_count,
    http_request_header_span, http_request_method,
};

fn slice_of(bytes: &[u8]) -> FermixSlice<u8> {
    FermixSlice {
        ptr: bytes.as_ptr(),
        len: bytes.len(),
    }
}

fn expect_ok(
    raw: &[u8],
    expected_method: HttpMethod,
    expected_minor: u32,
    expected_headers: i64,
    expected_body_len: i64,
    expected_target: &[u8],
) {
    let mut req = HttpRequest::new();
    let summary = http_parse_request(slice_of(raw), &mut req)
        .into_result()
        .map_err(HttpErr::from)
        .expect("expected Ok summary");
    assert_eq!(summary.version_minor, expected_minor);
    assert_eq!(summary.header_count, expected_headers);
    assert_eq!(summary.body_len, expected_body_len);
    let ts = summary.target_start as usize;
    let tl = summary.target_len as usize;
    assert_eq!(&raw[ts..ts + tl], expected_target);

    let method = http_request_method(&mut req)
        .into_result()
        .map(|m| m.into_enum())
        .map_err(HttpErr::from)
        .expect("expected Ok HttpMethod");
    assert_eq!(method, expected_method);
    assert_eq!(http_request_header_count(&mut req), expected_headers);
    assert!(http_request_diag_len(&mut req) > 0);
}

fn expect_err(label: &str, raw: &[u8], expected: HttpErr) {
    let mut req = HttpRequest::new();
    let res = http_parse_request(slice_of(raw), &mut req)
        .into_result()
        .map_err(HttpErr::from);
    match res {
        Ok(s) => panic!("expected Err({expected:?}) for {label}, got Ok({s:?})"),
        Err(actual) => {
            assert_eq!(actual, expected, "wrong error for {label}");
        }
    }
}

fn main() {
    // Valid requests
    let v_get = b"GET /index.html HTTP/1.1\r\nHost: example.com\r\nUser-Agent: fmx/1.0\r\n\r\n";
    expect_ok(v_get, HttpMethod::Get, 1, 2, 0, b"/index.html");
    expect_ok(
        b"POST /api/v1/items HTTP/1.1\r\nHost: api.local\r\nContent-Length: 11\r\n\r\nhello=world",
        HttpMethod::Post, 1, 2, 11, b"/api/v1/items",
    );
    expect_ok(
        b"PUT /res/42 HTTP/1.0\r\nContent-Length: 4\r\n\r\nabcd",
        HttpMethod::Put, 0, 1, 4, b"/res/42",
    );
    expect_ok(
        b"DELETE /res/42 HTTP/1.1\r\nHost: api.local\r\n\r\n",
        HttpMethod::Delete, 1, 1, 0, b"/res/42",
    );
    expect_ok(
        b"HEAD /health HTTP/1.1\r\nHost: api.local\r\n\r\n",
        HttpMethod::Head, 1, 1, 0, b"/health",
    );

    // Header span inspection
    let mut req = HttpRequest::new();
    let _ = http_parse_request(slice_of(v_get), &mut req).into_result().map_err(HttpErr::from).unwrap();
    let ns = http_request_header_span(&mut req, 1, 0) as usize;
    let nl = http_request_header_span(&mut req, 1, 1) as usize;
    let vs = http_request_header_span(&mut req, 1, 2) as usize;
    let vl = http_request_header_span(&mut req, 1, 3) as usize;
    assert_eq!(&v_get[ns..ns + nl], b"User-Agent");
    assert_eq!(&v_get[vs..vs + vl], b"fmx/1.0");

    // Adversarial & malformed inputs
    expect_err(
        "smuggling-cl-te",
        b"POST /submit HTTP/1.1\r\nHost: a\r\nContent-Length: 5\r\nTransfer-Encoding: chunked\r\n\r\nhello",
        HttpErr::RequestSmuggling,
    );
    expect_err(
        "duplicate-cl",
        b"POST /submit HTTP/1.1\r\nContent-Length: 5\r\nContent-Length: 10\r\n\r\nhello",
        HttpErr::DuplicateContentLength,
    );
    let mut big_hdr = b"GET / HTTP/1.1\r\nX-Big: ".to_vec();
    big_hdr.extend(std::iter::repeat_n(b'A', 4150));
    big_hdr.extend_from_slice(b"\r\n\r\n");
    expect_err("oversized-header", &big_hdr, HttpErr::HeaderTooLarge(4113));

    let mut many_hdr = b"GET / HTTP/1.1\r\n".to_vec();
    for _ in 0..65 {
        many_hdr.extend_from_slice(b"X-H: 1\r\n");
    }
    many_hdr.extend_from_slice(b"\r\n");
    expect_err("too-many-headers", &many_hdr, HttpErr::TooManyHeaders(65));

    expect_err("bare-lf", b"GET / HTTP/1.1\nHost: a\r\n\r\n", HttpErr::InvalidCrlf(14));
    expect_err("bare-cr", b"GET / HTTP/1.1\rHost: a\r\n\r\n", HttpErr::InvalidCrlf(14));
    expect_err("lowercase-method", b"get / HTTP/1.1\r\n\r\n", HttpErr::InvalidMethod);
    expect_err("version-2.0", b"GET / HTTP/2.0\r\n\r\n", HttpErr::InvalidVersion(6));
    expect_err("target-no-slash", b"GET index.html HTTP/1.1\r\n\r\n", HttpErr::InvalidTarget(4));
    expect_err("target-ctrl", b"GET /bad\x07path HTTP/1.1\r\n\r\n", HttpErr::InvalidTarget(8));
    expect_err("negative-cl", b"POST /a HTTP/1.1\r\nContent-Length: -5\r\n\r\n", HttpErr::NegativeContentLength);
    expect_err("nonnum-cl", b"POST /a HTTP/1.1\r\nContent-Length: 12abc\r\n\r\n", HttpErr::InvalidContentLength);
    expect_err("truncated-req", b"GET /index.html HTTP/1.1", HttpErr::TruncatedRequest(24));
    expect_err("truncated-hdr", b"GET / HTTP/1.1\r\nHost: example.com\r\n", HttpErr::TruncatedRequest(35));
    expect_err("truncated-body", b"POST /upload HTTP/1.1\r\nContent-Length: 10\r\n\r\nhello", HttpErr::TruncatedBody(50));
    expect_err("missing-colon", b"GET / HTTP/1.1\r\nBadHeaderNoColon\r\n\r\n", HttpErr::MalformedHeader(16));
    expect_err("null-byte", b"GET /a\x00b HTTP/1.1\r\n\r\n", HttpErr::NullByte(6));
    expect_err("empty-input", b"", HttpErr::EmptyInput);

    println!("Rust #![forbid(unsafe_code)] PASS | 5 valid + 18 adversarial checks | FermixResult::into_result() + RAII Drop OK");
}
""", encoding="utf-8")

        host_rs_bin = work / "host_rs"
        run(
            [
                "rustc", "--edition", "2024", "-O", str(host_rs),
                "--extern", f"fmx_http1={rlib}", "-L", str(work),
                "-l", "dylib=fmx_http1", "-C", f"link-arg=-Wl,-rpath,{work}",
                "-o", str(host_rs_bin),
            ],
            cwd=work,
            env=env,
        )
        out_rs = run([str(host_rs_bin)], cwd=work, env=env)
        print(f"[Rust]  {out_rs}")
        print("FMX_HTTP1 DUAL-HOST ADVERSARIAL VERIFICATION (C23 ASan+UBSan+LSan + Rust #![forbid(unsafe_code)]) PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
