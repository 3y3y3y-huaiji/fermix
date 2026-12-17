"""End-to-end Stage-1 tests for `async fn` / `.await` state machines (`#98b`, Wave 2c).

Validates across `fermix1 check`, C23 `emit`, GCC 15 (`-std=c23 -Wall -Wextra -Werror
-fsanitize=address,undefined`), and native execution:
1. Multi-`.await` `async fn` lowered to explicit `FmxFuture_<fn>` struct + `init` /
   `unwind` / `cancel` / `poll` with zero `malloc`/`calloc`/`realloc`.
2. Mid-flight `memcpy` relocation (old slot poisoned with `0xA5`) proving the
   No-Self-Referential Future Rule without `Pin`.
3. Deterministic LIFO `errdefer` and `defer` unwinding:
   - normal completion runs `defer` and skips `errdefer`
   - error exit runs `errdefer` and `defer` in strict LIFO order
   - mid-flight cancellation runs registered `errdefer` and `defer` in LIFO order
   - idempotent double-cancel and post-`DONE` cancel are no-ops
4. `@max_future_bytes(N)` emits `_Static_assert(sizeof(FmxFuture_<fn>) <= N, ...)`.
5. Negative diagnostics:
   - `E5003`: `inout` borrow and `[u8]` slice view held live across `.await`
   - `E5004`: synthesized future frame size exceeds `@max_future_bytes(N)` ceiling
   - `E5005`: `@no_await` guard type held live across `.await`
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_DIR = ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"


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


def _resolve_stage1_compiler(work: Path, cc: str) -> Path:
    override = os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")
    if override:
        override_path = Path(override)
        if not override_path.is_file():
            raise RuntimeError(f"Configured Stage-1 compiler binary does not exist: {override_path}")
        return override_path

    exe = ".exe" if os.name == "nt" else ""
    out = work / f"fermix1{exe}"
    proc = _run(
        [
            cc,
            "-std=c23",
            "-O2",
            "-I",
            str(RUNTIME_DIR),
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
    return out


class Stage1AsyncAwaitTests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fmx_stage1_async_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = _find_cc()
        cls.fermix1 = _resolve_stage1_compiler(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _check(self, name: str, source: str) -> subprocess.CompletedProcess[str]:
        fmx = self.work / f"{name}.fmx"
        fmx.write_text(source, encoding="utf-8")
        return _run([str(self.fermix1), "check", str(fmx)])

    def _compile_emit_run(
        self, name: str, source: str, harness_c: str
    ) -> tuple[str, subprocess.CompletedProcess[str]]:
        fmx = self.work / f"{name}.fmx"
        c_file = self.work / f"{name}.c"
        host_c = self.work / f"{name}_host.c"
        exe = ".exe" if os.name == "nt" else ""
        bin_file = self.work / f"{name}{exe}"
        fmx.write_text(source, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", str(fmx)])
        self.assertEqual(
            chk.returncode,
            0,
            f"[{name}] fermix1 check failed:\nstdout:\n{chk.stdout}\nstderr:\n{chk.stderr}",
        )

        em = _run([str(self.fermix1), "emit", str(fmx), str(c_file)])
        self.assertEqual(
            em.returncode,
            0,
            f"[{name}] fermix1 emit failed:\nstdout:\n{em.stdout}\nstderr:\n{em.stderr}",
        )
        emitted_c = c_file.read_text(encoding="utf-8")
        host_c.write_text(emitted_c + "\n" + harness_c, encoding="utf-8")

        cc_cmd = [
            self.cc,
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fsanitize=address,undefined",
            "-I",
            str(RUNTIME_DIR),
            str(host_c),
            str(RUNTIME_C),
            "-o",
            str(bin_file),
        ]
        cc_res = _run(cc_cmd)
        self.assertEqual(
            cc_res.returncode,
            0,
            f"[{name}] C23 compile failed:\nstdout:\n{cc_res.stdout}\nstderr:\n{cc_res.stderr}\n"
            f"Emitted C:\n{emitted_c}",
        )

        run_res = _run([str(bin_file)], env=_asan_env())
        self.assertEqual(
            run_res.returncode,
            0,
            f"[{name}] executable failed ({run_res.returncode}):\n"
            f"stdout:\n{run_res.stdout}\nstderr:\n{run_res.stderr}",
        )
        return emitted_c, run_res

    def test_multi_await_relocation_cancel_and_zero_malloc(self) -> None:
        src = r"""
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
"""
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
    /* A: Normal multi-await completion + mid-flight memcpy relocation (no Pin needed) */
    reset_ev();
    FmxContext cx = { .poll_count = 0, .step_ready_on_poll = {2, 4}, .step_err = {0, 0} };
    FmxFuture_transfer f0 = fmx_future_transfer_init(5);
    assert(fmx_future_transfer_poll(&f0, &cx).tag == FMX_POLL_PENDING); /* poll 1: waiting s1 */
    assert(fmx_future_transfer_poll(&f0, &cx).tag == FMX_POLL_PENDING); /* poll 2: s1 ready, waiting s2 */

    /* Relocate suspended future by value and poison old slot */
    FmxFuture_transfer f1 = {0};
    memcpy(&f1, &f0, sizeof(FmxFuture_transfer));
    memset(&f0, 0xA5, sizeof(FmxFuture_transfer));

    assert(fmx_future_transfer_poll(&f1, &cx).tag == FMX_POLL_PENDING); /* poll 3: waiting s2 */
    FmxPollI64 res = fmx_future_transfer_poll(&f1, &cx);                /* poll 4: Ready */
    assert(res.tag == FMX_POLL_READY_OK);
    assert(res.value == 105 + 210);
    /* Normal exit: defer(10) runs, errdefer(20, 30) skipped */
    assert(g_ev_n == 1 && g_ev[0] == 10);
    /* Cancel after DONE is a no-op */
    fmx_future_transfer_cancel(&f1);
    assert(g_ev_n == 1);

    /* B: Error exit at await 2 runs errdefer(30), errdefer(20), defer(10) in LIFO order */
    reset_ev();
    FmxContext cx_err = { .poll_count = 0, .step_ready_on_poll = {1, 2}, .step_err = {0, 55} };
    FmxFuture_transfer fe = fmx_future_transfer_init(10);
    assert(fmx_future_transfer_poll(&fe, &cx_err).tag == FMX_POLL_PENDING);
    FmxPollI64 er = fmx_future_transfer_poll(&fe, &cx_err);
    assert(er.tag == FMX_POLL_READY_ERR && er.err == 55);
    assert(g_ev_n == 3 && g_ev[0] == 30 && g_ev[1] == 20 && g_ev[2] == 10);

    /* C: Mid-flight cancel at await 1 unwinds only registered cleanups (20, 10) + idempotent */
    reset_ev();
    FmxContext cx_c1 = { .poll_count = 0, .step_ready_on_poll = {5, 6}, .step_err = {0, 0} };
    FmxFuture_transfer fc1 = fmx_future_transfer_init(1);
    assert(fmx_future_transfer_poll(&fc1, &cx_c1).tag == FMX_POLL_PENDING);
    fmx_future_transfer_cancel(&fc1);
    fmx_future_transfer_cancel(&fc1);
    assert(fc1.state == 0xFFFFFFFFU);
    assert(g_ev_n == 2 && g_ev[0] == 20 && g_ev[1] == 10);

    /* D: Mid-flight cancel at await 2 unwinds 30, 20, 10 + idempotent */
    reset_ev();
    FmxContext cx_c2 = { .poll_count = 0, .step_ready_on_poll = {1, 5}, .step_err = {0, 0} };
    FmxFuture_transfer fc2 = fmx_future_transfer_init(2);
    assert(fmx_future_transfer_poll(&fc2, &cx_c2).tag == FMX_POLL_PENDING);
    fmx_future_transfer_cancel(&fc2);
    fmx_future_transfer_cancel(&fc2);
    assert(fc2.state == 0xFFFFFFFFU);
    assert(g_ev_n == 3 && g_ev[0] == 30 && g_ev[1] == 20 && g_ev[2] == 10);

    puts("stage1_async_await_ok");
    return 0;
}
"""
        emitted_c, run_res = self._compile_emit_run("async_transfer", src, harness)
        self.assertIn("typedef struct FmxFuture_transfer", emitted_c)
        self.assertIn("_Static_assert(sizeof(FmxFuture_transfer) <= 256", emitted_c)
        self.assertNotIn("malloc(", emitted_c)
        self.assertNotIn("calloc(", emitted_c)
        self.assertNotIn("realloc(", emitted_c)
        self.assertIn("stage1_async_await_ok", run_res.stdout)

    def test_e5003_inout_borrow_across_await(self) -> None:
        src = """
async fn bad_borrow(inout buf: i64) -> i64 {
    let x: i64 = (1).await;
    return buf + x;
}
"""
        res = self._check("e5003_inout", src)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("E5003", res.stdout + res.stderr)

    def test_e5003_slice_view_across_await(self) -> None:
        src = """
async fn bad_slice(data: [u8]) -> i64 {
    let x: i64 = (1).await;
    return x + (data.len as i64);
}
"""
        res = self._check("e5003_slice", src)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("E5003", res.stdout + res.stderr)

    def test_e5004_max_future_bytes_exceeded(self) -> None:
        src = """
@max_future_bytes(16)
async fn too_big(a: i64, b: i64, c: i64) -> i64 {
    let x: i64 = (a + b).await;
    return x + c;
}
"""
        res = self._check("e5004_frame_ceiling", src)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("E5004", res.stdout + res.stderr)

    def test_e5005_no_await_guard_across_await(self) -> None:
        src = """
@no_await
struct SpinLockGuard {
    held: i64,
}

async fn bad_lock(g: SpinLockGuard) -> i64 {
    let x: i64 = (1).await;
    return g.held + x;
}
"""
        res = self._check("e5005_no_await", src)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("E5005", res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
