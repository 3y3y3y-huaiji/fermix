#![forbid(unsafe_code)]

//! Zero-`unsafe` Rust host demonstrating cross-version Fermix Resilient ABI
//! hot-upgrade without recompiling the host binary.

use fermix_dyn::WidgetLib;
use std::env;
use std::process;

fn main() {
    let lib_path = env::args().nth(1).unwrap_or_else(|| {
        eprintln!("Usage: rust_host_bin <path/to/libwidget.so>");
        process::exit(2);
    });

    let lib = WidgetLib::open(&lib_path).unwrap_or_else(|e| {
        eprintln!("Failed to load resilient library `{lib_path}`: {e}");
        process::exit(1);
    });

    let abi_major = lib.abi_major();
    let abi_minor = lib.abi_minor();
    let size = lib.size();
    let align = lib.align();

    assert_eq!(abi_major, 1, "expected ABI major version 1");
    assert_eq!(lib.drop_count(), 0, "expected 0 drops before constructing Widget");

    let final_score = {
        let mut widget = lib.new_widget(42, 100).unwrap_or_else(|e| {
            eprintln!("Failed to construct Widget: {e}");
            process::exit(1);
        });

        assert_eq!(widget.id(), 42, "widget_get_id mismatch");
        assert_eq!(widget.score(), 100, "initial widget_get_score mismatch");

        let updated = widget.add_score(15);
        assert_eq!(updated, 115, "widget_add_score return value mismatch");
        assert_eq!(widget.score(), 115, "mutated widget_get_score mismatch");
        updated
    }; // RAII Drop invokes `widget_destroy_in_place` and deallocates opaque storage.

    let drops = lib.drop_count();
    assert_eq!(drops, 1, "expected exactly 1 Drop invocation after scope exit");

    println!(
        "Rust host OK: abi=v{abi_major}.{abi_minor} size={size} align={align} score={final_score} drops={drops}"
    );
}
