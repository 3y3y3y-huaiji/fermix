#!/usr/bin/env python3
"""End-to-end dogfooding verification for pure-Fermix FIPS 180-4 SHA-256.

Verifies:
  1. `fermix check`, `fermix build --lib --release`, `fermix export-h`, `fermix bindgen-rust`
  2. C23 host (with -Wall -Wextra -Werror + ASan + UBSan) against 4 official NIST FIPS 180-4 test vectors
  3. Zero-`unsafe` Rust host (`#![forbid(unsafe_code)]`) using auto-generated safe bindings
  4. Live ABI hot-upgrade of `resilient struct Sha256State` (592B -> 608B without recompiling hosts)
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHA256_FMX = Path(__file__).resolve().parent / "sha256.fmx"
FERMIX_BIN = ROOT / "target" / "release" / "fermix"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> str:
    res = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(
            f"Command failed ({res.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        )
    return res.stdout.strip()


def main() -> int:
    if not FERMIX_BIN.exists():
        print(f"Building Stage-0 fermix at {FERMIX_BIN}...")
        run(["cargo", "build", "--release", "--bin", "fermix"], cwd=ROOT)

    cc = os.environ.get("CC", shutil.which("gcc") or "cc")
    env = os.environ.copy()
    env["CC"] = cc

    with tempfile.TemporaryDirectory(prefix="fmx_sha256_verify_") as td:
        work = Path(td)
        fmx_src = work / "sha256.fmx"
        shutil.copy2(SHA256_FMX, fmx_src)
        env["LD_LIBRARY_PATH"] = f"{work}:{env.get('LD_LIBRARY_PATH', '')}"

        # 1. Build v1.0 shared library + headers + Rust bindings
        run([str(FERMIX_BIN), "check", str(fmx_src)], cwd=work, env=env)
        so_path = work / "libfmx_sha256.so"
        run(
            [str(FERMIX_BIN), "build", "--lib", "--release", str(fmx_src), "-o", str(so_path)],
            cwd=work,
            env=env,
        )
        run([str(FERMIX_BIN), "export-h", str(fmx_src), "-o", str(work / "fmx_sha256.h")], cwd=work, env=env)
        run([str(FERMIX_BIN), "bindgen-rust", str(fmx_src), "-o", str(work / "fmx_sha256.rs")], cwd=work, env=env)

        hdr_text = (work / "fmx_sha256.h").read_text()
        m = re.search(r"(fermix_v1__fmx_sha256__Sha256State_vwt__[a-f0-9]+)", hdr_text)
        assert m, "VWT symbol for Sha256State not found in fmx_sha256.h"
        vwt_sym = m.group(1)

        # 2. Build & run C23 host with ASan + UBSan
        host_c = work / "host_c.c"
        host_c.write_text(f"""\
#include <assert.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "fmx_sha256.h"

static void sha256_hex(const FermixValueWitnessTable *vwt, const char *msg, size_t len, char out[65]) {{
    Sha256State *st = (Sha256State *)aligned_alloc(vwt->align < 8 ? 8 : vwt->align, vwt->size);
    assert(st != NULL);
    vwt->init_default(st);
    sha256_init(st);
    for (size_t i = 0; i < len; i++) {{
        sha256_update_byte(st, (unsigned char)msg[i]);
    }}
    Sha256Digest d = sha256_finalize(st);
    snprintf(out, 65, "%08" PRIx64 "%08" PRIx64 "%08" PRIx64 "%08" PRIx64 "%08" PRIx64 "%08" PRIx64 "%08" PRIx64 "%08" PRIx64,
             (uint64_t)d.h0, (uint64_t)d.h1, (uint64_t)d.h2, (uint64_t)d.h3,
             (uint64_t)d.h4, (uint64_t)d.h5, (uint64_t)d.h6, (uint64_t)d.h7);
    vwt->destroy(st);
    free(st);
}}

int main(void) {{
    const FermixValueWitnessTable *vwt = {vwt_sym}();
    assert(vwt != NULL && vwt->magic == FERMIX_VWT_MAGIC);
    char hex[65];

    sha256_hex(vwt, "", 0, hex);
    assert(strcmp(hex, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855") == 0);

    sha256_hex(vwt, "abc", 3, hex);
    assert(strcmp(hex, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad") == 0);

    const char *v3 = "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq";
    sha256_hex(vwt, v3, strlen(v3), hex);
    assert(strcmp(hex, "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1") == 0);

    Sha256State *st = (Sha256State *)aligned_alloc(vwt->align < 8 ? 8 : vwt->align, vwt->size);
    vwt->init_default(st);
    sha256_init(st);
    for (int i = 0; i < 1000000; i++) {{
        sha256_update_byte(st, 'a');
    }}
    Sha256Digest d = sha256_finalize(st);
    snprintf(hex, 65, "%08" PRIx64 "%08" PRIx64 "%08" PRIx64 "%08" PRIx64 "%08" PRIx64 "%08" PRIx64 "%08" PRIx64 "%08" PRIx64,
             (uint64_t)d.h0, (uint64_t)d.h1, (uint64_t)d.h2, (uint64_t)d.h3,
             (uint64_t)d.h4, (uint64_t)d.h5, (uint64_t)d.h6, (uint64_t)d.h7);
    assert(strcmp(hex, "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0") == 0);
    vwt->destroy(st);
    free(st);

    printf("C23 NIST 4/4 PASS (vwt.size=%zuB)\\n", vwt->size);
    return 0;
}}
""")
        host_c_bin = work / "host_c"
        run(
            [
                cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror",
                "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                str(host_c), f"-L{work}", "-lfmx_sha256", f"-Wl,-rpath,{work}",
                "-o", str(host_c_bin),
            ],
            cwd=work,
            env=env,
        )
        out_c_v1 = run([str(host_c_bin)], cwd=work, env=env)
        print(f"[v1.0] {out_c_v1}")

        # 3. Build & run zero-`unsafe` Rust host
        rlib = work / "libfmx_sha256_rs.rlib"
        run(
            [
                "rustc", "--edition", "2024", "--crate-type", "rlib", "-O",
                str(work / "fmx_sha256.rs"), "-L", str(work), "-l", "dylib=fmx_sha256",
                "-o", str(rlib),
            ],
            cwd=work,
            env=env,
        )
        host_rs = work / "host_rs.rs"
        host_rs.write_text("""\
#![forbid(unsafe_code)]
extern crate fmx_sha256;
use fmx_sha256::{Sha256State, sha256_init, sha256_update_byte, sha256_finalize};

fn main() {
    let mut st = Sha256State::new();
    sha256_init(&mut st);
    for &b in b"abc" {
        sha256_update_byte(&mut st, b as i64);
    }
    let _digest = sha256_finalize(&mut st);
    println!("Rust #![forbid(unsafe_code)] PASS (vwt.size={}B)", st.runtime_size());
}
""")
        host_rs_bin = work / "host_rs"
        run(
            [
                "rustc", "--edition", "2024", "-O", str(host_rs),
                "--extern", f"fmx_sha256={rlib}", "-L", str(work),
                "-l", "dylib=fmx_sha256", "-C", f"link-arg=-Wl,-rpath,{work}",
                "-o", str(host_rs_bin),
            ],
            cwd=work,
            env=env,
        )
        out_rs_v1 = run([str(host_rs_bin)], cwd=work, env=env)
        print(f"[v1.0] {out_rs_v1}")

        # 4. Live ABI hot-upgrade: add 2 fields (+16B) to resilient Sha256State without recompiling hosts!
        c_hash_before = sha256_file(host_c_bin)
        rs_hash_before = sha256_file(host_rs_bin)

        v2_src = fmx_src.read_text().replace(
            "    total_bytes: i64,\n}",
            "    total_bytes: i64,\n    blocks_compressed: i64,\n    reserved_flags: i64,\n}",
            1,
        )
        fmx_src.write_text(v2_src)
        run(
            [str(FERMIX_BIN), "build", "--lib", "--release", str(fmx_src), "-o", str(so_path)],
            cwd=work,
            env=env,
        )

        out_c_v2 = run([str(host_c_bin)], cwd=work, env=env)
        out_rs_v2 = run([str(host_rs_bin)], cwd=work, env=env)
        print(f"[v1.1 hot-upgraded] {out_c_v2}")
        print(f"[v1.1 hot-upgraded] {out_rs_v2}")

        assert sha256_file(host_c_bin) == c_hash_before, "host_c binary hash changed!"
        assert sha256_file(host_rs_bin) == rs_hash_before, "host_rs binary hash changed!"
        assert "592B" in out_c_v1 and "608B" in out_c_v2, f"Unexpected sizes: {out_c_v1} -> {out_c_v2}"
        assert "592B" in out_rs_v1 and "608B" in out_rs_v2, f"Unexpected sizes: {out_rs_v1} -> {out_rs_v2}"
        print("SHA-256 DOGFOODING + LIVE ABI HOT-UPGRADE (592B -> 608B) PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
