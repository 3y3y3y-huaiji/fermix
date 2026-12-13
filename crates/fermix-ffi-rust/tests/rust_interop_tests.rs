use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{SystemTime, UNIX_EPOCH};

use fermix_abi::{
    AbiType, AbiVersion, FERMIX_VWT_MAGIC, FieldDef, PrimitiveType, StructDef, StructResilience,
    TargetAbi, compute_frozen_layout,
};
use fermix_ffi_rust::{
    BindgenError, ExportManifest, ExportedFn, ExportedParam, FermixFunction, FermixModuleSpec,
    FermixParam, MvsMode, RustBindgenConfig, emit_c23_header, emit_fermix_extern_declarations,
    export_function_symbol, export_struct_align_symbol, export_struct_field_offset_symbol,
    export_struct_size_symbol, generate_rust_bindings,
};

fn cc_command() -> Command {
    let cc = std::env::var("CC").unwrap_or_else(|_| "gcc".to_string());
    let parts: Vec<&str> = cc.split_whitespace().collect();
    if let Some((first, rest)) = parts.split_first() {
        let mut cmd = Command::new(first);
        cmd.args(rest);
        cmd
    } else {
        Command::new("gcc")
    }
}

fn rustc_bin() -> String {
    std::env::var("RUSTC").unwrap_or_else(|_| "rustc".to_string())
}

fn make_temp_dir(prefix: &str) -> PathBuf {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("clock")
        .as_nanos();
    let dir = std::env::temp_dir().join(format!("{prefix}_{}_{nanos}", std::process::id()));
    fs::create_dir_all(&dir).expect("create temp dir");
    dir
}

fn collect_rlibs(dir: &Path, out: &mut Vec<PathBuf>) {
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_dir() {
            collect_rlibs(&path, out);
        } else if path.extension().and_then(|e| e.to_str()) == Some("rlib") {
            out.push(path);
        }
    }
}

fn find_fermix_ffi_rust_rlib() -> (PathBuf, Vec<PathBuf>) {
    let exe = std::env::current_exe().expect("current_exe");
    // Locate the Cargo profile directory (e.g. `<target_dir>/debug`) across both
    // classic `<target>/debug/deps` and Cargo 1.100+ `<target>/debug/build/<pkg>/<hash>/out`.
    let mut search_root = exe.parent().expect("exe parent").to_path_buf();
    for ancestor in exe.ancestors() {
        if ancestor
            .file_name()
            .and_then(|n| n.to_str())
            .is_some_and(|n| n == "debug" || n == "release")
        {
            search_root = ancestor.to_path_buf();
            break;
        }
    }

    let mut rlibs = Vec::new();
    collect_rlibs(&search_root, &mut rlibs);

    let ffi_rlib = rlibs
        .iter()
        .find(|p| {
            p.file_name().and_then(|n| n.to_str()).is_some_and(|n| {
                n == "libfermix_ffi_rust.rlib" || n.starts_with("libfermix_ffi_rust-")
            })
        })
        .cloned()
        .unwrap_or_else(|| {
            panic!(
                "could not locate libfermix_ffi_rust.rlib under {}",
                search_root.display()
            )
        });

    let mut dep_dirs = Vec::new();
    for p in &rlibs {
        if let Some(parent) = p.parent() {
            let pb = parent.to_path_buf();
            if !dep_dirs.contains(&pb) {
                dep_dirs.push(pb);
            }
        }
    }
    (ffi_rlib, dep_dirs)
}

fn ld_library_path_with(extra: &Path) -> String {
    match std::env::var("LD_LIBRARY_PATH") {
        Ok(existing) if !existing.is_empty() => format!("{}:{existing}", extra.display()),
        _ => extra.display().to_string(),
    }
}

#[test]
fn e2e_rust_calling_fermix_abi_c23_library() {
    let target = TargetAbi::host();
    let tmp = make_temp_dir("fermix_ffi_rust_e2e_c23_to_rust");

    // 1. Define a frozen struct (with internal padding) and a resilient struct (with private fields).
    let vec2_def = StructDef {
        module: "bank::core".to_string(),
        name: "Vec2".to_string(),
        resilience: StructResilience::Frozen,
        fields: vec![
            FieldDef::public("tag", AbiType::Primitive(PrimitiveType::U8)),
            FieldDef::public("x", AbiType::Primitive(PrimitiveType::F64)),
            FieldDef::public("y", AbiType::Primitive(PrimitiveType::F64)),
        ],
    };
    let vec2_layout = compute_frozen_layout(&vec2_def, &target).expect("vec2 frozen layout");

    let account_def = StructDef {
        module: "bank::core".to_string(),
        name: "Account".to_string(),
        resilience: StructResilience::Resilient,
        fields: vec![
            FieldDef::private("audit_magic", AbiType::Primitive(PrimitiveType::U64)),
            FieldDef::public("id", AbiType::Primitive(PrimitiveType::U64)),
            FieldDef::private("salt", AbiType::Primitive(PrimitiveType::U64)),
            FieldDef::public("balance", AbiType::Primitive(PrimitiveType::I64)),
        ],
    };

    let scale_fn = FermixFunction::new(
        "bank::core",
        "scale_vec2",
        AbiVersion::V1_0,
        vec![
            FermixParam::inout_param("v", AbiType::FrozenStruct(vec2_layout.clone())),
            FermixParam::sink_param("factor", AbiType::Primitive(PrimitiveType::F64)),
        ],
        AbiType::Primitive(PrimitiveType::F64),
    );
    let dot_fn = FermixFunction::new(
        "bank::core",
        "vec2_dot",
        AbiVersion::V1_0,
        vec![
            FermixParam::let_param("a", AbiType::FrozenStruct(vec2_layout.clone())),
            FermixParam::let_param("b", AbiType::FrozenStruct(vec2_layout)),
        ],
        AbiType::Primitive(PrimitiveType::F64),
    );
    let deposit_fn = FermixFunction::new(
        "bank::core",
        "account_deposit",
        AbiVersion::V1_0,
        vec![
            FermixParam::inout_param(
                "acct",
                AbiType::ResilientRef {
                    module: "bank::core".to_string(),
                    name: "Account".to_string(),
                },
            ),
            FermixParam::sink_param("amount", AbiType::Primitive(PrimitiveType::I64)),
        ],
        AbiType::Primitive(PrimitiveType::I64),
    );
    let destroy_count_fn = FermixFunction::new(
        "bank::core",
        "get_destroy_count",
        AbiVersion::V1_0,
        vec![],
        AbiType::Primitive(PrimitiveType::U64),
    );

    let spec = FermixModuleSpec {
        module: "bank::core".to_string(),
        abi_version: AbiVersion::V1_0,
        structs: vec![vec2_def, account_def],
        functions: vec![
            scale_fn.clone(),
            dot_fn.clone(),
            deposit_fn.clone(),
            destroy_count_fn.clone(),
        ],
    };

    let generated = generate_rust_bindings(
        &spec,
        &RustBindgenConfig {
            target,
            emit_vwt_runtime: true,
            emit_layout_assertions: true,
            module_doc: None,
        },
    )
    .expect("generate rust bindings");

    let vwt = &generated.value_witness_tables[0];
    assert_eq!(vwt.magic, FERMIX_VWT_MAGIC);
    assert_eq!(vwt.size, 32);
    assert_eq!(vwt.align, 8);

    // 2. Write and compile the real C23 shared library implementing the Fermix ABI.
    let c_src = format!(
        r#"
#include <stddef.h>
#include <stdint.h>
#include <string.h>

typedef struct Vec2 {{
    uint8_t tag;
    double x;
    double y;
}} Vec2;

_Static_assert(sizeof(Vec2) == 24, "Vec2 size");
_Static_assert(offsetof(Vec2, tag) == 0, "Vec2.tag offset");
_Static_assert(offsetof(Vec2, x) == 8, "Vec2.x offset");
_Static_assert(offsetof(Vec2, y) == 16, "Vec2.y offset");

typedef struct AccountStorage {{
    uint64_t audit_magic;
    uint64_t id;
    uint64_t salt;
    int64_t balance;
}} AccountStorage;

_Static_assert(sizeof(AccountStorage) == 32, "AccountStorage size");

typedef struct FermixValueWitnessTable {{
    uint32_t magic;
    uint16_t abi_major;
    uint16_t abi_minor;
    size_t size;
    size_t stride;
    size_t align;
    uint32_t flags;
    void (*init_default)(void*);
    void (*init_with_copy)(void*, const void*);
    void (*assign_with_copy)(void*, const void*);
    void (*destroy)(void*);
}} FermixValueWitnessTable;

static uint64_t g_destroy_count = 0;

void {init_default}(void* dst) {{
    AccountStorage* a = (AccountStorage*)dst;
    a->audit_magic = 0xCAFEBABEULL;
    a->id = 0;
    a->salt = 0x1337ULL;
    a->balance = 100;
}}

void {init_with_copy}(void* dst, const void* src) {{
    memcpy(dst, src, sizeof(AccountStorage));
}}

void {assign_with_copy}(void* dst, const void* src) {{
    memcpy(dst, src, sizeof(AccountStorage));
}}

void {destroy}(void* ptr) {{
    AccountStorage* a = (AccountStorage*)ptr;
    a->audit_magic = 0;
    a->balance = 0;
    g_destroy_count += 1;
}}

static const FermixValueWitnessTable ACCOUNT_VWT = {{
    .magic = 0x464D5831u,
    .abi_major = 1,
    .abi_minor = 0,
    .size = sizeof(AccountStorage),
    .stride = sizeof(AccountStorage),
    .align = _Alignof(AccountStorage),
    .flags = 0x5u,
    .init_default = {init_default},
    .init_with_copy = {init_with_copy},
    .assign_with_copy = {assign_with_copy},
    .destroy = {destroy},
}};

const FermixValueWitnessTable* {vwt_sym}(void) {{
    return &ACCOUNT_VWT;
}}

uint64_t {get_id}(const void* self_ptr) {{
    return ((const AccountStorage*)self_ptr)->id;
}}

void {set_id}(void* self_ptr, uint64_t val) {{
    ((AccountStorage*)self_ptr)->id = val;
}}

int64_t {get_balance}(const void* self_ptr) {{
    return ((const AccountStorage*)self_ptr)->balance;
}}

void {set_balance}(void* self_ptr, int64_t val) {{
    ((AccountStorage*)self_ptr)->balance = val;
}}

double {scale_sym}(Vec2* v, double factor) {{
    v->x *= factor;
    v->y *= factor;
    return v->x + v->y;
}}

double {dot_sym}(const Vec2* a, const Vec2* b) {{
    return a->x * b->x + a->y * b->y;
}}

int64_t {deposit_sym}(void* acct, int64_t amount) {{
    AccountStorage* a = (AccountStorage*)acct;
    a->balance += amount;
    return a->balance;
}}

uint64_t {destroy_count_sym}(void) {{
    return g_destroy_count;
}}
"#,
        init_default = vwt.init_default_symbol,
        init_with_copy = vwt.init_with_copy_symbol,
        assign_with_copy = vwt.assign_with_copy_symbol,
        destroy = vwt.destroy_symbol,
        vwt_sym = vwt.vwt_symbol,
        get_id = vwt.public_fields[0].getter_symbol,
        set_id = vwt.public_fields[0].setter_symbol,
        get_balance = vwt.public_fields[1].getter_symbol,
        set_balance = vwt.public_fields[1].setter_symbol,
        scale_sym = scale_fn.mangled_symbol(),
        dot_sym = dot_fn.mangled_symbol(),
        deposit_sym = deposit_fn.mangled_symbol(),
        destroy_count_sym = destroy_count_fn.mangled_symbol(),
    );

    let c_path = tmp.join("fermix_bank.c");
    let so_path = tmp.join("libfermix_bank.so");
    fs::write(&c_path, c_src).expect("write fermix_bank.c");

    let gcc_out = cc_command()
        .env("LD_LIBRARY_PATH", ld_library_path_with(&tmp))
        .args([
            "-std=c23", "-shared", "-fPIC", "-Wall", "-Wextra", "-Werror", "-o",
        ])
        .arg(&so_path)
        .arg(&c_path)
        .output()
        .expect("invoke C23 compiler");
    assert!(
        gcc_out.status.success(),
        "C23 compiler failed:\nstdout: {}\nstderr: {}",
        String::from_utf8_lossy(&gcc_out.stdout),
        String::from_utf8_lossy(&gcc_out.stderr)
    );

    // 3. Write generated bindings and a zero-unsafe Rust caller binary.
    let bindings_path = tmp.join("bindings.rs");
    fs::write(&bindings_path, &generated.source).expect("write bindings.rs");

    let caller_rs = r#"
mod bindings;

#[forbid(unsafe_code)]
fn run_safe_client() {
    use bindings::{Account, FERMIX_VWT_MAGIC, Vec2, account_deposit, get_destroy_count, scale_vec2, vec2_dot};

    let mut v = Vec2 { tag: 7, x: 3.0, y: 4.0 };
    let sum = scale_vec2(&mut v, 2.5);
    let other = Vec2 { tag: 1, x: 2.0, y: -1.0 };
    let dot = vec2_dot(&v, &other);

    let (magic, rsize, ralign, orig_id, orig_bal, clone_bal) = {
        let mut acct = Account::new();
        assert_eq!(acct.vwt_magic(), FERMIX_VWT_MAGIC);
        assert_eq!(acct.abi_version(), (1, 0));
        acct.set_id(42);
        let new_bal = account_deposit(&mut acct, 500);
        assert_eq!(new_bal, 600);

        let mut cloned = acct.clone();
        let c_bal = account_deposit(&mut cloned, 50);
        (
            acct.vwt_magic(),
            acct.runtime_size(),
            acct.runtime_align(),
            acct.id(),
            acct.balance(),
            c_bal,
        )
    };

    let destroys = get_destroy_count();
    println!(
        "vec=({},{:.1},{:.1}) sum={:.1} dot={:.1} magic=0x{:08X} size={} align={} id={} bal={} clone_bal={} destroys={}",
        v.tag, v.x, v.y, sum, dot, magic, rsize, ralign, orig_id, orig_bal, clone_bal, destroys
    );
}

fn main() {
    run_safe_client();
}
"#;
    let main_rs_path = tmp.join("main.rs");
    let bin_path = tmp.join("rust_caller");
    fs::write(&main_rs_path, caller_rs).expect("write main.rs");

    let rustc_out = Command::new(rustc_bin())
        .args([
            "--edition",
            "2024",
            "-D",
            "warnings",
            "-L",
            &format!("native={}", tmp.display()),
            "-l",
            "dylib=fermix_bank",
            "-C",
            &format!("link-arg=-Wl,-rpath,{}", tmp.display()),
            "-o",
        ])
        .arg(&bin_path)
        .arg(&main_rs_path)
        .output()
        .expect("invoke rustc");
    assert!(
        rustc_out.status.success(),
        "rustc failed:\nstdout: {}\nstderr: {}",
        String::from_utf8_lossy(&rustc_out.stdout),
        String::from_utf8_lossy(&rustc_out.stderr)
    );

    // 4. Execute the Rust binary and assert exact runtime output.
    let run_out = Command::new(&bin_path)
        .env("LD_LIBRARY_PATH", ld_library_path_with(&tmp))
        .output()
        .expect("run rust_caller");
    assert!(
        run_out.status.success(),
        "rust_caller failed:\nstdout: {}\nstderr: {}",
        String::from_utf8_lossy(&run_out.stdout),
        String::from_utf8_lossy(&run_out.stderr)
    );

    let stdout = String::from_utf8_lossy(&run_out.stdout).trim().to_string();
    assert_eq!(
        stdout,
        "vec=(7,7.5,10.0) sum=17.5 dot=5.0 magic=0x464D5831 size=32 align=8 id=42 bal=600 clone_bal=650 destroys=2"
    );

    let _ = fs::remove_dir_all(&tmp);
}

#[test]
fn e2e_c23_calling_rust_cdylib_via_fermix_export() {
    let target = TargetAbi::host();
    let tmp = make_temp_dir("fermix_ffi_rust_e2e_rust_to_c23");

    // 1. Define the Rust export manifest and emit .fmx + .h files.
    let body_def = StructDef {
        module: "physics".to_string(),
        name: "Body".to_string(),
        resilience: StructResilience::Frozen,
        fields: vec![
            FieldDef::public("id", AbiType::Primitive(PrimitiveType::U32)),
            FieldDef::public("mass", AbiType::Primitive(PrimitiveType::F64)),
            FieldDef::public("vx", AbiType::Primitive(PrimitiveType::F64)),
            FieldDef::public("vy", AbiType::Primitive(PrimitiveType::F64)),
        ],
    };
    let body_layout = compute_frozen_layout(&body_def, &target).expect("body layout");

    let manifest = ExportManifest {
        module: "physics".to_string(),
        abi_version: AbiVersion::V1_0,
        structs: vec![body_def],
        functions: vec![
            ExportedFn {
                name: "apply_impulse".to_string(),
                params: vec![
                    ExportedParam::inout_param("body", AbiType::FrozenStruct(body_layout.clone())),
                    ExportedParam::sink_param("jx", AbiType::Primitive(PrimitiveType::F64)),
                    ExportedParam::sink_param("jy", AbiType::Primitive(PrimitiveType::F64)),
                ],
                return_ty: AbiType::Primitive(PrimitiveType::F64),
            },
            ExportedFn {
                name: "kinetic_energy".to_string(),
                params: vec![ExportedParam::let_param(
                    "body",
                    AbiType::FrozenStruct(body_layout),
                )],
                return_ty: AbiType::Primitive(PrimitiveType::F64),
            },
        ],
    };

    let fermix_decl = emit_fermix_extern_declarations(&manifest, &target).expect("emit .fmx");
    assert!(fermix_decl.contains("export module physics abi(\"1.0\");"));
    assert!(fermix_decl.contains("pub frozen struct Body"));
    assert!(fermix_decl.contains("@link_name(\"fermix_v1__physics__apply_impulse\")"));
    assert!(
        fermix_decl
            .contains("pub fn apply_impulse(inout body: Body, sink jx: f64, sink jy: f64) -> f64;")
    );
    assert!(fermix_decl.contains("@link_name(\"fermix_v1__physics__kinetic_energy\")"));
    assert!(fermix_decl.contains("pub fn kinetic_energy(let body: Body) -> f64;"));

    let c23_header = emit_c23_header(&manifest, &target).expect("emit .h");
    let header_path = tmp.join("physics.h");
    fs::write(&header_path, &c23_header).expect("write physics.h");

    // 2. Compile a real Rust cdylib using fermix_ffi_rust::fermix_export!.
    let rust_cdylib_src = r#"
fermix_ffi_rust::fermix_export! {
    module "physics";

    pub struct Body {
        pub id: u32,
        pub mass: f64,
        pub vx: f64,
        pub vy: f64,
    }

    pub unsafe fn apply_impulse(body: *mut Body, jx: f64, jy: f64) -> f64 {
        let b = unsafe { &mut *body };
        b.vx += jx / b.mass;
        b.vy += jy / b.mass;
        (b.vx * b.vx + b.vy * b.vy).sqrt()
    }

    pub unsafe fn kinetic_energy(body: *const Body) -> f64 {
        let b = unsafe { &*body };
        0.5 * b.mass * (b.vx * b.vx + b.vy * b.vy)
    }
}
"#;
    let rust_lib_path = tmp.join("physics_lib.rs");
    let rust_so_path = tmp.join("libphysics_rust.so");
    fs::write(&rust_lib_path, rust_cdylib_src).expect("write physics_lib.rs");

    let (rlib_path, dep_dirs) = find_fermix_ffi_rust_rlib();
    let mut rustc_cmd = Command::new(rustc_bin());
    rustc_cmd.args([
        "--edition",
        "2024",
        "--crate-type",
        "cdylib",
        "-D",
        "warnings",
    ]);
    for dir in &dep_dirs {
        rustc_cmd
            .arg("-L")
            .arg(format!("dependency={}", dir.display()));
    }
    let rustc_out = rustc_cmd
        .arg("--extern")
        .arg(format!("fermix_ffi_rust={}", rlib_path.display()))
        .arg("-o")
        .arg(&rust_so_path)
        .arg(&rust_lib_path)
        .output()
        .expect("invoke rustc cdylib");
    assert!(
        rustc_out.status.success(),
        "rustc cdylib failed:\nstdout: {}\nstderr: {}",
        String::from_utf8_lossy(&rustc_out.stdout),
        String::from_utf8_lossy(&rustc_out.stderr)
    );

    // 3. Compile a real C23 caller with GCC 15 linking the Rust cdylib.
    let c_caller_src = r#"
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include "physics.h"

static uint64_t f64_bits(double x) {
    uint64_t bits = 0;
    memcpy(&bits, &x, sizeof(bits));
    return bits;
}

int main(void) {
    if (fermix_v1__physics__Body__size() != sizeof(Body)) return 10;
    if (fermix_v1__physics__Body__align() != _Alignof(Body)) return 11;
    if (fermix_v1__physics__Body__offset_id() != offsetof(Body, id)) return 12;
    if (fermix_v1__physics__Body__offset_mass() != offsetof(Body, mass)) return 13;
    if (fermix_v1__physics__Body__offset_vx() != offsetof(Body, vx)) return 14;
    if (fermix_v1__physics__Body__offset_vy() != offsetof(Body, vy)) return 15;

    Body b = { .id = 9, .mass = 2.0, .vx = 0.0, .vy = 0.0 };
    double speed = fermix_v1__physics__apply_impulse(&b, 6.0, 8.0);
    double ke = fermix_v1__physics__kinetic_energy(&b);

    printf(
        "id=%u vx=%.1f vy=%.1f speed=%.1f(0x%016llx) ke=%.1f(0x%016llx)\n",
        b.id,
        b.vx,
        b.vy,
        speed,
        (unsigned long long)f64_bits(speed),
        ke,
        (unsigned long long)f64_bits(ke)
    );
    return 0;
}
"#;
    let c_caller_path = tmp.join("caller.c");
    let c_bin_path = tmp.join("c_caller");
    fs::write(&c_caller_path, c_caller_src).expect("write caller.c");

    let gcc_out = cc_command()
        .env("LD_LIBRARY_PATH", ld_library_path_with(&tmp))
        .args([
            "-std=c23",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            &tmp.display().to_string(),
            "-L",
            &tmp.display().to_string(),
            "-Wl,-rpath",
            &tmp.display().to_string(),
            "-o",
        ])
        .arg(&c_bin_path)
        .arg(&c_caller_path)
        .arg("-lphysics_rust")
        .output()
        .expect("invoke C23 caller compiler");
    assert!(
        gcc_out.status.success(),
        "C23 caller compiler failed:\nstdout: {}\nstderr: {}",
        String::from_utf8_lossy(&gcc_out.stdout),
        String::from_utf8_lossy(&gcc_out.stderr)
    );

    // 4. Execute the C23 binary and verify exact bit-identical IEEE-754 output.
    let run_out = Command::new(&c_bin_path)
        .env("LD_LIBRARY_PATH", ld_library_path_with(&tmp))
        .output()
        .expect("run c_caller");
    assert!(
        run_out.status.success(),
        "c_caller failed (code {:?}):\nstdout: {}\nstderr: {}",
        run_out.status.code(),
        String::from_utf8_lossy(&run_out.stdout),
        String::from_utf8_lossy(&run_out.stderr)
    );

    let expected_speed_bits = 5.0_f64.to_bits();
    let expected_ke_bits = 25.0_f64.to_bits();
    let expected = format!(
        "id=9 vx=3.0 vy=4.0 speed=5.0(0x{expected_speed_bits:016x}) ke=25.0(0x{expected_ke_bits:016x})"
    );
    let stdout = String::from_utf8_lossy(&run_out.stdout).trim().to_string();
    assert_eq!(stdout, expected);

    let _ = fs::remove_dir_all(&tmp);
}

#[test]
fn mvs_mode_and_layout_safety_assertions() {
    let target = TargetAbi::x86_64_sysv();

    let packet_def = StructDef {
        module: "net::wire".to_string(),
        name: "Packet".to_string(),
        resilience: StructResilience::Frozen,
        fields: vec![
            FieldDef::public("tag", AbiType::Primitive(PrimitiveType::U8)),
            FieldDef::public("timestamp", AbiType::Primitive(PrimitiveType::I64)),
            FieldDef::public("flags", AbiType::Primitive(PrimitiveType::U16)),
            FieldDef::public("crc", AbiType::Primitive(PrimitiveType::U32)),
            FieldDef::public("tail", AbiType::Primitive(PrimitiveType::U8)),
        ],
    };
    let packet_layout = compute_frozen_layout(&packet_def, &target).expect("packet layout");
    assert_eq!(packet_layout.size, 32);
    assert_eq!(packet_layout.align, 8);

    let process_fn = FermixFunction::new(
        "net::wire",
        "process_packet",
        AbiVersion::V1_0,
        vec![
            FermixParam::let_param("hdr", AbiType::FrozenStruct(packet_layout.clone())),
            FermixParam::inout_param("dst", AbiType::FrozenStruct(packet_layout.clone())),
            FermixParam::sink_param("owned", AbiType::FrozenStruct(packet_layout)),
        ],
        AbiType::Primitive(PrimitiveType::U32),
    );

    let spec = FermixModuleSpec {
        module: "net::wire".to_string(),
        abi_version: AbiVersion::V1_0,
        structs: vec![packet_def],
        functions: vec![process_fn.clone()],
    };

    let generated = generate_rust_bindings(
        &spec,
        &RustBindgenConfig {
            target,
            emit_vwt_runtime: false,
            emit_layout_assertions: true,
            module_doc: None,
        },
    )
    .expect("generate bindings");

    let src = &generated.source;

    // Verify frozen struct derives & compile-time size/align/offset assertions.
    assert!(src.contains("#[repr(C)]"));
    assert!(src.contains("#[derive(Debug, Clone, Copy, PartialEq)]"));
    assert!(src.contains("assert!(core::mem::size_of::<Packet>() == 32);"));
    assert!(src.contains("assert!(core::mem::align_of::<Packet>() == 8);"));
    assert!(src.contains("assert!(core::mem::offset_of!(Packet, tag) == 0);"));
    assert!(src.contains("assert!(core::mem::offset_of!(Packet, timestamp) == 8);"));
    assert!(src.contains("assert!(core::mem::offset_of!(Packet, flags) == 16);"));
    assert!(src.contains("assert!(core::mem::offset_of!(Packet, crc) == 20);"));
    assert!(src.contains("assert!(core::mem::offset_of!(Packet, tail) == 24);"));

    // Verify MVS mode mapping: Let -> &T (*const T), Inout -> &mut T (*mut T), Sink -> T (T).
    assert!(
        src.contains("pub fn process_packet(hdr: &Packet, dst: &mut Packet, owned: Packet) -> u32")
    );
    assert!(src.contains(&format!(
        "pub(super) fn {}(hdr: *const super::Packet, dst: *mut super::Packet, owned: super::Packet) -> u32;",
        process_fn.mangled_symbol()
    )));
    assert!(src.contains("hdr as *const Packet, dst as *mut Packet, owned"));

    // Verify symbol helper determinism matches fermix_export! naming contract.
    assert_eq!(
        export_function_symbol("physics", "kinetic_energy"),
        "fermix_v1__physics__kinetic_energy"
    );
    assert_eq!(
        export_struct_size_symbol("physics", "Body"),
        "fermix_v1__physics__Body__size"
    );
    assert_eq!(
        export_struct_align_symbol("physics", "Body"),
        "fermix_v1__physics__Body__align"
    );
    assert_eq!(
        export_struct_field_offset_symbol("physics", "Body", "vx"),
        "fermix_v1__physics__Body__offset_vx"
    );

    // Verify invalid frozen struct embedding a resilient struct is rejected cleanly.
    let bad_spec = FermixModuleSpec {
        module: "bad".to_string(),
        abi_version: AbiVersion::V1_0,
        structs: vec![StructDef {
            module: "bad".to_string(),
            name: "BadFrozen".to_string(),
            resilience: StructResilience::Frozen,
            fields: vec![FieldDef::public(
                "inner",
                AbiType::ResilientRef {
                    module: "bank".to_string(),
                    name: "Account".to_string(),
                },
            )],
        }],
        functions: vec![],
    };
    let err = generate_rust_bindings(&bad_spec, &RustBindgenConfig::default()).unwrap_err();
    assert!(matches!(err, BindgenError::Layout(_)));

    // Verify MVS mode keywords.
    assert_eq!(MvsMode::Let.fermix_keyword(), "let");
    assert_eq!(MvsMode::Inout.fermix_keyword(), "inout");
    assert_eq!(MvsMode::Sink.fermix_keyword(), "sink");
}
