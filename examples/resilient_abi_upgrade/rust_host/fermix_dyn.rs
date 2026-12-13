//! Safe Rust dynamic-loading wrapper for Fermix Resilient ABI libraries.
//!
//! Represents the generated `bindgen-rust` safe binding layer:
//! - Encapsulates POSIX `dlopen`/`dlsym`/`dlclose` and opaque aligned heap storage.
//! - Queries `widget_size()` and `widget_align()` from the shared library's
//!   Value Witness metadata at runtime — never hardcoding struct size or layout.
//! - Exposes a 100% safe RAII API (`WidgetLib`, `WidgetHandle`) so downstream
//!   Rust application crates can enforce `#![forbid(unsafe_code)]`.

use std::alloc::{alloc_zeroed, dealloc, Layout};
use std::ffi::{c_char, c_int, c_void, CStr, CString};

const RTLD_NOW: c_int = 2;

#[cfg_attr(target_os = "linux", link(name = "dl"))]
extern "C" {
    fn dlopen(filename: *const c_char, flags: c_int) -> *mut c_void;
    fn dlsym(handle: *mut c_void, symbol: *const c_char) -> *mut c_void;
    fn dlclose(handle: *mut c_void) -> c_int;
    fn dlerror() -> *const c_char;
}

type FnAbiVersion = extern "C" fn() -> u32;
type FnSize = extern "C" fn() -> u64;
type FnAlign = extern "C" fn() -> u64;
type FnInitInto = extern "C" fn(*mut c_void, i64, i64);
type FnGetId = extern "C" fn(*mut c_void) -> i64;
type FnGetScore = extern "C" fn(*mut c_void) -> i64;
type FnAddScore = extern "C" fn(*mut c_void, i64) -> i64;
type FnDestroyInPlace = extern "C" fn(*mut c_void);
type FnDropCount = extern "C" fn() -> i64;

fn last_dl_error() -> String {
    unsafe {
        let err = dlerror();
        if err.is_null() {
            "unknown dlopen/dlsym error".to_string()
        } else {
            CStr::from_ptr(err).to_string_lossy().into_owned()
        }
    }
}

unsafe fn load_sym<T: Copy>(handle: *mut c_void, name: &str) -> Result<T, String> {
    let c_name = CString::new(name).map_err(|e| format!("invalid symbol `{name}`: {e}"))?;
    let ptr = dlsym(handle, c_name.as_ptr());
    if ptr.is_null() {
        return Err(format!("missing symbol `{name}`: {}", last_dl_error()));
    }
    Ok(std::mem::transmute_copy(&ptr))
}

/// Dynamically loaded Fermix Resilient Widget shared library.
pub struct WidgetLib {
    handle: *mut c_void,
    fn_abi_version: FnAbiVersion,
    fn_size: FnSize,
    fn_align: FnAlign,
    fn_init_into: FnInitInto,
    fn_get_id: FnGetId,
    fn_get_score: FnGetScore,
    fn_add_score: FnAddScore,
    fn_destroy_in_place: FnDestroyInPlace,
    fn_drop_count: FnDropCount,
}

impl WidgetLib {
    /// Opens a compiled Fermix resilient `.so` / `.dylib` and resolves its C ABI symbols.
    pub fn open(path: &str) -> Result<Self, String> {
        let c_path = CString::new(path).map_err(|e| format!("invalid library path: {e}"))?;
        let handle = unsafe { dlopen(c_path.as_ptr(), RTLD_NOW) };
        if handle.is_null() {
            return Err(format!("dlopen(`{path}`) failed: {}", last_dl_error()));
        }

        let res = unsafe {
            Ok(Self {
                handle,
                fn_abi_version: load_sym(handle, "widget_abi_version")?,
                fn_size: load_sym(handle, "widget_size")?,
                fn_align: load_sym(handle, "widget_align")?,
                fn_init_into: load_sym(handle, "widget_init_into")?,
                fn_get_id: load_sym(handle, "widget_get_id")?,
                fn_get_score: load_sym(handle, "widget_get_score")?,
                fn_add_score: load_sym(handle, "widget_add_score")?,
                fn_destroy_in_place: load_sym(handle, "widget_destroy_in_place")?,
                fn_drop_count: load_sym(handle, "widget_drop_count")?,
            })
        };

        if res.is_err() {
            unsafe {
                dlclose(handle);
            }
        }
        res
    }

    pub fn abi_version(&self) -> u32 {
        (self.fn_abi_version)()
    }

    pub fn abi_major(&self) -> u32 {
        self.abi_version() / 100
    }

    pub fn abi_minor(&self) -> u32 {
        self.abi_version() % 100
    }

    pub fn size(&self) -> usize {
        (self.fn_size)() as usize
    }

    pub fn align(&self) -> usize {
        (self.fn_align)() as usize
    }

    pub fn drop_count(&self) -> i64 {
        (self.fn_drop_count)()
    }

    /// Allocates opaque storage using the library's runtime Value Witness size/alignment
    /// and initializes a `Widget` in place.
    pub fn new_widget(&self, id: i64, score: i64) -> Result<WidgetHandle<'_>, String> {
        let size = self.size();
        let align = self.align();
        if size == 0 || !align.is_power_of_two() {
            return Err(format!(
                "invalid Widget layout reported by library: size={size}, align={align}"
            ));
        }

        let layout = Layout::from_size_align(size, align)
            .map_err(|e| format!("Layout::from_size_align({size}, {align}) failed: {e}"))?;

        let ptr = unsafe { alloc_zeroed(layout) };
        if ptr.is_null() {
            return Err(format!("allocation failed for Widget ({size} bytes)"));
        }

        (self.fn_init_into)(ptr as *mut c_void, id, score);
        Ok(WidgetHandle {
            lib: self,
            ptr,
            layout,
        })
    }
}

impl Drop for WidgetLib {
    fn drop(&mut self) {
        if !self.handle.is_null() {
            unsafe {
                dlclose(self.handle);
            }
            self.handle = std::ptr::null_mut();
        }
    }
}

/// Safe RAII handle to an opaque, runtime-sized Fermix `resilient struct Widget`.
///
/// The borrow `'a` statically guarantees that this handle is destroyed before
/// `WidgetLib` calls `dlclose`.
pub struct WidgetHandle<'a> {
    lib: &'a WidgetLib,
    ptr: *mut u8,
    layout: Layout,
}

impl<'a> WidgetHandle<'a> {
    pub fn id(&self) -> i64 {
        (self.lib.fn_get_id)(self.ptr as *mut c_void)
    }

    pub fn score(&self) -> i64 {
        (self.lib.fn_get_score)(self.ptr as *mut c_void)
    }

    pub fn add_score(&mut self, delta: i64) -> i64 {
        (self.lib.fn_add_score)(self.ptr as *mut c_void, delta)
    }
}

impl Drop for WidgetHandle<'_> {
    fn drop(&mut self) {
        (self.lib.fn_destroy_in_place)(self.ptr as *mut c_void);
        unsafe {
            dealloc(self.ptr, self.layout);
        }
    }
}
