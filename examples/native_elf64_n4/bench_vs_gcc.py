#!/usr/bin/env python3
"""Benchmark suite comparing pure-Fermix `fermix-native` N4 (--O2) against GCC -O0 and GCC -O2 (C23)."""

import os
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
N4_DIR = ROOT / "backends" / "native"
N4_SRC = N4_DIR / "fermix_native.fmx"

RUNS = 3


@dataclass(frozen=True)
class Workload:
    name: str
    description: str
    fmx_source: str
    c_source: str


WORKLOADS = [
    Workload(
        name="iter_fib(300_000_000)",
        description="Tight data-dependent loop",
        fmx_source="""module bench_iter_fib;

fn iter_fib(n: i64) -> i64 {
    var a: i64 = 0;
    var b: i64 = 1;
    var i: i64 = 0;
    while i < n {
        let t: i64 = a + b;
        a = b;
        b = t;
        i += 1;
    }
    return a;
}

fn main() -> i32 {
    let ans: i64 = iter_fib(300000000);
    return ans as i32;
}
""",
        c_source="""#include <stdint.h>

__attribute__((noinline))
static int64_t iter_fib(int64_t n) {
    int64_t a = 0;
    int64_t b = 1;
    for (int64_t i = 0; i < n; ++i) {
        int64_t t = a + b;
        a = b;
        b = t;
    }
    return a;
}

int main(void) {
    volatile int64_t n = 300000000;
    int64_t ans = iter_fib(n);
    return (int)(ans & 0xff);
}
""",
    ),
    Workload(
        name="fib(36)",
        description="Dense recursion",
        fmx_source="""module bench_fib;

fn fib(n: i64) -> i64 {
    if n <= 1 {
        return n;
    } else {
        let f1: i64 = fib(n - 1);
        let f2: i64 = fib(n - 2);
        return f1 + f2;
    }
}

fn main() -> i32 {
    let ans: i64 = fib(36);
    return ans as i32;
}
""",
        c_source="""#include <stdint.h>

__attribute__((noinline))
static int64_t fib(int64_t n) {
    if (n <= 1) {
        return n;
    }
    return fib(n - 1) + fib(n - 2);
}

int main(void) {
    volatile int64_t n = 36;
    int64_t ans = fib(n);
    return (int)(ans & 0xff);
}
""",
    ),
    Workload(
        name="lcg_mix(200_000_000)",
        description="Multiply-add LCG loop",
        fmx_source="""module bench_lcg_mix;

fn lcg_mix(n: i64) -> i64 {
    var x: i64 = 1;
    var i: i64 = 0;
    while i < n {
        x = x * 1664525 + 1013904223;
        i += 1;
    }
    return x;
}

fn main() -> i32 {
    let ans: i64 = lcg_mix(200000000);
    return ans as i32;
}
""",
        c_source="""#include <stdint.h>

__attribute__((noinline))
static int64_t lcg_mix(int64_t n) {
    int64_t x = 1;
    for (int64_t i = 0; i < n; ++i) {
        x = x * 1664525 + 1013904223;
    }
    return x;
}

int main(void) {
    volatile int64_t n = 200000000;
    int64_t ans = lcg_mix(n);
    return (int)(ans & 0xff);
}
""",
    ),
    Workload(
        name="mix6_loop(50_000_000)",
        description="High-register-pressure 6-var ALU loop",
        fmx_source="""module bench_mix6_loop;

fn mix6_loop(n: i64) -> i64 {
    var a: i64 = 1;
    var b: i64 = 2;
    var c: i64 = 3;
    var d: i64 = 4;
    var e: i64 = 5;
    var f: i64 = 6;
    var i: i64 = 0;
    while i < n {
        let t1: i64 = a + b;
        let t2: i64 = c + d;
        let t3: i64 = e + f;
        a = t1 + t3;
        b = t2 - a;
        c = t3 + b;
        d = t1 + c;
        e = t2 + d;
        f = t3 - e;
        i += 1;
    }
    return a + b + c + d + e + f;
}

fn main() -> i32 {
    let ans: i64 = mix6_loop(50000000);
    return ans as i32;
}
""",
        c_source="""#include <stdint.h>

__attribute__((noinline))
static int64_t mix6_loop(int64_t n) {
    int64_t a = 1;
    int64_t b = 2;
    int64_t c = 3;
    int64_t d = 4;
    int64_t e = 5;
    int64_t f = 6;
    for (int64_t i = 0; i < n; ++i) {
        int64_t t1 = a + b;
        int64_t t2 = c + d;
        int64_t t3 = e + f;
        a = t1 + t3;
        b = t2 - a;
        c = t3 + b;
        d = t1 + c;
        e = t2 + d;
        f = t3 - e;
    }
    return a + b + c + d + e + f;
}

int main(void) {
    volatile int64_t n = 50000000;
    int64_t ans = mix6_loop(n);
    return (int)(ans & 0xff);
}
""",
    ),
]


def run_build(cmd):
    res = subprocess.run(cmd, cwd=str(ROOT), text=True, capture_output=True)
    if res.returncode != 0:
        raise RuntimeError(
            f"Build failed ({res.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        )
    return res


def measure_binary(bin_path: Path, runs: int = RUNS):
    times_ms = []
    exit_code = None
    for _ in range(runs):
        t0 = time.perf_counter()
        res = subprocess.run([str(bin_path)], capture_output=True)
        t1 = time.perf_counter()
        if exit_code is None:
            exit_code = res.returncode
        elif res.returncode != exit_code:
            raise AssertionError(
                f"Non-deterministic exit code for {bin_path.name}: "
                f"{res.returncode} != {exit_code}"
            )
        times_ms.append((t1 - t0) * 1000.0)
    return statistics.median(times_ms), exit_code, bin_path.stat().st_size


def main():
    with tempfile.TemporaryDirectory(prefix="n4_bench_") as tmp:
        tmp_path = Path(tmp)
        n4_bin = tmp_path / "fermix-native"

        print(f"Building {N4_SRC.relative_to(ROOT)}...", file=sys.stderr)
        run_build(["fermix1", "build", "--std", str(N4_SRC), "-o", str(n4_bin)])

        rows = []
        for idx, wl in enumerate(WORKLOADS):
            stem = f"wl_{idx}"
            fmx_path = tmp_path / f"{stem}.fmx"
            fcore_path = tmp_path / f"{stem}.fcore"
            c_path = tmp_path / f"{stem}.c"

            fmx_elf = tmp_path / f"{stem}_fmx_o2"
            gcc_o0_elf = tmp_path / f"{stem}_gcc_o0"
            gcc_o2_elf = tmp_path / f"{stem}_gcc_o2"

            fmx_path.write_text(wl.fmx_source, encoding="utf-8")
            c_path.write_text(wl.c_source, encoding="utf-8")

            run_build(["fermix1", "emit-core", str(fmx_path), str(fcore_path)])
            run_build([str(n4_bin), "--O2", str(fcore_path), "-o", str(fmx_elf)])
            os.chmod(fmx_elf, 0o755)

            run_build(["gcc", "-std=c23", "-O0", "-fwrapv", str(c_path), "-o", str(gcc_o0_elf)])
            run_build(["gcc", "-std=c23", "-O2", "-fwrapv", str(c_path), "-o", str(gcc_o2_elf)])

            print(f"Benchmarking {wl.name} ({RUNS} runs median)...", file=sys.stderr)
            fmx_ms, fmx_rc, fmx_sz = measure_binary(fmx_elf)
            o0_ms, o0_rc, o0_sz = measure_binary(gcc_o0_elf)
            o2_ms, o2_rc, o2_sz = measure_binary(gcc_o2_elf)

            assert fmx_rc == o0_rc == o2_rc, (
                f"Exit code mismatch on {wl.name}: "
                f"Fermix N4={fmx_rc}, GCC -O0={o0_rc}, GCC -O2={o2_rc}"
            )

            speedup_vs_o0 = o0_ms / fmx_ms if fmx_ms > 0 else float("inf")
            ratio_vs_o2 = fmx_ms / o2_ms if o2_ms > 0 else float("inf")

            rows.append(
                {
                    "name": wl.name,
                    "rc": fmx_rc,
                    "fmx_ms": fmx_ms,
                    "o0_ms": o0_ms,
                    "o2_ms": o2_ms,
                    "speedup_vs_o0": speedup_vs_o0,
                    "ratio_vs_o2": ratio_vs_o2,
                    "fmx_sz": fmx_sz,
                    "o0_sz": o0_sz,
                    "o2_sz": o2_sz,
                }
            )

        print(
            "| Workload | Exit | Fermix N4 `--O2` (ms) | GCC `-O0` (ms) | GCC `-O2` (ms) "
            "| Speedup vs `-O0` | Ratio vs `-O2` | ELF64 Size (Fmx / `-O0` / `-O2` B) |"
        )
        print(
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
        )
        for r in rows:
            print(
                f"| `{r['name']}` | {r['rc']} | {r['fmx_ms']:.1f} | {r['o0_ms']:.1f} | {r['o2_ms']:.1f} "
                f"| {r['speedup_vs_o0']:.2f}x | {r['ratio_vs_o2']:.2f}x "
                f"| {r['fmx_sz']} / {r['o0_sz']} / {r['o2_sz']} |"
            )

    return 0


if __name__ == "__main__":
    sys.exit(main())
