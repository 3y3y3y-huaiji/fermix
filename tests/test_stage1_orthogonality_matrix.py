"""End-to-end Stage-1 orthogonality matrix contract tests."""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class Stage1OrthogonalityMatrixTests(Stage1TestCase):
    work_prefix = "fermix_ortho_matrix_"

    def _run_e2e(self, case_name: str, source: str) -> None:
        self.check_emit_compile_run(case_name, source)

    def test_e1_inferred_stack_closure(self) -> None:
        self._run_e2e(
            "e1_inferred_stack_closure",
            """module e1_inferred_stack_closure;

fn apply(x: i64, cb: fn(i64) -> i64) -> i64 {
    return cb(x);
}

fn main() -> i32 {
    let f = fn(x: i64) -> i64 => x + 1;
    let direct: i64 = f(41);
    let via_cb: i64 = apply(41, f);
    if direct == 42 && via_cb == 42 {
        return 0;
    }
    return 1;
}
""",
        )

    def test_e1_inferred_generic_call_return(self) -> None:
        self._run_e2e(
            "e1_inferred_generic_call_return",
            """module e1_inferred_generic_call_return;

fn id[T](x: T) -> T {
    return x;
}

fn main() -> i32 {
    let v = id.[i64](42);
    if v == 42 {
        return 0;
    }
    return 1;
}
""",
        )

    def test_generic_nested_simd_type_arg(self) -> None:
        self._run_e2e(
            "generic_nested_simd_type_arg",
            """module generic_nested_simd_type_arg;

fn take_first[T](x: T) -> T {
    return x;
}

fn main() -> i32 {
    let a: Simd[i64, 3] = Simd[i64, 3].{ 10, 20, 30 };
    let b: Simd[i64, 3] = take_first.[Simd[i64, 3]](a);
    if b[0] == 10 && b[1] == 20 && b[2] == 30 {
        return 0;
    }
    return 1;
}
""",
        )

    def test_if_else_cpu_has_simd_add(self) -> None:
        self._run_e2e(
            "if_else_cpu_has_simd_add",
            """module if_else_cpu_has_simd_add;

fn vadd(a: Simd[i64, 3], b: Simd[i64, 3]) -> Simd[i64, 3] using (Avx2) {
    return a + b;
}

fn combine(x: Simd[i64, 3], y: Simd[i64, 3]) -> Simd[i64, 3] {
    return if @cpu_has(Avx2) { vadd(x, y) } else { x + y };
}

fn main() -> i32 {
    let x: Simd[i64, 3] = Simd[i64, 3].{ 1, 2, 3 };
    let y: Simd[i64, 3] = Simd[i64, 3].{ 10, 20, 30 };
    let z: Simd[i64, 3] = combine(x, y);
    if z[0] == 11 && z[1] == 22 && z[2] == 33 {
        return 0;
    }
    return 1;
}
""",
        )

    def test_raw_ffi_block_as_rvalue_expr(self) -> None:
        self._run_e2e(
            "raw_ffi_block_as_rvalue_expr",
            """module raw_ffi_block_as_rvalue_expr;

extern "C" fn abs(x: i32) -> i32;

fn compute_abs(v: i32) -> i32 using (FFI) {
    var dst: i32 = 0;
    dst = raw(FFI) { abs(v) };
    return dst;
}

fn main() -> i32 using (FFI) {
    let r: i32 = compute_abs(-42);
    if r == 42 {
        return 0;
    }
    return 1;
}
""",
        )

    def test_defer_nested_match_expr(self) -> None:
        self._run_e2e(
            "defer_nested_match_expr",
            """module defer_nested_match_expr;

enum Tag {
    Small,
    Big(i64),
}

fn apply_on_exit(t: Tag, inout acc: i64) {
    defer {
        acc += match t {
            Tag.Small => 7,
            Tag.Big(n) => n * 2,
        };
    }
    acc += 1;
}

fn main() -> i32 {
    var acc: i64 = 0;
    apply_on_exit(Tag.Small, inout acc);
    apply_on_exit(Tag.Big(10), inout acc);
    if acc == 29 {
        return 0;
    }
    return 1;
}
""",
        )

    def test_if_expr_branch_with_catch(self) -> None:
        self._run_e2e(
            "if_expr_branch_with_catch",
            """module if_expr_branch_with_catch;

fn fast(n: i64) -> i64 ! i32 {
    if n < 0 {
        fail 1;
    }
    return n * 2;
}

fn pick(cond: bool, n: i64) -> i64 {
    return if cond { fast(n) catch _e => -1 } else { 10 };
}

fn main() -> i32 {
    let a: i64 = pick(true, 9);
    let b: i64 = pick(true, -5);
    let c: i64 = pick(false, 9);
    if a == 18 && b == -1 && c == 10 {
        return 0;
    }
    return 1;
}
""",
        )

    def test_var_inout_simd_index_read(self) -> None:
        self._run_e2e(
            "var_inout_simd_index_read",
            """module var_inout_simd_index_read;

fn bump(inout v: Simd[i64, 3]) {
    v = v + Simd[i64, 3].splat(5);
}

fn main() -> i32 {
    var a = Simd[i64, 3].{ 1, 2, 3 };
    bump(inout a);
    if a[0] == 6 && a[1] == 7 && a[2] == 8 {
        return 0;
    }
    return 1;
}
""",
        )


if __name__ == "__main__":
    unittest.main()
