# fermix-full

Dual-track packaging for the Fermix toolchain, built from the same source tree.

## Artifacts

`python3 tools/fermix-full/build.py --out-dir <dir>` produces:

| Binary | Role | Budget |
| --- | --- | --- |
| `fermix` | Minimal self-hosted core compiler (`check` / `emit` / `build` / ...) | stripped `<= 8 MiB` |
| `fermix-fmt` | Standalone trivia-preserving formatter sibling | sibling binary |
| `fermix-lsp` | Standalone JSON-RPC 2.0 language server sibling | sibling binary |
| `fermix-native` | Standalone x86_64/ELF64 native backend sibling | sibling binary |
| `fermix-full` | All-in-one bundle with unified CLI dispatch | stripped `<= 10 MiB` |

`fermix-full` embeds the four stripped binaries and dispatches:

```text
fermix-full check|emit|emit-*|build|run|test|export-h|bindgen-rust|cache|version ...
fermix-full fmt [--check] [--write|-w] [file.fmx]
fermix-full lsp [--stdio]
fermix-full native [--O0|--O2] [<in.fcore>|-] -o <out_elf>
```

The unified launcher writes only the selected embedded payload to a private
temporary file, runs it with inherited stdio, propagates its exit status, and
removes the temporary file before returning.

## Build & Test

```sh
python3 tools/fermix-full/build.py --out-dir /tmp/fermix-full-build
python3 tools/fermix-full/verify.py
```

The builder probes `CC` / `gcc` / `clang` / `cc` for `-std=c23` or `-std=c2x`,
compiles the core compiler once from `bootstrap/seed/fermix1.c` plus
`runtime/fermix_std.c`, emits the sibling tools with that compiler, and then
links the bundled launcher. Size budgets follow
[`docs/BINARY_SIZE_BUDGET.md`](../../docs/BINARY_SIZE_BUDGET.md).
