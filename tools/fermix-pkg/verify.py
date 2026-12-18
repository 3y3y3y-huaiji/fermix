#!/usr/bin/env python3
"""Verification runner for standalone pure-Fermix `fermix-pkg` (#264)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent


def main() -> int:
    cmd = [
        sys.executable,
        "-m",
        "unittest",
        "discover",
        "-s",
        str(TOOL_DIR / "tests"),
        "-v",
    ]
    return subprocess.run(cmd, cwd=TOOL_DIR.parent.parent).returncode


if __name__ == "__main__":
    raise SystemExit(main())
