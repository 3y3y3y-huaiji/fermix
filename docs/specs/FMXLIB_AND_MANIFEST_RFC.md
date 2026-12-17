# RFC #84: `FMXPKG1` `.fmxlib` Binary Container & `fermix.toml` / `fermix.lock` Manifest Specification

> **Status: Design Specification & Zero-Dependency Reference Implementation (`Refs: #84`, 2026-12-17).**
>
> **Boundary vs. Shipped Ground Truth:**
> - **Shipped today (`#84` companion tooling & ABI foundation):** Stage-1 supports unidirectional `export-h` and the `"FMX1"` (`0x464D5831`) ABI v1.0.0-beta.1 contract (`docs/abi.md`). ADR-07 standardized the manifest filename as `fermix.toml`.
> - **Delivered in this PR (`tools/fermix-pkg/`):** Canonical `FMXPKG1` container format specification, lightweight `fermix.toml` / `fermix.lock` schema, and pure Python 3 stdlib reference CLI (`pack`, `inspect`, `verify`, `extract-obj`, `check-manifest`, `lock`). Compiler-integrated `import-h` and native `.fmxlib` linking remain follow-up Stage-1 work under `#84`.

---

## 简体中文摘要

本 RFC 为 Fermix 议题 `fermix-lang/fermix#84` 定义零外部依赖的多目标预编译包容器格式 **`.fmxlib`（`FMXPKG1`）** 以及轻量级包清单格式 **`fermix.toml` / `fermix.lock`**，与仓库 ADR-05（零外部依赖）及 ADR-07（`fermix.toml` 与 `"FMX1"` ABI 魔数）保持一致：

1. **`FMXPKG1` 二进制容器格式**：小端序（Little-Endian）、固定 40 字节文件头（魔数 `FMXPKG1\0` + IEEE CRC-32 校验）、预排序固定步长（40 字节）TOC 目录表（支持 `O(log N)` 二分查找）、NUL 结尾字符串表，以及严格 **8 字节对齐**、零填充的载荷区。相同输入打包结果逐字节确定（Bit-for-bit Deterministic），不包含时间戳、UID/GID 或文件权限等非确定性元数据。
2. **标准 `.fmxlib` 目录布局**：
   - `abi/public.h`：导出的 C ABI 头文件；
   - `meta/manifest.json`：包含 `name`、`version`、`abi_version`、`targets`、`capabilities`（对应 `using(...)`）以及除清单自身外全部条目的 `sha256` 映射；
   - `obj/{target}.o`：按目标三元组存放的多目标预编译对象文件。
3. **轻量级 `fermix.toml` 与 `fermix.lock`**：采用标准 TOML 子集（`[package]`、`[targets]`、`[dependencies]`），支持本地路径依赖、`path`、`.fmxlib` 归档与 `fermix-wheels` 生态库条目；`fermix.lock` 按依赖名称字典序确定性生成，固定精确 SHA-256 摘要并支持漂移检测。
4. **预链接安全校验**：在链接前强制校验魔数与头校验和、TOC 严格递增、路径穿越防护（拒绝 `..`、绝对路径、反斜杠与空段）、条目级 IEEE CRC-32、清单级 SHA-256、`abi_version` 兼容性及目标架构 `{target}` 是否存在。

---

## English Executive Summary

This RFC defines the **`.fmxlib` (`FMXPKG1`)** multi-target binary package container and the lightweight **`fermix.toml` / `fermix.lock`** manifest format for `fermix-lang/fermix#84`, adhering to ADR-05 (zero external dependencies) and ADR-07 (`fermix.toml` and `"FMX1"` ABI identity):

1. **`FMXPKG1` Binary Container**: Little-endian, 40-byte fixed header (`FMXPKG1\0` magic + IEEE CRC-32), fixed-stride (40-byte) pre-sorted TOC for true **`O(log N)` binary search**, NUL-terminated string table, and strictly **8-byte aligned**, zero-padded entry payloads. Output is bit-for-bit deterministic with no timestamps, ownership, or mode metadata.
2. **Standard `.fmxlib` Layout**:
   - `abi/public.h`: exported C ABI header;
   - `meta/manifest.json`: package metadata (`name`, `version`, `abi_version`, `targets`, `capabilities` for `using(...)`, and per-entry `sha256` digests for every non-manifest entry);
   - `obj/{target}.o`: per-target precompiled object files.
3. **Lightweight `fermix.toml` & `fermix.lock`**: Cargo/Zig-inspired pure TOML subset (`[package]`, `[targets]`, `[dependencies]`) supporting local path dependencies, `.fmxlib` artifacts, and `fermix-wheels` packages. `fermix.lock` is generated deterministically in sorted dependency order, pinning exact SHA-256 digests and detecting drift.
4. **Pre-link Validation Gates**: Rejects bad magic/header CRC-32, unsorted or duplicate TOC entries, path traversal (`..`, leading `/`, `\`, empty segments, NUL bytes), entry CRC-32 corruption, manifest SHA-256 tampering, missing target objects, and `abi_version` mismatches.

---

## 1. `FMXPKG1` Binary Container Format

All multi-byte integers are **little-endian unsigned integers**. All alignment padding bytes **MUST** be `0x00`. Consumers **MUST** reject files whose size is not a multiple of 8 bytes or whose reserved/flag fields are non-zero in format version `1`.

### 1.1 File Layout

```text
+-----------------------------------+  offset 0
| Header (40 bytes)                 |
+-----------------------------------+  offset 40 (toc_offset)
| TOC Entries (entry_count * 40 B)  |  sorted by UTF-8 byte order
+-----------------------------------+  offset 40 + entry_count * 40
| String Table (NUL-terminated)     |  padded with 0x00 to 8-byte boundary
+-----------------------------------+  8-byte aligned
| Entry Payload 0                   |  padded with 0x00 to 8-byte boundary
| Entry Payload 1                   |  padded with 0x00 to 8-byte boundary
| ...                               |
| Entry Payload N-1                 |  padded with 0x00 to 8-byte boundary
+-----------------------------------+  EOF (multiple of 8 bytes)
```

### 1.2 Header (40 bytes, struct `<8sIIIIQII`)

Matching the 40-byte header convention of `"FMX1"` `FmxPwtHeader`:

| Offset | Size | Type | Field | Value / Constraint |
| --- | --- | --- | --- | --- |
| `0` | `8` | `char[8]` | `magic` | Exact bytes `FMXPKG1\0` (`46 4D 58 50 4B 47 31 00`) |
| `8` | `4` | `uint32` | `format_version` | `1` |
| `12` | `4` | `uint32` | `flags` | `0` (reserved; MUST be `0` in v1) |
| `16` | `4` | `uint32` | `entry_count` | Number of entries in the TOC |
| `20` | `4` | `uint32` | `reserved` | `0` (MUST be `0` in v1) |
| `24` | `8` | `uint64` | `toc_offset` | `40` in v1 (MUST be 8-byte aligned) |
| `32` | `4` | `uint32` | `strtab_size` | Unpadded byte length of the string table |
| `36` | `4` | `uint32` | `header_crc32` | IEEE CRC-32 (`zlib.crc32`) of bytes `0..36` |

### 1.3 TOC Entry (40 bytes, struct `<IIIIQQQ`)

Every TOC entry has fixed size `40` bytes, enabling `O(log N)` binary search directly over indices `0 .. entry_count - 1`:

| Offset | Size | Type | Field | Value / Constraint |
| --- | --- | --- | --- | --- |
| `0` | `4` | `uint32` | `name_offset` | Byte offset from start of string table |
| `4` | `4` | `uint32` | `name_len` | UTF-8 byte length of entry name (excluding trailing NUL) |
| `8` | `4` | `uint32` | `crc32` | IEEE CRC-32 of the unpadded payload bytes |
| `12` | `4` | `uint32` | `entry_flags` | `0` (reserved; MUST be `0` in v1) |
| `16` | `8` | `uint64` | `payload_offset` | Absolute file offset of payload (MUST satisfy `% 8 == 0`) |
| `24` | `8` | `uint64` | `payload_size` | Exact unpadded byte length of payload |
| `32` | `8` | `uint64` | `reserved` | `0` (MUST be `0` in v1) |

### 1.4 String Table & Ordering Rules

- Entry names are UTF-8 encoded, concatenated in the string table, each terminated by a single `0x00` byte for zero-copy C interoperability.
- `name_offset + name_len + 1 <= strtab_size`, and the byte at `name_offset + name_len` **MUST** be `0x00`.
- TOC entries **MUST** be strictly increasing by raw UTF-8 bytes (`prev_name_bytes < curr_name_bytes`). Duplicates and out-of-order entries are invalid.
- **Path Safety**: Every entry name MUST be a normalized relative POSIX path:
  - Non-empty, no leading `/`, no trailing `/`, no `\\`, no `\0`, no `:`.
  - Split on `/`: no empty segment (`//`), no `.` segment, no `..` segment.

### 1.5 Determinism & Alignment

- Producers sort entries by `name.encode("utf-8")` before writing TOC, string table, and payloads.
- The string table is padded with `0x00` to an 8-byte boundary before the first payload.
- Each payload starts at an 8-byte aligned offset (`payload_offset % 8 == 0`) and is followed by `(8 - (payload_size % 8)) % 8` zero bytes.
- Re-packing identical inputs (regardless of insertion order) **MUST** yield byte-for-byte identical output and identical SHA-256.

---

## 2. Standard `.fmxlib` Layout

A conforming `.fmxlib` archive contains:

| Entry Path | Required | Description |
| --- | --- | --- |
| `abi/public.h` | Yes | Exported C ABI header compatible with `docs/abi.md`. |
| `meta/manifest.json` | Yes | Canonical JSON metadata (sorted keys, UTF-8, trailing `\n`). |
| `obj/{target}.o` | Yes (1+) | Precompiled object file for each target triple declared in `targets`. |

### 2.1 `meta/manifest.json` Schema

```json
{
  "abi_version": "1.0",
  "capabilities": ["Alloc", "Mem"],
  "entries": {
    "abi/public.h": {
      "sha256": "<64 lowercase hex chars>"
    },
    "obj/x86_64-unknown-linux-gnu.o": {
      "sha256": "<64 lowercase hex chars>"
    }
  },
  "name": "example_pkg",
  "targets": ["x86_64-unknown-linux-gnu"],
  "version": "0.1.0"
}
```

Field invariants:
- `name`: non-empty string matching `^[A-Za-z0-9][A-Za-z0-9._-]*$`.
- `version`: non-empty semantic version string (`X.Y.Z` with optional pre-release/build suffix).
- `abi_version`: string matching the Fermix ABI version (e.g. `"1.0"`).
- `targets`: non-empty sorted list of target triples; for every `t` in `targets`, `obj/{t}.o` **MUST** exist in the container and in `entries`.
- `capabilities`: sorted list of explicit Fermix capability names required by `using(...)` (e.g. `"Alloc"`, `"FsCap"`, `"Mem"`, `"NetCap"`, `"Spawn"`).
- `entries`: map from every non-manifest entry path in the container to `{ "sha256": "<64 hex>" }`. `meta/manifest.json` does not self-hash inside `entries`.

### 2.2 Pre-Link Verification Rules

Before linking a `.fmxlib` for target `T` and compiler ABI version `A`, the consumer MUST verify:
1. Container header magic, version, flags, `toc_offset`, and `header_crc32`.
2. TOC sort order, path safety, string table bounds, 8-byte payload alignment, and zeroed padding.
3. Per-entry IEEE CRC-32 against the TOC.
4. `meta/manifest.json` presence, schema validity, exact entry-set bijection (excluding `meta/manifest.json`), and per-entry SHA-256 match.
5. `manifest["abi_version"] == A` (reject on ABI version mismatch).
6. `T in manifest["targets"]` and `obj/{T}.o` exists in the container (reject on target mismatch).

---

## 3. `fermix.toml` & `fermix.lock` Manifest Format

### 3.1 `fermix.toml` (Pure TOML Subset)

```toml
[package]
name = "hello_app"
version = "0.1.0"
abi_version = "1.0"
edition = "2026"
capabilities = ["Alloc"]

[targets]
default = "x86_64-unknown-linux-gnu"
supported = ["x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu"]

[dependencies]
local_util = { path = "../local_util" }
codec = { fmxlib = "vendor/codec.fmxlib", abi_version = "1.0" }
wheel_math = { wheel = "fermix-math", version = "0.2.0", sha256 = "0123...abcd" }
```

Validation rules:
- `[package]` is required with `name` and `version`. `abi_version` defaults to `"1.0"`.
- `[targets]` is optional; if `default` and `supported` are both present, `default` MUST be in `supported`.
- Each `[dependencies.<name>]` entry MUST be a table specifying **exactly one** source kind:
  - `path`: relative POSIX path to a local Fermix package directory (must not contain `..`? Note: sibling relative paths like `../local_util` are valid in manifests when resolved against the project directory, while `.fmxlib` *internal* entry paths strictly forbid `..`.).
  - `fmxlib`: path to a local `.fmxlib` archive file.
  - `wheel`: package name from `fermix-wheels` (requires `version`; accepts optional `sha256` or `path`).

**Manifest Resolution Order (`fermix-wheels` Compatibility):** When resolving a `path` dependency (or invoking `check-manifest` / `lock` on a package directory), `fermix-pkg` searches for a manifest in strict priority order: `fermix.toml` (canonical strict schema) -> `fmxpkg.toml` (`FMXPKG/1` schema with `[package]`, optional `[entrypoints]` and `[capabilities]` with `using = [...]`) -> `wheel.toml` (legacy `[wheel]` schema; `version` defaults to `"0.0.0"` when omitted). Whichever file matches first has its exact bytes hashed into `fermix.lock`.

### 3.2 `fermix.lock` (Deterministic Lockfile)

`fermix.lock` is generated deterministically in sorted dependency order (`name` ascending) and records exact SHA-256 digests:

```toml
lock_version = 1
package_name = "hello_app"
package_version = "0.1.0"

[[dependency]]
abi_version = "1.0"
kind = "fmxlib"
name = "codec"
sha256 = "<64 hex>"
source = "vendor/codec.fmxlib"
version = "0.1.0"
```

SHA-256 resolution rules:
- `fmxlib`: exact SHA-256 of the `.fmxlib` archive bytes (also validated as a valid `FMXPKG1` container).
- `path`: SHA-256 of the resolved manifest file bytes (using the fallback resolution order below).
- `wheel`: declared `sha256` (validated as 64 lowercase hex chars), or SHA-256 of a local `path` archive if provided.

Drift detection (`lock --check`) recomputes the expected lockfile from `fermix.toml` and fails if the on-disk `fermix.lock` differs in any byte.

---

## 4. Reference CLI (`tools/fermix-pkg/`)

Pure Python 3 stdlib (zero external dependencies):

- `pack`: pack `abi/public.h`, `obj/{target}.o` files, and generated `meta/manifest.json` into a deterministic `.fmxlib`.
- `inspect`: display header metadata, manifest fields, and TOC entries.
- `verify`: run full `FMXPKG1` structural, CRC-32, SHA-256, optional `--target`, and optional `--abi-version` pre-link checks.
- `extract-obj`: verify and extract `obj/{target}.o` to an output path.
- `check-manifest`: parse and validate `fermix.toml` (and optional `--check-lock`).
- `lock`: generate or `--check` `fermix.lock`.
