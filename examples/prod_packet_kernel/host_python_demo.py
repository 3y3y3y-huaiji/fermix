#!/usr/bin/env python3
"""Standalone Python ctypes host for the Fermix C23 packet_kernel library."""

from __future__ import annotations

import argparse
import ctypes
import os
import subprocess
import sys
import tempfile
from pathlib import Path


class PacketHeader(ctypes.Structure):
    """Exact C ABI layout matching `pub frozen struct PacketHeader`."""

    _fields_ = [
        ("magic", ctypes.c_uint32),
        ("version", ctypes.c_uint32),
        ("payload_len", ctypes.c_uint32),
        ("checksum", ctypes.c_uint32),
    ]


class PacketStatus:
    """Enum discriminants matching `pub enum PacketStatus`."""

    OK = 0
    BAD_MAGIC = 1
    BAD_VERSION = 2
    BAD_CHECKSUM = 3
    PAYLOAD_TOO_LARGE = 4


def bind_kernel(lib_path: Path) -> ctypes.CDLL:
    """Load the compiled shared library and configure ctypes ABI signatures."""
    lib = ctypes.CDLL(str(lib_path))

    lib.packet_fnv_checksum.argtypes = [
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
    ]
    lib.packet_fnv_checksum.restype = ctypes.c_uint32

    lib.packet_build_header.argtypes = [
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
    ]
    lib.packet_build_header.restype = PacketHeader

    lib.packet_validate_header.argtypes = [
        PacketHeader,
        ctypes.c_uint32,
    ]
    lib.packet_validate_header.restype = ctypes.c_int

    lib.packet_bump_len.argtypes = [
        ctypes.POINTER(PacketHeader),
        ctypes.c_uint32,
        ctypes.c_uint32,
    ]
    lib.packet_bump_len.restype = ctypes.c_int

    return lib


def run_checks(lib: ctypes.CDLL) -> None:
    """Exercise all 4 exported C ABI functions on valid and invalid packets."""
    seed = 42

    # 1. Build and validate a well-formed packet header.
    hdr: PacketHeader = lib.packet_build_header(1, 256, seed)
    expected_csum: int = lib.packet_fnv_checksum(
        hdr.magic, hdr.version, hdr.payload_len, seed
    )
    assert hdr.magic == 0x464D5831, f"unexpected magic: {hdr.magic:#x}"
    assert hdr.version == 1
    assert hdr.payload_len == 256
    assert hdr.checksum == expected_csum
    assert lib.packet_validate_header(hdr, seed) == PacketStatus.OK

    # 2. Mutate length in place via `inout` (C23 `restrict` pointer).
    rc: int = lib.packet_bump_len(ctypes.byref(hdr), 128, seed)
    assert rc == PacketStatus.OK
    assert hdr.payload_len == 384
    assert hdr.checksum == lib.packet_fnv_checksum(
        hdr.magic, hdr.version, hdr.payload_len, seed
    )
    assert lib.packet_validate_header(hdr, seed) == PacketStatus.OK

    # 3. Corrupted magic -> BadMagic.
    bad_magic = PacketHeader(hdr.magic ^ 0xFF, hdr.version, hdr.payload_len, hdr.checksum)
    assert lib.packet_validate_header(bad_magic, seed) == PacketStatus.BAD_MAGIC

    # 4. Unsupported version -> BadVersion.
    bad_version: PacketHeader = lib.packet_build_header(99, 64, seed)
    assert lib.packet_validate_header(bad_version, seed) == PacketStatus.BAD_VERSION

    # 5. Tampered checksum -> BadChecksum.
    bad_csum = PacketHeader(hdr.magic, hdr.version, hdr.payload_len, hdr.checksum ^ 1)
    assert lib.packet_validate_header(bad_csum, seed) == PacketStatus.BAD_CHECKSUM

    # 6. Oversized payload -> PayloadTooLarge (validation and in-place bump).
    oversized: PacketHeader = lib.packet_build_header(2, 70000, seed)
    assert lib.packet_validate_header(oversized, seed) == PacketStatus.PAYLOAD_TOO_LARGE

    prev_len = hdr.payload_len
    prev_csum = hdr.checksum
    assert (
        lib.packet_bump_len(ctypes.byref(hdr), 65500, seed)
        == PacketStatus.PAYLOAD_TOO_LARGE
    )
    assert hdr.payload_len == prev_len
    assert hdr.checksum == prev_csum

    print(
        "Python ctypes host OK: "
        f"magic=0x{hdr.magic:08X} version={hdr.version} "
        f"payload_len={hdr.payload_len} checksum=0x{hdr.checksum:08X}"
    )


def compile_shared_lib(c_src: Path, out_so: Path) -> None:
    """Compile the emitted ISO C23 source into a shared library."""
    cc = os.environ.get("CC", "gcc")
    cmd = [cc, "-std=c23", "-O2", "-shared", "-fPIC", str(c_src), "-o", str(out_so)]
    subprocess.run(cmd, check=True)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify Fermix C23 packet_kernel from Python via ctypes."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--lib",
        type=Path,
        help="Path to a precompiled shared library (.so) built from packet_kernel.c.",
    )
    group.add_argument(
        "--c-src",
        type=Path,
        help="Path to emitted packet_kernel.c (compiled to a temporary .so via gcc -std=c23).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.lib is not None:
        lib = bind_kernel(args.lib.resolve())
        run_checks(lib)
        return 0

    with tempfile.TemporaryDirectory(prefix="fermix_pkt_") as tmpdir:
        so_path = Path(tmpdir) / "libpacket_kernel.so"
        compile_shared_lib(args.c_src.resolve(), so_path)
        lib = bind_kernel(so_path)
        run_checks(lib)
    return 0


if __name__ == "__main__":
    sys.exit(main())
