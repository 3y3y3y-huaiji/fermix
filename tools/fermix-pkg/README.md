# `fermix-pkg`

Zero-dependency (pure Python 3 stdlib) reference CLI for Fermix **`.fmxlib` (`FMXPKG1`)** binary containers, **`#209` crypto-agile inline signing envelope / `alg_id` registry**, and **`fermix.toml` / `fermix.lock`** manifests (`Refs: #84, #209`).

Specification: [`docs/specs/FMXLIB_AND_MANIFEST_RFC.md`](../../docs/specs/FMXLIB_AND_MANIFEST_RFC.md).

## 简体中文用法

- **打包多目标 `.fmxlib`**：
  ```bash
  python3 tools/fermix-pkg/fermix_pkg.py pack \
    --name demo --version 0.1.0 --abi-version 1.0 \
    --header abi/public.h \
    --obj x86_64-unknown-linux-gnu=build/x86_64.o \
    --obj aarch64-unknown-linux-gnu=build/aarch64.o \
    --capability Alloc \
    -o dist/demo.fmxlib
  ```
- **查看 / 校验 / 提取对象文件**：
  ```bash
  python3 tools/fermix-pkg/fermix_pkg.py inspect dist/demo.fmxlib
  python3 tools/fermix-pkg/fermix_pkg.py verify dist/demo.fmxlib --target x86_64-unknown-linux-gnu --abi-version 1.0
  python3 tools/fermix-pkg/fermix_pkg.py extract-obj dist/demo.fmxlib --target x86_64-unknown-linux-gnu -o out/demo.o
  ```
- **校验 `fermix.toml`（含 `[security].allow_caps` 与 `#209` 签名算法策略）与生成/检测 `fermix.lock`**：
  ```bash
  python3 tools/fermix-pkg/fermix_pkg.py check-manifest fermix.toml
  python3 tools/fermix-pkg/fermix_pkg.py lock fermix.toml -o fermix.lock
  python3 tools/fermix-pkg/fermix_pkg.py lock fermix.toml --check
  ```

## English Usage

Pure Python 3 standard library (`tomllib`, `struct`, `zlib`, `hashlib`, `json`, `argparse`) with zero third-party packages:

- `pack`: Deterministically packs `abi/public.h`, `obj/{target}.o`, and canonical `meta/manifest.json` into an 8-byte aligned `FMXPKG1` archive.
- `inspect`: Prints header metadata, validated manifest JSON, and sorted TOC entries.
- `verify`: Validates header CRC-32, TOC ordering, path safety, zeroed padding, per-entry CRC-32, manifest SHA-256 bijection, and optional `--target` / `--abi-version` pre-link gates.
- `extract-obj`: Verifies the archive and extracts `obj/{target}.o`.
- `check-manifest`: Parses and validates `fermix.toml` (including `[security].allow_caps` and fail-closed `#209` `sig_alg`/`alg_id`/`key_id` registry rules, plus optional `--check-lock`).
- `lock`: Generates or checks (`--check`) a deterministic `fermix.lock` pinning exact SHA-256 digests and optional signature metadata (`sig_alg`, `alg_id`, `key_id`).

## Tests

```bash
python3 -m unittest discover -s tools/fermix-pkg/tests -v
```
