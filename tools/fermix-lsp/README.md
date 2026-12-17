# fermix-lsp

Standalone pure-Fermix Language Server Protocol server over JSON-RPC 2.0 stdio
(zero Rust, sibling binary to `fermix`).

## Features

- **`textDocument/publishDiagnostics`**:
  - Unterminated string / character / block comment literals.
  - Unbalanced or mismatched delimiters (`()`, `[]`, `{}`).
  - Missing `;` after `let` / `var` declarations.
  - Receiver-mode mismatches (`E1007`): missing `.inout.` on mutating methods and
    missing `.sink.` on consuming methods (including built-in `Vec` / `HashMap` /
    `RingBuf` containers).
- **`textDocument/definition`**: resolves functions, structs, enums, interfaces,
  type aliases, constants, locals, parameters, and fields (including open sibling docs).
- **`textDocument/hover`**: renders function signatures and binding types (explicit
  annotations and simple inferred types such as `vec_new.[T]()`).
- **`textDocument/completion`**: infers receiver types through `ls_infer_expr_type`
  (explicit annotations and `vec_new` / `hashmap_new` / `ringbuf_new` initializers)
  and offers `.inout.` mutating methods plus `.sink.drop` for `Vec`, `HashMap`, and
  `RingBuf`, along with fields for user-defined `struct` types in the current document.
- **`textDocument/documentSymbol`**: lists top-level `fn`, `struct`, `enum`, `interface`,
  `const`, and `type` declarations with ranges and selection ranges.
- **`textDocument/codeAction`**: offers Quick Fix `.inout.` / `.sink.` receiver-mode
  insertions for `E1007` diagnostics.

## Build & Test

```sh
python3 tools/fermix-lsp/build.py --out /tmp/fermix-lsp
python3 tools/fermix-lsp/verify.py
```

The server speaks `Content-Length` framed JSON-RPC 2.0 on stdin/stdout and writes
responses unbuffered. It is emitted from `fermix_lsp.fmx` by the Stage-1 compiler and
linked against `runtime/fermix_std.c`; it is intentionally decoupled from the core
`fermix` binary to preserve the 1 MiB core budget.
