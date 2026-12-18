#!/usr/bin/env python3
"""Run `tests/test_*.py` unittest modules in parallel subprocesses.

Zero external dependencies (stdlib only). Each module runs in its own Python
subprocess so output stays grouped per module and modules cannot share mutable
global state. Prints per-module wall time and exits non-zero if any module fails.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def discover_modules(tests_dir: Path, pattern: str) -> list[str]:
    modules = sorted(p.stem for p in tests_dir.glob(pattern) if p.is_file())
    if not modules:
        raise RuntimeError(f"No test modules matching {pattern!r} under {tests_dir}")
    return modules


def run_module(module: str, root: Path, timeout_s: int) -> tuple[str, int, float, str]:
    t0 = time.monotonic()
    cmd = [sys.executable, "-m", "unittest", f"tests.{module}", "-v"]
    try:
        proc = subprocess.run(
            cmd,
            cwd=root,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        elapsed = time.monotonic() - t0
        combined = (proc.stdout or "") + (proc.stderr or "")
        return module, proc.returncode, elapsed, combined
    except subprocess.TimeoutExpired as exc:
        elapsed = time.monotonic() - t0
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        err = exc.stderr if isinstance(exc.stderr, str) else ""
        return module, 124, elapsed, f"{out}{err}\n[TIMEOUT] tests.{module} exceeded {timeout_s}s\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run unittest modules in parallel.")
    default_jobs = max(1, min(os.cpu_count() or 2, 4))
    parser.add_argument(
        "-j",
        "--jobs",
        type=int,
        default=int(os.environ.get("FERMIX_TEST_JOBS", str(default_jobs))),
        help=f"Max concurrent test modules (default: {default_jobs})",
    )
    parser.add_argument("--tests-dir", type=Path, default=ROOT / "tests")
    parser.add_argument("--pattern", default="test_*.py")
    parser.add_argument("--timeout", type=int, default=600, help="Per-module timeout in seconds")
    args = parser.parse_args(argv)

    jobs = max(1, args.jobs)
    modules = discover_modules(args.tests_dir, args.pattern)
    print(f"Running {len(modules)} test modules with {jobs} parallel worker(s)...", flush=True)

    wall_start = time.monotonic()
    results: list[tuple[str, int, float, str]] = []
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {pool.submit(run_module, mod, ROOT, args.timeout): mod for mod in modules}
        for fut in as_completed(futures):
            mod, rc, elapsed, output = fut.result()
            results.append((mod, rc, elapsed, output))
            status = "PASS" if rc == 0 else f"FAIL(rc={rc})"
            print(f"[{status}] tests.{mod} ({elapsed:.2f}s)", flush=True)

    wall_elapsed = time.monotonic() - wall_start
    cpu_sum = sum(elapsed for _, _, elapsed, _ in results)
    failures = [item for item in results if item[1] != 0]

    for mod, rc, elapsed, output in sorted(failures, key=lambda x: x[0]):
        print(f"\n===== FAILED: tests.{mod} (rc={rc}, {elapsed:.2f}s) =====", file=sys.stderr)
        print(output.rstrip(), file=sys.stderr)

    print("\nSlowest 5 test modules:")
    for mod, rc, elapsed, _ in sorted(results, key=lambda x: x[2], reverse=True)[:5]:
        print(f"  - tests.{mod}: {elapsed:.2f}s ({'ok' if rc == 0 else 'FAIL'})")

    speedup = (cpu_sum / wall_elapsed) if wall_elapsed > 0 else 1.0
    print(
        f"\nCompleted {len(results)} modules in {wall_elapsed:.2f}s wall "
        f"({cpu_sum:.2f}s total, {speedup:.2f}x parallelism); {len(failures)} failed."
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
