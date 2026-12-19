"""Regression tests for Issue #353 (Wave 4 Security Hardening S1).

Verifies that:
1. `bootstrap/stage1/src/cache.fmx` safely shell-quotes `cache_dir` across
   `status`, `gc`, and `clean` instead of interpolating raw `d='...'`.
2. `bootstrap/stage1/src/cli.fmx` avoids predictable `/tmp/fermix_run_<basename>`
   and `/tmp/fermix_test_<basename>` paths and shell-quotes all untrusted paths
   passed to `fermix_os_exec`.
3. A Stage-1 binary built from the fixed sources does not execute injected shell
   commands supplied via `FERMIX_CACHE_DIR`, `HOME`, or malicious filenames.
"""

from __future__ import annotations

import os
import stat
import unittest
from pathlib import Path

from tests._stage1_harness import REPO_ROOT, Stage1TestCase, run_cmd

CACHE_FMX = REPO_ROOT / "bootstrap" / "stage1" / "src" / "cache.fmx"
CLI_FMX = REPO_ROOT / "bootstrap" / "stage1" / "src" / "cli.fmx"

MINIMAL_MAIN = "fn main() -> i32 {\n    return 0;\n}\n"
MINIMAL_TEST = "fn test_ok() -> bool {\n    return true;\n}\n"


def _make_cc_c2x_shim(work: Path, real_cc: str) -> Path:
    """Create a tiny CC wrapper mapping -std=c23 to -std=c2x when host gcc is older."""
    shim = work / "cc_shim.sh"
    body = (
        "#!/bin/sh\n"
        'args=""\n'
        'for a in "$@"; do\n'
        "    if [ \"$a\" = \"-std=c23\" ]; then\n"
        "        a=\"-std=c2x\"\n"
        "        args=\"$args '-Wno-sign-compare'\"\n"
        "    fi\n"
        "    # Re-quote each arg safely for eval\n"
        "    q=$(printf '%s' \"$a\" | sed \"s/'/'\\\\\\\\''/g\")\n"
        "    args=\"$args '$q'\"\n"
        "done\n"
        f"eval \"exec '{real_cc}' $args\"\n"
    )
    shim.write_text(body, encoding="utf-8")
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
    return shim


class TestCliCacheShellInjectionStatic(unittest.TestCase):
    """Static source-level security invariants for cache.fmx and cli.fmx."""

    def test_cache_fmx_no_raw_single_quote_interpolation(self) -> None:
        src = CACHE_FMX.read_text(encoding="utf-8")
        self.assertNotIn('fmx_str_push_cstr(cmd, "d=\'");', src)
        self.assertGreaterEqual(src.count('fmx_str_push_cstr(cmd, "d=");'), 3)
        self.assertGreaterEqual(src.count("shell_push_quoted_handle(cmd, cache_dir);"), 3)

    def test_cli_fmx_no_predictable_tmp_paths(self) -> None:
        src = CLI_FMX.read_text(encoding="utf-8")
        self.assertNotIn('"/tmp/fermix_run_"', src)
        self.assertNotIn('"/tmp/fermix_test_"', src)
        self.assertIn("fn create_private_tmp_dir(", src)
        self.assertIn("fn remove_private_tmp_dir(", src)
        self.assertIn("fn exec_quoted_bin(", src)
        self.assertIn('"/proc/sys/kernel/random/uuid"', src)
        self.assertIn('"mkdir -m 700 "', src)

    def test_cli_fmx_quotes_untrusted_build_and_test_paths(self) -> None:
        src = CLI_FMX.read_text(encoding="utf-8")
        self.assertIn("shell_push_quoted_handle(cmd, c_path);", src)
        self.assertIn("shell_push_quoted_cstr(cmd, out_bin);", src)
        self.assertIn("shell_push_quoted_handle(cmd, tmp_bin);", src)
        self.assertNotIn('fmx_str_push_cstr(rm_cmd, "rm -f \'");', src)
        self.assertNotIn("fermix_os_exec(fmx_str_as_cstr(tmp_bin));", src)


class TestCliCacheShellInjectionRuntime(Stage1TestCase):
    """Live negative shell-injection tests against the Stage-1 binary."""

    work_prefix = "fmx_shell_inj_"
    need_stage1 = True

    def _skip_if_unrefreshed_seed(self) -> None:
        if not (os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")):
            seed_c = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"
            if seed_c.is_file() and "create_private_tmp_dir" not in seed_c.read_text(
                encoding="utf-8", errors="ignore"
            ):
                self.skipTest(
                    "Pre-refresh bootstrap/seed/fermix1.c does not yet include #353 fix; "
                    "pass FERMIX_STAGE1_BIN pointing to a Stage-1 build from src/"
                )

    def _env_with_cc(self, extra: dict[str, str]) -> dict[str, str]:
        env = os.environ.copy()
        probe = self.work / "std_probe.c"
        if not probe.exists():
            probe.write_text("int main(void) { return 0; }\n", encoding="utf-8")
        c23_ok = (
            run_cmd([self.cc, "-std=c23", str(probe), "-o", str(self.work / "p")]).returncode == 0
        )
        if not c23_ok:
            env["CC"] = str(_make_cc_c2x_shim(self.work, self.cc))
        env.update(extra)
        return env

    def test_cache_subcommands_block_env_injection(self) -> None:
        self._skip_if_unrefreshed_seed()
        sentinel = self.work / "cache_pwned"
        payloads = [
            f"/tmp/x';touch {sentinel};echo INJECTED_MARKER;#",
            f"/tmp/x$(touch {sentinel})",
            f"/tmp/x`touch {sentinel}`",
        ]
        subcmds = [
            ("cache", "status"),
            ("cache", "status", "--format=json"),
            ("cache", "gc"),
            ("cache", "clean"),
        ]
        for payload in payloads:
            env = os.environ.copy()
            env["FERMIX_CACHE_DIR"] = payload
            for args in subcmds:
                res = run_cmd([str(self.stage1), *args], env=env)
                self.assertEqual(
                    res.returncode,
                    0,
                    f"{args} failed on payload {payload!r}: {res.stderr}",
                )
                self.assertFalse(
                    sentinel.exists(),
                    f"Command injection executed for {args} with FERMIX_CACHE_DIR={payload!r}",
                )
                lines = (res.stdout + "\n" + res.stderr).splitlines()
                self.assertNotIn("INJECTED_MARKER", lines)

    def test_cache_home_fallback_blocks_injection(self) -> None:
        self._skip_if_unrefreshed_seed()
        sentinel = self.work / "home_pwned"
        env = os.environ.copy()
        env.pop("FERMIX_CACHE_DIR", None)
        env["HOME"] = f"/tmp/h';touch {sentinel};echo INJECTED_MARKER;#"
        res = run_cmd([str(self.stage1), "cache", "status"], env=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(sentinel.exists(), "Command injection executed via HOME")
        self.assertNotIn("INJECTED_MARKER", (res.stdout + "\n" + res.stderr).splitlines())

    def test_run_and_test_block_filename_injection(self) -> None:
        self._skip_if_unrefreshed_seed()
        sentinel = self.work / "file_pwned"
        malicious_names = [
            f"a';touch {sentinel.name};echo INJECTED_MARKER;#.fmx",
            f"b$(touch {sentinel.name}).fmx",
            f"c`touch {sentinel.name}`.fmx",
        ]
        env = self._env_with_cc({"FERMIX_CACHE_DIR": str(self.work / "cache")})
        for name in malicious_names:
            fmx_main = self.work / name
            fmx_main.write_text(MINIMAL_MAIN, encoding="utf-8")
            run_res = run_cmd(
                [str(self.stage1), "run", "--no-cache", str(fmx_main)],
                cwd=self.work,
                env=env,
            )
            self.assertEqual(
                run_res.returncode,
                0,
                f"run failed for {name!r}: stdout={run_res.stdout} stderr={run_res.stderr}",
            )
            self.assertFalse(sentinel.exists(), f"Injection executed via run filename {name!r}")

            fmx_test = self.work / f"t_{name}"
            fmx_test.write_text(MINIMAL_TEST, encoding="utf-8")
            test_res = run_cmd(
                [str(self.stage1), "test", str(fmx_test)],
                cwd=self.work,
                env=env,
            )
            self.assertEqual(
                test_res.returncode,
                0,
                f"test failed for {name!r}: stdout={test_res.stdout} stderr={test_res.stderr}",
            )
            self.assertFalse(sentinel.exists(), f"Injection executed via test filename {name!r}")
