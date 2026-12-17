#!/usr/bin/env python3
"""Standalone zero-dependency ABI snapshot diff tool (`abi-diff`).

Supports single-file and directory comparisons with optional stripping of
leading Fermix provenance comment headers (``/* fermix-provenance: ... */``
and ``// fermix-provenance: ...``) while leaving all non-provenance comments
and code untouched.
"""

from __future__ import annotations

import argparse
import difflib
import re
import sys
from pathlib import Path

_BLOCK_PROVENANCE_RE = re.compile(
    r"/\*\s*fermix-provenance:.*?\*/[ \t]*(?:\r?\n)?",
    re.DOTALL,
)
_LINE_PROVENANCE_RE = re.compile(
    r"//\s*fermix-provenance:[^\r\n]*(?:\r?\n)?",
)
_LEADING_BLANK_RE = re.compile(r"(?:[ \t]*\r?\n)+")


def strip_provenance_header(text: str) -> str:
    """Strip leading Fermix provenance comment blocks from *text*.

    Recognizes leading ``/* fermix-provenance: ... */`` block comments
    (single- or multi-line) and ``// fermix-provenance: ...`` line comments.
    Stops at the first non-provenance comment or code line so non-provenance
    comments and embedded provenance strings are never modified.
    """
    pos = 0
    length = len(text)
    while pos < length:
        block_match = _BLOCK_PROVENANCE_RE.match(text, pos)
        if block_match is not None:
            pos = block_match.end()
            continue

        line_match = _LINE_PROVENANCE_RE.match(text, pos)
        if line_match is not None:
            pos = line_match.end()
            continue

        # Only consume blank lines that appear between provenance headers.
        if pos > 0:
            blank_match = _LEADING_BLANK_RE.match(text, pos)
            if blank_match is not None:
                after_blank = blank_match.end()
                if _BLOCK_PROVENANCE_RE.match(text, after_blank) or _LINE_PROVENANCE_RE.match(
                    text, after_blank
                ):
                    pos = after_blank
                    continue
        break

    return text[pos:]


def diff_abi_texts(
    expected: str,
    actual: str,
    *,
    ignore_provenance: bool = True,
    fromfile: str = "old",
    tofile: str = "new",
) -> list[str]:
    """Return unified diff lines between *expected* and *actual* ABI texts.

    Returns an empty list when the texts match (after provenance-header
    stripping when *ignore_provenance* is ``True``).
    """
    left = strip_provenance_header(expected) if ignore_provenance else expected
    right = strip_provenance_header(actual) if ignore_provenance else actual
    if left == right:
        return []
    return list(
        difflib.unified_diff(
            left.splitlines(keepends=True),
            right.splitlines(keepends=True),
            fromfile=fromfile,
            tofile=tofile,
        )
    )


def _collect_files(root: Path) -> dict[str, Path]:
    return {
        path.relative_to(root).as_posix(): path
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _format_missing_diff(label: str, text: str, *, removed: bool) -> str:
    if removed:
        header_old, header_new = f"{label} (removed)", "/dev/null"
        diff_lines = list(
            difflib.unified_diff(
                text.splitlines(keepends=True),
                [],
                fromfile=header_old,
                tofile=header_new,
            )
        )
    else:
        header_old, header_new = "/dev/null", f"{label} (added)"
        diff_lines = list(
            difflib.unified_diff(
                [],
                text.splitlines(keepends=True),
                fromfile=header_old,
                tofile=header_new,
            )
        )
    if diff_lines:
        return "".join(diff_lines)
    return f"--- {header_old}\n+++ {header_new}\n"


def diff_abi_paths(
    old_path: Path,
    new_path: Path,
    *,
    ignore_provenance: bool = True,
) -> tuple[bool, str]:
    """Compare two ABI files or directories.

    Returns ``(is_identical, diff_output)``. When comparing directories,
    relative file paths are matched recursively and added, removed, or changed
    files are reported as unified diffs.
    """
    if not old_path.exists():
        return False, f"error: path does not exist: {old_path}\n"
    if not new_path.exists():
        return False, f"error: path does not exist: {new_path}\n"

    if old_path.is_dir() != new_path.is_dir():
        return (
            False,
            f"error: cannot compare file with directory: {old_path} vs {new_path}\n",
        )

    if old_path.is_file():
        old_text = old_path.read_text(encoding="utf-8", errors="replace")
        new_text = new_path.read_text(encoding="utf-8", errors="replace")
        diff_lines = diff_abi_texts(
            old_text,
            new_text,
            ignore_provenance=ignore_provenance,
            fromfile=str(old_path),
            tofile=str(new_path),
        )
        return (not diff_lines), "".join(diff_lines)

    old_files = _collect_files(old_path)
    new_files = _collect_files(new_path)
    all_rels = sorted(set(old_files) | set(new_files))

    chunks: list[str] = []
    for rel in all_rels:
        old_file = old_files.get(rel)
        new_file = new_files.get(rel)
        if old_file is None and new_file is not None:
            new_text = new_file.read_text(encoding="utf-8", errors="replace")
            chunks.append(_format_missing_diff(f"{new_path.name}/{rel}", new_text, removed=False))
        elif new_file is None and old_file is not None:
            old_text = old_file.read_text(encoding="utf-8", errors="replace")
            chunks.append(_format_missing_diff(f"{old_path.name}/{rel}", old_text, removed=True))
        elif old_file is not None and new_file is not None:
            old_text = old_file.read_text(encoding="utf-8", errors="replace")
            new_text = new_file.read_text(encoding="utf-8", errors="replace")
            diff_lines = diff_abi_texts(
                old_text,
                new_text,
                ignore_provenance=ignore_provenance,
                fromfile=f"{old_path.name}/{rel}",
                tofile=f"{new_path.name}/{rel}",
            )
            if diff_lines:
                chunks.append("".join(diff_lines))

    output = "".join(chunks)
    return (not output), output


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="abi-diff",
        description="Compare Fermix ABI snapshot files or directories with optional provenance-header stripping.",
    )
    parser.add_argument("old", type=Path, help="Baseline ABI file or directory.")
    parser.add_argument("new", type=Path, help="Candidate ABI file or directory.")
    parser.add_argument(
        "--strict-provenance",
        action="store_true",
        help="Include leading fermix-provenance comment headers in the diff.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    is_identical, diff_output = diff_abi_paths(
        args.old,
        args.new,
        ignore_provenance=not args.strict_provenance,
    )
    if diff_output:
        sys.stdout.write(diff_output)
        if not diff_output.endswith("\n"):
            sys.stdout.write("\n")
    return 0 if is_identical else 1


if __name__ == "__main__":
    raise SystemExit(main())
