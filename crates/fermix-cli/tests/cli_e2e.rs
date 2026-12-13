use std::path::{Path, PathBuf};
use std::process::Command;

fn fermix_bin() -> &'static str {
    env!("CARGO_BIN_EXE_fermix")
}

fn workspace_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("crates dir")
        .parent()
        .expect("workspace root")
        .to_path_buf()
}

fn fermix_cmd() -> Command {
    let mut cmd = Command::new(fermix_bin());
    cmd.current_dir(workspace_root());
    cmd
}

#[test]
fn enum_match_check_run_test() {
    let chk = fermix_cmd()
        .args(["check", "examples/enum_match.fmx"])
        .output()
        .expect("run fermix check");
    assert!(
        chk.status.success(),
        "check failed: {}",
        String::from_utf8_lossy(&chk.stderr)
    );

    let run = fermix_cmd()
        .args(["run", "examples/enum_match.fmx"])
        .output()
        .expect("run fermix run");
    assert!(
        run.status.success(),
        "run failed: {}",
        String::from_utf8_lossy(&run.stderr)
    );
    let stdout = String::from_utf8_lossy(&run.stdout);
    assert!(
        stdout.contains("circle_area=75"),
        "unexpected stdout: {stdout}"
    );
    assert!(
        stdout.contains("rect_area=42"),
        "unexpected stdout: {stdout}"
    );
    assert!(
        stdout.contains("point_area=0"),
        "unexpected stdout: {stdout}"
    );
    assert!(
        stdout.contains("curved=true"),
        "unexpected stdout: {stdout}"
    );

    let tst = fermix_cmd()
        .args(["test", "examples/enum_match.fmx"])
        .output()
        .expect("run fermix test");
    assert!(
        tst.status.success(),
        "test failed: {}",
        String::from_utf8_lossy(&tst.stderr)
    );
    let t_stdout = String::from_utf8_lossy(&tst.stdout);
    assert!(
        t_stdout.contains("[PASS] test_shapes"),
        "unexpected test stdout: {t_stdout}"
    );
}

#[test]
fn error_handling_check_run_test() {
    let chk = fermix_cmd()
        .args(["check", "examples/error_handling.fmx"])
        .output()
        .expect("run fermix check");
    assert!(
        chk.status.success(),
        "check failed: {}",
        String::from_utf8_lossy(&chk.stderr)
    );

    let run = fermix_cmd()
        .args(["run", "examples/error_handling.fmx"])
        .output()
        .expect("run fermix run");
    assert!(
        run.status.success(),
        "run failed: {}",
        String::from_utf8_lossy(&run.stderr)
    );
    let stdout = String::from_utf8_lossy(&run.stdout);
    assert!(stdout.contains("ok_val=50"), "unexpected stdout: {stdout}");
    assert!(
        stdout.contains("err_val=-99"),
        "unexpected stdout: {stdout}"
    );

    let tst = fermix_cmd()
        .args(["test", "examples/error_handling.fmx"])
        .output()
        .expect("run fermix test");
    assert!(
        tst.status.success(),
        "test failed: {}",
        String::from_utf8_lossy(&tst.stderr)
    );
    let t_stdout = String::from_utf8_lossy(&tst.stdout);
    assert!(
        t_stdout.contains("[PASS] test_errors"),
        "unexpected test stdout: {t_stdout}"
    );
}

#[test]
fn interface_dispatch_check_run_test() {
    let chk = fermix_cmd()
        .args(["check", "examples/interface_dispatch.fmx"])
        .output()
        .expect("run fermix check");
    assert!(
        chk.status.success(),
        "check failed: {}",
        String::from_utf8_lossy(&chk.stderr)
    );

    let run = fermix_cmd()
        .args(["run", "examples/interface_dispatch.fmx"])
        .output()
        .expect("run fermix run");
    assert!(
        run.status.success(),
        "run failed: {}",
        String::from_utf8_lossy(&run.stderr)
    );
    let stdout = String::from_utf8_lossy(&run.stdout);
    assert!(
        stdout.contains("square_area_x2=72"),
        "unexpected stdout: {stdout}"
    );
    assert!(
        stdout.contains("rect_area_x3=108"),
        "unexpected stdout: {stdout}"
    );

    let tst = fermix_cmd()
        .args(["test", "examples/interface_dispatch.fmx"])
        .output()
        .expect("run fermix test");
    assert!(
        tst.status.success(),
        "test failed: {}",
        String::from_utf8_lossy(&tst.stderr)
    );
    let t_stdout = String::from_utf8_lossy(&tst.stdout);
    assert!(
        t_stdout.contains("[PASS] test_dispatch"),
        "unexpected test stdout: {t_stdout}"
    );
}

#[test]
fn non_exhaustive_match_fails_with_e3005() {
    let tmp = std::env::temp_dir().join("fermix_cli_test_e3005.fmx");
    std::fs::write(
        &tmp,
        r#"
enum Color {
    Red,
    Green,
    Blue,
}

fn code(c: Color) -> i32 {
    return match c {
        Color.Red => 1,
        Color.Green => 2,
    };
}
"#,
    )
    .expect("write temp fermix");

    let chk = fermix_cmd()
        .args(["check", tmp.to_str().unwrap()])
        .output()
        .expect("run fermix check");
    let _ = std::fs::remove_file(&tmp);

    assert!(
        !chk.status.success(),
        "expected non-exhaustive match to fail"
    );
    let combined = format!(
        "{}{}",
        String::from_utf8_lossy(&chk.stdout),
        String::from_utf8_lossy(&chk.stderr)
    );
    assert!(
        combined.contains("E3005"),
        "expected E3005 diagnostic, got: {combined}"
    );
}

#[test]
fn missing_interface_method_fails_with_e3006() {
    let tmp = std::env::temp_dir().join("fermix_cli_test_e3006.fmx");
    std::fs::write(
        &tmp,
        r#"
interface Measurable {
    fn area(self: Self) -> i64;
    fn perimeter(self: Self) -> i64;
}

frozen struct Box2D {
    w: i64,
    h: i64,
}

impl Measurable for Box2D {
    fn area(self: Box2D) -> i64 {
        return self.w * self.h;
    }
}
"#,
    )
    .expect("write temp fermix");

    let chk = fermix_cmd()
        .args(["check", tmp.to_str().unwrap()])
        .output()
        .expect("run fermix check");
    let _ = std::fs::remove_file(&tmp);

    assert!(
        !chk.status.success(),
        "expected missing interface method to fail"
    );
    let combined = format!(
        "{}{}",
        String::from_utf8_lossy(&chk.stdout),
        String::from_utf8_lossy(&chk.stderr)
    );
    assert!(
        combined.contains("E3006"),
        "expected E3006 diagnostic, got: {combined}"
    );
}

#[test]
fn resilient_export_h_and_bindgen_rust() {
    let chk = fermix_cmd()
        .args(["check", "examples/resilient_export.fmx"])
        .output()
        .expect("run fermix check");
    assert!(
        chk.status.success(),
        "check failed: {}",
        String::from_utf8_lossy(&chk.stderr)
    );

    let out_h = fermix_cmd()
        .args(["export-h", "examples/resilient_export.fmx"])
        .output()
        .expect("run fermix export-h");
    assert!(
        out_h.status.success(),
        "export-h failed: {}",
        String::from_utf8_lossy(&out_h.stderr)
    );
    let header = String::from_utf8_lossy(&out_h.stdout);
    assert!(header.contains("Money"), "header missing Money: {header}");
    assert!(
        header.contains("Account"),
        "header missing Account: {header}"
    );
    assert!(
        header.contains("money_add"),
        "header missing money_add: {header}"
    );
    assert!(
        header.contains("account_deposit"),
        "header missing account_deposit: {header}"
    );

    let out_rs = fermix_cmd()
        .args(["bindgen-rust", "examples/resilient_export.fmx"])
        .output()
        .expect("run fermix bindgen-rust");
    assert!(
        out_rs.status.success(),
        "bindgen-rust failed: {}",
        String::from_utf8_lossy(&out_rs.stderr)
    );
    let rs = String::from_utf8_lossy(&out_rs.stdout);
    assert!(rs.contains("pub struct Money"), "rs missing Money: {rs}");
    assert!(
        rs.contains("pub struct Account"),
        "rs missing Account: {rs}"
    );
    assert!(
        rs.contains("pub fn money_add"),
        "rs missing money_add: {rs}"
    );
    assert!(
        rs.contains("pub fn account_deposit"),
        "rs missing account_deposit: {rs}"
    );
}

#[test]
fn v02_examples_check_and_emit_c_drop_schedule() {
    for ex in [
        "examples/drop_raii.fmx",
        "examples/subscript_yield.fmx",
        "examples/static_contracts.fmx",
        "examples/generic_bounds.fmx",
    ] {
        let chk = fermix_cmd()
            .args(["check", ex])
            .output()
            .expect("run fermix check");
        assert!(
            chk.status.success(),
            "fermix check {ex} failed:\nstdout: {}\nstderr: {}",
            String::from_utf8_lossy(&chk.stdout),
            String::from_utf8_lossy(&chk.stderr)
        );
    }

    let emit = fermix_cmd()
        .args(["build", "--emit-c", "examples/drop_raii.fmx"])
        .output()
        .expect("run fermix build --emit-c");
    assert!(
        emit.status.success(),
        "emit-c failed: {}",
        String::from_utf8_lossy(&emit.stderr)
    );
    let c_src = String::from_utf8_lossy(&emit.stdout);
    let main_src = c_src
        .split("int main(")
        .nth(1)
        .expect("generated C23 should contain main");
    assert!(
        main_src.contains("fermix_local___impl_Drop_Guard_drop(g2);")
            && main_src.contains("fermix_local___impl_Drop_Guard_drop(g1);"),
        "expected deterministic LIFO Drop calls in generated C23 main:\n{main_src}"
    );
    let idx_g2 = main_src
        .find("fermix_local___impl_Drop_Guard_drop(g2);")
        .unwrap();
    let idx_g1 = main_src
        .find("fermix_local___impl_Drop_Guard_drop(g1);")
        .unwrap();
    assert!(
        idx_g2 < idx_g1,
        "expected LIFO drop order (g2 before g1) in main"
    );

    for ex in [
        "examples/subscript_yield.fmx",
        "examples/static_contracts.fmx",
        "examples/generic_bounds.fmx",
    ] {
        let emit_ex = fermix_cmd()
            .args(["build", "--emit-c", ex])
            .output()
            .expect("run fermix build --emit-c");
        assert!(
            emit_ex.status.success(),
            "fermix build --emit-c {ex} failed:\nstdout: {}\nstderr: {}",
            String::from_utf8_lossy(&emit_ex.stdout),
            String::from_utf8_lossy(&emit_ex.stderr)
        );
    }
}

#[test]
fn v02_cli_rejects_uninstantiated_generic_bound_violation_with_e3008() {
    let tmp = std::env::temp_dir().join("fermix_cli_v02_e3008.fmx");
    std::fs::write(
        &tmp,
        r#"
module bad_generic;

interface Measurable {
    fn measure(self: Self) -> i64;
}

fn broken_uninstantiated[T](item: T) -> i64
    where T: Measurable
{
    return item.missing_method();
}

fn main() -> i32 {
    return 0;
}
"#,
    )
    .expect("write temp file");

    let chk = fermix_cmd()
        .args(["check", tmp.to_str().unwrap()])
        .output()
        .expect("run fermix check");
    let _ = std::fs::remove_file(&tmp);

    assert!(!chk.status.success(), "expected E3008 failure");
    let combined = format!(
        "{}{}",
        String::from_utf8_lossy(&chk.stdout),
        String::from_utf8_lossy(&chk.stderr)
    );
    assert!(
        combined.contains("E3008"),
        "expected E3008 diagnostic before monomorphization, got: {combined}"
    );
}

#[test]
fn v02_cli_rejects_unproven_static_requires_must_use_and_bad_yield() {
    let tmp = std::env::temp_dir().join("fermix_cli_v02_negatives.fmx");
    std::fs::write(
        &tmp,
        r#"
module bad_v02;

@must_use
fn pos_only(x: i64) -> i64
    where static requires x > 0
{
    return x;
}

fn caller(n: i64) -> i64 {
    pos_only(n);
    yield n;
    return n;
}
"#,
    )
    .expect("write temp file");

    let chk = fermix_cmd()
        .args(["check", tmp.to_str().unwrap()])
        .output()
        .expect("run fermix check");
    let _ = std::fs::remove_file(&tmp);

    assert!(!chk.status.success(), "expected v0.2 checks to fail");
    let combined = format!(
        "{}{}",
        String::from_utf8_lossy(&chk.stdout),
        String::from_utf8_lossy(&chk.stderr)
    );
    assert!(
        combined.contains("E3007"),
        "expected E3007 for unproven static requires, got: {combined}"
    );
    assert!(
        combined.contains("E2005"),
        "expected E2005 for discarded @must_use call, got: {combined}"
    );
    assert!(
        combined.contains("E1009"),
        "expected E1009 for yield outside subscript, got: {combined}"
    );
}

#[test]
fn self_host_primitives_check_run_test() {
    let example = workspace_root().join("examples/self_host_primitives.fmx");

    let chk = fermix_cmd()
        .args(["check", example.to_str().unwrap()])
        .output()
        .expect("run fermix check");
    assert!(
        chk.status.success(),
        "check failed: stdout={} stderr={}",
        String::from_utf8_lossy(&chk.stdout),
        String::from_utf8_lossy(&chk.stderr)
    );

    let run = fermix_cmd()
        .args(["run", example.to_str().unwrap()])
        .output()
        .expect("run fermix run");
    assert!(
        run.status.success(),
        "run failed: stdout={} stderr={}",
        String::from_utf8_lossy(&run.stdout),
        String::from_utf8_lossy(&run.stderr)
    );
    let stdout = String::from_utf8_lossy(&run.stdout);
    assert_eq!(
        stdout,
        "arr_sum=130\nwhile_sum=8\nstrlen=13\nstage=fermix-stage1\n"
    );

    let tst = fermix_cmd()
        .args(["test", example.to_str().unwrap()])
        .output()
        .expect("run fermix test");
    assert!(
        tst.status.success(),
        "test failed: stdout={} stderr={}",
        String::from_utf8_lossy(&tst.stdout),
        String::from_utf8_lossy(&tst.stderr)
    );
    let tst_out = String::from_utf8_lossy(&tst.stdout);
    assert!(
        tst_out.contains("[PASS] test_self_host_primitives"),
        "expected test_self_host_primitives to pass, got: {tst_out}"
    );
}

#[test]
fn break_continue_outside_loop_fails_with_e1010() {
    let tmp = std::env::temp_dir().join("fermix_cli_bad_loop_ctrl.fmx");
    std::fs::write(
        &tmp,
        r#"
module bad_loop_ctrl;

fn main() -> i32 {
    break;
    continue;
    return 0;
}
"#,
    )
    .expect("write temp file");

    let chk = fermix_cmd()
        .args(["check", tmp.to_str().unwrap()])
        .output()
        .expect("run fermix check");
    let _ = std::fs::remove_file(&tmp);

    assert!(!chk.status.success(), "expected E1010 failure");
    let combined = format!(
        "{}{}",
        String::from_utf8_lossy(&chk.stdout),
        String::from_utf8_lossy(&chk.stderr)
    );
    assert!(
        combined.contains("E1010"),
        "expected E1010 diagnostic for break/continue outside loop, got: {combined}"
    );
}

#[test]
fn scoped_unsafe_example_and_diagnostics_e2e() {
    let example = workspace_root().join("examples").join("scoped_unsafe.fmx");
    let run = fermix_cmd()
        .args(["run", example.to_str().unwrap()])
        .output()
        .expect("run scoped_unsafe.fmx");
    assert!(
        run.status.success(),
        "scoped_unsafe.fmx failed: {}",
        String::from_utf8_lossy(&run.stderr)
    );

    let bad_file =
        std::env::temp_dir().join(format!("fermix_cli_bad_unsafe_{}.fmx", std::process::id()));
    std::fs::write(
        &bad_file,
        r#"
fn main() -> i32 {
    raw {
        let a: i64 = 1;
    }
    raw(Mem) {
        let b: i64 = 2;
    }
    return 0;
}
"#,
    )
    .expect("write bad_unsafe file");

    let chk = fermix_cmd()
        .args(["check", bad_file.to_str().unwrap()])
        .output()
        .expect("check bad_unsafe");
    let _ = std::fs::remove_file(&bad_file);

    assert!(!chk.status.success(), "expected E2006/E2007 failure");
    let combined = format!(
        "{}{}",
        String::from_utf8_lossy(&chk.stdout),
        String::from_utf8_lossy(&chk.stderr)
    );
    assert!(
        combined.contains("E2006") && combined.contains("E2007"),
        "expected both E2006 and E2007 diagnostics, got: {combined}"
    );
}

#[test]
fn global_content_addressed_cache_hit_and_cli_commands() {
    let cache_dir =
        std::env::temp_dir().join(format!("fermix_cli_cache_e2e_{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&cache_dir);

    let example = workspace_root().join("examples").join("hello.fmx");
    let out1 = cache_dir.join("out1.bin");
    let out2 = cache_dir.join("out2.bin");

    // First build populates the global cache.
    let b1 = fermix_cmd()
        .env("FERMIX_CACHE_DIR", &cache_dir)
        .args([
            "build",
            example.to_str().unwrap(),
            "-o",
            out1.to_str().unwrap(),
        ])
        .output()
        .expect("first build");
    assert!(
        b1.status.success(),
        "first build failed: {}",
        String::from_utf8_lossy(&b1.stderr)
    );

    // Second build with identical source hits the global cache.
    let b2 = fermix_cmd()
        .env("FERMIX_CACHE_DIR", &cache_dir)
        .args([
            "build",
            example.to_str().unwrap(),
            "-o",
            out2.to_str().unwrap(),
        ])
        .output()
        .expect("second build");
    assert!(
        b2.status.success(),
        "second build failed: {}",
        String::from_utf8_lossy(&b2.stderr)
    );
    let b2_out = String::from_utf8_lossy(&b2.stdout);
    assert!(
        b2_out.contains("(cached "),
        "expected cache hit message on second build, got: {b2_out}"
    );

    // `fermix cache status` and `fermix cache clean` succeed.
    let status = fermix_cmd()
        .env("FERMIX_CACHE_DIR", &cache_dir)
        .args(["cache", "status"])
        .output()
        .expect("cache status");
    assert!(status.status.success());
    let status_out = String::from_utf8_lossy(&status.stdout);
    assert!(status_out.contains("entries:"), "got: {status_out}");

    let clean = fermix_cmd()
        .env("FERMIX_CACHE_DIR", &cache_dir)
        .args(["cache", "clean"])
        .output()
        .expect("cache clean");
    assert!(clean.status.success());

    let _ = std::fs::remove_dir_all(&cache_dir);
}

#[test]
fn stage1_self_hosting_fixed_point_bootstrap() {
    let work = std::env::temp_dir().join(format!("fermix_stage1_boot_{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&work);
    std::fs::create_dir_all(&work).expect("create bootstrap work dir");

    let exe_ext = if cfg!(target_os = "windows") {
        ".exe"
    } else {
        ""
    };
    let stage1_src = workspace_root()
        .join("bootstrap")
        .join("stage1")
        .join("fermix1.fmx");
    let cache_dir = work.join("cache");
    let stage1_bin = work.join(format!("stage1{exe_ext}"));
    let stage2_c = work.join("stage2.c");
    let stage2_bin = work.join(format!("stage2{exe_ext}"));
    let stage3_c = work.join("stage3.c");

    // Step 1: Stage-0 (Rust) compiles fermix1.fmx -> stage1
    let b1 = fermix_cmd()
        .env("FERMIX_CACHE_DIR", &cache_dir)
        .args([
            "build",
            "--std",
            stage1_src.to_str().unwrap(),
            "-o",
            stage1_bin.to_str().unwrap(),
        ])
        .output()
        .expect("stage0 build stage1");
    assert!(
        b1.status.success(),
        "stage0 failed to build stage1: {}",
        String::from_utf8_lossy(&b1.stderr)
    );

    // Step 2: Stage-1 compiles fermix1.fmx -> stage2.c
    let s1 = Command::new(&stage1_bin)
        .args([stage1_src.to_str().unwrap(), stage2_c.to_str().unwrap()])
        .output()
        .expect("run stage1");
    assert!(
        s1.status.success(),
        "stage1 failed: {}",
        String::from_utf8_lossy(&s1.stderr)
    );

    // Step 3: Compile stage2.c + libfermix_std.a -> stage2
    let mut std_lib = None;
    let runtime_root = cache_dir.join("runtime");
    if let Ok(entries) = std::fs::read_dir(&runtime_root) {
        for entry in entries.flatten() {
            let cand = entry.path().join("libfermix_std.a");
            if cand.is_file() {
                std_lib = Some(cand);
                break;
            }
        }
    }
    let std_lib = std_lib.expect("cached libfermix_std.a not found");
    let cc = std::env::var("CC").unwrap_or_else(|_| "gcc".to_string());
    let b2 = Command::new(&cc)
        .args([
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            stage2_c.to_str().unwrap(),
            std_lib.to_str().unwrap(),
            "-o",
            stage2_bin.to_str().unwrap(),
        ])
        .output()
        .expect("compile stage2.c");
    assert!(
        b2.status.success(),
        "C compiler failed on stage2.c: {}",
        String::from_utf8_lossy(&b2.stderr)
    );

    // Step 4: Stage-2 compiles fermix1.fmx -> stage3.c
    let s2 = Command::new(&stage2_bin)
        .args([stage1_src.to_str().unwrap(), stage3_c.to_str().unwrap()])
        .output()
        .expect("run stage2");
    assert!(
        s2.status.success(),
        "stage2 failed: {}",
        String::from_utf8_lossy(&s2.stderr)
    );

    // Step 5: Fixed-point proof: stage2.c == stage3.c byte-for-byte!
    let bytes2 = std::fs::read(&stage2_c).expect("read stage2.c");
    let bytes3 = std::fs::read(&stage3_c).expect("read stage3.c");
    assert!(!bytes2.is_empty(), "stage2.c must not be empty");
    assert_eq!(
        bytes2, bytes3,
        "self-hosting fixed point violated: stage2.c != stage3.c"
    );

    let _ = std::fs::remove_dir_all(&work);
}

#[test]
fn p1_conditional_sink_move_drop_flags_e2e() {
    let tmp = std::env::temp_dir().join(format!(
        "fermix_cli_p1_cond_sink_{}.fmx",
        std::process::id()
    ));
    std::fs::write(
        &tmp,
        r#"
module p1_cond_sink;

frozen struct Guard {
    pub id: i64,
}

impl Drop for Guard {
    fn drop(sink self: Guard) {
        @print("drop_guard", self.id);
    }
}

fn acquire(id: i64) -> Guard {
    return Guard { id: id };
}

fn consume(sink g: Guard) -> i64 {
    @print("consumed", g.id);
    return g.id;
}

fn run_case(flag: bool, id: i64) -> i64 {
    let g: Guard = acquire(id);
    if flag {
        let moved: i64 = consume(sink g);
        @print("after_consume", moved);
    }
    @print("before_exit", id);
    return 0;
}

fn main() -> i32 {
    run_case(true, 101);
    run_case(false, 202);
    return 0;
}
"#,
    )
    .expect("write temp file");

    let chk = fermix_cmd()
        .args(["check", tmp.to_str().unwrap()])
        .output()
        .expect("run fermix check");
    assert!(
        chk.status.success(),
        "check failed:\nstdout: {}\nstderr: {}",
        String::from_utf8_lossy(&chk.stdout),
        String::from_utf8_lossy(&chk.stderr)
    );

    let run = fermix_cmd()
        .args(["run", tmp.to_str().unwrap()])
        .output()
        .expect("run fermix run");
    let _ = std::fs::remove_file(&tmp);
    assert!(
        run.status.success(),
        "run failed:\nstdout: {}\nstderr: {}",
        String::from_utf8_lossy(&run.stdout),
        String::from_utf8_lossy(&run.stderr)
    );
    let stdout = String::from_utf8_lossy(&run.stdout);
    // flag == true: Guard(101) is dropped inside consume(), NOT double-dropped at run_case exit.
    // flag == false: Guard(202) is NOT consumed, dropped once at run_case exit.
    assert_eq!(
        stdout.matches("drop_guard=101").count(),
        1,
        "Guard(101) must drop exactly once:\n{stdout}"
    );
    assert_eq!(
        stdout.matches("drop_guard=202").count(),
        1,
        "Guard(202) must drop exactly once:\n{stdout}"
    );
    let expected = "\
consumed=101
drop_guard=101
after_consume=101
before_exit=101
before_exit=202
drop_guard=202
";
    assert_eq!(stdout, expected, "unexpected drop sequence:\n{stdout}");
}

#[test]
fn p1_nested_struct_recursive_drop_glue_lifo_e2e() {
    let tmp = std::env::temp_dir().join(format!(
        "fermix_cli_p1_nested_drop_{}.fmx",
        std::process::id()
    ));
    std::fs::write(
        &tmp,
        r#"
module p1_nested_drop;

frozen struct Guard {
    pub id: i64,
}

impl Drop for Guard {
    fn drop(sink self: Guard) {
        @print("drop_guard", self.id);
    }
}

frozen struct Wrapper {
    pub g1: Guard,
    pub g2: Guard,
}

fn acquire(id: i64) -> Guard {
    return Guard { id: id };
}

fn main() -> i32 {
    let w: Wrapper = Wrapper {
        g1: acquire(10),
        g2: acquire(20),
    };
    @print("w_g1", w.g1.id);
    @print("w_g2", w.g2.id);
    return 0;
}
"#,
    )
    .expect("write temp file");

    let chk = fermix_cmd()
        .args(["check", tmp.to_str().unwrap()])
        .output()
        .expect("run fermix check");
    assert!(
        chk.status.success(),
        "check failed:\nstdout: {}\nstderr: {}",
        String::from_utf8_lossy(&chk.stdout),
        String::from_utf8_lossy(&chk.stderr)
    );

    let run = fermix_cmd()
        .args(["run", tmp.to_str().unwrap()])
        .output()
        .expect("run fermix run");
    let _ = std::fs::remove_file(&tmp);
    assert!(
        run.status.success(),
        "run failed:\nstdout: {}\nstderr: {}",
        String::from_utf8_lossy(&run.stdout),
        String::from_utf8_lossy(&run.stderr)
    );
    let stdout = String::from_utf8_lossy(&run.stdout);
    let expected = "\
w_g1=10
w_g2=20
drop_guard=20
drop_guard=10
";
    assert_eq!(
        stdout, expected,
        "expected LIFO nested drop (g2 then g1):\n{stdout}"
    );
}

#[test]
fn p1_subscript_yield_inout_mutable_projection_e2e() {
    let tmp = std::env::temp_dir().join(format!(
        "fermix_cli_p1_subscript_inout_{}.fmx",
        std::process::id()
    ));
    std::fs::write(
        &tmp,
        r#"
module p1_subscript_inout;

frozen struct Pair {
    pub a: i64,
    pub b: i64,
}

subscript pick(inout p: Pair, first: bool) -> inout i64 {
    if first {
        yield inout p.a;
    } else {
        yield inout p.b;
    }
}

fn main() -> i32 {
    var p: Pair = Pair { a: 1, b: 2 };
    pick(inout p, true) = 99;
    pick(inout p, false) = 77;
    @print("a", p.a);
    @print("b", p.b);
    return 0;
}
"#,
    )
    .expect("write temp file");

    let chk = fermix_cmd()
        .args(["check", tmp.to_str().unwrap()])
        .output()
        .expect("run fermix check");
    assert!(
        chk.status.success(),
        "check failed:\nstdout: {}\nstderr: {}",
        String::from_utf8_lossy(&chk.stdout),
        String::from_utf8_lossy(&chk.stderr)
    );

    let run = fermix_cmd()
        .args(["run", tmp.to_str().unwrap()])
        .output()
        .expect("run fermix run");
    let _ = std::fs::remove_file(&tmp);
    assert!(
        run.status.success(),
        "run failed:\nstdout: {}\nstderr: {}",
        String::from_utf8_lossy(&run.stdout),
        String::from_utf8_lossy(&run.stderr)
    );
    let stdout = String::from_utf8_lossy(&run.stdout);
    assert_eq!(stdout, "a=99\nb=77\n", "unexpected stdout:\n{stdout}");
}

#[test]
fn p1_bitwise_and_shift_ops_e2e() {
    let tmp = std::env::temp_dir().join("fermix_p1_bitwise_ops.fmx");
    std::fs::write(
        &tmp,
        r#"
fn main() -> i32 {
    let a: i64 = 12;
    let b: i64 = 10;
    let x_and: i64 = a & b;
    let x_or: i64 = a | b;
    let x_xor: i64 = a ^ b;
    let x_shl: i64 = 1 << 4;
    let x_shr: i64 = 32 >> 2;
    var acc: i64 = 15;
    acc &= 6;
    acc |= 8;
    acc ^= 3;
    acc <<= 1;
    acc >>= 2;
    @print("and", x_and);
    @print("or", x_or);
    @print("xor", x_xor);
    @print("shl", x_shl);
    @print("shr", x_shr);
    @print("acc", acc);
    return 0;
}
"#,
    )
    .expect("write temp file");

    let chk = fermix_cmd()
        .args(["check", tmp.to_str().unwrap()])
        .output()
        .expect("run fermix check");
    assert!(
        chk.status.success(),
        "check failed:\nstdout: {}\nstderr: {}",
        String::from_utf8_lossy(&chk.stdout),
        String::from_utf8_lossy(&chk.stderr)
    );

    let run = fermix_cmd()
        .args(["run", tmp.to_str().unwrap()])
        .output()
        .expect("run fermix run");
    let _ = std::fs::remove_file(&tmp);
    assert!(
        run.status.success(),
        "run failed:\nstdout: {}\nstderr: {}",
        String::from_utf8_lossy(&run.stdout),
        String::from_utf8_lossy(&run.stderr)
    );
    let stdout = String::from_utf8_lossy(&run.stdout);
    // 15 & 6 = 6; 6 | 8 = 14; 14 ^ 3 = 13; 13 << 1 = 26; 26 >> 2 = 6
    assert_eq!(
        stdout, "and=8\nor=14\nxor=6\nshl=16\nshr=8\nacc=6\n",
        "unexpected stdout:\n{stdout}"
    );
}

#[test]
fn adr11_syntax_unification_end_to_end_run() {
    let tmp = std::env::temp_dir().join(format!("fermix_cli_adr11_{}.fmx", std::process::id()));
    std::fs::write(
        &tmp,
        r#"
enum Shape {
    Circle(i64),
    Unit,
}

fn id[T](x: T) -> T {
    return x;
}

fn guarded(x: i64) -> i64 ! i64
    where requires x >= 0
{
    if x == 0 {
        fail 7;
    }
    return x;
}

fn raw_helper(v: i64) -> i64 using(Mem) {
    raw(Mem) {
        return v;
    }
}

fn main() -> i32 using(Mem) {
    let s1: Shape = Shape.Circle(10);
    let s2: Shape = Shape.Unit;
    let a: i64 = match s1 {
        Shape.Circle(r) => r,
        Shape.Unit => 0,
    };
    let b: i64 = match s2 {
        Shape.Circle(r) => r,
        Shape.Unit => 5,
    };
    let c: i64 = id.[i64](a + b);
    let d: i64 = guarded(0) catch e => e + 3;
    let e: i64 = raw_helper(c + d);
    if e == 25 {
        return 0;
    }
    return 1;
}
"#,
    )
    .expect("write adr11 e2e file");

    let run = fermix_cmd()
        .args(["run", tmp.to_str().unwrap()])
        .output()
        .expect("run adr11 e2e");
    let _ = std::fs::remove_file(&tmp);

    assert!(
        run.status.success(),
        "adr11 e2e failed: stdout={} stderr={}",
        String::from_utf8_lossy(&run.stdout),
        String::from_utf8_lossy(&run.stderr)
    );
}

#[test]
fn adr12_fwrapv_and_array_bounds_safety_e2e() {
    let pid = std::process::id();

    // 1. Deterministic two's-complement signed wrapping under `-fwrapv` + in-bounds array access.
    let ok_file = std::env::temp_dir().join(format!("fermix_cli_adr12_ok_{pid}.fmx"));
    std::fs::write(
        &ok_file,
        r#"
fn wrap_add(x: i64, y: i64) -> i64 {
    return x + y;
}

fn read_elem(idx: i64) -> i64 {
    var arr: [i64; 4] = @zeroed();
    arr[0] = 10;
    arr[1] = 20;
    arr[2] = 30;
    arr[3] = 40;
    return arr[idx];
}

fn main() -> i32 {
    let max_i64: i64 = 9223372036854775807;
    let wrapped: i64 = wrap_add(max_i64, 1);
    let v: i64 = read_elem(2);
    if wrapped < 0 && v == 30 {
        return 0;
    }
    return 1;
}
"#,
    )
    .expect("write adr12 ok file");

    let run_ok = fermix_cmd()
        .args(["run", ok_file.to_str().unwrap()])
        .output()
        .expect("run adr12 ok");
    let _ = std::fs::remove_file(&ok_file);
    assert!(
        run_ok.status.success(),
        "adr12 fwrapv/in-bounds run failed: stdout={} stderr={}",
        String::from_utf8_lossy(&run_ok.stdout),
        String::from_utf8_lossy(&run_ok.stderr)
    );

    // 2. Out-of-bounds dynamic array indexing must trap at runtime.
    let oob_file = std::env::temp_dir().join(format!("fermix_cli_adr12_oob_{pid}.fmx"));
    std::fs::write(
        &oob_file,
        r#"
fn read_oob(idx: i64) -> i64 {
    var arr: [i64; 4] = @zeroed();
    arr[0] = 10;
    arr[1] = 20;
    arr[2] = 30;
    arr[3] = 40;
    return arr[idx];
}

fn main() -> i32 {
    let x: i64 = read_oob(4);
    if x == 0 {
        return 0;
    }
    return 1;
}
"#,
    )
    .expect("write adr12 oob file");

    let run_oob = fermix_cmd()
        .args(["run", oob_file.to_str().unwrap()])
        .output()
        .expect("run adr12 oob");
    let _ = std::fs::remove_file(&oob_file);
    assert!(
        !run_oob.status.success(),
        "expected out-of-bounds array access to trap, but exited cleanly"
    );
    let oob_stderr = String::from_utf8_lossy(&run_oob.stderr);
    assert!(
        oob_stderr.contains("FERMIX TRAP: array index out of bounds"),
        "expected array bounds trap message on stderr, got:\n{oob_stderr}"
    );
}
