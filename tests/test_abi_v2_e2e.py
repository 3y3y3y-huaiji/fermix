"""Compiler-driven ABI v2 end-to-end tests (`#217`).

Unlike the hand-written C23 lowering fixtures in `test_rfc_98_lowering_abi.py`,
these tests build and invoke the real `fermix1` compiler on `.fmx` sources and
verify emitted artifacts/runtime behavior for:

1. `dyn Interface` 2-word fat-pointer dispatch + `"FMX1"` PWT header
2. escaping `sink fn` owned closures with deterministic LIFO drop
3. `async fn` state machine (`FmxFuture_<fn>` / `poll`) and `@max_future_bytes`
4. `FmxGenericBufHandle` resilient generic ABI surface (`export-h` + `bindgen-rust`)
5. `--profile=library` zero-stdio trap-hook C output
6. `--with-provenance` deterministic provenance headers
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_DIR = ROOT / "runtime"
GENERIC_LIB_FMX = ROOT / "examples" / "resilient_abi_upgrade" / "generic_vec_lib.fmx"


def _find_cc() -> str:
    for cand in (os.environ.get("CC"), "gcc", "clang", "cc"):
        if cand:
            resolved = shutil.which(cand)
            if resolved:
                return resolved
    raise RuntimeError("No C compiler found on PATH (set CC or install gcc/clang)")


def _run(cmd: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _asan_env() -> dict[str, str]:
    env = os.environ.copy()
    existing = env.get("ASAN_OPTIONS", "")
    if "detect_leaks" not in existing:
        env["ASAN_OPTIONS"] = (existing + ":detect_leaks=1").lstrip(":")
    return env


class AbiV2CompilerE2ETests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fmx_abi_v2_e2e_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = _find_cc()

        override = os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")
        if override:
            override_path = Path(override)
            if not override_path.is_file():
                raise RuntimeError(f"Configured Stage-1 compiler binary does not exist: {override_path}")
            cls.fermix1 = override_path
        else:
            exe = ".exe" if os.name == "nt" else ""
            out = cls.work / f"fermix1{exe}"
            proc = _run(
                [
                    cls.cc,
                    "-std=c23",
                    "-O2",
                    "-fwrapv",
                    f"-I{RUNTIME_DIR}",
                    str(SEED_C),
                    str(RUNTIME_C),
                    "-o",
                    str(out),
                ]
            )
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Failed to compile bootstrap seed compiler:\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
                )
            cls.fermix1 = out

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _write_fmx(self, name: str, source: str) -> Path:
        path = self.work / f"{name}.fmx"
        path.write_text(source, encoding="utf-8")
        return path

    def _check(self, fmx: Path) -> None:
        proc = _run([str(self.fermix1), "check", str(fmx)])
        self.assertEqual(
            proc.returncode,
            0,
            f"fermix1 check failed:\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )

    def _emit(self, fmx: Path, name: str, extra_args: tuple[str, ...] = ()) -> Path:
        out_c = self.work / f"{name}.c"
        proc = _run([str(self.fermix1), "emit", *extra_args, str(fmx), str(out_c)])
        self.assertEqual(
            proc.returncode,
            0,
            f"fermix1 emit failed:\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )
        return out_c

    def _compile_and_run_c(self, name: str, c_path: Path, *, runtime: bool = False) -> subprocess.CompletedProcess[str]:
        exe = ".exe" if os.name == "nt" else ""
        bin_path = self.work / f"{name}{exe}"
        cmd = [
            self.cc,
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fsanitize=address,undefined",
            str(c_path),
        ]
        if runtime:
            cmd.append(str(RUNTIME_C))
        cmd += ["-o", str(bin_path)]
        cc_proc = _run(cmd)
        self.assertEqual(
            cc_proc.returncode,
            0,
            f"[{name}] C23 compile failed:\nstdout:\n{cc_proc.stdout}\nstderr:\n{cc_proc.stderr}",
        )
        run_proc = _run([str(bin_path)], env=_asan_env())
        self.assertEqual(
            run_proc.returncode,
            0,
            f"[{name}] execution failed ({run_proc.returncode}):\n"
            f"stdout:\n{run_proc.stdout}\nstderr:\n{run_proc.stderr}",
        )
        return run_proc

    def test_dyn_interface_compiler_driven_e2e(self) -> None:
        fmx = self._write_fmx(
            "abi_v2_dyn",
            """interface Calc {
    fn apply(self: Self, x: i64) -> i64;
}

struct Adder {
    bias: i64,
}

impl Calc for Adder {
    fn apply(self: Adder, x: i64) -> i64 {
        return x + self.bias;
    }
}

struct Scaler {
    factor: i64,
}

impl Calc for Scaler {
    fn apply(self: Scaler, x: i64) -> i64 {
        return x * self.factor;
    }
}

fn eval_dyn(c: dyn Calc, x: i64) -> i64 {
    return c.apply(x);
}

fn main() -> i32 {
    let a: Adder = Adder.{ bias: 10 };
    let s: Scaler = Scaler.{ factor: 3 };
    let r1: i64 = eval_dyn(a, 5);
    let r2: i64 = eval_dyn(s, 7);
    let da: dyn Calc = a;
    let ds: dyn Calc = s;
    let r3: i64 = da.apply(2);
    let r4: i64 = ds.apply(4);
    if r1 == 15 && r2 == 21 && r3 == 12 && r4 == 12 {
        return 0;
    }
    return 1;
}
""",
        )
        self._check(fmx)
        c_path = self._emit(fmx, "abi_v2_dyn")
        c_text = c_path.read_text(encoding="utf-8")
        self.assertIn("FmxPwtHeader", c_text)
        self.assertIn("0x464D5831", c_text)
        self.assertIn("sizeof(FmxDyn_Calc) == 2 * sizeof(void *)", c_text)
        self._compile_and_run_c("abi_v2_dyn", c_path)

    def test_sink_closure_compiler_driven_e2e(self) -> None:
        fmx = self._write_fmx(
            "abi_v2_sink",
            """module abi_v2_sink;

struct Token {
    tag: i64,
    val: i64,
}

impl Drop for Token {
    fn drop(sink self: Token) using (IO) {
        @print("drop:");
        @print(self.tag);
        @print(";");
    }
}

fn make_adder(scale: i64) -> sink fn(i64) -> i64 using (IO, Alloc) {
    let first: Token = Token.{ tag: 101, val: 10 };
    let second: Token = Token.{ tag: 202, val: 20 };
    return sink [first, second, scale] fn(x: i64) -> i64 {
        return (first.val + second.val + x) * scale;
    };
}

fn main() -> i64 using (IO) {
    let f: sink fn(i64) -> i64 = make_adder(3);
    let r1: i64 = f(5);
    let r2: i64 = f(10);
    @assert(r1 == 105 && r2 == 120);
    return 0;
}
""",
        )
        self._check(fmx)
        c_path = self._emit(fmx, "abi_v2_sink")
        c_text = c_path.read_text(encoding="utf-8")
        self.assertIn("typedef struct FmxClosureVTable", c_text)
        self.assertIn("typedef struct FmxOwnedClosure", c_text)
        self.assertIn("sizeof(FmxOwnedClosure) == 2 * sizeof(void *)", c_text)
        run_proc = self._compile_and_run_c("abi_v2_sink", c_path, runtime=True)
        flat = run_proc.stdout.replace("\n", "").replace(" ", "")
        self.assertIn("drop:202;drop:101;", flat)

    def test_async_state_machine_compiler_driven_e2e(self) -> None:
        fmx = self._write_fmx(
            "abi_v2_async",
            r"""
extern "C" fn record_ev(code: i64);

@max_future_bytes(256)
async fn transfer(amount: i64) -> i64 ! i64 using (FFI) {
    defer { record_ev(10); }
    errdefer { record_ev(20); }
    let s1: i64 = (amount + 100).await;
    errdefer { record_ev(30); }
    let s2: i64 = (s1 * 2).await;
    return s1 + s2;
}
""",
        )
        self._check(fmx)
        c_path = self._emit(fmx, "abi_v2_async")
        emitted = c_path.read_text(encoding="utf-8")
        self.assertIn("typedef struct FmxFuture_transfer", emitted)
        self.assertIn("_Static_assert(sizeof(FmxFuture_transfer) <= 256", emitted)
        self.assertNotIn("malloc(", emitted)

        harness = r"""
#include <assert.h>
#include <string.h>

static int g_ev[16];
static int g_ev_n = 0;

static void reset_ev(void) {
    g_ev_n = 0;
    memset(g_ev, 0, sizeof(g_ev));
}

void record_ev(int64_t code) {
    assert(g_ev_n < 16);
    g_ev[g_ev_n++] = (int)code;
}

int main(void) {
    FmxContext cx = { .poll_count = 0, .step_ready_on_poll = {2, 4}, .step_err = {0, 0} };
    FmxFuture_transfer f0 = fmx_future_transfer_init(5);
    assert(fmx_future_transfer_poll(&f0, &cx).tag == FMX_POLL_PENDING);
    assert(fmx_future_transfer_poll(&f0, &cx).tag == FMX_POLL_PENDING);
    FmxFuture_transfer f1 = {0};
    memcpy(&f1, &f0, sizeof(FmxFuture_transfer));
    memset(&f0, 0xA5, sizeof(FmxFuture_transfer));
    assert(fmx_future_transfer_poll(&f1, &cx).tag == FMX_POLL_PENDING);
    FmxPollI64 res = fmx_future_transfer_poll(&f1, &cx);
    assert(res.tag == FMX_POLL_READY_OK && res.value == 315);
    assert(g_ev_n == 1 && g_ev[0] == 10);
    fmx_future_transfer_cancel(&f1);
    assert(g_ev_n == 1);

    reset_ev();
    FmxContext cx_err = { .poll_count = 0, .step_ready_on_poll = {1, 2}, .step_err = {0, 55} };
    FmxFuture_transfer fe = fmx_future_transfer_init(10);
    assert(fmx_future_transfer_poll(&fe, &cx_err).tag == FMX_POLL_PENDING);
    FmxPollI64 er = fmx_future_transfer_poll(&fe, &cx_err);
    assert(er.tag == FMX_POLL_READY_ERR && er.err == 55);
    assert(g_ev_n == 3 && g_ev[0] == 30 && g_ev[1] == 20 && g_ev[2] == 10);
    return 0;
}
"""
        host_c = self.work / "abi_v2_async_host.c"
        host_c.write_text(emitted + "\n" + harness, encoding="utf-8")
        self._compile_and_run_c("abi_v2_async", host_c, runtime=True)

    def test_generic_buf_handle_compiler_driven_e2e(self) -> None:
        self._check(GENERIC_LIB_FMX)
        header = self.work / "generic_vec_lib.h"
        rust_bindings = self.work / "generic_vec_lib.rs"
        emitted_c = self._emit(GENERIC_LIB_FMX, "generic_vec_lib", ("--profile=freestanding",))
        for cmd in (
            [str(self.fermix1), "export-h", "--profile=freestanding", str(GENERIC_LIB_FMX), "-o", str(header)],
            [str(self.fermix1), "bindgen-rust", str(GENERIC_LIB_FMX), "-o", str(rust_bindings)],
        ):
            proc = _run(cmd)
            self.assertEqual(proc.returncode, 0, f"command failed: {cmd}\n{proc.stdout}\n{proc.stderr}")

        h_text = header.read_text(encoding="utf-8")
        for token in (
            "FERMIX_GENERIC_BUF_HANDLE_DEFINED",
            "typedef struct FmxGenericBufHandle",
            "sizeof(FmxGenericBufHandle) == 24",
            "typedef FmxGenericBufHandle fermix_generic_buf_t;",
            "const fermix_vwt_t *T_vwt",
            "fmx_gbuf_elem_offset",
        ):
            self.assertIn(token, h_text)
        rs_text = rust_bindings.read_text(encoding="utf-8")
        self.assertIn("pub struct FmxGenericBufHandle", rs_text)
        self.assertIn("pub len: u64", rs_text)
        self.assertIn("T_vwt", rs_text)

        probe_c = self.work / "generic_vec_probe.c"
        probe_c.write_text(
            '#include "generic_vec_lib.h"\n'
            'int gen_probe(void) { return (int)sizeof(FmxGenericBufHandle); }\n',
            encoding="utf-8",
        )
        for src_path in (probe_c, emitted_c):
            proc = _run(
                [
                    self.cc,
                    "-std=c23",
                    "-ffreestanding",
                    "-fno-builtin",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    f"-I{self.work}",
                    "-c",
                    str(src_path),
                    "-o",
                    str(self.work / f"{src_path.stem}.o"),
                ]
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"generic C compile failed for {src_path.name}:\n{proc.stdout}\n{proc.stderr}",
            )

    def test_library_profile_and_provenance_compiler_driven_e2e(self) -> None:
        fmx = self._write_fmx(
            "abi_v2_lib",
            """pub fn get_elem(arr: [i64; 3], idx: i64) -> i64 {
    return arr[idx];
}

pub fn check_pos(x: i64) -> i64 {
    @assert(x > 0, "must be positive");
    return x;
}
""",
        )
        self._check(fmx)
        src_sha = hashlib.sha256(fmx.read_bytes()).hexdigest()
        prov_re = re.compile(
            rf"^/\* fermix-provenance: source_sha256={src_sha} "
            r"abi=1\.0\.0-beta\.\d+ profile=library compiler=fermix-1\.0\.0-beta\.\d+ \*/$"
        )

        # Single-TU emit under --profile=library: zero stdio / abort, trap hook only
        lib_c = self._emit(fmx, "abi_v2_lib_single", ("--profile=library", "--with-provenance"))
        c_text = lib_c.read_text(encoding="utf-8")
        self.assertRegex(c_text.splitlines()[0], prov_re)
        self.assertNotIn("#include <stdio.h>", c_text)
        self.assertNotIn("#include <stdlib.h>", c_text)
        self.assertNotIn("#include <string.h>", c_text)
        self.assertNotIn("abort();", c_text)
        self.assertNotIn("g_fmx_trap_handler", c_text)
        self.assertIn("FMX_NORETURN void fermix_trap_code(uint32_t trap_code);", c_text)
        self.assertIn("#define FMX_TRAP(code) do { fermix_trap_code((uint32_t)(code)); for (;;) {} } while (0)", c_text)
        proc = _run(
            [
                self.cc,
                "-std=c23",
                "-ffreestanding",
                "-fno-builtin",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-c",
                str(lib_c),
                "-o",
                str(self.work / "abi_v2_lib_single.o"),
            ]
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"library-profile single C compile failed:\n{proc.stdout}\n{proc.stderr}",
        )

        # Library-pair emit with provenance headers compiles under freestanding C23
        lib_prefix = self.work / "abi_v2_lib_artifact"
        proc = _run(
            [
                str(self.fermix1),
                "emit",
                "--lib",
                "--profile=library",
                "--with-provenance",
                str(fmx),
                str(lib_prefix),
            ]
        )
        self.assertEqual(proc.returncode, 0, f"emit --lib failed:\n{proc.stdout}\n{proc.stderr}")
        h_path = Path(f"{lib_prefix}.h")
        c_path = Path(f"{lib_prefix}.c")
        self.assertRegex(h_path.read_text(encoding="utf-8").splitlines()[0], prov_re)
        self.assertRegex(c_path.read_text(encoding="utf-8").splitlines()[0], prov_re)
        self.assertIn("fermix_trap_code", c_path.read_text(encoding="utf-8"))
        self.assertNotIn("g_fmx_trap_handler", c_path.read_text(encoding="utf-8"))
        h_text = h_path.read_text(encoding="utf-8")
        self.assertIn("get_elem(", h_text)
        self.assertIn("check_pos(", h_text)

        proc = _run(
            [
                self.cc,
                "-std=c23",
                "-ffreestanding",
                "-fno-builtin",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-c",
                str(c_path),
                "-o",
                str(self.work / "abi_v2_lib_artifact.o"),
            ]
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"library-profile C compile failed:\n{proc.stdout}\n{proc.stderr}",
        )

        header_path = self.work / "abi_v2_lib_prov.h"
        proc = _run(
            [
                str(self.fermix1),
                "export-h",
                "--with-provenance",
                "--profile=library",
                str(fmx),
                "-o",
                str(header_path),
            ]
        )
        self.assertEqual(proc.returncode, 0, f"export-h --with-provenance failed:\n{proc.stdout}\n{proc.stderr}")
        self.assertRegex(header_path.read_text(encoding="utf-8").splitlines()[0], prov_re)


if __name__ == "__main__":
    unittest.main()
