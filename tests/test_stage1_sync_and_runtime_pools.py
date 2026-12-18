"""Contract tests for sound `std/sync.fmx` concurrency and thread-safe runtime pools."""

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
    raise RuntimeError("No C compiler found on PATH")


def _run(cmd: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _c_std_flag(cc: str, work: Path) -> str:
    probe = work / "std_probe.c"
    probe.write_text("int main(void) { return 0; }\n", encoding="utf-8")
    for flag in ("-std=c23", "-std=c2x"):
        if _run([cc, flag, str(probe), "-o", str(work / "std_probe")]).returncode == 0:
            return flag
    raise RuntimeError(f"Compiler {cc} supports neither -std=c23 nor -std=c2x")


def _sanitizer_env() -> dict[str, str]:
    env = os.environ.copy()
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1"
    env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    env["TSAN_OPTIONS"] = "halt_on_error=1:second_deadlock_stack=1"
    return env


class Stage1SyncAndRuntimePoolTests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    c_std: str
    fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fmx_sync_pools_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = _find_cc()
        cls.c_std = _c_std_flag(cls.cc, cls.work)
        override = os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")
        if override:
            cls.fermix1 = Path(override)
            if not cls.fermix1.is_file():
                raise RuntimeError(f"Configured Stage-1 compiler not found: {cls.fermix1}")
        else:
            out = cls.work / "fermix1"
            proc = _run(
                [
                    cls.cc,
                    cls.c_std,
                    "-O2",
                    f"-I{RUNTIME_DIR}",
                    str(SEED_C),
                    str(RUNTIME_C),
                    "-o",
                    str(out),
                ]
            )
            if proc.returncode != 0:
                raise RuntimeError(f"Failed to compile seed compiler:\n{proc.stdout}\n{proc.stderr}")
            cls.fermix1 = out

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _check(self, name: str, source: str) -> subprocess.CompletedProcess[str]:
        fmx = self.work / f"{name}.fmx"
        fmx.write_text(source, encoding="utf-8")
        return _run([str(self.fermix1), "check", str(fmx)])

    def _compile_run(
        self,
        name: str,
        fmx_path: Path,
        sanitizer: str,
    ) -> tuple[subprocess.CompletedProcess[str], str]:
        c_path = self.work / f"{name}_{sanitizer}.c"
        bin_path = self.work / f"{name}_{sanitizer}"
        emit = _run([str(self.fermix1), "emit", str(fmx_path), str(c_path)])
        self.assertEqual(emit.returncode, 0, f"emit failed:\n{emit.stdout}\n{emit.stderr}")
        c_text = c_path.read_text(encoding="utf-8")
        cc = _run(
            [
                self.cc,
                self.c_std,
                "-O1",
                "-g",
                "-fwrapv",
                f"-fsanitize={sanitizer}",
                "-fno-omit-frame-pointer",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(c_path),
                str(RUNTIME_C),
                f"-I{RUNTIME_DIR}",
                "-pthread",
                "-o",
                str(bin_path),
            ]
        )
        if cc.returncode != 0:
            return cc, c_text
        run = _run([str(bin_path)], env=_sanitizer_env())
        return run, c_text

    def test_sync_surface_is_scoped_and_has_no_dangling_spawn_or_guard(self) -> None:
        sync_src = (ROOT / "std" / "sync.fmx").read_text(encoding="utf-8")
        stripped = "\n".join(line.split("//", 1)[0] for line in sync_src.splitlines())
        for forbidden in (
            "MutexGuardI64",
            "pub fn mutex_lock",
            "spawn_atomic",
            "spawn_mutex",
            "spawn_chan",
            "pub fn spawn_i64",
            "fmx_thread_spawn_i64",
            " > 0",
        ):
            self.assertNotIn(forbidden, stripped)
        for required in (
            "pub fn mutex_with",
            "pub struct Arc[T]",
            "pub fn thread_scope",
            "pub fn thread_scope_spawn",
            "fmx_thread_spawn_owned",
            "!= 0",
        ):
            self.assertIn(required, stripped)

    def test_example_passes_check_and_sanitized_concurrent_run(self) -> None:
        example = ROOT / "examples" / "concurrency_safe.fmx"
        chk = _run([str(self.fermix1), "check", str(example)])
        self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stdout}\n{chk.stderr}")

        asan_run, c_text = self._compile_run("concurrency_safe", example, "address,undefined")
        self.assertEqual(
            asan_run.returncode,
            0,
            f"ASan+UBSan run failed:\n{asan_run.stdout}\n{asan_run.stderr}",
        )
        self.assertIn("concurrency_safe OK", asan_run.stdout)
        self.assertIn("20000", asan_run.stdout)
        self.assertIn("8000", asan_run.stdout)
        self.assertIn("5050", asan_run.stdout)
        # No object-pointer cast of a function pointer at the C ABI boundary.
        self.assertNotIn("(void *)(uintptr_t)", c_text)

        tsan_run, _ = self._compile_run("concurrency_safe", example, "thread")
        if tsan_run.returncode != 0 and "unrecognized argument" in (tsan_run.stderr or ""):
            self.skipTest("ThreadSanitizer runtime unavailable on host")
        self.assertEqual(
            tsan_run.returncode,
            0,
            f"TSan run failed:\n{tsan_run.stdout}\n{tsan_run.stderr}",
        )
        self.assertNotIn("WARNING: ThreadSanitizer", tsan_run.stderr)

    def test_runtime_string_and_ast_pools_are_thread_safe(self) -> None:
        src = """module pool_stress;
import "__SYNC_PATH__";

extern "C" fn fmx_str_new() -> i64;
extern "C" fn fmx_str_push_i64(h: i64, val: i64);
extern "C" fn fmx_str_len(h: i64) -> i64;
extern "C" fn fmx_str_free(h: i64);
extern "C" fn fmx_ast_new() -> i64;
extern "C" fn fmx_ast_push(a: i64, tag: i64, x: i64, y: i64, z: i64) -> i64;
extern "C" fn fmx_ast_tag(a: i64, n: i64) -> i64;
extern "C" fn fmx_ast_free(a: i64);

fn pool_worker(arg: i64) -> i64 using (FFI) {
    var acc: i64 = arg;
    var i: i64 = 0;
    while i < 2000 {
        var h: i64 = 0;
        raw(FFI) {
            h = fmx_str_new();
            fmx_str_push_i64(h, i);
        }
        var ln: i64 = 0;
        raw(FFI) {
            ln = fmx_str_len(h);
            fmx_str_free(h);
        }
        var a: i64 = 0;
        raw(FFI) {
            a = fmx_ast_new();
        }
        var n: i64 = 0;
        raw(FFI) {
            n = fmx_ast_push(a, 7, i, 0, 0);
        }
        var tg: i64 = 0;
        raw(FFI) {
            tg = fmx_ast_tag(a, n);
            fmx_ast_free(a);
        }
        acc += ln + tg;
        i += 1;
    }
    return acc;
}

fn main() -> i32 using (Spawn, FFI, IO) {
    var scope = thread_scope();
    let w0: sink fn(i64) -> unit = sink fn(arg: i64) {
        let r: i64 = pool_worker(arg);
        if r < 0 { @print("bad"); }
    };
    let w1: sink fn(i64) -> unit = sink fn(arg: i64) {
        let r: i64 = pool_worker(arg);
        if r < 0 { @print("bad"); }
    };
    thread_scope_spawn(inout scope, sink w0, 0);
    thread_scope_spawn(inout scope, sink w1, 1);
    thread_scope_join(inout scope);
    @print("pool_stress_ok");
    return 0;
}
"""
        fmx = self.work / "pool_stress.fmx"
        fmx.write_text(src.replace("__SYNC_PATH__", str(ROOT / "std" / "sync.fmx")), encoding="utf-8")
        chk = _run([str(self.fermix1), "check", str(fmx)])
        self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stdout}\n{chk.stderr}")

        asan_run, _ = self._compile_run("pool_stress", fmx, "address,undefined")
        self.assertEqual(
            asan_run.returncode,
            0,
            f"ASan+UBSan pool stress failed:\n{asan_run.stdout}\n{asan_run.stderr}",
        )
        self.assertIn("pool_stress_ok", asan_run.stdout)

        tsan_run, _ = self._compile_run("pool_stress", fmx, "thread")
        if tsan_run.returncode != 0 and "unrecognized argument" in (tsan_run.stderr or ""):
            self.skipTest("ThreadSanitizer runtime unavailable on host")
        self.assertEqual(
            tsan_run.returncode,
            0,
            f"TSan pool stress failed:\n{tsan_run.stdout}\n{tsan_run.stderr}",
        )
        self.assertNotIn("WARNING: ThreadSanitizer", tsan_run.stderr)

    def test_negative_escape_and_capability_diagnostics(self) -> None:
        cases = (
            (
                "missing_spawn_cap",
                "E5002",
                """module missing_spawn_cap;
import "__SYNC_PATH__";
fn main() -> i32 using (FFI) {
    let w: sink fn(i64) -> unit = sink fn(_a: i64) { };
    let h = spawn(sink w, 0);
    return 0;
}
""",
            ),
            (
                "non_send_capture",
                "E5001",
                """module non_send_capture;
import "__SYNC_PATH__";
fn main() -> i32 using (Spawn, FFI, Alloc) {
    let p: *u8 = @null_ptr.[u8]();
    spawn(sink [p] fn(_a: i64) { }, 0);
    return 0;
}
""",
            ),
            (
                "use_after_sink",
                "E1002",
                """module use_after_sink;
import "__SYNC_PATH__";
fn main() -> i32 using (Alloc) {
    var x: i64 = 1;
    let w: sink fn(i64) -> unit = sink [x] fn(_a: i64) { };
    let y: i64 = x;
    return 0;
}
""",
            ),
        )
        for name, expected_code, source in cases:
            proc = self._check(name, source.replace("__SYNC_PATH__", str(ROOT / "std" / "sync.fmx")))
            combined = f"{proc.stdout}\n{proc.stderr}"
            self.assertNotEqual(proc.returncode, 0, f"{name} unexpectedly passed check")
            self.assertIn(expected_code, combined, f"{name} missing {expected_code}:\n{combined}")


if __name__ == "__main__":
    unittest.main()
