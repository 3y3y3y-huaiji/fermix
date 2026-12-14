//! End-to-end Stage-0 verification for Phase 2.1 (`--profile=freestanding`) and
//! Phase 2.4 (`--c-std=c23|c99|c89`), plus slice `FMX_RESTRICT` and fixed-stride
//! window bounds-check elimination (`while pos + N <= buf.len`).

use std::path::PathBuf;
use std::process::Command;
use std::sync::atomic::{AtomicU64, Ordering};

static TMP_SEQ: AtomicU64 = AtomicU64::new(0);

fn unique_tmp_dir(tag: &str) -> PathBuf {
    let n = TMP_SEQ.fetch_add(1, Ordering::Relaxed);
    let dir =
        std::env::temp_dir().join(format!("fermix_fs_cstd_{tag}_{}_{}", std::process::id(), n));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).expect("create temp dir");
    dir
}

fn find_gcc() -> Option<&'static str> {
    if Command::new("gcc")
        .arg("--version")
        .output()
        .map(|o| o.status.success())
        .unwrap_or(false)
    {
        return Some("gcc");
    }
    None
}

fn extract_c_fn_body(c_src: &str, fn_name: &str) -> String {
    let needle = format!("{fn_name}(");
    let mut search_from = 0usize;
    while let Some(rel) = c_src[search_from..].find(&needle) {
        let start = search_from + rel;
        let line_start = c_src[..start].rfind('\n').map(|i| i + 1).unwrap_or(0);
        if let Some(brace_rel) = c_src[start..].find('{') {
            let semi_rel = c_src[start..].find(';');
            if semi_rel.map(|s| s < brace_rel).unwrap_or(false) {
                search_from = start + needle.len();
                continue;
            }
            let brace_idx = start + brace_rel;
            let mut depth = 0i32;
            for (i, ch) in c_src[brace_idx..].char_indices() {
                match ch {
                    '{' => depth += 1,
                    '}' => {
                        depth -= 1;
                        if depth == 0 {
                            return c_src[line_start..=brace_idx + i].to_string();
                        }
                    }
                    _ => {}
                }
            }
        }
        break;
    }
    panic!("function `{fn_name}` definition not found in generated C");
}

#[test]
fn stage0_freestanding_c23_c99_c89_restrict_window_and_fmx_trap() {
    let fermix_bin = PathBuf::from(env!("CARGO_BIN_EXE_fermix"));
    let workspace_root = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .parent()
        .unwrap()
        .to_path_buf();
    let fixture = workspace_root.join("bootstrap/stage1/tests/test_freestanding_c_std.fmx");
    assert!(fixture.exists(), "missing fixture: {}", fixture.display());

    let tmp_dir = unique_tmp_dir("stage0");

    let modes: &[(&str, &[&str])] = &[
        ("fs_c23", &["--profile=freestanding", "--c-std=c23"]),
        ("fs_c99", &["--freestanding", "--c-std=c99"]),
        ("fs_c89", &["--profile", "freestanding", "--c-std", "c89"]),
        ("hosted_c89", &["--profile=hosted", "--c-std=c89"]),
    ];

    for (prefix, flags) in modes {
        let out_prefix = tmp_dir.join(prefix);
        let mut cmd = Command::new(&fermix_bin);
        cmd.current_dir(&workspace_root).arg("emit").arg("--lib");
        for f in *flags {
            cmd.arg(f);
        }
        cmd.arg(&fixture).arg(&out_prefix);
        let res = cmd.output().expect("run fermix emit");
        assert!(
            res.status.success(),
            "fermix emit failed for {prefix}:\nstdout: {}\nstderr: {}",
            String::from_utf8_lossy(&res.stdout),
            String::from_utf8_lossy(&res.stderr)
        );
    }

    // Static audit on freestanding C and H files.
    for prefix in ["fs_c23", "fs_c99", "fs_c89"] {
        let c_text = std::fs::read_to_string(tmp_dir.join(format!("{prefix}.c"))).unwrap();
        let h_text = std::fs::read_to_string(tmp_dir.join(format!("{prefix}.h"))).unwrap();
        for banned in ["<stdio.h>", "<stdlib.h>", "<string.h>", "fprintf", "abort"] {
            assert!(
                !c_text.contains(banned),
                "{prefix}.c unexpectedly contains hosted libc reference `{banned}`"
            );
            assert!(
                !h_text.contains(banned),
                "{prefix}.h unexpectedly contains hosted libc reference `{banned}`"
            );
        }
        assert!(
            c_text.contains("const uint8_t * FMX_RESTRICT buf_ptr, size_t buf_len"),
            "{prefix}.c missing FMX_RESTRICT on read-only slice param"
        );
        assert!(
            c_text.contains("uint8_t * FMX_RESTRICT buf_ptr, size_t buf_len"),
            "{prefix}.c missing FMX_RESTRICT on mutable slice param"
        );
        for win_fn in ["window_sum_4", "xor_window_4"] {
            let body = extract_c_fn_body(&c_text, win_fn);
            assert!(
                !body.contains("FMX_TRAP_OOB") && !body.contains("fmx_idx_check"),
                "{prefix}.c `{win_fn}` retained bounds trap inside window loop:\n{body}"
            );
        }
    }

    // Compiler gates & runtime FMX_TRAP override test (when gcc is available).
    if let Some(gcc) = find_gcc() {
        let compile_gates: &[(&str, &[&str])] = &[
            (
                "fs_c23",
                &[
                    "-std=c23",
                    "-O2",
                    "-ffreestanding",
                    "-fno-builtin",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-c",
                ],
            ),
            (
                "fs_c99",
                &[
                    "-std=c99",
                    "-pedantic",
                    "-O2",
                    "-ffreestanding",
                    "-fno-builtin",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-c",
                ],
            ),
            (
                "fs_c89",
                &[
                    "-std=c89",
                    "-pedantic",
                    "-O2",
                    "-ffreestanding",
                    "-fno-builtin",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-c",
                ],
            ),
            (
                "hosted_c89",
                &[
                    "-std=c89",
                    "-pedantic",
                    "-O2",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-c",
                ],
            ),
        ];

        for (prefix, cflags) in compile_gates {
            let c_path = tmp_dir.join(format!("{prefix}.c"));
            let o_path = tmp_dir.join(format!("{prefix}.o"));
            let out = Command::new(gcc)
                .args(*cflags)
                .arg(&c_path)
                .arg("-o")
                .arg(&o_path)
                .output()
                .expect("run gcc");
            assert!(
                out.status.success(),
                "gcc gate `{prefix}` failed:\nstderr: {}",
                String::from_utf8_lossy(&out.stderr)
            );
        }

        // Runtime C89 host test verifying FMX_TRAP(code) override for OOB (1) and CONTRACT (2).
        let host_c = tmp_dir.join("host_trap_test.c");
        std::fs::write(
            &host_c,
            r#"#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>

static jmp_buf g_trap_env;
static int g_last_trap_code = 0;

#define FMX_TRAP(code) do { g_last_trap_code = (int)(code); longjmp(g_trap_env, 1); } while (0)

#include "fs_c89.c"

int main(void) {
    uint8_t buf[8] = {1, 2, 3, 4, 10, 20, 30, 40};
    if (classify_frame(0) != 10u) return 1;
    if (classify_frame(1) != 20u) return 2;
    if (classify_frame(9) != 30u) return 3;
    if (zeroed_header_sum() != 12u) return 4;
    if (window_sum_4(buf, 8) != 110u) return 5;
    xor_window_4(buf, 8, 0xFFu);
    if (buf[0] != 0xFEu || buf[7] != (uint8_t)(40u ^ 0xFFu)) return 6;
    if (checked_add(10u, 20u) != 30u) return 7;
    if (read_byte_checked(buf, 8, 0) != 0xFEu) return 8;

    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) {
        (void)read_byte_checked(buf, 8, 8);
        return 9;
    }
    if (g_last_trap_code != FMX_TRAP_OOB || g_last_trap_code != 1) return 10;

    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) {
        (void)checked_add(1000u, 1u);
        return 11;
    }
    if (g_last_trap_code != FMX_TRAP_CONTRACT || g_last_trap_code != 2) return 12;

    return 0;
}
"#,
        )
        .unwrap();

        let host_bin = tmp_dir.join("host_trap_test");
        let build = Command::new(gcc)
            .args([
                "-std=c89",
                "-pedantic",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                tmp_dir.to_str().unwrap(),
                host_c.to_str().unwrap(),
                "-o",
                host_bin.to_str().unwrap(),
            ])
            .output()
            .expect("compile host_trap_test");
        assert!(
            build.status.success(),
            "host_trap_test compile failed:\n{}",
            String::from_utf8_lossy(&build.stderr)
        );
        let run = Command::new(&host_bin)
            .output()
            .expect("run host_trap_test");
        assert!(
            run.status.success(),
            "host_trap_test failed with exit {:?}",
            run.status.code()
        );
    }

    let _ = std::fs::remove_dir_all(&tmp_dir);
}
