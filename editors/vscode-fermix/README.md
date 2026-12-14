# Fermix for Visual Studio Code

Zero-dependency syntax highlighting, language configuration, and live Stage-1 `fermix1 check --format=json` diagnostics (with `fermix lsp` fallback) for the Fermix (`.fmx`) programming language.

## Features

- **Native Stage-1 `fermix1 check --format=json` Diagnostics**: Runs `fermix1 check --format=json` on open, save, and debounced edit, mapping structured JSON diagnostics (`file`, `line`, `col`/`column`, `code`, `function`, `message`, `hint`) into native VS Code Problems entries with error codes, `source: "fermix1"`, and actionable `hint:` guidance in both the diagnostic message and related information.
- **Fallback `fermix lsp` Support**: Preserves zero-dependency JSON-RPC stdio fallback to `fermix lsp` when `fermix.useStage1Diagnostics` is disabled or when `fermix1` is not available on `PATH` (configurable via `fermix.enableLspFallback`, `fermix.lspPath`, and `fermix.lspArgs`).
- **Fermix v0.2 Syntax Highlighting**: Full TextMate grammar (`syntaxes/fermix.tmLanguage.json`) covering:
  - Declarations, ownership/parameter modes (`sink`, `inout`, `let`, `var`), and error-handling (`try`, `catch`, `fail`).
  - Concurrency, capability, and bare-metal syntax (`parallel`, `raw(...)`, `using(...)`, `Mem`, `Asm`, `FFI`).
  - Contracts and bounded loops (`where`, `requires`, `ensures`, `invariant`, `loop(max = ...)`).
  - Attributes and overflow-checked/saturating/wrapping intrinsics (`@bitfield`, `@mmio`, `@no_recursion`, `@zeroed`, `@must_use`, `@export`, `@align`, `@packed`, `@comptime`, `@sat_add`/`@sat_sub`/`@sat_mul`, `@wrap_add`/`@wrap_sub`/`@wrap_mul`, `@checked_add`/`@checked_sub`/`@checked_mul`).
  - Primitive types (`u8`–`u64`, `i8`–`i64`, `usize`, `isize`, `f32`, `f64`, `bool`, `str`, `void`).
- **Language Configuration**: Line (`//`) and block (`/* ... */`) comment toggling, bracket matching, auto-closing pairs, and surrounding pairs.

## Configuration

| Setting | Default | Description |
| --- | --- | --- |
| `fermix.compilerPath` | `"fermix1"` | Path to the Stage-1 `fermix1` executable used for `check --format=json`. |
| `fermix.useStage1Diagnostics` | `true` | Enable native `fermix1 check --format=json` diagnostics. Set `false` to use `fermix lsp` directly. |
| `fermix.diagnosticsOnChange` | `true` | Run diagnostics automatically as you type (debounced). |
| `fermix.diagnosticsDebounceMs` | `350` | Debounce delay in milliseconds before checking unsaved edits. |
| `fermix.lspPath` | `"fermix"` | Executable path for the fallback `fermix lsp` language server. |
| `fermix.lspArgs` | `["lsp"]` | Arguments passed to `fermix.lspPath`. |
| `fermix.enableLspFallback` | `true` | Fall back to `fermix lsp` automatically if `fermix.compilerPath` is not found. |

## Install / Sideload

Copy or symlink this folder into your VS Code extensions directory, then reload VS Code (`Developer: Reload Window`):

### Linux / macOS

```sh
mkdir -p ~/.vscode/extensions
cp -r editors/vscode-fermix ~/.vscode/extensions/fermix
```

Or create a symlink to track updates from your checkout directly:

```sh
mkdir -p ~/.vscode/extensions
ln -s "$(pwd)/editors/vscode-fermix" ~/.vscode/extensions/fermix
```

### Windows (PowerShell)

```powershell
New-Item -ItemType Directory -Force "$HOME\.vscode\extensions" | Out-Null
Copy-Item -Recurse -Force "editors\vscode-fermix" "$HOME\.vscode\extensions\fermix"
```

## Development & Testing

```sh
cd editors/vscode-fermix
pnpm run typecheck   # tsc --noEmit -p .
pnpm run compile     # tsc -p . -> emits out/*.js
node --test test/*.test.mjs
```
