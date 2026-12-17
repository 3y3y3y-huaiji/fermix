#!/usr/bin/env python3
"""Build and run the local automated test suite for `fermix-full`."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent


def main() -> int:
    sys.path.insert(0, str(TOOL_DIR))
    sys.path.insert(0, str(TOOL_DIR / "tests"))
    suite = unittest.defaultTestLoader.discover(str(TOOL_DIR / "tests"), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
