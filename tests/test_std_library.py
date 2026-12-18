"""End-to-end contract tests for Fermix std RAII wrappers (`std/collections.fmx`, `std/io.fmx`, `std/os.fmx`)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_DIR = ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"
STD_DIR = ROOT / "std"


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


def _sanitizer_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1"
    env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    if extra:
        env.update(extra)
    return env


class StdLibraryTests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    c_std: str
    fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fmx_std_lib_")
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

    def _check_source(self, name: str, source: str) -> subprocess.CompletedProcess[str]:
        fmx = self.work / f"{name}.fmx"
        fmx.write_text(source, encoding="utf-8")
        return _run([str(self.fermix1), "check", str(fmx)])

    def _compile_and_run_sanitized(
        self,
        name: str,
        source: str,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        fmx = self.work / f"{name}.fmx"
        c_path = self.work / f"{name}.c"
        bin_path = self.work / f"{name}_asan"
        fmx.write_text(source, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", str(fmx)])
        self.assertEqual(chk.returncode, 0, f"check failed for {name}:\n{chk.stdout}\n{chk.stderr}")

        emit = _run([str(self.fermix1), "emit", str(fmx), str(c_path)])
        self.assertEqual(emit.returncode, 0, f"emit failed for {name}:\n{emit.stdout}\n{emit.stderr}")

        cc = _run(
            [
                self.cc,
                self.c_std,
                "-O1",
                "-g",
                "-fwrapv",
                "-fsanitize=address,undefined",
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
        self.assertEqual(cc.returncode, 0, f"C23 compile failed for {name}:\n{cc.stdout}\n{cc.stderr}")

        return _run([str(bin_path)], env=_sanitizer_env(extra_env))

    def test_all_std_modules_check_and_have_no_legacy_let_params(self) -> None:
        legacy_let_param = re.compile(r"(\(|,\s*)let\s+")
        for fname in ("collections.fmx", "io.fmx", "os.fmx", "sync.fmx", "prelude.fmx"):
            path = STD_DIR / fname
            self.assertTrue(path.is_file(), f"Missing std module: {path}")
            src = path.read_text(encoding="utf-8")
            stripped = "\n".join(line.split("//", 1)[0] for line in src.splitlines())
            self.assertIsNone(
                legacy_let_param.search(stripped),
                f"Legacy `let` parameter modifier found in {path}",
            )
            chk = _run([str(self.fermix1), "check", str(path)])
            self.assertEqual(
                chk.returncode,
                0,
                f"fermix1 check failed on {path}:\n{chk.stdout}\n{chk.stderr}",
            )

        # Every public function in std/io.fmx and std/os.fmx must declare explicit IO capability.
        for fname in ("io.fmx", "os.fmx"):
            src = (STD_DIR / fname).read_text(encoding="utf-8")
            pub_fns = [line.strip() for line in src.splitlines() if line.strip().startswith("pub fn ")]
            self.assertTrue(pub_fns, f"Expected pub fn declarations in std/{fname}")
            for line in pub_fns:
                self.assertIn("IO", line, f"Missing explicit IO capability in std/{fname}: {line}")

    def test_collections_raii_wrappers_asan_ubsan_zero_leaks(self) -> None:
        src = """module test_collections_e2e;
import "__COLLECTIONS_PATH__";

fn test_safe_string() -> i64 using (FFI) {
    var s1: SafeString = string_new();
    string_push_cstr(inout s1, "fermix-");
    string_push_i64(inout s1, 248);

    var s2: SafeString = string_from_cstr("fermix-248");
    var s3: SafeString = string_from_cstr("fermix-999");

    if string_len(inout s1) != 10 {
        return 1;
    }
    if !string_eq(inout s1, inout s2) {
        return 2;
    }
    if string_eq(inout s1, inout s3) {
        return 3;
    }
    if !string_contains(inout s1, "248") {
        return 4;
    }
    if string_contains(inout s1, "xyz") {
        return 5;
    }
    if !string_contains(inout s1, "") {
        return 6;
    }
    let _cstr: str = string_as_cstr(inout s1);
    return 0;
}

fn test_vec_i64() -> i64 using (FFI) {
    var v: VecI64 = vec_i64_with_capacity(8);
    if vec_i64_len(inout v) != 0 || vec_i64_cap(inout v) < 8 {
        return 10;
    }
    var i: i64 = 0;
    while i < 20 {
        vec_i64_push(inout v, i * 10);
        i += 1;
    }
    if vec_i64_len(inout v) != 20 || vec_i64_cap(inout v) < 20 {
        return 11;
    }
    if vec_i64_get(inout v, 7) != 70 {
        return 12;
    }
    vec_i64_set(inout v, 7, 777);
    if vec_i64_get(inout v, 7) != 777 {
        return 13;
    }
    let last: i64 = vec_i64_pop(inout v);
    if last != 190 || vec_i64_len(inout v) != 19 {
        return 14;
    }
    var v2: VecI64 = vec_i64_new();
    vec_i64_push(inout v2, -42);
    if vec_i64_pop(inout v2) != -42 {
        return 15;
    }
    return 0;
}

fn test_vec_f64() -> i64 using (FFI) {
    var v: VecF64 = vec_f64_with_capacity(4);
    if vec_f64_len(inout v) != 0 || vec_f64_cap(inout v) < 4 {
        return 20;
    }
    vec_f64_push(inout v, 1.5);
    vec_f64_push(inout v, 2.25);
    vec_f64_push(inout v, 3.75);
    vec_f64_push(inout v, 4.5);
    vec_f64_push(inout v, 5.0);
    if vec_f64_len(inout v) != 5 || vec_f64_cap(inout v) < 5 {
        return 21;
    }
    if vec_f64_get(inout v, 1) != 2.25 {
        return 22;
    }
    vec_f64_set(inout v, 1, 9.5);
    if vec_f64_get(inout v, 1) != 9.5 {
        return 23;
    }
    let last: f64 = vec_f64_pop(inout v);
    if last != 5.0 || vec_f64_len(inout v) != 4 {
        return 24;
    }
    var v2: VecF64 = vec_f64_new();
    vec_f64_push(inout v2, 0.5);
    if vec_f64_pop(inout v2) != 0.5 {
        return 25;
    }
    return 0;
}

fn test_hashmap_i64() -> i64 using (FFI) {
    var m: HashMapI64 = hashmap_i64_new();
    if hashmap_i64_len(inout m) != 0 {
        return 30;
    }
    var k: i64 = 0;
    while k < 40 {
        let inserted: bool = hashmap_i64_insert(inout m, k, k * k + 1);
        if !inserted {
            return 31;
        }
        k += 1;
    }
    if hashmap_i64_len(inout m) != 40 || hashmap_i64_cap(inout m) < 40 {
        return 32;
    }
    // Overwrite existing key returns false
    if hashmap_i64_insert(inout m, 10, 9999) {
        return 33;
    }
    var out_val: i64 = 0;
    if !hashmap_i64_get(inout m, 10, inout out_val) || out_val != 9999 {
        return 34;
    }
    if !hashmap_i64_contains(inout m, 39) || hashmap_i64_contains(inout m, 999) {
        return 35;
    }
    if !hashmap_i64_remove(inout m, 10) || hashmap_i64_remove(inout m, 10) {
        return 36;
    }
    if hashmap_i64_len(inout m) != 39 {
        return 37;
    }
    if hashmap_i64_get(inout m, 10, inout out_val) {
        return 38;
    }
    return 0;
}

fn test_arena_and_compaction() -> i64 using (Mem, FFI) {
    var a: Arena = arena_new();
    let h0: FermixHandle = arena_alloc(inout a, 100);
    let h1: FermixHandle = arena_alloc(inout a, 200);
    let h2: FermixHandle = arena_alloc(inout a, 300);
    let h3: FermixHandle = arena_alloc(inout a, 400);

    if arena_live_count(inout a) != 4 || arena_capacity(inout a) < 4 {
        return 40;
    }
    var val: i64 = 0;
    if !arena_get(inout a, h1, inout val) || val != 200 {
        return 41;
    }
    if !arena_set(inout a, h1, 222) {
        return 42;
    }
    if !arena_get(inout a, h1, inout val) || val != 222 {
        return 43;
    }

    // Remove h1 and verify generational invalidation
    if !arena_remove(inout a, h1) {
        return 44;
    }
    if arena_remove(inout a, h1) || arena_get(inout a, h1, inout val) || arena_set(inout a, h1, 999) {
        return 45;
    }
    // Reallocating reuses slot with bumped generation; old h1 stays invalid
    let h1_new: FermixHandle = arena_alloc(inout a, 555);
    if handle_eq(h1, h1_new) {
        return 46;
    }
    if arena_get(inout a, h1, inout val) {
        return 47;
    }
    if !arena_get(inout a, h1_new, inout val) || val != 555 {
        return 48;
    }

    // Remove h0 and h2, then compact
    if !arena_remove(inout a, h0) || !arena_remove(inout a, h2) {
        return 49;
    }
    var comp: ArenaCompaction = arena_compact(inout a);
    if arena_compaction_count(inout comp) != 2 {
        return 50;
    }
    if arena_compaction_new_capacity(inout comp) != 2 || arena_compaction_old_capacity(inout comp) < 4 {
        return 51;
    }
    if arena_compaction_reclaimed_slots(inout comp) == 0 {
        return 52;
    }

    // Pre-compaction handles must be invalidated
    if arena_get(inout a, h1_new, inout val) || arena_get(inout a, h3, inout val) {
        return 53;
    }

    // Remapped handles resolve to the preserved values
    var r1: FermixHandle = FermixHandle.{ index: 0, gen: 0 };
    var r3: FermixHandle = FermixHandle.{ index: 0, gen: 0 };
    if !arena_compaction_remap(inout comp, h1_new, inout r1) {
        return 54;
    }
    if !arena_compaction_remap(inout comp, h3, inout r3) {
        return 55;
    }
    if !arena_get(inout a, r1, inout val) || val != 555 {
        return 56;
    }
    if !arena_get(inout a, r3, inout val) || val != 400 {
        return 57;
    }
    return 0;
}

fn write_slice_helper(inout b: UninitBuf, s: [u8]) -> bool using (Mem, FFI) {
    return uninit_buf_write_slice(inout b, s);
}

fn test_uninit_buf() -> i64 using (Mem, FFI) {
    var b: UninitBuf = uninit_buf_alloc_uninit(6);
    if uninit_buf_cap(inout b) != 6 || uninit_buf_len_init(inout b) != 0 {
        return 60;
    }
    if !uninit_buf_write_byte(inout b, 65) {
        return 61;
    }
    var payload: [u8; 4] = [66, 67, 68, 69];
    if !write_slice_helper(inout b, payload[0..4]) {
        return 62;
    }
    if uninit_buf_len_init(inout b) != 5 {
        return 63;
    }
    if uninit_buf_read_byte(inout b, 0) != 65 || uninit_buf_read_byte(inout b, 4) != 69 {
        return 64;
    }
    // Exceeding capacity must fail cleanly without overflow
    if write_slice_helper(inout b, payload[0..2]) {
        return 65;
    }
    uninit_buf_reset(inout b);
    if uninit_buf_len_init(inout b) != 0 || uninit_buf_cap(inout b) != 6 {
        return 66;
    }
    if !uninit_buf_write_byte(inout b, 90) || uninit_buf_read_byte(inout b, 0) != 90 {
        return 67;
    }
    return 0;
}

fn main() -> i32 using (Mem, FFI, IO) {
    let r1: i64 = test_safe_string();
    let r2: i64 = test_vec_i64();
    let r3: i64 = test_vec_f64();
    let r4: i64 = test_hashmap_i64();
    let r5: i64 = test_arena_and_compaction();
    let r6: i64 = test_uninit_buf();
    if r1 != 0 || r2 != 0 || r3 != 0 || r4 != 0 || r5 != 0 || r6 != 0 {
        @print("FAIL");
        @print(r1);
        @print(r2);
        @print(r3);
        @print(r4);
        @print(r5);
        @print(r6);
        return 1;
    }
    @print("COLLECTIONS_RAII_OK");
    return 0;
}
""".replace("__COLLECTIONS_PATH__", str(STD_DIR / "collections.fmx"))

        # Ensure user test code contains zero raw(FFI) or manual fermix_*_free calls
        self.assertNotIn("raw(FFI)", src)
        self.assertNotIn("extern \"C\"", src)
        self.assertNotIn("_free(", src)

        run = self._compile_and_run_sanitized("test_collections_e2e", src)
        self.assertEqual(
            run.returncode,
            0,
            f"ASan+UBSan collections run failed:\n{run.stdout}\n{run.stderr}",
        )
        self.assertIn("COLLECTIONS_RAII_OK", run.stdout)

    def test_io_and_os_raii_wrappers_asan_ubsan_zero_leaks(self) -> None:
        tmp_file = self.work / "io_roundtrip.txt"
        missing_file = self.work / "does_not_exist_248.txt"

        src = """module test_io_os_e2e;
import "__COLLECTIONS_PATH__";
import "__IO_PATH__";
import "__OS_PATH__";

fn main() -> i32 using (IO, FFI) {
    var msg: SafeString = string_from_cstr("hello fermix std ");
    string_push_i64(inout msg, 248);

    if !write_file("__TMP_FILE__", inout msg) {
        return 1;
    }

    var ok: bool = false;
    var loaded: SafeString = read_file("__TMP_FILE__", inout ok);
    if !ok || !string_eq(inout msg, inout loaded) {
        return 2;
    }

    var missing_ok: bool = true;
    var missing_str: SafeString = read_file("__MISSING_FILE__", inout missing_ok);
    if missing_ok || string_len(inout missing_str) != 0 {
        return 3;
    }

    println_str(inout loaded);
    println_i64(248);
    println_f64(3.5);

    let t1: u64 = time_ns();
    let t2: u64 = time_ns();
    if t1 == 0 || t2 < t1 {
        return 4;
    }

    var env_found: bool = false;
    var env_val: SafeString = env_get("FERMIX_TEST_248_VAR", inout env_found);
    var expected_env: SafeString = string_from_cstr("ok-248");
    if !env_found || !string_eq(inout env_val, inout expected_env) {
        return 5;
    }

    var absent_found: bool = true;
    var absent_val: SafeString = env_get("FERMIX_TEST_248_ABSENT_XYZ", inout absent_found);
    if absent_found || string_len(inout absent_val) != 0 {
        return 6;
    }

    return 0;
}
"""
        src = (
            src.replace("__COLLECTIONS_PATH__", str(STD_DIR / "collections.fmx"))
            .replace("__IO_PATH__", str(STD_DIR / "io.fmx"))
            .replace("__OS_PATH__", str(STD_DIR / "os.fmx"))
            .replace("__TMP_FILE__", str(tmp_file))
            .replace("__MISSING_FILE__", str(missing_file))
        )

        self.assertNotIn("raw(FFI)", src)
        self.assertNotIn("extern \"C\"", src)
        self.assertNotIn("_free(", src)

        run = self._compile_and_run_sanitized(
            "test_io_os_e2e",
            src,
            extra_env={"FERMIX_TEST_248_VAR": "ok-248"},
        )
        self.assertEqual(
            run.returncode,
            0,
            f"ASan+UBSan io/os run failed:\n{run.stdout}\n{run.stderr}",
        )
        self.assertIn("hello fermix std 248", run.stdout)
        self.assertIn("248", run.stdout)
        self.assertIn("3.5", run.stdout)
        self.assertEqual(tmp_file.read_text(encoding="utf-8"), "hello fermix std 248")

    def test_stage1_build_command_with_std_wrappers(self) -> None:
        src = """module test_std_build;
import "__COLLECTIONS_PATH__";
import "__OS_PATH__";

fn main() -> i32 using (IO, FFI) {
    var s: SafeString = string_from_cstr("build-ok");
    var v: VecI64 = vec_i64_with_capacity(2);
    vec_i64_push(inout v, 11);
    vec_i64_push(inout v, 31);
    let total: i64 = vec_i64_get(inout v, 0) + vec_i64_get(inout v, 1);
    let ts: u64 = time_ns();
    if total != 42 || ts == 0 || !string_contains(inout s, "ok") {
        return 1;
    }
    @print("STD_BUILD_OK");
    return 0;
}
"""
        src = src.replace("__COLLECTIONS_PATH__", str(STD_DIR / "collections.fmx")).replace(
            "__OS_PATH__", str(STD_DIR / "os.fmx")
        )
        fmx = self.work / "test_std_build.fmx"
        bin_path = self.work / "test_std_build_bin"
        fmx.write_text(src, encoding="utf-8")

        build = _run([str(self.fermix1), "build", "--std", str(fmx), "-o", str(bin_path)])
        self.assertEqual(
            build.returncode,
            0,
            f"fermix1 build --std failed:\n{build.stdout}\n{build.stderr}",
        )
        run = _run([str(bin_path)])
        self.assertEqual(run.returncode, 0, f"built binary failed:\n{run.stdout}\n{run.stderr}")
        self.assertIn("STD_BUILD_OK", run.stdout)

    def test_negative_capability_and_non_send_diagnostics(self) -> None:
        cases = (
            (
                "missing_ffi_for_println",
                "E2004",
                """module missing_ffi_for_println;
import "__IO_PATH__";
fn helper() using (IO) {
    println_i64(42);
}
fn main() -> i32 using (IO) {
    helper();
    return 0;
}
""",
            ),
            (
                "missing_mem_for_uninit_buf_write",
                "E2007",
                """module missing_mem_for_uninit_buf_write;
import "__COLLECTIONS_PATH__";
fn main() -> i32 using (FFI) {
    var b: UninitBuf = uninit_buf_alloc_uninit(4);
    let _ok: bool = uninit_buf_write_byte(inout b, 1);
    return 0;
}
""",
            ),
            (
                "non_send_safe_string_chan_send",
                "E5001",
                """module non_send_safe_string_chan_send;
import "__COLLECTIONS_PATH__";
import "__SYNC_PATH__";
fn main() -> i32 using (FFI) {
    var ch: ChannelI64 = chan_new(4);
    let s: SafeString = string_from_cstr("no-send");
    let _ok: bool = chan_send(inout ch, s);
    return 0;
}
""",
            ),
        )
        for name, expected_code, template in cases:
            source = (
                template.replace("__COLLECTIONS_PATH__", str(STD_DIR / "collections.fmx"))
                .replace("__IO_PATH__", str(STD_DIR / "io.fmx"))
                .replace("__OS_PATH__", str(STD_DIR / "os.fmx"))
                .replace("__SYNC_PATH__", str(STD_DIR / "sync.fmx"))
            )
            proc = self._check_source(name, source)
            combined = f"{proc.stdout}\n{proc.stderr}"
            self.assertNotEqual(proc.returncode, 0, f"{name} unexpectedly passed check")
            self.assertIn(expected_code, combined, f"{name} missing {expected_code}:\n{combined}")


if __name__ == "__main__":
    unittest.main()
