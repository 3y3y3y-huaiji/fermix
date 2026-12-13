use std::fs;
use std::path::PathBuf;
use std::process::Command;
use std::sync::atomic::{AtomicU64, Ordering};

use fermix_abi::TargetAbi;
use fermix_std::{
    C23_STRICT_FLAGS, FERMIX_STD_HEADER, FERMIX_STD_PRELUDE, FERMIX_STD_SOURCE,
    build_static_runtime, configure_compiler_env, fermix_buffer_abi_layout,
    fermix_handle_abi_layout, find_c23_compiler,
};

static COUNTER: AtomicU64 = AtomicU64::new(0);

fn fresh_temp_dir(tag: &str) -> PathBuf {
    let id = COUNTER.fetch_add(1, Ordering::Relaxed);
    let pid = std::process::id();
    let dir = std::env::temp_dir().join(format!("fermix_std_test_{tag}_{pid}_{id}"));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir).expect("create temp test dir");
    dir
}

#[test]
fn embedded_assets_and_prelude_cover_all_runtime_symbols() {
    assert!(FERMIX_STD_HEADER.contains("FermixVecI64"));
    assert!(FERMIX_STD_HEADER.contains("FermixArenaCompaction"));
    assert!(FERMIX_STD_SOURCE.contains("fermix_arena_compact"));
    assert!(!FERMIX_STD_SOURCE.contains("memset("));

    let expected_symbols = [
        "fermix_trap",
        "fermix_vec_i64_new",
        "fermix_vec_i64_with_capacity",
        "fermix_vec_i64_push",
        "fermix_vec_i64_pop",
        "fermix_vec_i64_get",
        "fermix_vec_i64_set",
        "fermix_vec_i64_len",
        "fermix_vec_i64_free",
        "fermix_vec_f64_new",
        "fermix_vec_f64_with_capacity",
        "fermix_vec_f64_push",
        "fermix_vec_f64_pop",
        "fermix_vec_f64_get",
        "fermix_vec_f64_set",
        "fermix_vec_f64_len",
        "fermix_vec_f64_free",
        "fermix_str_from_cstr",
        "fermix_str_len",
        "fermix_str_push_cstr",
        "fermix_str_eq",
        "fermix_str_contains",
        "fermix_str_as_cstr",
        "fermix_str_free",
        "fermix_hashmap_i64_new",
        "fermix_hashmap_i64_insert",
        "fermix_hashmap_i64_get",
        "fermix_hashmap_i64_remove",
        "fermix_hashmap_i64_len",
        "fermix_hashmap_i64_free",
        "fermix_arena_new",
        "fermix_arena_alloc",
        "fermix_arena_get",
        "fermix_arena_set",
        "fermix_arena_remove",
        "fermix_arena_live_count",
        "fermix_arena_capacity",
        "fermix_arena_compact",
        "fermix_arena_compaction_free",
        "fermix_arena_free",
        "fermix_uninit_buf_alloc_uninit",
        "fermix_uninit_buf_write_slice",
        "fermix_uninit_buf_len_init",
        "fermix_uninit_buf_read_byte",
        "fermix_uninit_buf_reset",
        "fermix_uninit_buf_free",
        "fermix_io_write_file",
        "fermix_io_read_file",
        "fermix_io_println_str",
        "fermix_io_println_i64",
        "fermix_io_println_f64",
        "fermix_os_time_ns",
        "fermix_os_env_get",
    ];

    for sym in expected_symbols {
        assert!(
            FERMIX_STD_HEADER.contains(sym),
            "runtime/fermix_std.h missing `{sym}`"
        );
        assert!(
            FERMIX_STD_PRELUDE.contains(sym),
            "std/prelude.fmx missing `{sym}`"
        );
    }
    assert!(FERMIX_STD_PRELUDE.contains("using (IO)"));
}

#[test]
fn abi_layouts_match_lp64_c23_expectations() {
    let target = TargetAbi::x86_64_sysv();
    let handle = fermix_handle_abi_layout(&target).expect("FermixHandle layout");
    assert_eq!(handle.size, 8);
    assert_eq!(handle.align, 4);
    assert_eq!(handle.fields[0].offset, 0);
    assert_eq!(handle.fields[1].offset, 4);

    for name in [
        "FermixVecI64",
        "FermixVecF64",
        "FermixStr",
        "FermixUninitBuf",
    ] {
        let layout = fermix_buffer_abi_layout(name, &target).expect("buffer layout");
        assert_eq!(layout.size, 24, "{name} size");
        assert_eq!(layout.align, 8, "{name} align");
        assert_eq!(layout.fields[0].offset, 0);
        assert_eq!(layout.fields[1].offset, 8);
        assert_eq!(layout.fields[2].offset, 16);
    }
}

#[test]
fn build_static_runtime_produces_valid_archive() {
    let out_dir = fresh_temp_dir("archive");
    let archive = build_static_runtime(&out_dir).expect("build_static_runtime should succeed");
    assert!(archive.is_file(), "libfermix_std.a must exist");
    let meta = fs::metadata(&archive).expect("archive metadata");
    assert!(meta.len() > 0, "libfermix_std.a must be non-empty");
    let _ = fs::remove_dir_all(&out_dir);
}

#[test]
fn end_to_end_c23_runtime_driver_passes_all_suites() {
    let out_dir = fresh_temp_dir("e2e");
    let archive = build_static_runtime(&out_dir).expect("build_static_runtime should succeed");

    let io_test_file = out_dir.join("roundtrip_io.txt");
    let driver_c = out_dir.join("driver.c");
    let driver_bin = out_dir.join("driver");

    let driver_src = r#"
#include "fermix_std.h"

#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void test_vec_i64_and_f64(void) {
    constexpr size_t N = 10000;

    FermixVecI64 vi = fermix_vec_i64_new();
    assert(fermix_vec_i64_len(&vi) == 0);
    for (size_t i = 0; i < N; ++i) {
        fermix_vec_i64_push(&vi, (int64_t)(i * 3 - 7));
    }
    assert(fermix_vec_i64_len(&vi) == N);
    assert(fermix_vec_i64_cap(&vi) >= N);

    for (size_t i = 0; i < N; ++i) {
        assert(fermix_vec_i64_get(&vi, i) == (int64_t)(i * 3 - 7));
    }
    fermix_vec_i64_set(&vi, 1234, 999999);
    assert(fermix_vec_i64_get(&vi, 1234) == 999999);

    for (size_t i = N; i > 0; --i) {
        int64_t popped = fermix_vec_i64_pop(&vi);
        int64_t expected = ((i - 1) == 1234) ? 999999 : (int64_t)((i - 1) * 3 - 7);
        assert(popped == expected);
    }
    assert(fermix_vec_i64_len(&vi) == 0);
    fermix_vec_i64_free(&vi);

    FermixVecF64 vf = fermix_vec_f64_with_capacity(16);
    assert(fermix_vec_f64_cap(&vf) == 16);
    for (size_t i = 0; i < N; ++i) {
        fermix_vec_f64_push(&vf, (double)i * 0.25 + 1.5);
    }
    assert(fermix_vec_f64_len(&vf) == N);
    for (size_t i = 0; i < N; ++i) {
        double got = fermix_vec_f64_get(&vf, i);
        double expected = (double)i * 0.25 + 1.5;
        assert(fabs(got - expected) < 1e-12);
    }
    fermix_vec_f64_set(&vf, 5000, -42.5);
    assert(fabs(fermix_vec_f64_get(&vf, 5000) - (-42.5)) < 1e-12);

    for (size_t i = N; i > 0; --i) {
        double popped = fermix_vec_f64_pop(&vf);
        double expected = ((i - 1) == 5000) ? -42.5 : ((double)(i - 1) * 0.25 + 1.5);
        assert(fabs(popped - expected) < 1e-12);
    }
    assert(fermix_vec_f64_len(&vf) == 0);
    fermix_vec_f64_free(&vf);
}

static void test_str(void) {
    FermixStr s = fermix_str_from_cstr("Hello, ");
    fermix_str_push_cstr(&s, "Fermix ");
    fermix_str_push_cstr(&s, "C23 \xCF\x80!");

    FermixStr expected = fermix_str_from_cstr("Hello, Fermix C23 \xCF\x80!");
    FermixStr different = fermix_str_from_cstr("Hello, World!");

    assert(fermix_str_eq(&s, &expected));
    assert(!fermix_str_eq(&s, &different));
    assert(fermix_str_len(&s) == strlen("Hello, Fermix C23 \xCF\x80!"));
    assert(fermix_str_contains(&s, "Fermix C23"));
    assert(fermix_str_contains(&s, "\xCF\x80"));
    assert(!fermix_str_contains(&s, "Rust"));
    assert(strcmp(fermix_str_as_cstr(&s), "Hello, Fermix C23 \xCF\x80!") == 0);

    fermix_str_free(&s);
    fermix_str_free(&expected);
    fermix_str_free(&different);
}

static void test_hashmap_i64(void) {
    constexpr int64_t N = 5000;
    FermixHashMapI64 m = fermix_hashmap_i64_new();
    assert(fermix_hashmap_i64_len(&m) == 0);

    for (int64_t k = 0; k < N; ++k) {
        bool inserted = fermix_hashmap_i64_insert(&m, k * 13 - 25000, k * k + 1);
        assert(inserted);
    }
    assert(fermix_hashmap_i64_len(&m) == (size_t)N);

    /* Update existing keys */
    for (int64_t k = 0; k < N; k += 5) {
        bool inserted = fermix_hashmap_i64_insert(&m, k * 13 - 25000, -(k + 1));
        assert(!inserted);
    }
    assert(fermix_hashmap_i64_len(&m) == (size_t)N);

    for (int64_t k = 0; k < N; ++k) {
        int64_t val = 0;
        assert(fermix_hashmap_i64_get(&m, k * 13 - 25000, &val));
        int64_t expected = (k % 5 == 0) ? -(k + 1) : (k * k + 1);
        assert(val == expected);
    }

    /* Remove half of the keys */
    for (int64_t k = 0; k < N; k += 2) {
        assert(fermix_hashmap_i64_remove(&m, k * 13 - 25000));
        assert(!fermix_hashmap_i64_remove(&m, k * 13 - 25000));
    }
    assert(fermix_hashmap_i64_len(&m) == (size_t)(N / 2));

    for (int64_t k = 0; k < N; ++k) {
        int64_t val = 0;
        bool found = fermix_hashmap_i64_get(&m, k * 13 - 25000, &val);
        if (k % 2 == 0) {
            assert(!found);
        } else {
            assert(found);
            int64_t expected = (k % 5 == 0) ? -(k + 1) : (k * k + 1);
            assert(val == expected);
        }
    }

    fermix_hashmap_i64_free(&m);
}

static void test_arena_compaction(void) {
    constexpr size_t TOTAL = 1000;
    constexpr size_t TO_DELETE = 750;
    constexpr size_t EXPECTED_LIVE = TOTAL - TO_DELETE;

    FermixArena arena = fermix_arena_new();
    FermixHandle handles[TOTAL];

    for (size_t i = 0; i < TOTAL; ++i) {
        handles[i] = fermix_arena_alloc(&arena, (int64_t)(i * 100 + 7));
    }
    assert(fermix_arena_live_count(&arena) == TOTAL);
    size_t pre_cap = fermix_arena_capacity(&arena);
    assert(pre_cap >= TOTAL);

    /* Delete 750 out of 1000 (75%): delete every item where (i % 4 != 0) */
    size_t deleted = 0;
    for (size_t i = 0; i < TOTAL; ++i) {
        if (i % 4 != 0) {
            assert(fermix_arena_remove(&arena, handles[i]));
            deleted++;
        }
    }
    assert(deleted == TO_DELETE);
    assert(fermix_arena_live_count(&arena) == EXPECTED_LIVE);

    /* Verify all 750 stale handles safely return false, and 250 live handles match */
    for (size_t i = 0; i < TOTAL; ++i) {
        int64_t val = 0;
        if (i % 4 != 0) {
            assert(!fermix_arena_get(&arena, handles[i], &val));
            assert(!fermix_arena_set(&arena, handles[i], 123));
            assert(!fermix_arena_remove(&arena, handles[i]));
        } else {
            assert(fermix_arena_get(&arena, handles[i], &val));
            assert(val == (int64_t)(i * 100 + 7));
        }
    }

    /* Compact the arena */
    FermixArenaCompaction comp = fermix_arena_compact(&arena);
    size_t post_cap = fermix_arena_capacity(&arena);
    assert(fermix_arena_live_count(&arena) == EXPECTED_LIVE);
    assert(comp.count == EXPECTED_LIVE);
    assert(comp.old_capacity == pre_cap);
    assert(comp.new_capacity == EXPECTED_LIVE);
    assert(post_cap == EXPECTED_LIVE);
    assert(post_cap < pre_cap);
    assert(comp.reclaimed_slots == pre_cap - post_cap);

    /* All pre-compaction handles are cleanly invalidated */
    for (size_t i = 0; i < TOTAL; ++i) {
        int64_t val = 0;
        assert(!fermix_arena_get(&arena, handles[i], &val));
    }

    /* Every remapped handle reads back its exact payload */
    for (size_t r = 0; r < comp.count; ++r) {
        FermixHandle old_h = comp.remaps[r].old_handle;
        FermixHandle new_h = comp.remaps[r].new_handle;
        int64_t val = 0;
        assert(fermix_arena_get(&arena, new_h, &val));
        assert(val == (int64_t)((size_t)old_h.index * 100 + 7));
        assert(fermix_arena_set(&arena, new_h, val + 1));
        assert(fermix_arena_get(&arena, new_h, &val));
        assert(val == (int64_t)((size_t)old_h.index * 100 + 8));
    }

    printf(
        "ARENA_METRICS: alloc=%zu deleted=%zu live=%zu old_cap=%zu new_cap=%zu reclaimed=%zu\n",
        TOTAL,
        deleted,
        fermix_arena_live_count(&arena),
        comp.old_capacity,
        comp.new_capacity,
        comp.reclaimed_slots
    );

    fermix_arena_compaction_free(&comp);
    fermix_arena_free(&arena);
}

static void test_uninit_buf(void) {
    FermixUninitBuf buf = fermix_uninit_buf_alloc_uninit(64);
    assert(fermix_uninit_buf_cap(&buf) == 64);
    assert(fermix_uninit_buf_len_init(&buf) == 0);

    const uint8_t part1[] = { 0xDE, 0xAD, 0xBE, 0xEF };
    const uint8_t part2[] = { 0x10, 0x20, 0x30 };
    assert(fermix_uninit_buf_write_slice(&buf, part1, sizeof(part1)));
    assert(fermix_uninit_buf_write_slice(&buf, part2, sizeof(part2)));
    assert(fermix_uninit_buf_len_init(&buf) == 7);

    assert(fermix_uninit_buf_read_byte(&buf, 0) == 0xDE);
    assert(fermix_uninit_buf_read_byte(&buf, 3) == 0xEF);
    assert(fermix_uninit_buf_read_byte(&buf, 6) == 0x30);

    /* Writing past capacity must fail cleanly without modifying len_init */
    uint8_t too_big[64] = { 0 };
    assert(!fermix_uninit_buf_write_slice(&buf, too_big, sizeof(too_big)));
    assert(fermix_uninit_buf_len_init(&buf) == 7);

    /* Reset without zero-fill and reuse */
    fermix_uninit_buf_reset(&buf);
    assert(fermix_uninit_buf_len_init(&buf) == 0);
    assert(fermix_uninit_buf_write_slice(&buf, part2, sizeof(part2)));
    assert(fermix_uninit_buf_len_init(&buf) == 3);
    assert(fermix_uninit_buf_read_byte(&buf, 0) == 0x10);

    fermix_uninit_buf_free(&buf);
}

static void test_io_and_os(const char *path) {
    const char *payload = "Fermix C23 IO roundtrip\nLine 2: 42\n";
    assert(fermix_io_write_file(path, payload, strlen(payload)));

    bool ok = false;
    FermixStr read_back = fermix_io_read_file(path, &ok);
    assert(ok);
    assert(fermix_str_len(&read_back) == strlen(payload));
    assert(strcmp(fermix_str_as_cstr(&read_back), payload) == 0);

    fermix_io_println_str(&read_back);
    fermix_io_println_i64(-1234567890123LL);
    fermix_io_println_f64(3.141592653589793);
    fermix_str_free(&read_back);

    /* Monotonic clock check */
    uint64_t t0 = fermix_os_time_ns();
    volatile uint64_t sink = 0;
    for (uint64_t i = 0; i < 100000; ++i) {
        sink += i;
    }
    (void)sink;
    uint64_t t1 = fermix_os_time_ns();
    assert(t0 > 0);
    assert(t1 >= t0);

    /* Environment variable lookup */
    bool found = false;
    FermixStr env_val = fermix_os_env_get("FERMIX_STD_TEST_ENV", &found);
    assert(found);
    assert(strcmp(fermix_str_as_cstr(&env_val), "fermix_c23_ok") == 0);
    fermix_str_free(&env_val);

    bool missing = true;
    FermixStr none = fermix_os_env_get("FERMIX_STD_NONEXISTENT_VAR_99999", &missing);
    assert(!missing);
    assert(fermix_str_len(&none) == 0);
    fermix_str_free(&none);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    test_vec_i64_and_f64();
    test_str();
    test_hashmap_i64();
    test_arena_compaction();
    test_uninit_buf();
    test_io_and_os(argv[1]);
    return 0;
}
"#;

    fs::write(&driver_c, driver_src).expect("write driver.c");

    let compiler = find_c23_compiler();
    let mut cc = Command::new(&compiler);
    configure_compiler_env(&mut cc, &compiler);
    cc.args(C23_STRICT_FLAGS)
        .arg("-I")
        .arg(&out_dir)
        .arg(&driver_c)
        .arg(&archive)
        .arg("-lm")
        .arg("-o")
        .arg(&driver_bin);

    let compile_out = cc.output().expect("invoke C23 compiler for driver");
    assert!(
        compile_out.status.success(),
        "driver C23 compilation failed:\nstdout:\n{}\nstderr:\n{}",
        String::from_utf8_lossy(&compile_out.stdout),
        String::from_utf8_lossy(&compile_out.stderr),
    );
    assert!(
        compile_out.stderr.is_empty(),
        "expected zero compiler warnings, got:\n{}",
        String::from_utf8_lossy(&compile_out.stderr)
    );

    let run_out = Command::new(&driver_bin)
        .arg(&io_test_file)
        .env("FERMIX_STD_TEST_ENV", "fermix_c23_ok")
        .output()
        .expect("run C23 test driver");

    let stdout = String::from_utf8_lossy(&run_out.stdout);
    let stderr = String::from_utf8_lossy(&run_out.stderr);
    assert!(
        run_out.status.success(),
        "C23 driver failed ({}):\nstdout:\n{stdout}\nstderr:\n{stderr}",
        run_out.status
    );
    assert!(
        stdout.contains(
            "ARENA_METRICS: alloc=1000 deleted=750 live=250 old_cap=1024 new_cap=250 reclaimed=774"
        ),
        "unexpected arena metrics in stdout:\n{stdout}"
    );

    let _ = fs::remove_dir_all(&out_dir);
}

#[test]
fn bounds_checked_traps_abort_cleanly() {
    let out_dir = fresh_temp_dir("trap");
    let archive = build_static_runtime(&out_dir).expect("build_static_runtime should succeed");

    let trap_c = out_dir.join("trap_driver.c");
    let trap_bin = out_dir.join("trap_driver");

    let trap_src = r#"
#include "fermix_std.h"

int main(void) {
    FermixVecI64 v = fermix_vec_i64_new();
    fermix_vec_i64_push(&v, 42);
    (void)fermix_vec_i64_get(&v, 5);
    return 0;
}
"#;
    fs::write(&trap_c, trap_src).expect("write trap_driver.c");

    let compiler = find_c23_compiler();
    let mut cc = Command::new(&compiler);
    configure_compiler_env(&mut cc, &compiler);
    cc.args(C23_STRICT_FLAGS)
        .arg("-I")
        .arg(&out_dir)
        .arg(&trap_c)
        .arg(&archive)
        .arg("-o")
        .arg(&trap_bin);

    let compile_out = cc.output().expect("compile trap_driver.c");
    assert!(
        compile_out.status.success(),
        "trap_driver compilation failed:\n{}",
        String::from_utf8_lossy(&compile_out.stderr)
    );

    let run_out = Command::new(&trap_bin).output().expect("run trap_driver");
    assert!(
        !run_out.status.success(),
        "out-of-bounds vector access must trap and abort"
    );
    let stderr = String::from_utf8_lossy(&run_out.stderr);
    assert!(
        stderr.contains("fermix runtime trap: FermixVecI64 index out of bounds"),
        "expected trap diagnostic on stderr, got: {stderr}"
    );

    let _ = fs::remove_dir_all(&out_dir);
}
